const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = {window: {}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '..', 'static', 'discussion-presentation.js'), 'utf8'), context);
const {timeline, waiting, turnPresentation, noteReceipt} = context.window.RoundtableDiscussion;

test('continuation checks both limits, even for a fresh hourly budget with no reset time', () => {
  const availability = (remaining, budget) => context.window.RoundtableDiscussion.recoveryAvailability(
    {needed: 2, remaining, budget});
  assert.equal(availability(7, {remaining: 1, resets_at: null}).limit, 'hour');
  assert.equal(availability(7, {remaining: 1, resets_at: '2000-01-01T00:00:00Z'}).enabled, false);
  assert.equal(availability(1, {remaining: 20}).limit, 'round');
  const ready = availability(7, {remaining: 2});
  assert.equal(ready.enabled, true);
  assert.match(ready.allowance, /至少需 2 次调用，本轮剩 7 次，本小时剩 2 次/);
  const unlimited = availability(7, {remaining: null, resets_at: null, unlimited: true});
  assert.equal(unlimited.enabled, true);
  assert.match(unlimited.allowance, /不限使用次数/);
  assert.equal(availability(1, {remaining: null, unlimited: true}).limit, 'round');
});

test('the wait uses running members, does not predict unstarted calls, and clears after the run', () => {
  const run = {status:'running', steps:[
    {role:'analysis_p1', provider:'DeepSeek', status:'running'},
    {role:'analysis_p2', provider:'Kimi', status:'running'},
    {role:'analysis_p3', provider:'千问', status:'pending'},
  ]};
  const name = value => value;
  assert.equal(waiting(run, false, name).text, 'DeepSeek、Kimi正在独立分析');
  run.decision = {phase:'research'};
  assert.match(waiting(run, false, name).text, /公开资料/);
  for (const status of ['awaiting_input', 'paused', 'completed', 'failed', 'needs_review']) {
    assert.equal(waiting({...run, status}, false, name).busy, false);
  }
  assert.equal(waiting(null, true, name).busy, true);
  assert.equal(waiting(null, false, name).text, '');
});

test('single replies distinguish a saved note, a dispatched one and a correction kept for later', () => {
  const name = value => value === 'kimi' ? 'Kimi' : value;
  const run = {status:'queued', decision:{direct_provider:'kimi'}, steps:[]};
  assert.equal(waiting(run, false, name).text, '已排队，本轮只问 Kimi');
  assert.match(noteReceipt(run, 'pending', name), /等待确认/);
  run.status = 'running';
  assert.doesNotMatch(waiting(run, false, name).text, /团队/);
  run.steps.push({role:'quick_p2', provider:'kimi', status:'running'});
  assert.equal(waiting(run, false, name).text, 'Kimi 正在回复');
  run.status = 'completed';
  assert.equal(noteReceipt(run, 'answered', name), '已随本轮问题发给 Kimi');
  assert.equal(noteReceipt(run, 'pending', name), '本轮未处理，已留给下一轮');
  run.decision.selected_members = [{provider:'kimi', model:'kimi-a'}];
  assert.equal(noteReceipt(run, 'pending', name, 'kimi'), '本轮未处理，保留给 Kimi · kimi-a');
  run.decision.selected_members.push({provider:'kimi', model:'kimi-b'});
  assert.equal(noteReceipt(run, 'pending', name, 'kimi'), '本轮未处理，保留给 Kimi');
  assert.equal(noteReceipt(run, 'forwarded', name), '已转入后续提问');
  assert.equal(waiting(run, false, name).busy, false);
  run.decision = {recovery:{kind:'late_update'}};
  assert.equal(noteReceipt(run, 'pending', name), '待确认更新建议');
  assert.equal(noteReceipt(run, 'answered', name), '成员已回应');
});

test('clarification waits only for explicitly addressed outstanding questions', () => {
  const note = {kind:'user', target_provider:'千问', status:'mention_queued'};
  const run = {status:'awaiting_input', discussion:[note]};
  assert.match(waiting(run, false, s => s).text, /千问/);
  note.status = 'mention_running';
  assert.equal(waiting(run, false, s => s).busy, true);
  note.status = 'answered';
  assert.equal(waiting(run, false, s => s).busy, false);
  note.status = 'mention_failed';
  assert.equal(waiting(run, false, s => s).busy, false);
});

test('reviews and responses show the reason and its source once, keeping the original in the record', () => {
  const reason = '这要看导师周五是否值班。' + '只有满足你的课表才能选。'.repeat(7);
  const item = {kind:'assistant', content: '核验记录\n- ' + reason + '\n- 另一条有条件的意见。',
    turn: {text: reason, detail_label:'完整核验（2 条）', reply_to:{kind:'member',label:'Kimi',text:'可以问能不能周五到岗。'}}};
  for (const role of ['review_p1','response_p2','extra_review','extra_response']) {
    const result = turnPresentation({...item, role});
    assert.equal(result.reference.label, '回应 Kimi');
    assert.equal(result.reference.text, item.turn.reply_to.text);
    assert.equal(result.text, reason);
    assert.equal(result.detail, '');
  }
  assert.ok(item.content.includes('另一条有条件的意见'));
  assert.equal(turnPresentation({...item,kind:'user'}), null);
  assert.equal(turnPresentation({...item,turn:null}), null);
});

test('a direct response stands alone while other stage notes remain expandable', () => {
  const text = '按你刚说的时间，可以先选周五。';
  const turn = {text, detail_label:'完整发言', reply_to:{kind:'user',label:'你',text:'我只有周五有空。'}};
  const item = {kind:'assistant', turn, content:text};
  assert.equal(turnPresentation(item).detail, '');
  assert.equal(turnPresentation(item).reference.label, '回复你');
  assert.equal(turnPresentation({...item,content:text+'\n\n核验记录'}).detail, '核验记录');
  assert.equal(turnPresentation({...item,turn:{text:'',detail_label:'查看原文'}}).detail, text);
});

test('the timeline groups only adjacent equivalent contributions and preserves an interjection', () => {
  const turn = (role, created_at) => ({role, created_at, content:'相同可见文本'});
  const run = {id:'round', workflow:'decision_v1', steps:[
    {role:'analysis_p1', output:'same'}, {role:'analysis_p2', output:'same'}, {role:'analysis_p3', output:'other source'},
  ], discussion:[
    turn('analysis_p1', '01'), turn('analysis_p2', '02'), turn('analysis_p3', '03'), turn('analysis_p1', '05'),
  ]};
  const messages = [{id:'note', content:'补充', created_at:'04'}];
  const result = timeline(messages, [run], []);
  assert.deepEqual(Array.from(result, row => row.message?.content || [row.stage, row.members.map(m => m.role).join(',')]),
    [['独立分析','analysis_p1,analysis_p2'], ['', 'analysis_p3'], '补充', ['独立分析','analysis_p1']]);
  run.discussion[1].later_user_notes = ['note'];
  assert.equal(timeline(messages, [run], []).length, 5);
});

test('completed reviews use their checked claim and response identity rather than visible text or raw claim IDs', () => {
  const grouped = discussion => Array.from(timeline([], [{id:'offers', workflow:'decision_v1', discussion}], []),
    row => row.members.map(m => m.role).join(','));
  const review = (n, equivalence) => ({role:'review_p' + n, content:'岗位职责可从乙的录用通知中核对。', equivalence});
  const same = [review(1, 'same'),review(2, 'same'),review(3, 'same')];
  assert.deepEqual(grouped(same), ['review_p1,review_p2,review_p3']);
  const addressed = ['Kimi', '千问'].map((label, index) => {
    const item = review(index + 1, 'same');
    item.turn = {text:item.content, reply_to:{kind:'member', label, text:'相同观点'}};
    return item;
  });
  assert.deepEqual(grouped(addressed), ['review_p1','review_p2']);
  for (const changed of ['different', undefined]) {
    assert.deepEqual(grouped([same[0],review(2, changed),same[2]]), ['review_p1','review_p2','review_p3']);
  }
});

test('forwarded notes stay at their own time with one linked receipt across retries', () => {
  const note = (id, status, time, origin) => ({kind:'user', id, status, content:'改到周一。', created_at:time, forwarded_from:origin});
  const run = (...discussion) => ({workflow:'decision_v1', discussion});
  const original = note('authored', 'forwarded', '1');
  const carried = note('carried', 'answered', '5', 'authored');
  const repeated = note('repeated', 'answered', '6');
  const messages = [{role:'user', id:'newer', created_at:'4', content:'改到周二。'}];
  const runs = [run(carried, repeated), run(note('retry', 'forwarded', '3', 'authored')),
    run(original, {id:'outdated', content:'原答复', created_at:'2'}), run(note('legacy', 'forwarded', '0'))];
  const entries = timeline(messages, runs, []);
  assert.deepEqual(Array.from(entries, x => x.item?.id || x.message.id),
    ['authored', 'outdated', 'newer', 'carried', 'repeated']);
  assert.equal(entries[3].item.forwarded_from, original.id);
  assert.equal(timeline([], [run(carried)], [])[0].item, carried);
});

test('timeline links active reports and shows each type of short answer exactly once', () => {
  const messages = ['old', 'quick', 'direct_member', 'quick_group', 'report'].map((id, index) =>
    ({id, role:'assistant', created_at:String(index), superseded_by:index ? null : 'quick'}));
  const runs = messages.slice(1).map(({id, created_at}) => ({
    workflow:'decision_v1', id, created_at,
    decision:{response_kind:id, result_message_id:id, sendable_text:id + ' draft'},
    discussion:[{role:'clarifier', content:id}, {role:'synthesizer', content:'already in report'}],
  }));
  runs[2].decision.concise_reply = 'checked';
  runs[2].discussion[1] = {role:'quick_p2', content:'second reply'};
  runs[3].discussion = [{kind:'user', content:'forwarded', status:'forwarded'}, runs[3].discussion[1]];
  const result = timeline(messages, runs, [{id:'archive', created_at:'2.5'}]);
  assert.deepEqual(Array.from(result, row => row.message?.id || row.bundle?.id || row.item.content),
    ['quick', 'direct_member', 'archive', 'checked', 'report']);
  assert.equal(result[0].report, null);
  assert.equal(result[0].sendable, 'quick draft');
  assert.equal(result[3].members, runs[2].discussion);
  assert.equal(result[4].report, runs[3]);
});

test('discussion progress counts saved reviews and differentiates skipped work from active reassessment', () => {
  const {stageProgress} = context.window.RoundtableDiscussion;
  const run = {workflow:'decision_v1', status:'running', max_calls:14, calls_used:7,
    decision:{phase:'review', discussion_mode:'deep'}, steps:[
      {role:'analysis_p1',status:'completed'}, {role:'analysis_p2',status:'completed'},
      {role:'review_p1',status:'completed'}, {role:'review_p2',status:'running'},
      {role:'response_p1',status:'pending'}, {role:'extra_review',status:'pending'},
      {role:'synthesizer',status:'pending'},
    ]};
  const status = () => Array.from(stageProgress(run), r => [r.title, r.status, r.count]);
  assert.deepEqual(status(), [['独立分析','done',''],['交叉核验','active','1/2'],['按需回应','pending',''],['整理建议','pending','']]);
  run.steps[3].status='completed';
  run.steps[4].status=run.steps[5].status='skipped';
  run.steps[6].status='running'; run.decision.phase='synthesis';
  assert.deepEqual(status().slice(2), [['无需回应','skipped',''], ['整理建议','active','']]);
  run.steps[6].status='pending';
  run.steps.push({role:'reassess_p2_U3',status:'running',provider:'kimi'});
  assert.deepEqual(status().slice(2), [['补充复核','active',''],['整理建议','pending','']]);
  assert.match(waiting(run, false, s => s).text, /根据你的补充复核/);
  for (const status of ['completed','failed','queued','paused','awaiting_input']) {
    assert.equal(stageProgress({...run, status}).length, 0);
  }
  for (const discussion_mode of ['quick',undefined]) {
    assert.equal(stageProgress({...run,decision:{discussion_mode}}).length, 0);
  }
  assert.equal(stageProgress({...run,decision:{...run.decision,direct_provider:'kimi'}}).length, 0);
  assert.equal(stageProgress({...run,steps:[]}).length, 0);
});

test('resume details retain the original panel, scope and conditional call cost', () => {
  const {resumeInfo} = context.window.RoundtableDiscussion;
  const recovery = {stage:'review_p1', label:'交叉核验 · DeepSeek', saved:['分析一','分析二']};
  const decision = {participants:[{label:'DeepSeek'}, {label:'Kimi'}],answer_review:{},discussion_mode:'deep',recovery};
  const run = {decision, error:'交叉核验 · DeepSeek的回复不完整或格式有误，本轮未标记完成。'};
  const info = resumeInfo(run);
  assert.equal(info.action, '继续审查');
  assert.equal(info.description, '回复不完整或格式有误。');
  const temporary = resumeInfo({error:'模型服务暂时不可用。', decision: {
    ...decision, recovery:{...recovery,kind:'temporary_provider'}}});
  assert.match(temporary.description, /暂时不可用.*可能计费/);
  assert.match(temporary.reuse, /2 步/);
  assert.match(info.title, /交叉核验 · DeepSeek/);
  assert.match(info.scope, /不联网检索，暂停个人记忆/);
  assert.deepEqual([...info.names], ['DeepSeek', 'Kimi']);
  assert.match(info.variable, /可能/);
  assert.match(info.reuse, /已保存的 2 步/);
  delete decision.answer_review;
  recovery.kind = 'late_update';
  recovery.stage = 'synthesizer';
  const updated = resumeInfo(run);
  assert.match(updated.action, /按补充/);
  assert.match(updated.reuse, /复评/);
  assert.doesNotMatch(updated.scope, /原回答/);
  assert.equal(updated.variable, '');
});
