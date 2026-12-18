const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const modelSettings = require('../static/model-settings.js');
const appSource = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');

function fakeNode(tag, props = {}, children = []) {
  const node = {
    tag,
    props: {...props},
    className: props.class || '',
    textContent: props.text || '',
    hidden: Object.prototype.hasOwnProperty.call(props, 'hidden'),
    disabled: false,
    checked: false,
    required: Object.prototype.hasOwnProperty.call(props, 'required'),
    value: '',
    listeners: {},
    children: [],
    classList: {
      classes: new Set((props.class || '').split(/\s+/).filter(Boolean)),
      toggle(name, force) {
        if (force) this.classes.add(name); else this.classes.delete(name);
      },
    },
    addEventListener(type, fn) {
      (this.listeners[type] ||= []).push(fn);
    },
    append(...items) {
      for (const item of items) if (item) this.children.push(item);
    },
    replaceChildren(...items) {
      this.children = items.filter(Boolean);
    },
    setAttribute(k, v) { this.props[k] = String(v); },
  };
  for (const child of Array.isArray(children) ? children : [children]) {
    if (child !== null && child !== undefined) node.children.push(child);
  }
  return node;
}

function collectButtons(nodes, out = []) {
  for (const node of Array.isArray(nodes) ? nodes : [nodes]) {
    if (!node || typeof node !== 'object') continue;
    if (node.tag === 'button') out.push(node);
    if (Array.isArray(node.children)) collectButtons(node.children, out);
  }
  return out;
}

test('model-settings helper labels unconfigured, pending, and verified connections accurately', () => {
  assert.equal(modelSettings.providerStatusMeta(null).text, '未配置');
  assert.equal(modelSettings.providerStatusMeta({verified: false}).text, '待测试');
  assert.equal(modelSettings.providerStatusMeta({verified: true}).text, '已连通');
  const qwenSummary = modelSettings.formatProviderSummary(
    {id: 'qwen', hint: 'hint'},
    {provider: 'qwen', model: 'qwen3.7-plus', key_hint: '****9999', service_platform: 'bailian', service_region: 'cn-beijing', verified: true},
  );
  assert.match(qwenSummary, /qwen3\.7-plus/);
  assert.match(qwenSummary, /\*\*\*\*9999/);
  assert.match(qwenSummary, /阿里云百炼/);
});

test('model-settings page lets users switch to personal keys after verifying one provider and supports multiple providers', async () => {
  const apiCalls = [];
  let refreshed = 0;
  let reloaded = 0;
  const mockData = {
    mode: 'server',
    server_available: true,
    server_members: [{provider: 'deepseek', provider_label: 'DeepSeek', model: 'deepseek-chat', ready: true}],
    providers: [
      {id: 'deepseek', label: 'DeepSeek', supports_model_list: true, default_model: 'deepseek-chat'},
      {id: 'kimi', label: 'Kimi', supports_model_list: true, default_model: 'kimi-k2.5'},
    ],
    connections: [
      {provider: 'deepseek', provider_label: 'DeepSeek', model: 'deepseek-chat', key_hint: '****1111', verified: true},
      {provider: 'kimi', provider_label: 'Kimi', model: 'kimi-k2.5', key_hint: '****2222', verified: true},
    ],
    selected_providers: ['deepseek', 'kimi'],
    personal_ready_count: 2,
    personal_team_ready: true,
  };
  global.document = {createTextNode: (t) => ({text: t})};
  global.window = {confirm: () => true};

  const ui = modelSettings.create({
    api: async (url, opts) => {
      apiCalls.push({url, opts});
      if (url === '/api/model-settings') return mockData;
      return {ok: true};
    },
    el: fakeNode,
    button(text, action, cls = 'button') {
      const btn = fakeNode('button', {class: cls, text});
      btn.addEventListener('click', action);
      return btn;
    },
    heading: (t, d) => fakeNode('div', {text: t}, [fakeNode('p', {text: d})]),
    row: (t, d, action) => fakeNode('div', {}, [fakeNode('strong', {text: t}), fakeNode('p', {text: d}), action]),
    notice: (t) => fakeNode('p', {text: t}),
    showToast: () => {},
    refreshCapabilities: async () => { refreshed++; },
    switchView: async () => { reloaded++; },
  });

  const nodes = await ui.renderPage();
  const buttons = collectButtons(nodes);
  const switchPersonal = buttons.find((b) => b.textContent === '改用我自己的密钥');
  assert.ok(switchPersonal && !switchPersonal.disabled);
  await switchPersonal.listeners.click[0]();
  assert.equal(apiCalls.some((c) => c.url === '/api/model-settings/team' && c.opts.body.mode === 'personal'), true);
  assert.equal(refreshed, 1);
  assert.equal(reloaded, 1);

  const retestBtn = buttons.find((b) => b.textContent === '重新测试');
  assert.ok(retestBtn);
  await retestBtn.listeners.click[0]();
  assert.equal(apiCalls.some((c) => c.url.endsWith('/verify') && c.opts.body.confirm_cost === true), true);

  mockData.personal_ready_count = 1;
  mockData.personal_team_ready = false;
  mockData.connections = mockData.connections.slice(0, 1);
  mockData.selected_providers = ['deepseek'];
  const once = collectButtons(await ui.renderPage()).find(b => b.textContent === '改用我自己的密钥');
  assert.ok(once && !once.disabled);
  await once.listeners.click[0]();
  assert.deepEqual(apiCalls.at(-1).opts.body.selected_providers, ['deepseek']);
  mockData.personal_ready_count = 0;
  mockData.connections = [];
  assert.ok(collectButtons(await ui.renderPage()).find(b => b.textContent === '改用我自己的密钥').disabled);
  delete global.document;
  delete global.window;
});

test('signup explains numeric passwords locally and leaves existing logins alone', () => {
  const input = fakeNode('input'), hint = fakeNode('span'), state = {mode:'register'};
  const ctx = vm.createContext({state, $: id => id === '#auth-password' ? input : hint});
  vm.runInContext(appSource.slice(appSource.indexOf('function newPasswordProblem('), appSource.indexOf('function setAuthMode(')), ctx);
  for (const value of ['827415936204', '１２３４５６７８９０１２']) {
    input.value = value;
    assert.match(ctx.refreshPasswordHint(), /不能全是数字/);
    assert.equal(input.props['aria-invalid'], 'true');
    assert.equal(hint.hidden, false);
  }
  for (const value of ['uY8qtX385pQm', 'twelveletters', '原创密码也可以使用中文字符']) {
    input.value = value;
    assert.equal(ctx.refreshPasswordHint(true), '');
    assert.equal(input.props['aria-invalid'], 'false');
  }
  input.value = 'abc123';
  assert.match(ctx.refreshPasswordHint(true), /至少 12 位/);
  state.mode = 'login';
  assert.equal(ctx.refreshPasswordHint(true), '');
  assert.equal(hint.hidden, true);
  assert.equal(input.props['aria-describedby'], '');
});

test('auth registration policy hides signup when closed and requires invite code in invite mode', () => {
  const elements = new Map();
  const $ = (sel) => {
    if (!elements.has(sel)) elements.set(sel, fakeNode('div'));
    return elements.get(sel);
  };
  const state = {mode: 'login', registrationMode: 'open', recoveryScope: null};
  const ctx = vm.createContext({$, state});
  const start = appSource.indexOf('function applyRegistrationPolicy(');
  const end = appSource.indexOf('async function useAuth(', start);
  assert.ok(start > 0 && end > start);
  vm.runInContext(appSource.slice(start, end), ctx);

  $('#auth-screen').dataset = {openTrial:'true'};
  // Closed mode hides register tab and forces login mode.
  ctx.applyRegistrationPolicy('closed');
  assert.equal($('#tab-register').hidden, true);
  ctx.setAuthMode('register');
  assert.equal(state.mode, 'login');
  assert.equal($('#auth-invite-field').hidden, true);

  assert.doesNotMatch($('#auth-description').textContent, /不限次数/);
  // Invite mode shows register tab and makes invite input visible + required only on register.
  ctx.applyRegistrationPolicy('invite');
  assert.equal($('#tab-register').hidden, false);
  ctx.setAuthMode('login');
  assert.equal($('#auth-invite-field').hidden, true);
  assert.equal($('#auth-invite').required, false);
  ctx.setAuthMode('register');
  assert.equal($('#auth-invite-field').hidden, false);
  assert.equal($('#auth-invite').required, true);

  // Open mode keeps invite input hidden even in register mode.
  ctx.applyRegistrationPolicy('open');
  ctx.setAuthMode('login');
  assert.match($('#auth-description').textContent, /多个 AI 检查错漏.*\n注册后不限次数/);
  assert.equal($('#tab-login').props['aria-pressed'], 'true');
  $('#auth-screen').dataset = {};
  ctx.setAuthMode('login');
  assert.doesNotMatch($('#auth-description').textContent, /不限次数/);
  ctx.setAuthMode('register');
  assert.equal($('#auth-invite-field').hidden, true);
  assert.equal($('#auth-invite').required, false);
});
