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

test('the timeline groups only adjacent equivalent contributions and preserves an interjection', () => {
  const app = read('app.js');
  const controller = app.slice(app.indexOf('function renderDiscussionTimeline('), app.indexOf('function teamChatMessage('));
  const ctx = {teamChatMessage: (item, run, label, members) => [label, members.map(m => m.role).join(',')]};
  vm.runInNewContext(controller, ctx);
  const run = {id: 'round', steps: [{role:'analysis_p1', output:'same'}, {role:'analysis_p2', output:'same'},
    {role:'analysis_p3', output:'other source'}]};
  const turn = role => ({run, item: {role, content:'相同可见文本'}});
  const result = ctx.renderDiscussionTimeline([turn('analysis_p1'), turn('analysis_p2'), turn('analysis_p3'),
    {node: '补充'}, turn('analysis_p1')]);
  assert.deepEqual(Array.from(result, row => typeof row === 'string' ? row : Array.from(row)),
    [['独立分析','analysis_p1,analysis_p2'], ['', 'analysis_p3'], '补充', ['独立分析','analysis_p1']]);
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
  const run = {id:'quick', decision:{concise_reply:brief}};
  const node = ctx.teamChatMessage({...members[0],content:brief}, run, '', members);
  assert.equal(node.find('details').length, 1);
  assert.equal(node.find('summary')[0].textContent, '查看成员答复');
  assert.equal(node.find('details')[0].find('p').length, 2);
  await node.find('button')[0].click();
  assert.deepEqual(copied, [brief]);
});

test('completed reviews use their checked claim and response identity rather than visible text or raw claim IDs', () => {
  const app = read('app.js');
  const controller = app.slice(app.indexOf('function renderDiscussionTimeline('), app.indexOf('function teamChatMessage('));
  const ctx = {teamChatMessage: (item, run, label, members) => members.map(m => m.role).join(',')};
  vm.runInNewContext(controller, ctx);
  const run = {id:'offers', steps:[]};
  const review = (n, equivalence) => ({run, item:{role:'review_p' + n, content:'岗位职责可从乙的录用通知中核对。', equivalence}});
  const same = [review(1, 'same'),review(2, 'same'),review(3, 'same')];
  assert.deepEqual(Array.from(ctx.renderDiscussionTimeline(same)), ['review_p1,review_p2,review_p3']);
  const addressed = ['Kimi', '千问'].map((label, index) => {
    const entry = review(index + 1, 'same');
    entry.item.turn = {text:entry.item.content, reply_to:{kind:'member', label, text:'相同观点'}};
    return entry;
  });
  assert.deepEqual(Array.from(ctx.renderDiscussionTimeline(addressed)), ['review_p1','review_p2']);
  for (const changed of ['different', undefined]) {
    assert.deepEqual(Array.from(ctx.renderDiscussionTimeline([same[0],review(2, changed),same[2]])),
      ['review_p1','review_p2','review_p3']);
  }
});
