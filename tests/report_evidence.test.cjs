const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const read = name => fs.readFileSync(path.join(__dirname, '..', 'static', name), 'utf8');
class Element {
  constructor(tag, text = '') { this.tag = tag; this.textContent = text; this.children = []; }
  append(...nodes) { this.children.push(...nodes); }
  addEventListener(name, handler) { this[name] = handler; }
  setAttribute(key, value) { this[key] = value; }
  find(tag) { return this.children.flatMap(child => [...(child.tag === tag ? [child] : []), ...child.find(tag)]); }
}
const window = {};
const document = {createElement: tag => new Element(tag), createTextNode: text => new Element('text', text),
  createDocumentFragment: () => new Element('fragment')};
vm.runInNewContext(read('message-format.js'), {document, window, URL});
const render = window.RoundtableMessage.render;
const state = {
  evidence: [
    {id: 'E1', type: 'file', name: '报价单', excerpt: '<b>仅六个月</b>', scope: '适用期'},
    {id: 'E2', type: 'calculation', status: 'executed', expression: '100*6', result: '600'},
  ],
  report_references: [
    {section: '主要依据', line: '六个月的报价', ids: ['E1', 'E2']},
    {section: '重要分歧与核验', line: '计算有误', ids: ['E2'], legacy_match: true},
  ],
};

test('the preview opens the corrected price even when a secondary timing calculation appears first', () => {
  const timing = '取货时间在周五以前';
  const price = '[用户提供（未经外部核实）] 90元是20张的套餐。';
  const summary = {recommendation:'选乙店。'};
  const report = '## 当前建议与条件\n选乙店。\n\n## 主要依据\n- ' + timing + '（依据 E2）\n- ' + price + '（依据 E3）';
  const decision = {summary, evidence:[...state.evidence,
    {id:'E3', type:'user', name:'用户原话', excerpt:'90元是20张的套餐。'}], report_references:[
      {section:'主要依据', line:timing, ids:['E2']},
      {section:'主要依据', line:price, ids:['E3'], basis_kind:'correction'}
    ]};
  const preview = render(report, decision).find('dl')[0];
  assert.equal(preview.find('summary')[0].textContent, '用户原话');
  assert.equal(preview.find('blockquote')[0].textContent, '90元是20张的套餐。');
});

test('a peer citation on an earlier calculation is never promoted to the current recommendation', () => {
  const d = {...state, discussion_mode:'roundtable', summary:{recommendation:'改为短租。',
    basis:[{status:'inference', text:'只需要两个月。'}]}};
  const view = render('## 当前建议与条件\n改为短租。\n\n## 重要分歧与核验\n- 计算有误', d);
  assert.equal(view.find('dl')[0].find('code').length, 0);
  assert.equal(view.find('dl')[0].find('dt')[0].textContent, '模型推断');
  assert.equal(view.find('code')[0].textContent, '100*6 = 600');
});

test('a short direct reply leads with its checked draft and has independent copy targets', async () => {
  const copied = [];
  const el = (tag, props = {}, children = []) => {
    const element = new Element(tag, props.text || '');
    element.append(...children.filter(Boolean));
    return element;
  };
  const ctx = {document, window:{}, URL, el, dateText: () => '', providerName: name => name,
    teamChatAvatar: () => el('span'), messageIcon: () => el('span'), memberReplyActions: () => [],
    navigator: {clipboard: {writeText: async text => copied.push(text)}}, clearTimeout() {}, setTimeout() {}, showToast() {}};
  const app = read('app.js');
  vm.runInNewContext(read('message-format.js'), ctx);
  vm.runInNewContext(read('discussion-presentation.js'), ctx);
  vm.runInNewContext(app.slice(app.indexOf('function teamChatMessage('), app.indexOf('function teamChatHistory(')), ctx);
  const draft = '两班都够开班，周三省270元，建议订周三。';
  const reason = '根据最新名单，15＋16－12＝19人。';
  const item = {id:'sample', role:'quick_p1', kind:'assistant', provider:'DeepSeek', draft_first:true,
    sendable_text:draft, content:reason + '可原样发送：' + draft};
  const run = {id:'instant', status:'completed', decision:{response_kind:'direct_member'}};
  const view = ctx.teamChatMessage(item, run);
  assert.equal(view.find('p')[0].textContent, draft);
  assert.equal(view.find('summary')[0].textContent, '查看回复说明');
  assert.equal(view.find('details')[0]['data-analysis-key'], 'instant/sample/reply');
  assert.deepEqual(view.find('button').map(b => b.textContent), ['复制这段话','复制说明']);
  for (const button of view.find('button')) await button.click();
  assert.deepEqual(copied, [draft, reason]);
  const identical = ctx.teamChatMessage({...item, content:draft}, run);
  assert.equal(identical.find('details').length, 0);
  assert.equal(identical.find('button').length, 1);
  const normal = ctx.teamChatMessage({...item, draft_first:false}, run);
  assert.equal(normal.find('details').length, 0);
  assert.ok(normal.find('text').some(t => t.textContent === reason));
});

test('the dedicated copy control contains only the displayed outbound wording', async () => {
  const copied = [];
  const context = {document, window: {}, URL, clearTimeout() {}, setTimeout() {},
    navigator: {clipboard: {writeText: async text => copied.push(text)}}};
  vm.runInNewContext(read('message-format.js'), context);
  const show = context.window.RoundtableMessage.render;
  const draft = '请问最晚几点能确认场地是否可用？';
  const reason = '按新取舍，先联系河西书屋。';
  const memberText = reason + '可单独复制这一行：' + draft;
  const view = show(memberText, null, false, draft);
  const button = view.find('button').find(node => node.textContent === '复制这段话');
  assert.ok(button);
  assert.equal(view.find('p').find(node => node.className === 'sendable-text').textContent, draft);
  assert.equal(view.find('text').map(node => node.textContent).join(''), reason);
  await button.click();
  assert.deepEqual(copied, [draft]);
  assert.equal(show(memberText).find('button').length, 0);

  const saved = {summary: {recommendation: reason, next_steps: [draft]}, sendable_text: draft};
  const report = show('## 当前建议与条件\n' + reason + '\n\n## 下一步\n- ' + draft, saved);
  assert.equal(report.find('p').filter(node => node.className === 'sendable-text').length, 1);
  await report.find('button').find(node => node.textContent === '复制这段话').click();
  assert.deepEqual(copied, [draft, draft]);
});

test('a decision immediately shows its conditions, action, disagreement and checked sources', () => {
  const advice = '先向供应商确认报价。\n总价在预算内，再决定是否采购。';
  const report = '## 当前建议与条件\n' + advice + '\n\n成立条件：\n- 报价适用期\n\n## 下一步\n- 询问税率\n\n## 主要依据\n- 六个月的报价（依据 E1、E2）';
  const participants = ['甲','乙','丙'].map((label, i) => ({id:'p' + i,label}));
  const final_opinions = participants.map((member, i) => ({participant:member.id, subject:'采购',
    stance: i === 2 ? 'oppose' : 'conditional', reason: i === 2 ? '税率未核实' : '需要总价'}));
  const decision = {...state, participants, final_opinions, summary:{recommendation:advice, conditions:['报价适用期'], next_steps:['询问税率']}};
  const textOf = element => element.textContent + element.children.map(textOf).join('');
  const rendered = render(report.replace(/\n/g, '\r\n'), decision);
  const disclosure = rendered.find('details').find(item => item.className === 'report-details');
  assert.ok(disclosure);
  assert.equal(disclosure.open, false);
  const preview = rendered.find('dl')[0];
  assert.ok(textOf(rendered.children[0]).startsWith(advice.replace('\n', '')));
  assert.ok(textOf(preview).includes('采购 · 2 位有条件支持，1 位反对'));
  assert.ok(textOf(preview).includes('丙 反对：税率未核实'));
  assert.ok(textOf(preview).includes('询问税率'));
  assert.ok(textOf(preview).includes('报价适用期'));
  assert.deepEqual(preview.find('summary').map(item => item.textContent), ['报价单', '计算过程']);
  assert.ok(textOf(disclosure).includes('报价适用期'));
  assert.ok(!textOf(disclosure).includes('先向供应商'));
  assert.deepEqual(disclosure.find('summary').map(item => item.textContent), ['查看完整报告', '报价单', '计算过程']);
  assert.equal(render(report, decision, true).find('details').find(item => item.className === 'report-details').open, true);
});

test('a requested short draft leads the report and the complete advice remains available', () => {
  const advice = '根据最新报价，建议选乙店。';
  const draft = '建议选乙店。比甲店省10元。';
  const report = '## 当前建议与条件\n' + advice + '\n\n## 下一步\n- 转发给社长';
  const decision = {draft_first: true, sendable_text: draft, participants: [{id:'p1', label:'成员'}],
    final_opinions: [{participant:'p1', stance:'support', subject:'乙店'}],
    summary: {recommendation: advice, next_steps: ['转发给社长']}};
  const tree = render(report, decision);
  assert.equal(tree.children[0].className, 'sendable-draft');
  assert.equal(tree.children[0].find('p')[0].textContent, draft);
  const detail = tree.find('details').find(item => item.className === 'report-details');
  assert.ok(detail.find('text').some(item => item.textContent.includes(advice)));
  assert.ok(!tree.find('dl')[0].find('dt').some(item => item.textContent === '下一步'));
});

test('a short conclusion copies only the requested answer, while the report stays available', async () => {
  const answer = '选乙，能坐下所有人且没有超预算。';
  const report = '## 当前建议与条件\n' + answer + '\n\n## 下一步\n- 带上名单';
  const copied = [];
  const context = {document, window: {}, URL, clearTimeout() {}, setTimeout() {},
    navigator: {clipboard: {writeText: async text => copied.push(text)}}};
  vm.runInNewContext(read('message-format.js'), context);
  const show = context.window.RoundtableMessage.render;
  const d = {short_delivery: true, summary: {recommendation: answer, next_steps: ['带上名单']}};
  const short = show(report, d);
  assert.equal(short.find('dl').length, 0);
  assert.equal(short.find('details')[0].open, false);
  assert.ok(short.find('details')[0].find('text').some(item => item.textContent.includes('带上名单')));
  const copy = short.find('button')[0];
  assert.equal(copy.textContent, '复制结论');
  await copy.click();
  assert.deepEqual(copied, [answer]);
  const draft = show(report, {...d, draft_first:true, draft_from:'甲', sendable_text:'请帮我确认能坐下24人吗？'});
  assert.equal(draft.find('small')[0].textContent, '来自 甲 对你的回复');
  assert.deepEqual(draft.find('button').map(item => item.textContent), ['复制这段话']);
  assert.equal(show('另一条消息', d).find('button').length, 0);
});

test('a bounded comparison keeps the full report and signals open questions without adding them to the answer', () => {
  const recommendation = '就「时间灵活」而言，乙线每小时一班。\n\n你更不愿放弃哪一点？';
  const report = '## 当前建议与条件\n' + recommendation + '\n\n## 未决问题\n- 末班车几点？';
  for (const extra of [{unknowns:['末班车几点？']}, {unresolved:['末班车几点？']}, {unknowns:[]}, {unknowns:['   ']}]) {
    const d = {short_delivery:true, summary:{recommendation, unknowns:extra.unknowns}, unresolved:extra.unresolved};
    const result = render(report, d);
    const pending = Boolean(extra.unresolved || extra.unknowns[0]?.trim());
    assert.equal(result.find('summary')[0].textContent, pending ? '查看完整报告 · 含待确认事项' : '查看完整报告');
    assert.equal(result.find('button')[0].textContent, '复制结论');
    assert.ok(result.find('details')[0].find('text').some(node => node.textContent.includes('末班车几点')));
  }
});

test('reviews link the actual note, prior claim and peer check without inferring consensus', () => {
  const raw = '<img src=invalid> [点此](https://example.invalid)';
  const change = {by:'甲', claim:'原来选乙', note:raw, number:2, reason:'总价已变', label:'修正判断'};
  const d = {summary:{recommendation:'重算后选甲。', next_steps:['查报价']}, participants:[{id:'p1',label:'甲'},{id:'p2',label:'乙'}],
    final_opinions:[{participant:'p1', subject:'选甲', stance:'support', reason:'能省10元'}],
    discussion_checks:{changes:[change],missing:['乙'],premises:[
      {by:'乙',about:'甲',claim:'按原价比较',premise:'加急费算进去了吗？',effect:'算上加急后差价会变。'}]}};
  const view = render('## 当前建议与条件\n重算后选甲。\n\n## 下一步\n查报价', d).find('dl')[0];
  assert.deepEqual(view.find('dt').map(el => el.textContent), ['补充后的复评','关键前提','下一步','成员意见']);
  assert.equal(view.find('a').length + view.find('img').length, 0);
  const text = view.find('div').map(el => el.textContent).join(' ');
  for (const phrase of [raw, '原来选乙', '总价已变', '乙没有单独记录', '乙 核对 甲', '差价会变', '甲 支持：能省10元']) {
    assert.ok(text.includes(phrase), phrase);
  }
  assert.equal(view.find('details').length, 3);
  assert.ok(!text.includes('2 位支持'));
  d.discussion_checks.coverage = [{number:1, note:raw, effects:[{by:'甲',effect:'新人数要换场地'}],missing:['乙']},
    {number:2,effects:[],missing:[]}];
  const multi = render('## 当前建议与条件\n重算后选甲。\n\n## 下一步\n查报价', d).find('dl')[0];
  assert.ok(multi.find('summary')[0].textContent.includes('第 1 条补充缺少部分复评'));
  assert.ok(multi.find('div').some(el => el.textContent.includes('甲 · 新人数要换场地')));
  assert.ok(multi.find('div').some(el => el.textContent.includes('乙未单独记录这条补充的影响')));
  assert.equal(multi.find('a').length + multi.find('img').length, 0);
  d.discussion_checks.changes = [{...change, member_id:'p1'},
    {...change, member_id:'p1', claim:'仍有其他费用', label:'维持原主张', reason:'运费条款未变'}];
  const grouped = render('## 当前建议与条件\n重算后选甲。\n\n## 下一步\n查报价', d).find('dl')[0];
  const heading = grouped.find('summary')[0].textContent;
  assert.equal(heading.split('甲 逐项复评').length, 2);
  assert.ok(!heading.includes('维持原主张'));
  assert.ok(grouped.find('div').some(el => el.textContent.includes('运费条款未变')));
});

test('a shared assumption remains a hypothesis, with both claims and a test, never a source or vote', () => {
  const content = '## 当前建议与条件\n先确认活动日期。\n\n## 下一步\n- 核对两个时段的价格';
  const detail = {by:'甲',about:'乙',own_claim:'租一整天',peer_claim:'租一天',premise:'必须一次办完？',
    alternative:'可以分两次开会',test:'<img src=x> 两组能否分开到场？',effect:'若能错峰则分场'};
  const decision = {discussion_mode:'deep', discussion_checks:{shared:[detail]},
    summary:{recommendation:'先确认活动日期。',basis:[{status:'inference',text:'这是估算结果'}],
      unknowns:['会场可否拆分？'],conditions:['允许错峰'],next_steps:['核对两个时段的价格']},
    participants:[{id:'p1',label:'甲'}, {id:'p2',label:'乙'}], final_opinions:[]};
  const view = render(content, decision).find('dl')[0];
  assert.deepEqual(view.find('dt').map(e => e.textContent), ['成立条件','下一步','尚待核实','模型推断','可能的盲区']);
  assert.equal(view.find('img').length + view.find('a').length, 0);
  assert.ok(view.find('summary')[0].textContent.includes('必须一次办完？'));
  const items = view.find('div').map(el => el.textContent).join(' ');
  for (const phrase of ['租一整天','租一天','分两次开会','若能错峰','<img src=x>']) assert.ok(items.includes(phrase));
  decision.final_opinions = [{participant:'p1',stance:'support',subject:'分场',reason:'可以错峰'},
    {participant:'p2',stance:'oppose',subject:'分场',reason:'场地只能连租'}];
  const titles = () => render(content, decision).find('dl')[0].find('dt').map(e => e.textContent);
  assert.ok(titles().includes('意见分歧'));
  decision.final_opinions[0].calculation_warning = '复算 <img> 应为 120 元。';
  const checked = render(content, decision);
  assert.ok(checked.find('div').some(el => el.textContent.includes('可以错峰 【算式核对】复算 <img> 应为 120 元。')));
  assert.equal(checked.find('img').length, 0);
  decision.final_opinions[1].subject = '增加预算';
  assert.ok(!titles().includes('意见分歧'));
  decision.short_delivery = true;
  decision.discussion_checks.missing = ['乙'];
  const short = render(content, decision);
  assert.equal(short.find('dl').length, 0);
  assert.ok(short.find('p').some(p => p.textContent.includes('缺少成员复评')));
});

test('the latest attributed revision is readable before expanding, without inventing a change of recommendation', () => {
  const advice = '仍选乙。';
  const source = '## 当前建议与条件\n' + advice + '\n\n## 下一步\n- 问清附加费';
  const row = {by:'甲', number:1, decision:'revise', label:'修正原主张', claim:'场地够用', note:'增加了两个人', reason:'甲座位不足。'};
  const d = {discussion_mode:'deep', summary:{recommendation:advice, next_steps:['问清附加费']},
    discussion_checks:{changes:[row], missing:[]}};
  const focus = () => render(source, d).find('div').filter(el => el.className === 'report-revision-text');
  assert.deepEqual(focus().map(e => e.textContent), ['甲 修正了判断 · 甲座位不足。']);
  const newest = {...row, number:2, by:'乙', reason:'价格仍适用。', decision:'retain', label:'维持原主张'};
  d.discussion_checks.changes.push(newest);
  assert.equal(focus().length, 0);
  d.discussion_checks.changes.push({...newest, decision:'open', reason:'需核实收费范围。'});
  assert.deepEqual(focus().map(e => e.textContent), ['乙 暂时无法确定 · 需核实收费范围。']);
  d.discussion_checks.coverage = [{number:3, effects:[], missing:['甲','乙']}];
  assert.equal(focus().length, 0);
  d.discussion_checks = {changes:[{...row, note:''}], missing:['乙']};
  assert.equal(focus().length, 0);
  d.discussion_checks = {changes:[{...row, decision:undefined}], missing:[]};
  assert.equal(focus().length, 0);
});

test('action preview keeps conflicts first and skips identical rows without merging close numbers', () => {
  const advice = '选乙。';
  const condition = '费用不超过 200 元。';
  const next = '核对总价。';
  const evidence = '报价有效期有冲突';
  const d = {...state, discussion_mode:'roundtable',summary:{recommendation:advice,
    conditions:[advice,condition], next_steps:[condition,' ',next], unknowns:[next,'费用不超过 201 元。']},
    report_references:[{section:'主要依据',line:evidence,ids:['E1'],basis_kind:'conflict'}]};
  const source = '## 当前建议与条件\n' + advice + '\n\n## 主要依据\n- ' + evidence + '（依据 E1）\n\n## 下一步\n- ' + next;
  const preview = render(source, d).find('dl')[0];
  assert.deepEqual(preview.find('dt').map(e => e.textContent), ['依据有冲突','成立条件','下一步','尚待核实']);
  assert.ok(preview.find('div').some(e => e.textContent === '费用不超过 201 元。'));
  assert.ok(preview.find('text').some(e => e.textContent === condition));
  assert.ok(preview.find('text').some(e => e.textContent === next));
});

test('the tally keeps distinct and unspecified proposals apart and counts only final opinions', () => {
  const participants = ['甲','乙','丙','丁'].map(label => ({id:label, label}));
  const final_opinions = [
    {participant:'甲', subject:'选 A', stance:'support', reason:'预算内'},
    {participant:'乙', subject:'选 B', stance:'support', reason:'省时'},
    {participant:'丙', subject:'', stance:'oppose', reason:'价格未定'},
  ];
  const tree = render('## 当前建议与条件\n先核实。\n\n## 下一步\n查报价', {
    summary:{recommendation:'先核实。', next_steps:['查报价']}, participants, final_opinions, user_updates_during_discussion:true,
  });
  const preview = tree.find('dl')[0].find('div').map(item => item.textContent);
  assert.ok(preview.includes('选 A · 1 位支持'));
  assert.ok(preview.includes('选 B · 1 位支持'));
  assert.ok(preview.includes('丙（未指明方案） · 1 位反对'));
  assert.ok(preview.includes('丁未作最终表态'));
  assert.ok(preview.includes('部分意见基于你补充前的条件。'));
});

test('review bubbles expose only unambiguous saved evidence and can open its excerpt in one click', () => {
  const sources = window.RoundtableMessage.sourceDetails;
  assert.equal(sources(state, ['E1'])[0].find('blockquote')[0].textContent, '<b>仅六个月</b>');
  assert.equal(sources(state, ['E1','X']).length, 0);
  assert.equal(sources({...state, evidence:[...state.evidence,state.evidence[0]]}, ['E1']).length, 0);
});

test('repeated references show each source once in first-use order without hiding a broken link', () => {
  const sources = window.RoundtableMessage.sourceDetails;
  const details = sources(state, ['E2', 'E1', 'E2', 'E1']);
  assert.equal(details.length, 2);
  assert.equal(details[0].find('code')[0].textContent, '100*6 = 600');
  assert.equal(details[1].find('blockquote')[0].textContent, '<b>仅六个月</b>');
  assert.equal(sources(state, ['E2', 'E2', 'missing']).length, 0);
  const ambiguous = {...state, evidence:[...state.evidence, {...state.evidence[1], result:5}]};
  assert.equal(sources(ambiguous, ['E2','E2']).length, 0);
});

test('show a short computed result beside a review while keeping the expression, scope and long decimals inside', () => {
  const readout = entry => window.RoundtableMessage.sourceDetails({evidence:[entry]}, ['E2']);
  const row = {...state.evidence[1], scope:'按两组的实际数量计算'};
  const [detail] = readout(row);
  assert.equal(detail.find('summary')[0].textContent, '核验算式 · 600');
  assert.equal(detail.find('code')[0].textContent, '100*6 = 600');
  assert.equal(detail.find('p')[0].textContent, row.scope);
  assert.equal(readout({...row, expression:'3-3', result:0})[0].find('summary')[0].textContent, '核验算式 · 0');
  assert.equal(readout({...row, expression:'1/3', result:'0.333333333'})[0].find('summary')[0].textContent, '计算过程');
  assert.equal(readout({...row, status:'not_run'}).length, 0);
});

test('ordinary replies, short answers and reports without a matching saved recommendation stay readable in full', () => {
  const full = '## 当前建议与条件\n先核对总价。\n\n## 下一步\n- 找到报价单。';
  for (const [text, decision] of [[full, null], [full, state], [full, {summary:{recommendation:'另一条建议。'}}],
    [full, {summary:{recommendation:'先核对总价。'}}],
    [full.split('\n\n')[0], {summary:{recommendation:'先核对总价。'}}]]) {
    assert.equal(render(text, decision).find('details').length, 0);
    assert.equal(render(text, decision).find('h2').length, text.includes('下一步') ? 2 : 1);
  }
});

test('a cited claim exposes the original excerpt and the actual calculation in place', () => {
  const tree = render('## 主要依据\n- 六个月的报价（依据 E1、E2）', state);
  assert.deepEqual(tree.find('summary').map(el => el.textContent), ['报价单', '计算过程']);
  assert.equal(tree.find('blockquote')[0].textContent, '<b>仅六个月</b>');
  assert.equal(tree.find('b').length, 0);
  assert.equal(tree.find('code')[0].textContent, '100*6 = 600');
  assert.equal(tree.find('details').every(el => !el.open), true);
});

test('a retrieved web citation exposes its checked excerpt, retrieval date and original page', () => {
  const evidence = [{id: 'E1', type: 'web', name: '公开条目', excerpt: '原文摘录',
    retrieved_at: '2026-01-01T00:00:00+00:00', attribution: '条目作者', url: 'https://example.org/page'}];
  const report_references = [{section: '主要依据', line: '有原文', ids: ['E1']}];
  const tree = render('## 主要依据\n- 有原文（依据 E1）', {evidence, report_references});
  assert.equal(tree.find('blockquote')[0].textContent, '原文摘录');
  assert.ok(tree.find('small')[0].textContent.includes('读取时间'));
  assert.equal(tree.find('a')[0].href, 'https://example.org/page');
});

test('only an unambiguous saved finding matches a legacy line without IDs', () => {
  const old = '## 重要分歧与核验\n- 计算有误\n  回应：接受纠错';
  const archived = render(old, state);
  assert.equal(archived.find('h2')[0].find('text')[0].textContent, '成员核验记录');
  assert.equal(archived.find('details').length, 1);
  assert.equal(render(old).find('h2')[0].find('text')[0].textContent, '重要分歧与核验');
  const current = {...state, report_references: [{...state.report_references[1], section:'成员核验记录'}]};
  assert.equal(render(old.replace('重要分歧与核验', '成员核验记录'), current).find('details').length, 1);
  const conflicting = {...state, report_references: [{...state.report_references[1], legacy_match: false}]};
  assert.equal(render(old, conflicting).find('details').length, 0);
  assert.equal(render(old.replace('计算有误', '另一项计算'), state).find('details').length, 0);
});

test('a multi-line claim must match through its last line', () => {
  const row = {section: '主要依据', line: '总价已列明\n包含六个月', ids: ['E1']};
  const saved = {...state, report_references: [row]};
  const quoted = '## 主要依据\n- 总价已列明\n包含六个月（依据 E1）';
  assert.equal(render(quoted, saved).find('details').length, 1);
  assert.equal(render(quoted.replace('六个月', '一年'), saved).find('details').length, 0);
});

test('other sections, unknown IDs, ordinary replies and unexecuted calculations never gain a source', () => {
  const line = '## 主要依据\n- 六个月的报价（依据 E1、E2）';
  for (const tree of [render(line.replace('主要依据', '下一步'), state), render(line.replace('E2', 'E9'), state),
    render(line), render(line, {...state, evidence: [state.evidence[0], {...state.evidence[1], status: 'not_run'}]})]) {
    assert.equal(tree.find('details').length, 0);
  }
});

test('a deliberate skipped agreement, a missing reply and an unproven link have different labels', () => {
  const el = (tag, props = {}, children = []) => {
    const node = new Element(tag, props.text || '');
    node.append(...children.filter(Boolean));
    return node;
  };
  const ctx = {document, el};
  const app = read('app.js');
  vm.runInNewContext(app.slice(app.indexOf('function decisionRecord('), app.indexOf('function renderTeamProgress(')), ctx);
  const positive = {id:'R1', author:'p2', claim_id:'P2C1', verdict:'supported', important:false, evidence_ids:['E1']};
  const decision = {skipped_agreements:['p2'], evidence:[
    {id:'E1', type:'calculation', status:'executed', expression:'300-260', result:'40'},
    {id:'E2', type:'calculation', status:'not_run', expression:'300 vs 260', result:'未能计算'}
  ], reviews:[positive, {...positive, id:'R2', author:'p1'}, {...positive, id:'R3', important:true},
    {...positive, id:'R4', verdict:'unverified', metric_limit_explained:true},
    {...positive, id:'R5', evidence_ids:[]}, {...positive, id:'R6'}],
    extra_round:{reviews:[{...positive,id:'R7'}]}, responses:[{finding_id:'R6',reason:'我核对了运费。'}]};
  const node = ctx.decisionRecord({id:'round',workflow:'decision_v1',decision},new Set());
  const copy = node.find('p').map(row=>row.textContent);
  assert.equal(copy.filter(t=>t.includes('无需重复回应')).length,1);
  assert.equal(copy.filter(t=>t.includes('尚无回应记录')).length,5);
  assert.equal(copy.filter(t=>t.includes('我核对了运费')).length,1);
  assert.ok(copy.includes('300-260 = 40'));
  assert.ok(copy.includes('300 vs 260 · 未能计算'));
  assert.equal(node.find('strong').filter(row=>row.textContent.includes('指标关系未证实')).length,1);
});

test('a concise team answer copies just the conclusion and keeps individual replies under details', async () => {
  const copied = [];
  const el = (tag, props = {}, children = []) => {
    const node = new Element(tag, props.text || '');
    node.append(...children.filter(Boolean));
    return node;
  };
  const ctx = {window: {}, document, el, dateText: () => '', providerName: name => name,
    teamChatAvatar: () => el('span'), messageIcon: () => el('span'), memberReplyActions: () => [],
    navigator: {clipboard: {writeText: async value => copied.push(value)}}, showToast() {}};
  const app = read('app.js');
  vm.runInNewContext(app.slice(app.indexOf('function teamChatMessage('), app.indexOf('function teamChatHistory(')), ctx);
  const brief = '22张应选甲店，省22元。';
  const members = [{role:'clarifier', provider:'DeepSeek', content:brief},
    {role:'quick_p2', provider:'Kimi', content:'选甲店，22张共98元，比乙店的120元便宜22元。'}];
  const run = {id:'quick', workflow:'decision_v1', decision:{concise_reply:brief, response_kind:'quick_group'}, discussion: members};
  vm.runInNewContext(read('discussion-presentation.js'), ctx);
  const [entry] = ctx.window.RoundtableDiscussion.timeline([], [run], []);
  const node = ctx.teamChatMessage(entry.item, entry.run, entry.stage, entry.members);
  assert.equal(node.find('details').length, 1);
  assert.equal(node.find('summary')[0].textContent, '查看成员答复');
  assert.equal(node.find('details')[0].find('p').length, 2);
  await node.find('button')[0].click();
  assert.deepEqual(copied, [brief]);
});

test("accepted corrections require a matching finding, and cannot displace a conflict", () => {
  const reference = {...state.report_references[1],accepted_change:{authors:["甲"],reviewers:["乙"],
    original:"总计500元",objection:"算式有误",response:"应为600元"}};
  const decision = {...state,discussion_mode:"deep",summary:{recommendation:"对照报价核实"},
    report_references:[reference]};
  const report = "## 当前建议与条件\n对照报价核实\n\n## 重要分歧与核验\n- 计算有误（依据 E2）";
  const get = (doc, info) => render(doc,info).find("dl")[0];
  const has = (doc,info) => Boolean(get(doc,info)?.find("dt").some(item => item.textContent === "成员更正"));
  assert.equal(has(report,decision),true);
  assert.ok(get(report,decision).find("strong").some(el => el.textContent === "100 × 6 = 600"));
  assert.equal(has(report.replace("计算有误","计算有待复核"),decision),false);
  assert.equal(has(report,{...decision,last_update:"U3"}),false);
  assert.equal(has(report,{...decision,evidence:[]}),false);
  const conflict = {...state.report_references[0],basis_kind:"conflict"};
  assert.equal(has(report+"\n\n## 主要依据\n- 六个月的报价（依据 E1、E2）",
    {...decision,report_references:[reference,conflict]}),false);
});
