const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8');
const draftText = script.slice(script.indexOf('function composerText()'), script.indexOf('const composerDrafts ='));
const getRun = script.slice(script.indexOf('function interjectionRun('), script.indexOf('function renderInterjectionControls('));
const controls = script.slice(script.indexOf('function renderInterjectionControls('),
  script.indexOf('$("#message-input").addEventListener("input"', script.indexOf('function renderInterjectionControls(')));
const send = script.slice(script.indexOf('async function sendInterjection('), script.indexOf('function decisionRecord('));
const clarify = script.slice(script.indexOf('async function submitClarification('), script.indexOf('async function requestReply('));
const lookupWait = script.slice(script.indexOf('function lookupOnlyWait('), script.indexOf('function monitoringCurrent('));
const monitor = script.slice(script.indexOf('function resumeReplyMonitoring('), script.indexOf('function replyContextCurrent('));

function setup(store = new Map()) {
  const run = {id: 'round', status: 'running', workflow: 'decision_v1'};
  const input = {value: '补充条件', focus() { this.focused = true; }};
  const target = {value: '', options: [{value: ''}, {value: 'kimi'}, {value: 'qwen'}]};
  const state = {user: {id: 'u'}, view: 'roundtable', authVersion: 1, viewVersion: 1, conversation: {id: 'chat'},
    teamChatDrafts: new Map(), teamChatSending: new Map(), replyFeedback: {}};
  const calls = [];
  let finish;
  let serial = 0;
  const ctx = vm.createContext({state, AbortSignal, currentTask: () => ({runs: [run]}), allTeamRuns: () => [run],
    sessionStorage: {getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value), removeItem: key => store.delete(key)},
    $: (selector) => selector === '#message-input' ? input : target,
    crypto: {randomUUID: () => String(++serial)},
    renderInterjectionControls() {}, renderModelControls() {}, composerDrafts: {remember() {}, forget() {}, text() {}},
    resizeComposer() {}, showToast() {}, reloadConversation: async () => {},
    pendingSubmission: () => null, memberReplyPending: () => false,
    api: (url, args) => { calls.push({url, body: args.body}); return new Promise(resolve => { finish = resolve; }); }
  });
  ctx.window = {};
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/text-limits.js'), 'utf8'), ctx);
  vm.runInContext(draftText + getRun + send + clarify + lookupWait + monitor, ctx);
  return {ctx, run, input, state, target, calls, ack: () => finish({accepted: true})};
}

test('live composer sends once to the existing round and keeps newly typed text', async () => {
  const env = setup();
  const run = env.ctx.interjectionRun();
  const first = env.ctx.sendInterjection(run, env.input.value);
  await env.ctx.sendInterjection(run, env.input.value);
  assert.equal(env.calls.length, 1);
  assert.equal(env.calls[0].url, '/api/conversations/chat/team-messages');
  assert.equal(env.calls[0].body.run_id, 'round');
  env.input.value = '下一条未发送的补充';
  env.ack(); await first;
  assert.equal(env.input.value, '下一条未发送的补充');
});

test('single-call composer never offers a team target or promises to deliver a late note', async () => {
  const {ctx, run, input, target, calls, ack} = setup();
  const nodes = new Map([['#message-input', input], ['#team-chat-target', target]]);
  ctx.$ = key => {
    if (!nodes.has(key)) nodes.set(key, {setAttribute() {}});
    return nodes.get(key);
  };
  const toasts = [];
  ctx.showToast = text => toasts.push(text);
  ctx.providerName = name => name === 'kimi' ? 'Kimi' : name;
  target.dataset = {run: run.id};
  vm.runInContext(controls, ctx);
  run.decision = {direct_provider:'kimi'};
  run.status = 'queued';
  ctx.renderInterjectionControls();
  assert.equal(ctx.$('#team-chat-target-row').hidden, true);
  assert.equal(ctx.$('#send-message').title, '保存补充');
  assert.match(ctx.$('#availability-text').textContent, /只问 Kimi/);
  run.status = 'running';
  run.steps = [{role:'quick_p2', status:'running'}];
  ctx.renderInterjectionControls();
  assert.match(input.placeholder, /下一轮/);
  assert.equal(ctx.$('#send-message').title, '保存给下一轮');
  assert.doesNotMatch(ctx.$('#composer-hint').textContent, /全体/);
  const sent = ctx.sendInterjection(run, input.value);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.target_provider, '');
  ack(); await sent;
  assert.deepEqual(toasts, []);
  run.decision = {};
  ctx.renderInterjectionControls();
  assert.equal(ctx.$('#team-chat-target-row').hidden, false);
  assert.equal(ctx.$('#send-message').title, '发送补充给全体');
});

test('draft begun during discussion stays an interjection if the report just arrived', () => {
  const {ctx, run, state, input} = setup();
  ctx.saveInterjectionDraft('chat', {runId: run.id, target: '', text: input.value});
  run.status = 'completed';
  assert.equal(ctx.interjectionRun(), run);
  state.conversation = {id: 'another-chat'};
  assert.equal(ctx.interjectionRun(), null);
  state.conversation = {id: 'chat'};
  run.status = 'awaiting_input';
  assert.equal(ctx.interjectionRun(), run);
  run.status = 'completed'; input.value = '';
  assert.equal(ctx.interjectionRun(), null);
});

test('a question arriving while drafting a reply preserves its recipient across reload and retry', async () => {
  const store = new Map();
  const first = setup(store);
  first.ctx.selectMemberReply(first.run.id, 'kimi', 'published-step');
  const fresh = setup(store);
  fresh.run.status = 'awaiting_input';
  assert.equal(fresh.ctx.interjectionRun(), fresh.run);
  fresh.target.value = fresh.ctx.interjectionDraft().target;
  const send = fresh.ctx.sendInterjection(fresh.run, fresh.input.value);
  fresh.ctx.useDraftAsAnswer();
  await fresh.ctx.submitClarification('');
  assert.equal(fresh.calls.length, 1);
  const {url, body} = fresh.calls[0];
  assert.equal(url, '/api/conversations/chat/team-messages');
  assert.equal(body.target_provider, 'kimi');
  assert.equal(body.reply_to_step, 'published-step');
  assert.equal(body.intent, 'clarification_mention');
  const retry = setup(store);
  const replay = retry.ctx.sendInterjection(retry.run, retry.input.value);
  assert.deepEqual({...retry.calls[0].body}, {...body});
  fresh.ack(); await send;
  retry.ack(); await replay;
});

test('a rejected mention can be explicitly converted into an answer without sending on conversion', async () => {
  const env = setup();
  env.ctx.selectMemberReply(env.run.id, 'kimi', 'published-step');
  env.run.status = 'awaiting_input';
  const api = env.ctx.api;
  env.ctx.api = async () => { throw Object.assign(new Error('quota'), {status: 429}); };
  await env.ctx.sendInterjection(env.run, env.input.value);
  assert.equal(env.ctx.interjectionDraft().target, 'kimi');
  env.ctx.api = api;
  env.ctx.useDraftAsAnswer();
  assert.equal(env.ctx.interjectionRun(), null);
  assert.equal(env.input.value, '补充条件');
  assert.equal(env.calls.length, 0);
  const answer = env.ctx.submitClarification(env.input.value);
  assert.equal(env.calls[0].url, '/api/conversations/chat/confirm-decision');
  assert.equal(env.calls[0].body.answer, '补充条件');
  env.ack(); await answer;
});

test('refresh after lost acknowledgement preserves the request, recipient and original run', async () => {
  const store = new Map();
  const first = setup(store); first.target.value = 'kimi';
  void first.ctx.sendInterjection(first.run, first.input.value);
  const savedId = first.calls[0].body.client_request_id;
  const fresh = setup(store);
  fresh.run.status = 'completed';
  assert.equal(fresh.ctx.interjectionRun(), fresh.run);
  // A pending replay retains the recipient even while capabilities reload.
  fresh.target.value = '';
  const replay = fresh.ctx.sendInterjection(fresh.run, fresh.input.value);
  assert.equal(fresh.calls[0].body.target_provider, 'kimi');
  assert.equal(fresh.calls[0].body.client_request_id, savedId);
  fresh.ack(); await replay;
  assert.equal(fresh.input.value, '');
  assert.equal(store.size, 0);
});

test('replying to a published remark keeps the draft and sends its real reference only on submit', async () => {
  const store = new Map();
  const env = setup(store);
  env.ctx.selectMemberReply(env.run.id, 'kimi', 'published-step');
  assert.equal(env.calls.length, 0);
  assert.equal(env.input.focused, true);
  assert.equal(env.target.value, 'kimi');
  assert.equal(env.input.value, '补充条件');
  void env.ctx.sendInterjection(env.run, env.input.value);
  const request = env.calls[0].body;
  assert.equal(request.reply_to_step, 'published-step');
  assert.equal(request.target_provider, 'kimi');
  const fresh = setup(store);
  fresh.ctx.selectMemberReply(fresh.run.id, 'qwen', 'different-step');
  const retry = fresh.ctx.sendInterjection(fresh.run, fresh.input.value);
  assert.deepEqual({...fresh.calls[0].body}, {...request});
  fresh.ack(); await retry;
});

test('stale and unavailable reply buttons cannot point the draft at a different round or member', () => {
  const env = setup();
  env.ctx.selectMemberReply('older-round', 'kimi', 'older-step');
  env.ctx.selectMemberReply(env.run.id, 'unavailable', 'wrong-step');
  env.run.status = 'completed';
  env.ctx.selectMemberReply(env.run.id, 'kimi', 'old-step');
  assert.equal(env.ctx.interjectionDraft(), null);
  assert.equal(env.target.value, '');
  assert.equal(env.calls.length, 0);
});

test('a lost interjection acknowledgement never becomes a clarification answer', () => {
  const {ctx, run, input} = setup();
  ctx.saveInterjectionDraft('chat', {runId: run.id, target: '', text: input.value, receipt: 'pending'});
  run.status = 'awaiting_input';
  assert.equal(ctx.interjectionRun(), run);
});

test('replaying a clarification after reload uses the original confirmation endpoint and run', async () => {
  const store = new Map();
  const old = setup(store); old.run.status = 'awaiting_input'; old.run.max_calls = 14;
  void old.ctx.submitClarification(old.input.value);
  const fresh = setup(store);
  fresh.run.status = 'completed';
  assert.equal(fresh.ctx.interjectionRun(), null);
  const saved = fresh.ctx.interjectionDraft();
  assert.equal(saved.kind, 'clarification');
  const retry = fresh.ctx.submitClarification(fresh.input.value, {id: saved.runId, max_calls: saved.maxCalls});
  assert.equal(old.calls[0].body.auto_public_search, true);
  assert.deepEqual({...fresh.calls[0].body}, {...old.calls[0].body});
  assert.equal(fresh.calls[0].url, '/api/conversations/chat/confirm-decision');
  fresh.ack(); await retry;
  assert.equal(store.size, 0);
});

test('opening an old lookup-only wait resumes once and leaves an unsent answer untouched', () => {
  const {ctx, run, input, calls, ack} = setup();
  run.status = 'awaiting_input';
  run.max_calls = 14;
  run.decision = {brief_draft: {public_search_query: '公开岗位要求', questions: []}};
  ctx.resumeReplyMonitoring();
  ctx.resumeReplyMonitoring();
  assert.equal(calls.length, 1);
  assert.deepEqual({...calls[0].body}, {run_id: run.id, answer: '', confirm_continue: true,
    expected_max_calls: 14, auto_public_search: true, resume_lookup_only: true});
  assert.equal(input.value, '补充条件');
  ack();
});

test('a saved confirmation waits for an explicit retry after hitting the hourly limit', async () => {
  const {ctx, run, input, calls, ack} = setup();
  run.status = 'awaiting_input';
  run.max_calls = 14;
  run.decision = {waiting_for_budget: true, brief_draft: {public_search_query: '公开岗位要求', questions: []}};
  ctx.resumeReplyMonitoring();
  assert.equal(calls.length, 0);
  const retry = ctx.submitClarification('');
  assert.equal(calls[0].body.resume_saved_brief, true);
  assert.equal(input.value, '补充条件');
  ack(); await retry;
});

test('a real question, a pending team message, or an unacknowledged answer prevents automatic resume', () => {
  const {ctx, run, calls} = setup();
  run.status = 'awaiting_input';
  run.decision = {brief_draft: {public_search_requested: true, questions: ['什么时候决定？']}};
  ctx.resumeReplyMonitoring();
  run.decision.brief_draft.questions = [];
  run.discussion = [{kind: 'user', status: 'mention_queued'}];
  ctx.resumeReplyMonitoring();
  run.discussion = [];
  ctx.saveInterjectionDraft('chat', {runId: run.id, kind: 'clarification', text: '一周之内', receipt: 'old-request'});
  ctx.resumeReplyMonitoring();
  assert.deepEqual(calls, []);
});

test('the heading and composer agree about whose turn it is and show both questions', () => {
  const {ctx, run, state} = setup();
  const nodes = new Map();
  ctx.$ = selector => {
    if (!nodes.has(selector)) nodes.set(selector, {value: '', setAttribute(name, value) { this[name] = value; }});
    return nodes.get(selector);
  };
  vm.runInContext(script.slice(script.indexOf('function renderClarificationPrompt('), script.indexOf('function renderReplyFeedback(')) +
    script.slice(script.indexOf('function taskLabel('), script.indexOf('function currentTask(')), ctx);
  const task = {status: 'waiting', runs: [run]};
  run.status = 'awaiting_input';
  run.decision = {brief_draft: {questions: ['你最看重什么？', '周几必须决定？']}};
  assert.equal(ctx.taskLabel(task), '等你补充');
  ctx.renderClarificationPrompt(true, run);
  assert.equal(ctx.$('#clarification-heading').textContent, '等你补充');
  assert.equal(ctx.$('#clarification-questions').textContent, '你最看重什么？\n周几必须决定？');
  assert.match(ctx.$('#message-input')['aria-describedby'], /clarification-questions/);
  run.decision.waiting_for_budget = true;
  assert.equal(ctx.taskLabel(task), '等待额度恢复');
  ctx.renderClarificationPrompt(true, run);
  assert.match(ctx.$('#clarification-questions').textContent, /已保存的回答/);
  run.decision = {brief_draft: {public_search_requested: true, questions: []}};
  assert.equal(ctx.taskLabel(task), '协作中');
  ctx.renderClarificationPrompt(false, run);
  assert.equal(ctx.$('#clarification-prompt').hidden, true);
  assert.doesNotMatch(ctx.$('#message-input')['aria-describedby'], /clarification-questions/);
  state.replyFeedback.chat = {briefStale: true};
  assert.equal(ctx.taskLabel(task), '已保存');
});
