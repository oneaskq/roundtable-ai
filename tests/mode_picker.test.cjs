const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const file = name => fs.readFileSync(path.join(__dirname, "..", name), "utf8");
const context = {window: {}};
vm.runInNewContext(file("static/mode-picker.js"), context);
const picker = context.window.RoundtablePicker;

test("the composer and confirmation use the same custom menu and truthful style names", () => {
  const markup = file("templates/app.html");
  for (const id of ["discussion-mode", "consent-audience"]) {
    assert.match(markup, new RegExp('<button[^>]*id="' + id + '"[^>]*aria-haspopup="menu"[^>]*aria-controls="mode-menu"'));
    assert.doesNotMatch(markup, new RegExp('<select[^>]*id="' + id + '"'));
  }
  const rows = Array.from(picker.modes(3));
  assert.deepEqual(rows.map(row => row.label), ["Auto", "Instant", "Thinking", "Pro"]);
  assert.deepEqual(rows.map(row => row.value), ["auto", "quick", "roundtable", "deep"]);
  assert.ok(rows.every(row => row.detail && !row.detail.includes("圆桌")));
  assert.doesNotMatch(markup.match(/<details id="team-picker"[\s\S]*?<\/details>/)[0], /圆桌/);
});

test("a single connection cannot authorize a team, even with a provider mention", () => {
  const people = [{provider:"kimi", model:"K3", id:"one"}];
  assert.deepEqual(Array.from(picker.audience(people, 14, "kimi", x => x), item => item.value), ["one"]);
  assert.deepEqual(Array.from(picker.modes(1), item => !!item.disabled), [false, false, true, true]);
});

test("each addressed variant comes first without an ambiguous Auto option or roster reorder", () => {
  const people = [{provider:"qwen",model:"Q1",id:"q"}, {provider:"kimi",model:"K3",id:"one"},
    {provider:"kimi",model:"K4",id:"two"}];
  const list = picker.audience(people, 9, "kimi", x => x);
  assert.deepEqual(Array.from(list, item => item.value), ["one", "two", "q", "team", "deep"]);
  assert.match(list[0].label, /K3/);
  assert.match(list[1].label, /K4/);
  assert.match(list[1].detail, /kimi.*1 次/);
  assert.match(list[2].label, /qwen/);
  assert.match(list.at(-1).detail, /9 次/);
  assert.deepEqual(people.map(m => m.id), ["q", "one", "two"]);
});

test("the panel avoids the trigger and stays in the visible area, including the software keyboard", () => {
  for (const viewport of [{left:0, top:0, width:1280, height:800}, {left:0, top:0, width:320, height:568},
                          {left:4, top:99, width:299, height:280}]) {
    for (const y of [10, Math.round(viewport.height / 2), viewport.height - 48]) {
      for (const alignEnd of [true, false]) {
        const rect = {left:viewport.left + 21, right:viewport.left + 91, top:viewport.top+y, bottom:viewport.top+y+36};
        const {left, top, width, maxHeight} = picker.geometry(rect, viewport, 306, alignEnd);
        const bottom = top + Math.min(maxHeight, 306);
        assert.ok(left >= viewport.left && left + width <= viewport.left + viewport.width);
        assert.ok(top >= viewport.top && bottom <= viewport.top + viewport.height);
        assert.ok(top >= rect.bottom || bottom <= rect.top);
      }
    }
  }
});

test("both composer panes line up with the same edge and respect viewport panning", () => {
  const area = {left:100, top:210, width:420, height:440};
  const rect = {left:300, right:470, top:250, bottom:286};
  const compact = picker.geometry(rect, area, 235, true);
  const models = picker.geometry(rect, area, 335, true, false);
  assert.equal(compact.left + compact.width, rect.right);
  assert.equal(models.left + models.width, rect.right);
  assert.equal(compact.top, models.top);
  assert.ok(models.width > compact.width);
  for (const top of [-350, 122, 600, 1300]) {
    for (const height of [165, 587]) {
      const box = picker.geometry({...rect, top, bottom:top + 36}, area, height, true, false);
      assert.ok(box.top >= area.top + 10);
      assert.ok(box.top + Math.min(height, box.maxHeight) <= area.top + area.height - 10);
    }
  }
});

test("the answer menu accommodates wider text, preserves the check and stays attached to the trigger", () => {
  const viewport = {left:40, top:40, width:650, height:520};
  const rect = {left:400, right:460, top:360, bottom:396};
  for (const [content, expected] of [[160, 182], [214, 214], [390, 280]]) {
    const box = picker.geometry(rect, viewport, 282, true, true, content);
    assert.equal(box.width, expected);
    assert.equal(box.left + box.width, rect.right);
    assert.ok(box.top + 282 < rect.top);
  }
  const tiny = picker.geometry(rect, {...viewport, width:220}, 326, true, true, 246);
  assert.equal(tiny.width, 200);
  assert.equal(tiny.left, viewport.left + 10);
  assert.equal(picker.geometry(rect, viewport, 280, true, false, 214).width, 280);
});

test("model choices stay at the composer while consent is invalidated and go back to the header on close", () => {
  const noop = () => {};
  const ctx = {window: {innerWidth:900, innerHeight:700, addEventListener:noop}, document:{addEventListener:noop},
    ResizeObserver: class { observe() {} }};
  vm.runInNewContext(file("static/mode-picker.js"), ctx);
  const api = ctx.window.RoundtablePicker;
  function el(tag, attrs = {}, children = []) {
    const classes = new Set();
    return {tag, attrs, children, events:{}, style:{}, scrollHeight:250,
      classList:{toggle:(key, yes)=>yes ? classes.add(key) : classes.delete(key),
        remove:key=>classes.delete(key), contains:key=>classes.has(key)},
      setAttribute(k, v) { attrs[k] = String(v); }, getAttribute:k=>String(attrs[k]),
      append(...nodes) { for (const node of nodes) node.parentElement = this; this.children.push(...nodes); },
      replaceChildren(...nodes) { this.children = nodes; for (const node of nodes) node.parentElement = this; },
      addEventListener(k, fn) { this.events[k] = fn; }, focus() { ctx.document.activeElement = this; },
      getBoundingClientRect:()=>({top:140,bottom:176,left:500,right:568,width:68,height:36}),
      querySelector:key=>key === ".mode-current" ? {} : null, closest:()=>null};
  }
  const panel = el("div"), button = el("button"), home = el("details"), models = el("div");
  panel.getBoundingClientRect = () => ({width: 222.3});
  button.id = "discussion-mode";
  button.value = "auto";
  home.append(models);
  const ui = api.create({el, panel, models});
  let scrolled = 0;
  const focused = tag => key => key === ":focus-visible" || key === tag + ":focus-visible";
  const input = {matches:focused("input"), closest:key=>{
    assert.equal(key, ".participant-option");
    return {scrollIntoView(options) { assert.equal(options.block, "nearest"); scrolled++; }};
  }};
  models.events.focusin({target: input});
  models.events.focusin({target: {matches:()=>false}});
  assert.equal(scrolled, 1);
  let settingsScrolls = 0;
  const settings = {matches:focused("button"), closest:()=>null, scrollIntoView(options) {
    assert.equal(options.block, "nearest");
    settingsScrolls++;
  }};
  models.events.focusin({target: settings});
  models.events.focusin({target: {...settings, matches:()=>false}});
  assert.equal(settingsScrolls, 1);
  ui.set(button, "回答方式", api.modes(3), "A + B + C");
  button.events.click();
  assert.equal(panel.style.width, "223px");
  ctx.window.innerWidth = 230;
  ui.place();
  assert.equal(panel.style.width, "210px");
  assert.equal(panel.classList.contains("stacked"), true);
  panel.children.at(-1).events.click();
  assert.equal(panel.classList.contains("stacked"), false);
  ctx.window.innerWidth = 900;
  ui.place();
  assert.equal(panel.style.width, "280px");
  assert.equal(models.parentElement, panel);
  assert.equal(panel.attrs.role, "dialog");
  models.events.focusin({target: input});
  assert.equal(scrolled, 2);
  ui.closeFor(el("button"));
  ui.set(button, "回答方式", api.modes(1), "B");
  assert.equal(panel.hidden, false);
  assert.equal(models.parentElement, panel);
  panel.children[0].events.click();
  assert.equal(panel.style.width, "223px");
  assert.equal(panel.classList.contains("stacked"), false);
  assert.equal(models.parentElement, home);
  assert.equal(panel.attrs.role, "menu");
  assert.equal(panel.children.filter(row => row.disabled).length, 2);
  assert.equal(ctx.document.activeElement, panel.children.at(-1));
  ui.close(true);
  button.events.keydown({key:"ArrowUp", preventDefault:noop});
  assert.equal(ctx.document.activeElement, panel.children.at(-1));
  panel.children.at(-1).events.click();
  ui.close(true);
  assert.equal(models.parentElement, home);
  assert.equal(button.attrs["aria-expanded"], "false");
  assert.equal(button.attrs["aria-haspopup"], "menu");
  assert.equal(ctx.document.activeElement, button);
});

test("reflow reveals the focused row in either menu without moving pointer selections or unrelated focus", () => {
  const observed = [], revealed = [];
  let resize;
  const ctx = {
    window: {addEventListener() {}},
    document: {addEventListener() {}},
    ResizeObserver: class {
      constructor(fn) { resize = fn; }
      observe(node) { observed.push(node); }
    },
  };
  vm.runInNewContext(file("static/mode-picker.js"), ctx);
  const container = () => ({addEventListener() {}, contains(node) { return node?.parentElement === this; }});
  const panel = container(), models = container();
  ctx.window.RoundtablePicker.create({panel, models});
  assert.deepEqual(observed, [panel, models]);
  const row = name => ({scrollIntoView(options) {
    assert.equal(options.block, "nearest");
    assert.equal(options.inline, "nearest");
    revealed.push(name);
  }});
  const keyboard = {matches: selector => selector === ":focus-visible"};
  const button = {...keyboard, ...row("Pro"), parentElement:panel, closest: () => null};
  const input = {...keyboard, parentElement:models,
    closest: selector => selector === ".participant-option" ? row("Kimi") : null};
  for (const node of [button, input, {...button, matches: () => false}, {...button, parentElement:null}, null]) {
    ctx.document.activeElement = node;
    resize();
  }
  assert.deepEqual(revealed, ["Pro", "Kimi"]);
});
