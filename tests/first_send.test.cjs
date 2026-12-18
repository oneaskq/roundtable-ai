// Exercise the actual consent and send handlers, including lost acknowledgements.
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const crypto = require('node:crypto').webcrypto;
const fs = require('node:fs');
const path = require('node:path');
const app = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
function section(start, end) {
  const from = app.indexOf(start), to = app.indexOf(end, from + start.length);
  assert.ok(from >= 0 && to > from);
  return app.slice(from, to);
}
function setup({loseAck = false, beforeResponse, formatCheck = () => ({requested_formats: []})} = {}) {
  const nodes = new Map(), storage = new Map(), posts = [], runs = [], acceptedGoals = [], choices = [];
  const state = {user:{id:'user1'}, view:'roundtable', viewVersion:1, authVersion:1, messages:[], tasks:[],
    messageSaveIds:new Map(), replyFeedback:{}, conversation:null, aiConsentFor:null};
  state.capabilities = {team:{revision:'team', default_member_ids:['a','b'],
    members:[{id:'a',provider:'kimi',model:'K1',ready:true},{id:'b',provider:'qwen',model:'Q1',ready:true}]}};
  function $(key) {
    if (!nodes.has(key)) nodes.set(key, {value:'', dataset:{}, listeners:{}, focus(){}, replaceChildren(...children){this.children = children;},
      addEventListener(type, callback) { this.listeners[type] = callback; },
      requestSubmit() { return submit(); }});
    return nodes.get(key);
  }
  let requested;
  const submit = async (id = '') => $('#composer').listeners.submit({preventDefault(){},submitter:{id}});
  $('#composer').requestSubmit = () => { requested = submit(); };
  const noop = () => {};
  const c = vm.createContext({state, $, crypto, TextEncoder, Uint8Array, window: {},
    sessionStorage:{getItem:k=>storage.get(k) || null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
    requestReply: (_reuse, goal, choice) => { runs.push(state.conversation?.id); acceptedGoals.push(goal); choices.push(choice); }, interjectionRun:()=>null, interjectionDraft:()=>null, pendingSubmission:()=>null,
    currentTask:()=>state.tasks[0], allTeamRuns:()=>state.tasks.flatMap(task=>task.runs || []),
    modelIdentity:()=>[state.deliveryMode, state.conversation?.sources_revision || 'team'].join(':'),
    sourcesUI:{getState:()=>({busy:false})}, modelName:()=>'Test A、Test B', providerName:name=>name, el:(_tag, attrs)=>attrs, deliveryLimit:()=>14,
    renderChat:noop,renderModelControls:noop,resizeComposer:noop,rememberConversation:noop,
    composerDrafts:{remember:noop,rememberOptions:noop,forget:noop,text:noop},reloadConversation:async()=>{},refreshWorkspace:async()=>{},showToast:noop,
    api:async(url, opt)=>{
      if (url === '/api/delivery-format') return formatCheck(opt.body.content);
      posts.push({url,body:opt.body});
      if (loseAck && posts.length === 1) throw new Error('lost response');
      if (beforeResponse) await beforeResponse();
      return {conversation: {id: state.conversation?.id || opt.body.client_message_id, sources_revision:state.conversation?.sources_revision},
        message:{id:opt.body.client_message_id},task:{id:'t',status:'waiting',goal:opt.body.content}};
    }});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/text-limits.js'), 'utf8'), c);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/delivery-intent.js'), 'utf8'), c);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/mode-picker.js'), 'utf8'), c);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/answer-review.js'), 'utf8'), c);
  c.modePicker = {set: noop, close: noop, closeFor: noop};
  vm.runInContext(section('function deliveryLimit(', 'function providerName('), c);
  vm.runInContext(section('function hasTeamConsent()', 'function renderParticipantOptions('), c);
  vm.runInContext(section('function closeAiConsent()', 'const composerDrafts ='), c);
  vm.runInContext(section('function promptAIConsent(', '$("#refresh-connection").addEventListener'), c);
  vm.runInContext(section('$("#request-reply").addEventListener', '$("#skip-clarification").addEventListener'), c);
  vm.runInContext(section('$("#composer").addEventListener("submit"', '$("#pause-task").addEventListener'), c);
  const pagehide = app.indexOf('window.addEventListener("pagehide", composerDrafts.saveOnPageHide');
  vm.runInContext(app.slice(app.lastIndexOf('$("#message-input").addEventListener("input"', pagehide), pagehide), c);
  const confirm = async () => { $('#ai-consent-confirm').listeners.click(); await requested; };
  $('#message-input').value = '比较两份实习说明';
  return {state,$,posts,runs,acceptedGoals,choices,submit,confirm,context:c};
}
const workbookGoal = '生成一份 XLSX 工作簿';
const csvOffer = {requested_formats:['XLSX'], replacement_formats:['CSV'], replacement_goal:'生成一份 CSV 表格'};

test('first consent describes only existing inputs, with optional materials and the billing source', async () => {
  for (const count of [0, 2]) {
    const f = setup();
    f.$('#message-input').value = '@Kimi 帮我提取日期';
    if (count) f.state.conversation = {id:'materials', included_sources_count:count};
    f.state.capabilities.key_source = 'personal';
    await f.submit();
    assert.equal(f.$('#consent-scope').textContent, count ? '将发送当前问题和所选 2 份材料的文字与出处。' : '将发送当前问题。');
    assert.match(f.$('#consent-privacy').textContent, /不联网检索.*个人 API 密钥.*计费/);
    assert.equal(f.posts.length, 0);
    f.$('#ai-consent-cancel').listeners.click();
    f.state.conversation = {id:'continued'};
    f.state.messages = [{id:'q1', role:'user', content:'上课'}];
    await f.submit();
    assert.match(f.$('#consent-scope').textContent, /本次对话/);
  }
});

test('automatic mode makes a local suggestion without posting, with explicit overrides before confirmation', async () => {
  for (const [question, suggestion, mode] of [
    ['你好！', 'a', 'quick'], ['今天晚上吃什么？', 'a', 'quick'],
    ['请帮我润色这句话，明天见。', 'a', 'quick'],
    ['你们分别评估两份工作。', 'team', 'roundtable'],
    ['这句话里有什么逻辑漏洞？', 'deep', 'deep'],
    ['请帮我检查这个判断里默认了哪些前提，有什么证据能推翻它？', 'deep', 'deep'],
    ['什么是投资风险？请联网核实。', 'team', 'roundtable'],
    ['@Kimi 说说你的意见', 'a', 'quick'],
    ['@千问 说说你的意见', 'b', 'quick'],
    ['比较 Kimi 和千问的特点。', 'team', 'roundtable'],
  ]) {
    const f = setup();
    f.$('#message-input').value = question;
    await f.submit();
    assert.deepEqual(f.posts, []);
    assert.equal(f.$('#consent-audience').value, suggestion, question);
    if (mode === 'quick') {
      assert.equal(f.$('#consent-limit').hidden, false);
      assert.equal(f.$('#consent-limit').textContent, '调用 1 次');
      assert.doesNotMatch(f.$('#ai-consent-text').textContent, /14 次/);
    }
    await f.confirm();
    assert.equal(f.choices[0].mode, mode);
    assert.equal(f.choices[0].audience, mode === 'quick' ? 'member' : mode ? 'team' : 'auto');
  }
  const f = setup();
  f.state.discussionMode = 'deep';
  f.$('#message-input').value = '你好';
  await f.submit();
  const picker = f.$('#consent-audience');
  assert.equal(picker.value, 'deep');
  assert.match(f.$('#ai-consent-text').textContent, /共同忽略的前提/);
  picker.value = 'b';
  picker.listeners.change();
  assert.doesNotMatch(f.$('#ai-consent-text').textContent, /共同忽略|14 次/);
  await f.confirm();
  assert.equal(f.choices[0].mode, 'quick');
  assert.equal(f.choices[0].memberId, 'b');
});

test('deep review never uses an ordinary team run as a time estimate', async () => {
  const f = setup();
  f.state.capabilities.recent_round_usage = [{workflow:'decision_v1',mode:'text',single:false,
    models:[['kimi','K1'],['qwen','Q1']],discussion_mode:'roundtable',calls:7,seconds:37}];
  await f.submit();
  assert.match(f.$('#consent-usage').textContent, /37 秒/);
  const picker = f.$('#consent-audience');
  picker.value = 'deep';
  picker.listeners.change();
  assert.doesNotMatch(f.$('#consent-usage').textContent, /37 秒/);
});

test('a named provider outside the roster cannot silently redirect to the selected provider', async () => {
  for (const saved of ['auto', 'quick', 'roundtable', 'deep']) {
    const f = setup();
    f.state.participantSelection = ['a'];
    f.state.discussionMode = saved;
    f.$('#message-input').value = '@千问 谈谈你的想法';
    let opened = 0;
    f.context.openTeamPicker = (provider, fromDraft) => {
      assert.equal(provider, 'qwen');
      assert.equal(fromDraft, true);
      opened++;
    };
    await f.submit();
    assert.equal(opened, 1, saved);
    assert.equal(f.state.pendingConsent, null);
    assert.equal(f.$('#message-input').value, '@千问 谈谈你的想法');
    assert.deepEqual(f.posts, []);
    assert.deepEqual(f.runs, []);
  }
});

test('a team mode keeps its scope and names the recipients even when a different provider was addressed', async () => {
  for (const mode of ['roundtable', 'deep']) {
    const f = setup();
    f.state.discussionMode = mode;
    f.$('#message-input').value = '@DeepSeek 帮我看看这个读书会计划。';
    await f.submit();
    assert.equal(f.$('#consent-recipients').hidden, false);
    assert.match(f.$('#consent-recipients').textContent, /deepseek 未参与.*kimi、qwen/);
    assert.equal(f.$('#ai-consent-confirm').textContent, '发给 2 个模型');
    assert.equal(f.$('#consent-limit').hidden, false);
    assert.equal(f.$('#consent-limit').textContent, '最多调用 14 次');
    assert.deepEqual(f.posts, []);
    await f.confirm();
    assert.equal(f.choices[0].mode, mode);
    assert.equal(f.choices[0].audience, 'team');
  }
});

test('a direct address reflects each change on the confirmation card and clears when restored', async () => {
  const f = setup();
  f.$('#message-input').value = '@Kimi 请比较两个方案。';
  await f.submit();
  const picker = f.$('#consent-audience'), notice = f.$('#consent-recipients');
  const choose = value => { picker.value = value; picker.listeners.change(); };
  assert.equal(notice.hidden, true);
  choose('team');
  assert.match(notice.textContent, /kimi、qwen 都会收到本轮消息/);
  choose('b');
  assert.equal(f.$('#ai-consent-confirm').textContent, '发给 qwen');
  assert.match(notice.textContent, /kimi 未参与.*qwen/);
  choose('a');
  assert.equal(notice.hidden, true);
  assert.equal(notice.textContent, '');
  assert.equal(f.$('#ai-consent-confirm').textContent, '确认发送');
  assert.deepEqual(f.posts, []);
  await f.confirm();
  assert.equal(f.choices[0].memberId, 'a');
});

function withTwoKimi() {
  const f = setup();
  const team = f.state.capabilities.team;
  team.members.push({id:'c',provider:'kimi',model:'K2',ready:true});
  team.default_member_ids.push('c');
  f.$('#message-input').value = '@Kimi 帮我核对这份书单。';
  return f;
}

test('Auto and Low wait for a specific model when two selected ones match a direct address', async () => {
  for (const mode of ['auto', 'quick']) {
    const f = withTwoKimi();
    f.state.discussionMode = mode;
    await f.submit();
    const picker = f.$('#consent-audience'), confirm = f.$('#ai-consent-confirm');
    assert.equal(picker.value, '');
    assert.match(f.$('#consent-recipients').textContent, /kimi.*型号/);
    assert.equal(f.$('#consent-usage').hidden, true);
    assert.equal(confirm.disabled, true);
    assert.equal(f.state.consentDraft.choice, null);
    await f.confirm();
    assert.deepEqual(f.posts, []);
    assert.deepEqual(f.runs, []);
    assert.equal(f.state.aiConsentFor, null);
    picker.value = 'c';
    picker.listeners.change();
    assert.equal(confirm.disabled, false);
    assert.equal(f.$('#consent-limit').textContent, '调用 1 次');
    assert.deepEqual(f.$('#consent-models').children.map(row => row.text), ['kimi · K2']);
    assert.equal(f.$('#consent-recipients').hidden, true);
    await f.confirm();
    assert.equal(f.posts.length, 1);
    assert.equal(f.choices[0].audience, 'member');
    assert.equal(f.choices[0].memberId, 'c');
    assert.equal(f.choices[0].mode, 'quick');
  }
});

test('explicit team scope survives a shared provider name, including a change on the consent card', async () => {
  for (const mode of ['roundtable','deep','auto']) {
    const f = withTwoKimi();
    f.state.discussionMode = mode;
    await f.submit();
    if (mode === 'auto') {
      const picker = f.$('#consent-audience');
      picker.value = 'team';
      picker.listeners.change();
    }
    assert.equal(f.$('#consent-recipients').textContent, 'kimi ×2 + qwen');
    assert.equal(f.$('#ai-consent-confirm').textContent, '发给 3 个模型');
    assert.equal(f.$('#ai-consent-confirm').disabled, false);
    await f.confirm();
    assert.equal(f.choices[0].audience, 'team');
    assert.equal(f.choices[0].mode, mode === 'deep' ? 'deep' : 'roundtable');
  }
});

test('a saved prompt needs the same model choice and a later single match resets the button', async () => {
  const f = withTwoKimi();
  f.state.deliveryMode = 'text';
  f.state.tasks = [{id:'task', goal:f.$('#message-input').value, runs:[]}];
  f.context.promptAIConsent('saved');
  assert.equal(f.$('#ai-consent-confirm').disabled, true);
  await f.confirm();
  assert.deepEqual(f.runs, []);
  f.$('#ai-consent-cancel').listeners.click();
  f.state.participantSelection = ['a', 'b'];
  f.context.promptAIConsent('saved');
  assert.equal(f.$('#ai-consent-confirm').disabled, false);
  await f.confirm();
  assert.equal(f.choices[0].memberId, 'a');
});

test('draft correction uses the composer only when the original question is still editable', () => {
  const f = setup();
  f.state.deliveryMode = 'text';
  f.state.participantSelection = ['a'];
  f.state.tasks = [{id:'task', goal:'@千问 帮我核对通知。', runs:[]}];
  const seen = [];
  f.context.openTeamPicker = (...args) => seen.push(args);
  f.context.promptAIConsent('saved');
  assert.deepEqual(seen, [['qwen', false]]);
  assert.equal(f.state.pendingConsent, null);
  assert.deepEqual(f.runs, []);
});

test('saved materials and follow-ups keep a team suggestion, short text does not preauthorize a call', async () => {
  const {discussionChoice} = setup().context.window.RoundtableDelivery;
  for (const options of [{materials:true}, {followup:true}]) {
    assert.equal(discussionChoice('请帮我改写原文', 'auto', options).mode, 'roundtable');
  }
  assert.equal(discussionChoice('请帮我'.repeat(46)).mode, 'roundtable');
  assert.equal(discussionChoice('@Kimi 找出盲点', 'roundtable').mode, 'roundtable');
  assert.equal(discussionChoice('找盲点', 'quick').mode, 'quick');
});

test('an answer review stays separate from the draft, skips silent submission and re-confirms stored requests', async () => {
  const f = setup(), c = f.context;
  vm.runInContext(section('function reviewBlocked(', 'const answerReviews ='), c);
  const target = {kind:'pasted', text:'这段是待核对的文字。'};
  const content = '请独立审查这个回答。';
  const models = ['b','a'];
  f.state.participantSelection = ['a'];
  assert.deepEqual([...c.window.RoundtableReview.defaults(f.state.capabilities.team.members, ['b'])], models);
  assert.equal(f.posts.length, 0);
  assert.equal(c.reviewBlocked(null), '');
  f.state.capabilities.team.members[1].ready = false;
  assert.match(c.reviewBlocked(null), /两个可用模型/);
  f.state.capabilities.team.members[1].ready = true;
  f.state.conversation = {id:'A', updated_at:'version', sources_revision:'expected'};
  const payload = {content, target, models, valid:()=>false, close:()=>{}};
  await assert.rejects(c.submitAnswerReview(payload), /变化/);
  assert.equal(f.posts.length, 0);
  const calls = [];
  c.api = async (_url, {body}) => {
    calls.push(body);
    return {message:{role:'user',id:body.client_message_id,content,review_target:target},
      task:{id:'t',goal:content,status:'waiting'},conversation:{id:'A',sources_revision:'expected'}};
  };
  await c.submitAnswerReview({...payload,valid:()=>true});
  assert.equal(f.$('#message-input').value, '比较两份实习说明');
  assert.equal(calls[0].review_context, 'version');
  assert.equal(calls[0].pause_memory, true);
  assert.equal(calls[0].review_target, target);
  assert.equal(f.choices[0].reviewMessageId, calls[0].client_message_id);
  assert.equal(f.choices[0].reviewModels, models);
  assert.equal(f.choices[0].mode, 'deep');
  let resumed;
  c.answerReviews = {open:(quote, message)=>{resumed = {quote, message};}};
  await c.startSavedDelivery();
  assert.equal(resumed.quote, target);
  assert.equal(resumed.message.id, calls[0].client_message_id);
  assert.equal(f.choices.length, 1);
  Object.assign(c, {
    AbortController, setTimeout, clearTimeout, replyContextCurrent: () => true, scheduleReplyPoll() {},
    rememberSubmission:()=>true, forgetSubmission() {}, clearReplyMonitoring() {},
    api: async (_url, {body}) => { calls.push(body); return {task:{id:'t'},run:{id:'queued'},queued:true}; },
  });
  vm.runInContext(section('async function requestReply(', 'async function checkPendingSubmission('), c);
  await c.requestReply(false, null, f.choices[0]);
  assert.equal(calls.length, 2);
  assert.equal(calls[1].expected_review, calls[0].client_message_id);
  assert.equal(calls[1].expected_sources, 'expected');
  assert.deepEqual(calls[1].participant_ids, models);
  assert.equal(calls[1].expected_max_calls, 14);
  assert.equal(calls[1].round_sources_only, true);
  assert.equal(calls[1].pause_memory, true);
  assert.equal(calls[1].round_audience, 'team');
  assert.ok(!JSON.stringify(calls[1]).includes(target.text));
});

test('one-round settings restore only to the same owner, conversation, task and run, then expire on acceptance', async () => {
  const f = setup(), c = f.context;
  f.state.tasks = [{id:'t', status:'waiting'}];
  f.state.conversation = {id:'A'};
  Object.assign(f.state, {roundSourcesOnly:true, pauseMemory:true, discussionMode:'deep'});
  c.rememberRoundOptions();
  f.state.conversation = {id:'B'};
  c.restoreRoundOptions();
  assert.equal(f.state.roundSourcesOnly, false);
  assert.equal(f.state.pauseMemory, false);
  assert.equal(f.state.discussionMode, 'auto');
  f.state.user = {id:'user2'};
  f.state.conversation = {id:'A'};
  c.restoreRoundOptions();
  assert.equal(f.state.pauseMemory, false);
  f.state.user = {id:'user1'};
  f.state.tasks[0].runs = [{id:'different'}];
  c.restoreRoundOptions();
  assert.equal(f.state.roundSourcesOnly, false);
  f.state.tasks[0].runs = [];
  c.restoreRoundOptions();
  assert.equal(f.state.pauseMemory, true);
  assert.equal(f.state.roundSourcesOnly, true);
  assert.equal(f.state.discussionMode, 'deep');
  await f.submit();
  await f.confirm();
  const sent = [];
  Object.assign(c, {
    AbortController, setTimeout, clearTimeout, replyContextCurrent: () => true, scheduleReplyPoll() {},
    rememberSubmission:()=>true, forgetSubmission() {}, clearReplyMonitoring() {},
    api: async (_url, {body}) => { sent.push(body); return {task:{id:'t'},run:{id:'accepted'},queued:true}; },
  });
  vm.runInContext(section('async function requestReply(', 'async function checkPendingSubmission('), c);
  await c.requestReply(false, null, f.choices[0]);
  assert.equal(sent[0].discussion_mode, 'deep');
  assert.equal(sent[0].expected_max_calls, 14);
  assert.equal(sent[0].round_audience, 'team');
  assert.equal(sent[0].round_sources_only, true);
  assert.equal(sent[0].pause_memory, true);
  assert.equal(f.state.roundSourcesOnly, false);
  assert.equal(f.state.pauseMemory, false);
  assert.equal(f.state.discussionMode, 'auto');
  f.state.tasks[0].runs = [];
  c.restoreRoundOptions();
  assert.equal(f.state.roundSourcesOnly, false);
});

test('a conversational style command uses the provided grammar and skips consent at any budget', async () => {
  // Django renders the grammar on the composer. The submit handler must use
  // it even if an active task is waiting or the hourly allowance is exhausted.
  const input = '后面都用中文，短一点就好。';
  const pattern = '^后面都用中文，短一点就好。$';
  for (const remaining of [0, 20]) {
    const f = setup();
    f.state.capabilities.hourly_budget = {remaining, resets_at:new Date(Date.now()+60000).toISOString()};
    f.state.conversation = {id:'chat'};
    f.state.tasks = [{id:'old', status:'waiting', goal:'做一份场地报价表'}];
    f.state.deliveryMode = 'files';
    f.state.aiConsentFor = 'files:team';
    f.$('#message-input').dataset = {replyStyle: pattern};
    f.$('#message-input').value = input;
    await f.submit();
    assert.equal(f.posts.length, 1);
    assert.equal(f.posts[0].body.content, input);
    assert.deepEqual(f.runs, []);
    assert.ok(!f.state.consentAction);
    assert.equal(f.state.deliveryMode, 'files');
    assert.equal(f.state.aiConsentFor, 'files:team');
  }
  const mixed = setup();
  mixed.$('#message-input').dataset = {replyStyle: pattern};
  mixed.$('#message-input').value = input + '再帮我比较场地价格。';
  await mixed.submit();
  assert.equal(mixed.state.consentAction, 'send');
  assert.deepEqual(mixed.posts, []);
});

test('a restricted round confirms its scope and reuses it when the same submission is retried', async () => {
  const f = setup();
  vm.runInContext(section('$("#round-sources-only").addEventListener', '$("#logout").addEventListener'), f.context);
  f.$('#round-sources-only').listeners.change({target: {checked: true}});
  await f.submit();
  assert.match(f.$('#consent-privacy').textContent, /不联网检索/);
  assert.match(f.$('#consent-privacy').textContent, /暂停读取和学习个人记忆/);
  await f.confirm();
  assert.equal(f.posts[0].body.pause_memory, true);
  const sent = [];
  let pending;
  Object.assign(f.context, {
    AbortController, setTimeout, clearTimeout, replyContextCurrent: () => true,
    pendingSubmission: () => pending, renderReplyFeedback() {}, clearReplyMonitoring() {},
    rememberSubmission(_id, value) { pending = value; return true; },
    api: async (_url, {body}) => { sent.push(body); throw Error('模拟回执丢失'); },
  });
  vm.runInContext(section('async function requestReply(', 'async function checkPendingSubmission('), f.context);
  await f.context.requestReply(false, null, f.choices[0]);
  assert.equal(sent[0].round_sources_only, true);
  assert.equal(sent[0].pause_memory, true);
  f.state.tasks[0].status = 'waiting';
  f.state.roundSourcesOnly = false;
  await f.context.requestReply(true);
  assert.deepEqual(sent[1], sent[0]);
});

test('a private turn can still use public search and save without learning', async () => {
  const f = setup();
  vm.runInContext(section('$("#pause-memory").addEventListener', '$("#logout").addEventListener'), f.context);
  f.$('#pause-memory').listeners.change({target: {checked:true}});
  await f.submit();
  assert.match(f.$('#consent-privacy').textContent, /自动检索.*暂停读取和学习/);
  await f.submit('ai-consent-save');
  assert.equal(f.posts[0].body.pause_memory, true);
  assert.deepEqual(f.runs, []);
});

test('choosing one model authorizes one call and shows only comparable past usage', async () => {
  const f = setup();
  f.state.capabilities.recent_round_usage = [{workflow:'decision_v1',mode:'text',single:true,models:[['qwen','Q1']],calls:1,seconds:74}];
  await f.submit();
  assert.equal(f.$('#consent-usage').hidden, true);
  assert.equal(f.$('#consent-usage').textContent, '');
  const select = f.$('#consent-audience');
  select.value = 'b';
  select.listeners.change();
  assert.equal(f.$('#consent-usage').hidden, false);
  assert.match(f.$('#consent-usage').textContent, /1 次，用时 1 分 14 秒/);
  f.state.capabilities.recent_round_usage[0].seconds = 0;
  select.listeners.change();
  assert.match(f.$('#consent-usage').textContent, /用时 不到 1 秒/);
  assert.equal(f.$('#consent-limit').textContent, '调用 1 次');
  assert.doesNotMatch(f.$('#ai-consent-text').textContent, /14 次|K1/);
  assert.equal(f.$('#consent-audience').value, 'b');
  assert.deepEqual(f.$('#consent-models').children.map(row => row.text), ['型号 Q1']);
  assert.match(f.$('#consent-privacy').textContent, /不联网检索/);
  assert.equal(f.$('#consent-title').textContent, '本轮回答');
  await f.confirm();
  assert.equal(f.posts[0].body.content, '比较两份实习说明');
  assert.equal(f.state.aiConsentFor, null);
  const sent = [];
  Object.assign(f.context, {AbortController, setTimeout, clearTimeout, replyContextCurrent: () => true,
    renderReplyFeedback() {}, clearReplyMonitoring() {}, rememberSubmission:()=>true,
    api:async(_url, {body})=>{sent.push(body);throw Error('模拟未收到回执');}});
  vm.runInContext(section('async function requestReply(', 'async function checkPendingSubmission('), f.context);
  await f.context.requestReply(false, null, f.choices[0]);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].expected_max_calls, 1);
  assert.equal(sent[0].round_audience, 'member');
  assert.equal(sent[0].direct_member_id, 'b');
  assert.equal(sent[0].discussion_mode, 'quick');
});

test('an unavailable output requires an explicit alternative and fresh cost consent', async () => {
  const f = setup({formatCheck: content => { assert.equal(content, workbookGoal); return csvOffer; }});
  f.state.deliveryMode = 'files';
  f.state.aiConsentFor = 'files:team';  // Prior consent to a different file request.
  f.$('#message-input').value = workbookGoal;
  await f.submit();
  assert.equal(f.$('#ai-consent-confirm').textContent, '改用 CSV');
  assert.match(f.$('#ai-consent-text').textContent, /XLSX/);
  f.$('#ai-consent-cancel').listeners.click();
  assert.equal(f.$('#message-input').value, workbookGoal);
  assert.deepEqual(f.posts, []);
  await f.submit();
  await f.confirm();
  assert.deepEqual(f.posts, []);
  assert.deepEqual(f.runs, []);
  assert.match(f.$('#ai-consent-text').textContent, /已选择交付 CSV[\s\S]*10 次/);
  await f.confirm();
  assert.equal(f.posts[0].body.content, workbookGoal);
  assert.deepEqual(f.acceptedGoals, [csvOffer.replacement_goal]);
  assert.equal(f.runs.length, 1);
});

test('a saved request keeps its original message, and checking an input file allows ordinary discussion', async () => {
  const f = setup({formatCheck: content => content === workbookGoal ? csvOffer : {requested_formats:[]}});
  f.state.conversation = {id:'saved'};
  f.state.tasks = [{id:'t', goal:workbookGoal, status:'waiting'}];
  await f.$('#request-reply').listeners.click();
  assert.equal(f.$('#ai-consent-confirm').textContent, '改用 CSV');
  await f.confirm();
  await f.confirm();
  assert.deepEqual(f.posts, []);
  assert.deepEqual(f.acceptedGoals, [csvOffer.replacement_goal]);
  f.$('#message-input').value = '分析上传的 PDF';
  await f.submit();
  assert.equal(f.state.deliveryMode, 'text');
  assert.equal(f.$('#consent-limit').textContent, '最多调用 14 次');
});

test('a late format check cannot act on a changed question or an unrelated conversation', async () => {
  for (const change of ['text','conversation']) {
    let resolve;
    const f = setup({formatCheck: () => new Promise(done => {resolve = done;})});
    f.$('#message-input').value = workbookGoal;
    const checking = f.submit();
    if (change === 'text') f.$('#message-input').value = '新问题';
    else f.state.conversation = {id:'different'};
    resolve(csvOffer);
    await checking;
    assert.ok(!f.state.pendingConsent);
    assert.deepEqual(f.runs, []);
    assert.deepEqual(f.posts, []);
  }
});

test('retry carries the exact chosen format; a pre-upgrade receipt rejected for its format is released', async () => {
  for (const accepted of [true, false]) {
    const f = setup();
    f.state.conversation = {id:'saved'};
    f.state.tasks = [{id:'t', goal:workbookGoal, status:'waiting'}];
    const body = {client_request_id:'same-request', expected_task:'t',
      ...(accepted ? {accepted_delivery_goal:csvOffer.replacement_goal} : {})};
    let pending = {id:'same-request', body};
    const submissions = [];
    Object.assign(f.context, {
      AbortController, setTimeout, clearTimeout,
      pendingSubmission: () => pending,
      forgetSubmission: () => { pending = null; },
      clearReplyMonitoring() {}, replyContextCurrent: () => true, scheduleReplyPoll() {},
      renderReplyFeedback() {},
      api: async (_url, options) => {
        submissions.push(options.body);
        if (!accepted) throw Object.assign(new Error('请选择交付格式'), {status:422, code:'unsupported_delivery_format'});
        return {queued:true, run:{id:'run'}, task:{id:'t'}};
      },
    });
    vm.runInContext(section('async function requestReply(', 'async function checkPendingSubmission('), f.context);
    await f.context.requestReply(true);
    assert.deepEqual(submissions, [body]);
    assert.equal(pending, null);
  }
});
test('a receipt after a finished recommendation saves immediately without team consent or a new run', async () => {
  const f = setup();
  f.state.conversation = {id:'completed-chat'};
  f.state.messages = [{id:'report',role:'assistant',content:'先确认到货日期。'}];
  f.state.tasks = [{id:'done',status:'completed',runs:[{decision:{result_message_id:'report',acknowledgements:['可以的']}}]}];
  f.$('#message-input').value = '可以的。';
  await f.submit();
  assert.equal(f.posts.length, 1);
  assert.equal(f.posts[0].body.content, '可以的。');
  assert.deepEqual(f.runs, []);
});

test('cancel preserves question and attachments; save only never starts a run', async () => {
  const f = setup();
  f.state.conversation = {id:'with-materials',sources_revision:'rev1',included_sources_count:2};
  await f.submit();
  assert.match(f.$('#consent-scope').textContent, /2 份材料/);
  f.$('#ai-consent-cancel').listeners.click();
  assert.equal(f.$('#message-input').value, '比较两份实习说明');
  assert.equal(f.posts.length, 0);
  assert.equal(f.state.conversation.included_sources_count, 2);
  await f.submit();
  await f.submit('ai-consent-save');
  assert.equal(f.posts.length, 1);
  assert.equal(f.posts[0].url, '/api/conversations/with-materials');
  assert.deepEqual(f.runs, []);
});
test('asking for a downloadable file in chat uses file collaboration and its cost before sending', async () => {
  const f = setup();
  f.$('#message-input').value = '把计划导出为一份 CSV 文件';
  await f.submit();
  assert.equal(f.state.deliveryMode, 'files');
  assert.equal(f.posts.length, 0);
  assert.match(f.$('#ai-consent-text').textContent, /可下载的文件.*10 次/);
  await f.confirm();
  assert.deepEqual(f.runs, [f.posts[0].body.client_message_id]);

  f.$('#message-input').value = '解释一下刚刚这个 CSV 里的两列是什么意思';
  await f.submit();
  assert.equal(f.state.deliveryMode, 'text');
  assert.equal(f.$('#consent-limit').textContent, '最多调用 14 次');
  assert.equal(f.posts.length, 1);
});
test('an exhausted hour saves the question once and a later explicit start uses that same question', async () => {
  const f = setup();
  f.state.capabilities.hourly_budget = {remaining:0, resets_at:new Date(Date.now() + 60000).toISOString()};
  await f.submit();
  assert.equal(f.posts.length, 1);
  assert.equal(f.posts[0].body.content, '比较两份实习说明');
  assert.deepEqual(f.runs, []);
  assert.ok(!f.state.pendingConsent);
  f.$('#request-reply').listeners.click();
  assert.ok(!f.state.pendingConsent);

  f.state.capabilities.hourly_budget.resets_at = new Date(Date.now() - 1000).toISOString();
  f.$('#request-reply').listeners.click();
  assert.equal(f.state.consentAction, 'saved');
  assert.deepEqual(f.runs, []);
  await f.confirm();
  assert.equal(f.posts.length, 1);
  assert.deepEqual(f.runs, [f.state.conversation.id]);
});
test('quota used up during a confirmed save does not start a new discussion', async () => {
  const f = setup({beforeResponse() {
    f.state.capabilities.hourly_budget = {remaining:0, resets_at:new Date(Date.now() + 60000).toISOString()};
  }});
  await f.submit();
  await f.confirm();
  assert.equal(f.posts.length, 1);
  assert.deepEqual(f.runs, []);
  f.$('#message-input').value = '把新条件也保存下来';
  await f.submit();
  assert.equal(f.posts[1].url, '/api/conversations/' + f.state.conversation.id);
  assert.deepEqual(f.runs, []);
});
test('the saved start button becomes available at reset without starting a run', () => {
  const {state, $, runs, context} = setup();
  state.conversation = {id:'saved'};
  state.tasks = [{id:'t',status:'waiting'}];
  $('#reply-feedback').classList = {toggle(){}};
  vm.runInContext(section('let watchedRecovery', 'function stopReplyWaiting('), context);
  context.renderModelControls = context.renderReplyFeedback;
  let now = Date.now();
  context.Date = class extends Date { static now() { return now; } };
  let expire;
  context.clearTimeout = () => {};
  context.setTimeout = (callback, delay) => {
    expire = () => { now += delay; callback(); };
    return 1;
  };
  vm.runInContext(section('let hourlyBudgetTimer;', 'async function refreshCapabilities('), context);
  context.applyCapabilities({...state.capabilities, hourly_budget:{remaining:0, resets_at:new Date(now + 5000).toISOString()}});
  assert.equal($('#request-reply').hidden, false);
  assert.equal($('#request-reply').disabled, true);
  assert.match($('#reply-feedback-text').textContent, /问题已保存.*额度恢复/);
  expire();
  assert.equal($('#request-reply').disabled, false);
  assert.match($('#reply-feedback-text').textContent, /确认后即可开始/);
  assert.deepEqual(runs, []);
});
test('changing text, materials, or conversation invalidates the confirmation', async () => {
  for (const change of ['text','sources','conversation','view']) {
    const f = setup();
    f.state.conversation = {id:'A',sources_revision:'before'};
    await f.submit();
    if (change === 'text') { f.$('#message-input').value = '另一个问题'; f.$('#message-input').listeners.input(); }
    if (change === 'sources') f.state.conversation.sources_revision = 'after';
    if (change === 'conversation') f.state.conversation = {id:'B',sources_revision:'before'};
    if (change === 'view') f.state.viewVersion++;
    await f.confirm();
    assert.deepEqual(f.posts, [], change);
    assert.deepEqual(f.runs, [], change);
  }
});
test('a follow-up can skip reloading only after a fresh acknowledgement of its exact predecessor', async () => {
  for (const kind of ["matched","stale","legacy","replay","other","changed"]) {
    const f = setup(), initial = f.context.api;
    f.state.conversation = {id:"chat",updated_at:"before",sources_revision:"sources",acceptance_revision:"cases"};
    f.state.messages = [{role:"assistant",id:"visible"}];
    f.state.tasks = [{id:"previous",updated_at:"earlier",status:"completed",
      runs:[{decision:{response_kind:"direct_member",result_message_id:"visible"}}]}];
    const draft = "能给个例子吗";
    f.$("#message-input").value = draft;
    let reloads = 0;
    f.context.reloadConversation = async () => {
      reloads++;
      if (kind === "changed") f.state.tasks[0] = {...f.state.tasks[0],updated_at:"newer"};
    };
    f.context.api = async (url,options) => {
      const saved = await initial(url,options);
      if (kind === "stale") throw Object.assign(new Error("重新确认"),{code:"previous_answer_changed",status:409});
      options.onStatus?.(kind === "replay" ? 200 : 201);
      if (kind !== "legacy" && kind !== "changed") saved.appended_after = kind === "other" ? "unseen" : "visible";
      saved.conversation.acceptance_revision = "cases";
      saved.task.conversation_id = "chat";
      saved.message.content = draft; saved.message.role = "user";
      return saved;
    };
    await f.submit();
    await f.confirm();
    assert.equal(f.posts.length,1,kind);
    assert.deepEqual({...f.posts[0].body.after_answer},{message:"visible",updated_at:"before",task:"previous",
      task_updated_at:"earlier",sources:"sources",acceptance:"cases"});
    assert.equal(reloads,kind==="matched"?0:1,kind);
    assert.equal(f.runs.length,["stale","changed"].includes(kind)?0:1,kind);
    if (kind === "stale") assert.equal(f.$("#message-input").value,draft);
  }
});

test('only a complete new 201 response skips the detail request, never a replay or another tab edit', async () => {
  for (const mode of ['created','replayed','incomplete','edited','sources','cases']) {
    const f = setup(), original = f.context.api;
    let reloads = 0;
    f.context.api = async (url,options) => {
      const saved = await original(url,options);
      options.onStatus?.(mode === 'created' || mode === 'incomplete' ? 201 : 200);
      if (mode !== 'incomplete') saved.task.conversation_id = saved.conversation.id;
      return saved;
    };
    f.context.reloadConversation = async () => {
      ++reloads;
      if (mode === 'edited') f.state.tasks = [{...f.state.tasks[0],updated_at:'elsewhere'}];
      if (mode === 'sources') f.state.conversation = {...f.state.conversation,sources_revision:'elsewhere'};
      if (mode === 'cases') f.state.conversation = {...f.state.conversation,acceptance_revision:'elsewhere'};
    };
    await f.submit();
    await f.confirm();
    assert.equal(reloads, mode === 'created' ? 0 : 1, mode);
    assert.equal(f.runs.length, ['edited','sources','cases'].includes(mode) ? 0 : 1, mode);
  }
});

test('one confirmation directly submits once; a lost save uses the same message id on retry', async () => {
  const f = setup({loseAck:true});
  await f.submit();
  assert.equal(f.posts.length, 0);
  await f.confirm();
  assert.equal(f.$('#message-input').value, '比较两份实习说明');
  assert.deepEqual(f.runs, []);
  await f.submit();
  await f.confirm();
  assert.equal(f.posts.length, 2);
  assert.equal(f.posts[0].body.client_message_id, f.posts[1].body.client_message_id);
  assert.equal(f.posts[0].url, '/api/conversations');
  assert.deepEqual(f.runs, [f.posts[0].body.client_message_id]);
  await f.confirm();  // Stale confirmation has no action.
  assert.equal(f.posts.length, 2);
});
test('navigating while a save is in flight leaves the next conversation untouched', async () => {
  let release, entered;
  const enteredPost = new Promise(resolve => { entered = resolve; });
  const gate = new Promise(resolve => { release = resolve; });
  const f = setup({beforeResponse: async () => { entered(); await gate; }});
  await f.submit();
  const confirmation = f.confirm();
  await enteredPost;
  f.state.conversation = {id:'other'};
  f.state.viewVersion++;
  f.$('#message-input').value = '另一个对话的草稿';
  release();
  await confirmation;
  assert.equal(f.state.conversation.id, 'other');
  assert.equal(f.$('#message-input').value, '另一个对话的草稿');
  assert.deepEqual(f.runs, []);
  assert.deepEqual(f.state.messages, []);
  assert.equal(f.state.messageSaveIds.size, 1);  // Reopening the original draft can safely retry.
});

test('a saved question opens setup directly and can start in place once its members are ready', async () => {
  const f = setup(), {state, $, context} = f;
  const initial = state.capabilities.team;
  state.capabilities.team = {revision:'', default_member_ids:[], members:[]};
  $('#reply-feedback').classList = {toggle(){}};
  vm.runInContext(section('let watchedRecovery', 'function stopReplyWaiting('), context);
  vm.runInContext(section('$("#refresh-connection").addEventListener', '$("#request-reply").addEventListener'), context);
  context.busy = (_button, action) => action();
  await f.submit();
  const savedId = state.conversation.id;
  context.renderReplyFeedback();
  assert.match($('#reply-feedback-text').textContent, /问题已保存.*连接一个模型/);
  assert.equal($('#setup-saved-question').hidden, false);
  $('#setup-saved-question').listeners.click();
  assert.equal($('#composer-options').open, true);
  assert.equal($('#connection-help').open, true);
  let next = {...initial, members:initial.members.slice(0, 1)};
  context.refreshCapabilities = async () => {state.capabilities.team = next; context.renderReplyFeedback();};
  await $('#refresh-connection').listeners.click();
  assert.equal($('#request-reply').hidden, false);
  assert.equal($('#request-reply').disabled, false);
  assert.equal($('#setup-saved-question').hidden, true);
  assert.equal($('#composer-options').open, false);
  assert.equal($('#request-reply').disabled, false);
  assert.equal(f.posts.length, 1);
  assert.deepEqual(f.runs, []);
  await $('#request-reply').listeners.click();
  await f.confirm();
  assert.equal(f.posts.length, 1);
  assert.deepEqual(f.runs, [savedId]);
  assert.equal(f.choices[0].mode, 'quick');
  assert.equal(f.choices[0].memberId, initial.members[0].id);
});

test('a single model requests Low for text and cannot start files on older servers', async () => {
  const f = setup();
  f.state.participantSelection = ['b'];
  f.state.discussionMode = 'deep';
  await f.submit();
  assert.equal(f.$('#consent-audience').value, 'b');
  assert.equal(f.state.consentDraft.options.length, 1);
  assert.equal(f.posts.length, 0);
  await f.confirm();
  assert.equal(f.choices[0].memberId, 'b');
  assert.equal(f.choices[0].mode, 'quick');

  const files = setup();
  files.state.participantSelection = ['b'];
  files.$('#message-input').value = '生成一份可下载的 CSV 文件';
  await files.submit();
  assert.equal(files.posts.length, 1);
  assert.equal(files.state.pendingConsent, null);
  assert.deepEqual(files.runs, []);
});

test("one selected writer requires a one-call consent with no claim of team review", async () => {
  const f = setup();
  f.state.capabilities.team.solo_files = true;
  f.state.participantSelection = ["b"];
  f.$("#message-input").value = "生成一份可下载的 CSV 文件";
  await f.submit();
  assert.equal(f.posts.length, 0);
  assert.match(f.$("#ai-consent-text").textContent, /单模型制作.*1 次.*不含其他模型复核/);
  await f.confirm();
  assert.equal(f.runs.length, 1);
  f.state.conversation.acceptance_cases = [{stdin:"",expected_stdout:"42"}];
  assert.equal(f.context.selectedTeamReady("files"),false);
  assert.equal(f.context.selectedTeamReady("review"),false);
});

test('homepage examples go into an editable new draft and never replace existing text', () => {
  const {state, $, context, runs, posts} = setup();
  vm.runInContext(section('$("#starter-prompts").addEventListener', '$("#request-reply").addEventListener'), context);
  context.Event = Event;
  const input = $('#message-input');
  input.value = '';
  let edits = 0;
  input.dispatchEvent = event => {assert.equal(event.type, 'input'); edits++;};
  const click = text => $('#starter-prompts').listeners.click({target:{closest:() => ({dataset:{prompt:text}})}});
  click('比较两份录用机会');
  click('审阅方案');
  assert.equal(input.value, '比较两份录用机会');
  state.conversation = {id:'saved'}; input.value = '';
  click('审阅方案');
  assert.equal(input.value, '');
  assert.equal(edits, 1);
  assert.deepEqual([posts, runs], [[], []]);
});

test('narrow scope stays with the same draft after cancel, and binds both save and model call after re-confirming', async () => {
  for (const mode of ['quick','roundtable','deep']) {
    const f = setup(), c = f.context;
    f.state.conversation = {id:'chat-123', sources_revision:'only', included_sources_count:1};
    f.state.messages = [{role:'user',content:'长'.repeat(25000)}];
    f.state.discussionMode = mode;
    await f.submit();
    const scope = f.$('#consent-current');
    assert.equal(f.$('#consent-history').hidden, false);
    assert.equal(f.$('#consent-long').hidden, false);
    assert.equal(scope.checked, false);
    scope.checked = true;
    scope.listeners.change();
    assert.match(f.$('#consent-scope').textContent, /只发送当前问题和所选 1 份/);
    assert.match(f.$('#consent-privacy').textContent, /不联网检索。暂停读取和学习个人记忆/);
    assert.deepEqual(f.posts, []);
    f.$('#ai-consent-cancel').listeners.click();
    await f.submit();
    assert.equal(scope.checked, true);
    assert.deepEqual([f.posts,f.runs],[[],[]]);
    f.$('#ai-consent-cancel').listeners.click();
    f.$('#message-input').value = '我在整理另一门课的材料，怎样做笔记？';
    await f.submit();
    assert.equal(scope.checked, false);
    scope.checked = true;
    scope.listeners.change();
    await f.confirm();
    assert.equal(f.posts[0].body.pause_memory, true);
    assert.equal(f.choices[0].questionOnly, true);
    assert.equal(f.choices[0].mode, mode);
    const sent = [];
    Object.assign(c, {AbortController,setTimeout,clearTimeout,replyContextCurrent:()=>true,scheduleReplyPoll(){},
      rememberSubmission:()=>true,forgetSubmission(){},clearReplyMonitoring(){},
      api:async (_url,{body}) => {sent.push(body);return {task:{id:'t'},run:{id:'accepted'},queued:true};}});
    vm.runInContext(section('async function requestReply(', 'async function checkPendingSubmission('), c);
    await c.requestReply(false, null, f.choices[0]);
    assert.equal(sent[0].question_only, true);
    assert.equal(sent[0].pause_memory, true);
    assert.equal(sent[0].round_sources_only, true);
    assert.equal(sent[0].expected_max_calls, mode==='quick' ? 1 : 14);
  }
});
