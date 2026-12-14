// Exercises the actual browser draft controller with a synthetic in-memory API.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');

const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
const controller = fs.readFileSync(path.join(__dirname, '..', 'static', 'composer-drafts.js'), 'utf8');

function storage() {
  const data = new Map();
  return { get length() { return data.size; }, key(index) { return [...data.keys()][index] ?? null; },
    getItem(key) { return data.get(key) ?? null; }, setItem(key, value) { data.set(key, String(value)); },
    removeItem(key) { data.delete(key); } };
}

async function fixture({ sharedStorage = storage(), rows = new Map(), deferred = false, network = {} } = {}) {
  const pending = [];
  const nodes = {'#message-input': {value: '', focus() {}}, '#composer-project': {value: ''},
    '#draft-conflict': {hidden: true}, '#draft-conflict-preview': {}, '#draft-status': {textContent: '', hidden: true}};
  function apply(body) {
    const key = body.conversation_id || 'new'; const old = rows.get(key);
    if (old && old.content === body.content && old.project_id === body.project_id) return {saved: true, revision: old.updated_at};
    if ((body.base_revision ?? null) !== (old?.updated_at ?? null)) {
      throw Object.assign(new Error('conflict'), {code: 'draft_conflict', draft: old});
    }
    const revision = String(Number(old?.updated_at || 0) + 1);
    rows.set(key, {...body, updated_at: revision}); return {saved: true, revision};
  }
  async function api(_url, options = {}) {
    if (network.offline) throw Error('offline');
    if (options.method !== 'POST') return {drafts: [...rows.values()]};
    if (deferred) return new Promise((resolve, reject) => pending.push(() => {
      try { resolve(apply(options.body)); } catch (error) { reject(error); }
    }));
    const saved = apply(options.body);
    if (network.loseAck) { network.loseAck = false; throw Error('response lost'); }
    return saved;
  }
  const state = {user: {id: 'synthetic-user'}, authVersion: 1, conversation: null, projects: []};
  const context = vm.createContext({state, sessionStorage: sharedStorage, api, window: {}, crypto: {randomUUID},
    renderModelControls() {}, resizeComposer() {}, csrfToken: () => 'token',
    $: (selector) => nodes[selector], setTimeout: () => 1, clearTimeout: () => {}});
  vm.runInContext(source.slice(source.indexOf('function resetRoundOptions('), source.indexOf('async function messageSaveReceipt(')), context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/text-limits.js'), 'utf8'), context);
  vm.runInContext(controller, context);
  const drafts = context.composerDrafts = context.window.RoundtableDrafts.create(context);
  await drafts.load();
  drafts.restore();
  return {context, state, nodes, rows, pending, sharedStorage, drafts};
}

test('starting from a project sets the project before materials and the new draft initialize', async () => {
  const {context, nodes, rows} = await fixture();
  for (const key of ['#conversation-menu', '#team-record', '#work-log']) nodes[key] = {};
  let startConversation, firstMaterialsProject;
  const noop = () => {};
  Object.assign(context, {
    el: noop, heading: noop, dateText: noop, exportLink: noop,
    document: {createTextNode: noop}, isMfaBlocked: () => false, closeAiConsent: noop,
    resetSources: noop, stopReplyWaiting: noop, rememberConversation: noop,
    setDeliveryMode: noop, renderConversationList: noop,
    button(label, handler) { if (label === '开始对话') startConversation = handler; },
    switchView() {
      context.composerDrafts.remember();
      firstMaterialsProject = nodes['#composer-project'].value;
    },
  });
  const draftApi = context.api;
  context.api = (url, options) => url === '/api/projects'
    ? {projects: [{id: 'selected-project', title: '预算'}]} : draftApi(url, options);
  Object.assign(context.state, {roundSourcesOnly:true, pauseMemory:true, discussionMode:'quick'});
  vm.runInContext(source.slice(source.indexOf('function newConversation('), source.indexOf('function hideArtifacts(')), context);
  vm.runInContext(source.slice(source.indexOf('function createProject('), source.indexOf('async function memoriesPage(')), context);
  await context.projectsPage();
  startConversation();
  assert.equal(context.state.pauseMemory, false);
  assert.equal(context.state.roundSourcesOnly, false);
  assert.equal(context.state.discussionMode, 'auto');
  assert.equal(firstMaterialsProject, 'selected-project');
  await context.composerDrafts.flushAll();
  assert.equal(rows.get('new').project_id, 'selected-project');
});

const preferenceKey = "roundtable:draft-options:synthetic-user";
const restricted = {discussionMode: "quick", pauseMemory: false, roundSourcesOnly: true};
function preferences(f) {
  const {discussionMode, pauseMemory, roundSourcesOnly} = f.state;
  return {discussionMode, pauseMemory, roundSourcesOnly};
}
const defaults = {discussionMode:"auto", pauseMemory:false, roundSourcesOnly:false};

test("an unsent first message keeps its mode and privacy across pending and acknowledged refreshes", async () => {
  const f = await fixture();
  Object.assign(f.state, restricted);
  f.context.rememberRoundOptions();
  assert.equal(f.sharedStorage.length, 0);
  f.nodes["#message-input"].value = "这份资料仅供本轮使用";
  f.drafts.remember();
  const next = await fixture(f);
  assert.deepEqual(preferences(next), restricted);
  assert.equal(next.sharedStorage.length, 1);
  assert.ok(!next.sharedStorage.getItem(preferenceKey).includes("这份资料"));
  assert.equal(next.rows.get("new").mode, undefined);
  assert.deepEqual(preferences(await fixture(next)), restricted);
  Object.assign(next.state, {discussionMode:"deep", pauseMemory:true, roundSourcesOnly:false});
  next.context.rememberRoundOptions();
  assert.deepEqual(preferences(await fixture(next)), preferences(next));
  Object.assign(next.state, defaults);
  next.context.rememberRoundOptions();
  assert.equal(next.sharedStorage.getItem(preferenceKey), null);
  assert.deepEqual(preferences(await fixture(next)), defaults);
});

test("first-message preferences expire on send, clearing, account cleanup or a newer remote revision", async () => {
  for (const action of ["send", "empty", "clear", "remote", "other-user", "corrupt"]) {
    const f = await fixture();
    f.nodes["#message-input"].value = "未发送";
    f.drafts.remember();
    Object.assign(f.state, restricted);
    f.context.rememberRoundOptions();
    await f.drafts.flushAll();
    assert.deepEqual(preferences(await fixture(f)), restricted);
    if (action === "send") {
      f.state.conversation = {id:"saved"};
      f.drafts.forget("new", "未发送");
    } else if (action === "empty") {
      f.nodes["#message-input"].value = "";
      f.drafts.remember();
    } else if (action === "clear") {
      f.drafts.clearStorage(f.state.user.id);
    } else if (action === "remote") {
      const other = await fixture({rows:f.rows});
      assert.deepEqual(preferences(other), defaults);
      other.nodes["#message-input"].value = "另一份草稿";
      other.drafts.remember();
      await other.drafts.flushAll();
    } else if (action === "other-user") {
      f.state.user = {id:"another"};
      f.drafts.restore();
      assert.deepEqual(preferences(f), defaults);
      continue;
    } else f.sharedStorage.setItem(preferenceKey, "{");
    await f.drafts.flushAll();
    assert.deepEqual(preferences(await fixture(f)), defaults, action);
  }
});

test("draft save completion uses the correct options after editing another draft or switching conversations", async () => {
  const f = await fixture({deferred:true});
  f.nodes["#message-input"].value = "一";
  f.drafts.remember();
  const saving = f.drafts.flushAll();
  f.nodes["#message-input"].value = "二";
  f.drafts.remember();
  Object.assign(f.state, restricted);
  f.context.rememberRoundOptions();
  f.state.conversation = {id:"other"};
  Object.assign(f.state, {discussionMode:"deep", roundSourcesOnly:false});
  f.pending.shift()();
  await new Promise(resolve => setImmediate(resolve));
  f.pending.shift()();
  await saving;
  assert.deepEqual(preferences(await fixture(f)), restricted);
  assert.equal(f.rows.get("new").content, "二");
});

test("a pending conflict keeps local first-message settings only when the local version is selected", async () => {
  for (const keep of [true, false]) {
    const f = await fixture();
    const other = await fixture({rows:f.rows});
    Object.assign(f.state, restricted);
    f.nodes["#message-input"].value = "本地";
    f.drafts.remember();
    other.nodes["#message-input"].value = "其他页面";
    other.drafts.remember();
    await other.drafts.flushAll();
    const conflict = await fixture(f);
    assert.deepEqual(preferences(conflict), restricted);
    conflict.drafts.resolveConflict(keep);
    await conflict.drafts.flushAll();
    assert.deepEqual(preferences(conflict), keep ? restricted : defaults);
    assert.deepEqual(preferences(await fixture(conflict)), keep ? restricted : defaults);
  }
});

test('typing while a save is in flight records the latest draft against the acknowledged revision', async () => {
  const f = await fixture({deferred: true});
  f.nodes['#message-input'].value = '第一个'; f.drafts.remember();
  const first = f.drafts.flushAll();
  f.nodes['#message-input'].value = '最后一个'; f.drafts.remember();
  const second = f.drafts.flushAll();
  assert.equal(f.pending.length, 1);
  f.pending[0](); await new Promise(resolve => setImmediate(resolve)); assert.equal(f.pending.length, 2);
  f.pending[1](); await Promise.all([first, second]);
  assert.equal(f.rows.get('new').content, '最后一个');
  assert.equal(f.sharedStorage.length, 0);
});

test('refresh replays an unacknowledged edit before restoring drafts', async () => {
  const first = await fixture();
  first.nodes['#message-input'].value = '刷新前未提交的文字'; first.drafts.remember();
  const refreshed = await fixture({sharedStorage: first.sharedStorage, rows: first.rows});
  assert.equal(refreshed.drafts.text('new'), '刷新前未提交的文字');
  assert.equal(refreshed.rows.get('new').content, '刷新前未提交的文字');
});

test('a successful submission only clears the text that was actually sent', async () => {
  const f = await fixture();
  f.nodes['#message-input'].value = '原内容'; f.drafts.remember();
  f.nodes['#message-input'].value = '继续输入的新内容'; f.drafts.remember();
  f.drafts.forget('new', '原内容');
  assert.equal(f.drafts.text('new'), '继续输入的新内容');
  f.drafts.forget('new', '继续输入的新内容');
  await f.drafts.flushAll();
  assert.equal(f.rows.get('new').content, '');
});

test('conflicting drafts survive a refresh and can be explicitly resolved using either version', async () => {
  for (const useLocal of [false, true]) {
    const a = await fixture();
    const b = await fixture({rows: a.rows});
    a.nodes['#message-input'].value = 'A 待保存'; a.drafts.remember();
    b.nodes['#message-input'].value = 'B 已保存'; b.drafts.remember();
    await b.drafts.flushAll(); await a.drafts.flushAll();
    assert.equal(a.rows.get('new').content, 'B 已保存');
    assert.equal(a.nodes['#draft-conflict'].hidden, false);
    assert.match(a.nodes['#draft-conflict-preview'].textContent, /B 已保存/);
    a.nodes['#message-input'].value = 'A 修改后'; a.drafts.remember();
    const refreshed = await fixture({rows: a.rows, sharedStorage: a.sharedStorage});
    assert.equal(refreshed.drafts.text('new'), 'A 修改后');
    assert.match(refreshed.nodes['#draft-conflict-preview'].textContent, /B 已保存/);
    refreshed.drafts.resolveConflict(useLocal);
    await refreshed.drafts.flushAll();
    assert.equal(a.rows.get('new').content, useLocal ? 'A 修改后' : 'B 已保存');
    assert.equal(refreshed.drafts.text('new'), a.rows.get('new').content);
    assert.equal(refreshed.sharedStorage.length, 0);
  }
});

test('legacy pending text survives refresh when another page has a different server version', async () => {
  const f = await fixture();
  f.nodes['#message-input'].value = '已保存'; f.drafts.remember(); await f.drafts.flushAll();
  f.sharedStorage.setItem('roundtable:pending-draft:synthetic-user:new', JSON.stringify({
    content: '旧页面未确认', conversation_id: null, project_id: null, sequence: 2, writer_id: f.rows.get('new').writer_id
  }));
  const refreshed = await fixture({rows: f.rows, sharedStorage: f.sharedStorage});
  assert.equal(f.rows.get('new').content, '已保存');
  assert.equal(refreshed.drafts.text('new'), '旧页面未确认');
  assert.match(refreshed.nodes['#draft-conflict-preview'].textContent, /已保存/);
});

test('an offline refresh restores this page’s pending text and checks its revision at reconnection', async () => {
  const a = await fixture();
  a.nodes['#message-input'].value = '离线编辑'; a.drafts.remember();
  const network = {offline: true};
  const refreshed = await fixture({rows: a.rows, sharedStorage: a.sharedStorage, network});
  assert.equal(refreshed.drafts.text('new'), '离线编辑');
  const b = await fixture({rows: a.rows});
  b.nodes['#message-input'].value = '其他页面在线编辑'; b.drafts.remember();
  await b.drafts.flushAll();
  network.offline = false;
  await refreshed.drafts.flushAll();
  assert.match(refreshed.nodes['#draft-conflict-preview'].textContent, /其他页面在线编辑/);
  assert.equal(refreshed.drafts.text('new'), '离线编辑');
});

test('a newer edit can continue after a lost acknowledgement for the same page’s prior save', async () => {
  const f = await fixture({network: {loseAck: true}});
  f.nodes['#message-input'].value = '第一段'; f.drafts.remember(); await f.drafts.flushAll();
  assert.equal(f.sharedStorage.length, 1);
  f.nodes['#message-input'].value = '第一段和第二段'; f.drafts.remember();
  await f.drafts.flushAll(); await f.drafts.flushAll();
  assert.equal(f.nodes['#draft-conflict'].hidden, true);
  assert.equal(f.sharedStorage.length, 0);
  assert.equal(f.rows.get('new').content, '第一段和第二段');
});

test('one corrupt entry does not suppress other pending drafts for this account', async () => {
  const sharedStorage = storage();
  sharedStorage.setItem('roundtable:pending-draft:synthetic-user:other', 'not JSON');
  const first = await fixture({sharedStorage});
  first.nodes['#message-input'].value = '继续同步';
  first.drafts.remember();
  const restored = await fixture({sharedStorage});
  assert.equal(restored.nodes['#message-input'].value, '继续同步');
  assert.equal(restored.rows.get('new').content, '继续同步');
});

test('a late save from a prior session cannot acknowledge or enqueue edits for the new account', async () => {
  const {state, drafts, nodes, pending, sharedStorage} = await fixture({deferred: true});
  nodes['#message-input'].value = '上一位';
  drafts.remember();
  const first = drafts.flushAll();
  state.authVersion++;
  state.user = {id: 'another-user'};
  drafts.reset();
  await drafts.load();
  nodes['#message-input'].value = '下一位';
  drafts.remember();
  pending[0]();
  await first;
  assert.equal(pending.length, 1);
  const saved = JSON.parse(sharedStorage.getItem('roundtable:pending-draft:another-user:new'));
  assert.equal(saved.content, '下一位');
  assert.equal(saved.base_revision, null);
});

test('leaving the page sends only edits without an unresolved conflict, and removal clears the queued edit', async () => {
  const first = await fixture();
  const other = await fixture({rows:first.rows});
  first.nodes['#message-input'].value = '本页';
  first.drafts.remember();
  other.nodes['#message-input'].value = '异地';
  other.drafts.remember();
  await other.drafts.flushAll();
  await first.drafts.flushAll();
  assert.equal(first.nodes['#draft-conflict'].hidden, false);
  const posts = [];
  first.context.fetch = async (path, options) => posts.push({path, ...options});
  first.state.conversation = {id:'chat'};
  first.nodes['#message-input'].value = '另一对话';
  first.drafts.saveOnPageHide();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].path, '/api/drafts');
  assert.equal(posts[0].keepalive, true);
  assert.equal(JSON.parse(posts[0].body).conversation_id, 'chat');
  first.drafts.remove('chat');
  assert.equal(first.drafts.text('chat'), undefined);
  assert.equal(first.sharedStorage.getItem('roundtable:pending-draft:synthetic-user:chat'), null);
  assert.equal(first.drafts.text('new'), '本页');
});

test('an oversized local edit waits across reloads and respects newer remote revisions when shortened', async () => {
  const f = await fixture();
  const long = '字'.repeat(11999) + '🍎尾';
  f.nodes['#message-input'].value = '之前的版本';
  f.drafts.remember();
  await f.drafts.flushAll();
  f.nodes['#message-input'].value = long;
  f.drafts.remember();
  await f.drafts.flushAll();
  const posts = [];
  f.context.fetch = async (...args) => posts.push(args);
  f.drafts.saveOnPageHide();
  assert.equal(posts.length, 0);
  assert.equal(f.rows.get('new').content, '之前的版本');
  const other = await fixture({rows:f.rows});
  other.nodes['#message-input'].value = '另一页的修改';
  other.drafts.remember();
  await other.drafts.flushAll();
  const next = await fixture({rows:f.rows, sharedStorage:f.sharedStorage});
  assert.equal(next.nodes['#message-input'].value, long);
  next.nodes['#message-input'].value = long.slice(0,-1);
  next.drafts.remember();
  await next.drafts.flushAll();
  assert.equal(next.nodes['#draft-conflict'].hidden, false);
  assert.equal(f.rows.get('new').content, '另一页的修改');
  next.drafts.resolveConflict(true);
  await next.drafts.flushAll();
  assert.equal(f.rows.get('new').content, long.slice(0,-1));
});
