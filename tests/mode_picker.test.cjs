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
  assert.deepEqual(Array.from(picker.audience(people, 14, true, x => x), item => item.value), ["one"]);
  assert.deepEqual(Array.from(picker.modes(1), item => !!item.disabled), [false, false, true, true]);
  people.push({provider:"kimi", model:"K4", id:"two"});
  const list = picker.audience(people, 9, true, x => x);
  assert.deepEqual(Array.from(list, item => item.value), ["auto", "one", "two", "team", "deep"]);
  assert.match(list[1].label, /K3/);
  assert.match(list[2].label, /K4/);
  assert.match(list.at(-1).detail, /9 次/);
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
