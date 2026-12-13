const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = file => fs.readFileSync(path.join(__dirname, '..', 'static', file), 'utf8');
const app = source('app.js');

function appearance({saved, dark = false, storageBlocked = false} = {}) {
  const events = {};
  const stored = new Map([['roundtable:appearance', saved]]);
  const addEventListener = (name, fn) => { events[name] = fn; };
  const media = {matches: dark, addEventListener};
  const selector = {addEventListener};
  const theme = {};
  const meta = {};
  const document = {
    documentElement: {dataset: theme}, addEventListener,
    getElementById: () => events.DOMContentLoaded ? selector : null,
    querySelector: () => meta,
  };
  const localStorage = {
    getItem(key) { if (storageBlocked) throw new Error('disabled'); return stored.get(key); },
    setItem(key, value) { if (storageBlocked) throw new Error('disabled'); stored.set(key, value); },
  };
  vm.runInNewContext(source('appearance.js'), {
    window: {addEventListener, matchMedia: () => media}, document, localStorage,
  });
  const systemChange = events.change;
  const firstPaint = theme.theme;
  events.DOMContentLoaded();
  return {firstPaint, theme, selector, meta, stored,
    setDark(value) { media.matches = value; systemChange(); },
    choose(value) { selector.value = value; events.change(); },
    otherTab(value) { events.storage({key: 'roundtable:appearance', newValue: value}); },
  };
}

test('appearance is ready at first paint and manual choices survive system changes', () => {
  const ui = appearance({saved: 'dark'});
  assert.equal(ui.firstPaint, 'dark');
  ui.setDark(false);
  assert.equal(ui.theme.theme, 'dark');
  ui.choose('light');
  assert.equal(ui.stored.get('roundtable:appearance'), 'light');
  ui.setDark(true);
  assert.equal(ui.theme.theme, 'light');
  ui.otherTab('system');
  assert.equal(ui.selector.value, 'system');
  assert.equal(ui.theme.theme, 'dark');
  ui.setDark(false);
  assert.equal(ui.theme.theme, 'light');
  assert.equal(ui.meta.content, '#ffffff');
});

test('invalid or unavailable storage still permits changing the theme', () => {
  for (const storageBlocked of [true, false]) {
    const ui = appearance({saved: 'unknown', dark: true, storageBlocked});
    assert.equal(ui.firstPaint, 'dark');
    assert.equal(ui.selector.value, 'system');
    ui.choose('light');
    assert.equal(ui.theme.theme, 'light');
    ui.otherTab(null);
    assert.equal(ui.theme.theme, 'dark');
  }
});

test('the settings menu fits above or below the tools button without covering the header', () => {
  const code = app.slice(app.indexOf('function placeComposerSettings()'),
    app.indexOf('$("#composer-options").addEventListener("toggle"'));
  for (const [width, height, y] of [[320, 568, 510], [390, 350, 282], [810, 375, 154],
    [1024, 625, 383], [1280, 800, 464], [1280, 800, 280]]) {
    const style = {};
    const bounds = rect => ({getBoundingClientRect: () => rect});
    const nodes = {
      '#composer-options': {open: true}, '#roundtable-view': {hidden: false},
      '.topbar': bounds({bottom: 56}), '#composer-options > summary': bounds({top: y, bottom: y + 36}),
      '#composer': bounds({width: width - 24, right: width - 12}), '.composer-settings': {style},
    };
    vm.runInNewContext(code + '\nplaceComposerSettings();', {
      $: key => nodes[key], window: {innerWidth: width, innerHeight: height},
    });
    const size = parseFloat(style.maxHeight);
    const top = style.top === 'auto' ? height - parseFloat(style.bottom) - size : parseFloat(style.top);
    assert.ok(top >= 56 && top + size <= height && size > 0);
    assert.ok(top + size < y || top > y + 36);
    assert.ok(parseFloat(style.width) + parseFloat(style.right) <= width);
  }
});

test('search navigation respects IME composition and opens only a deliberate choice', () => {
  const start = app.indexOf('$("#chat-search-dialog").addEventListener("keydown"');
  const end = app.indexOf('$("#chat-search-dialog").addEventListener("click"', start);
  let selected = -1, opened = -1, handle;
  const input = {value: '', focus: () => { selected = -1; }};
  const results = [0, 1].map(i => ({focus: () => { selected = i; }, click: () => { opened = i; }}));
  const elements = {
    '#conversation-search': input, '#search-results': {querySelectorAll: () => results},
    '#chat-search-dialog': {addEventListener: (_, fn) => { handle = fn; }},
  };
  vm.runInNewContext(app.slice(start, end), {$: id => elements[id]});
  const key = (key, options = {}) => handle({key, target: results[selected] || input, preventDefault() {}, ...options});
  key('Enter');
  input.value = '项目';
  key('Enter', {isComposing: true});
  key('Enter', {keyCode: 229});
  assert.equal(opened, -1);
  key('ArrowDown');
  key('ArrowDown');
  assert.equal(selected, 1);
  key('ArrowUp');
  key('ArrowUp');
  assert.equal(selected, -1);
  key('Enter');
  assert.equal(opened, 0);
  let closed = false;
  const escape = {stopPropagation() {}, currentTarget: {close() { closed = true; }}};
  key('Escape', {...escape, isComposing: true});
  assert.equal(closed, false);
  key('Escape', escape);
  assert.equal(closed, true);
});
