// Optional browser check. Run explicitly, outside the dependency-free Node suite.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const {chromium, firefox, webkit} = require("playwright-core");

const root = path.resolve(__dirname, "../..");
const origin = "https://roundtable.invalid";
const members = [
  {id: "a", provider: "deepseek", model: "deepseek-flash", ready: true},
  {id: "b", provider: "kimi", model: "kimi-k3.1-pro", ready: true},
  {id: "c", provider: "qwen", model: "qwen3.7-plus", ready: true},
];
const fixtures = new Map([
  ["/api/auth/me", {authenticated: true, user: {id: 1, display_name: "体验者"}}],
  ["/api/capabilities", {team: {
    configured: true, decision_ready: true, quick_ready: true, revision: "test",
    members, default_member_ids: members.map(m => m.id),
  }}],
  ["/api/projects", {projects: []}],
  ["/api/conversations", {conversations: []}],
]);

function renderHome() {
  const win = process.platform === "win32";
  const venv = path.join(root, ".venv314", win ? "Scripts/python.exe" : "bin/python");
  const python = process.env.ROUNDTABLE_TEST_PYTHON || (fs.existsSync(venv) ? venv : win ? "python" : "python3");
  const script = [
    "import os, sys, django",
    "sys.path.insert(0, os.getcwd())",
    "os.environ['DJANGO_SETTINGS_MODULE'] = 'config.test_settings'",
    "django.setup()",
    "from django.template.loader import render_to_string",
    "print(render_to_string('app.html', {'open_trial': True, 'csrf_token': 'test'}))",
  ].join("\n");
  return execFileSync(python, ["-I", "-B", "-X", "utf8", "-c", script],
    {cwd: root, encoding: "utf8", windowsHide: true});
}

async function isolatedPage(browser, errors, mobile, roster = members) {
  const page = await browser.newPage({
    serviceWorkers: "block", hasTouch: mobile,
    // Playwright supports touch in Firefox, but not its mobile viewport flag.
    isMobile: mobile && browser.browserType().name() !== "firefox",
    viewport: mobile ? {width: 390, height: 844} : {width: 1280, height: 800},
  });
  const body = renderHome();
  const drafts = [];
  const team = {...fixtures.get("/api/capabilities").team, members: roster,
    default_member_ids: roster.filter(m => m.ready).slice(0, 3).map(m => m.id)};
  page.setDefaultTimeout(5000);
  page.on("pageerror", e => errors.push(e.message));
  // No running server, browser profile or provider connection. Only the in-memory draft accepts writes.
  await page.route("**/*", route => {
    const req = route.request();
    const url = new URL(req.url());
    const key = url.pathname;
    if (url.origin === origin && key === "/api/drafts") {
      if (req.method() === "GET") return route.fulfill({json: {drafts}});
      if (req.method() === "POST") {
        const {content, conversation_id, project_id} = req.postDataJSON();
        const revision = new Date().toISOString();
        drafts[0] = {content, conversation_id, project_id, updated_at: revision};
        return route.fulfill({json: {saved: true, revision}});
      }
    }
    if (url.origin === origin && req.method() === "GET") {
      if (key === "/") return route.fulfill({body, contentType: "text/html; charset=utf-8"});
      if (key === "/api/capabilities") return route.fulfill({json: {team}});
      if (fixtures.has(key)) return route.fulfill({json: fixtures.get(key)});
      if (/^\/static\/[\w/-]+\.(css|js|svg|png)$/.test(key)) {
        const file = path.join(root, key);
        if (fs.existsSync(file)) return route.fulfill({path: file});
      }
    }
    errors.push(req.method() + " " + url.origin + key);
    return route.abort();
  });
  await page.goto(origin);
  await page.locator("#message-input:enabled").waitFor();
  await page.locator("#discussion-mode").waitFor();
  return page;
}

function checkMenu(menu) {
  const issues = [];
  const box = menu.getBoundingClientRect();
  const trigger = document.querySelector("#discussion-mode").getBoundingClientRect();
  if (box.left < -1 || box.top < -1 || box.right > innerWidth + 1 || box.bottom > innerHeight + 1)
    issues.push("outside viewport");
  if (box.top < trigger.bottom - 1 && box.bottom > trigger.top + 1) issues.push("covers trigger");
  if (menu.scrollWidth > menu.clientWidth + 1) issues.push("horizontal scroll");
  for (const row of menu.querySelectorAll('[role="menuitemradio"]')) {
    const check = row.querySelector(".picker-check").getBoundingClientRect();
    for (const node of row.querySelectorAll(".mode-copy > span")) {
      const text = document.createRange();
      text.selectNodeContents(node);
      if (text.getBoundingClientRect().right > check.left + 1) issues.push(node.textContent);
    }
  }
  return issues;
}

function launch() {
  const name = process.env.ROUNDTABLE_TEST_BROWSER || "chromium";
  const engines = {chromium, firefox, webkit};
  if (!Object.hasOwn(engines, name)) throw new Error("Unknown browser " + name);
  const executablePath = process.env["ROUNDTABLE_TEST_" + name.toUpperCase()];
  if (executablePath) return engines[name].launch({executablePath});
  if (name !== "chromium") return engines[name].launch();
  return chromium.launch({channel: process.platform === "win32" ? "msedge" : "chromium"});
}

test("actual layout keeps all four answer styles readable and the focused row visible", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, false);
  const trigger = page.locator("#discussion-mode"), menu = page.locator("#mode-menu");
  for (const [width, height] of [[1280, 800], [390, 844], [320, 570], [540, 240]]) {
    await page.setViewportSize({width, height});
    for (const rule of ["", "font-size:18px!important", "font-size:28px!important",
      "letter-spacing:.12em!important;word-spacing:.16em!important"]) {
      const sheet = await page.addStyleTag({content: "#mode-menu *{" + rule + "}"});
      await trigger.press("ArrowDown");
      await menu.waitFor();
      const labels = await menu.locator(".mode-name").allTextContents();
      assert.deepEqual(labels, ["Auto", "Instant", "Thinking", "Pro"]);
      assert.deepEqual(await menu.evaluate(checkMenu), [], [width, height, rule].join(" "));
      const steps = labels.concat("选择模型…").map(label => [label, "ArrowDown"]);
      steps.push(["Auto", "End"], ["选择模型…", "ArrowUp"], ["Pro", "Home"], ["Auto", "Escape"]);
      for (const [label, key] of steps) {
        const focused = menu.locator("button:focus");
        assert.ok((await focused.innerText()).includes(label));
        assert.ok(await focused.evaluate(el => {
          const box = el.getBoundingClientRect(), panel = el.parentElement.getBoundingClientRect();
          return box.top >= panel.top - 1 && box.bottom <= panel.bottom + 1;
        }), ["partially visible", label, width, height, rule].join(" "));
        await page.keyboard.press(key);
      }
      assert.equal(await trigger.evaluate(el => el === document.activeElement), true);
      await sheet.evaluate(el => el.remove());
    }
  }
  assert.deepEqual(errors, []);
});

test("keyboard position stays distinct from the selected model in both menus and contrast themes", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, false);
  const trigger = page.locator("#discussion-mode"), header = page.locator("#team-picker > summary");
  const choices = page.locator("#participant-options label");
  await page.setViewportSize({width: 540, height: 240});
  const focusRing = node => {
    const style = getComputedStyle(node);
    return style.outlineStyle !== "none" && parseFloat(style.outlineWidth) >= 2;
  };
  for (const forcedColors of ["none", "active"]) {
    await page.emulateMedia({forcedColors, colorScheme: forcedColors === "active" ? "dark" : "light"});
    for (const entry of [trigger, header]) {
      if (entry === trigger) {
        await trigger.press("ArrowUp");
        assert.ok(await page.locator("#mode-menu .mode-models").evaluate(focusRing));
        await page.keyboard.press("ArrowRight");
        await page.keyboard.press("ArrowDown");
      } else {
        await header.press("ArrowDown");
      }
      const first = choices.first(), second = choices.nth(1);
      if (await page.evaluate(() => matchMedia("(forced-colors: active)").matches)) {
        const logo = second.locator(".team-chat-logo");
        assert.equal(await logo.evaluate(img => getComputedStyle(img).backgroundColor), "rgb(255, 255, 255)");
      }
      assert.ok(await first.evaluate(focusRing));
      assert.equal(await second.evaluate(focusRing), false);
      await page.keyboard.press("ArrowDown");
      assert.equal(await first.evaluate(focusRing), false);
      assert.ok(await second.evaluate(focusRing));
      assert.equal(await choices.locator("input:checked").count(), 3);
      await page.keyboard.press("Space");
      assert.ok(await second.evaluate(focusRing));
      assert.equal(await second.locator(".picker-check").isVisible(), false);
      assert.equal(await first.locator(".picker-check").isVisible(), true);
      await page.keyboard.press("Space");
      assert.equal(await second.locator(".picker-check").isVisible(), true);
      await page.keyboard.press("End");
      assert.ok(await page.locator("#team-manage").evaluate(button => {
        const row = button.getBoundingClientRect();
        const popup = button.closest("#mode-menu") || button.closest(".team-popover");
        const bounds = popup.getBoundingClientRect();
        return button.matches(":focus-visible") && row.top >= bounds.top && row.bottom <= bounds.bottom;
      }));
      await page.keyboard.press("Escape");
      assert.ok(await entry.evaluate(el => document.activeElement === el));
    }
  }
  assert.deepEqual(errors, []);
});

test("touch and keyboard share one model list with the header, without sending the draft", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const trigger = page.locator("#discussion-mode"), menu = page.locator("#mode-menu");
  const draft = page.locator("#message-input"), options = page.locator("#participant-options");
  const text = "比较两个方案，先检查已知条件。";
  const saved = page.waitForResponse(r => r.url() === origin + "/api/drafts" && r.request().method() === "POST");
  await draft.fill(text);
  await trigger.tap();
  await menu.locator('[data-value="roundtable"]').tap();
  assert.equal(await trigger.innerText(), "Thinking");
  await trigger.tap();
  assert.match(await menu.locator('[aria-checked="true"]').innerText(), /Thinking/);
  await menu.locator(".mode-models").tap();
  await menu.locator("#participant-options").waitFor();
  const icons = options.locator("img.team-chat-logo");
  assert.equal(await icons.count(), 3);
  await icons.evaluateAll(imgs => Promise.all(imgs.map(img => img.decode())));
  await options.locator("label").first().tap();
  await page.keyboard.press("ArrowLeft");
  assert.equal(await menu.locator(".mode-models:focus").count(), 1);
  await page.keyboard.press("Escape");
  await page.locator("#team-picker summary").tap();
  assert.equal(await page.locator("#team-picker #participant-options").count(), 1);
  assert.equal(await options.locator("input:checked").count(), 2);
  assert.equal(await options.locator("input").first().isChecked(), false);
  await options.locator("label").nth(1).tap();
  await page.locator("#team-picker summary").tap();
  await trigger.tap();
  assert.deepEqual(await menu.locator("button:disabled .mode-name").allTextContents(), ["Thinking", "Pro"]);
  await menu.locator('[data-value="quick"]').tap();
  assert.equal(await trigger.innerText(), "Instant");
  assert.equal(await draft.inputValue(), text);
  assert.ok((await saved).ok());
  await page.reload();
  await page.locator("#message-input:enabled").waitFor();
  assert.equal(await draft.inputValue(), text);
  assert.equal(await trigger.innerText(), "Instant");
  assert.equal(await options.locator("input:checked").count(), 1);
  assert.equal(await page.locator("#team-names").textContent(), "千问");
  assert.deepEqual(errors, []);
});

test("a provider logo and its fallback never cover each other, including slow and failed loads", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  let release;
  const gate = new Promise(done => { release = done; });
  // Distinct URLs prevent previously loaded icons in the header from
  // satisfying the requests made by the confirmation menu.
  await page.route(/\/static\/icons\/.*\?delayed$/, async route => {
    await gate;
    const file = new URL(route.request().url()).pathname;
    if (file.endsWith("kimi.svg")) return route.abort();
    return route.fulfill({path: path.join(root, file)});
  });
  await page.locator("#team-progress").evaluate(node => {
    for (const key of ["iconDeepseek", "iconKimi", "iconQwen"]) {
      node.dataset[key] = node.dataset[key].split("?")[0] + "?delayed";
    }
  });
  const input = page.locator("#message-input");
  await input.fill("请帮我看看两种方案。");
  await input.press("Enter");
  await page.locator("#consent-audience").tap();
  const icons = page.locator("#mode-menu .team-chat-avatar");
  const snapshot = () => icons.evaluateAll(items => items.map(icon => {
    const visible = node => !!node && node.getBoundingClientRect().height > 0;
    return [icon.dataset.provider, visible(icon.querySelector("img")), visible(icon.firstElementChild)];
  }));
  try {
    assert.deepEqual(await snapshot(), [["deepseek", false, true], ["kimi", false, true], ["qwen", false, true]]);
  } finally {
    release();
  }
  await page.waitForFunction(() => document.querySelectorAll("#mode-menu img.team-chat-logo").length === 2 &&
    document.querySelectorAll("#mode-menu .team-chat-avatar-fallback[hidden]").length === 2);
  assert.deepEqual(await snapshot(), [["deepseek", true, false], ["kimi", false, true], ["qwen", true, false]]);
  assert.equal(await page.locator('#mode-menu [data-provider="kimi"]').innerText(), "K");
  assert.deepEqual(errors, []);
});

test("changing the mode or available height keeps the whole draft readable", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const input = page.locator("#message-input");
  const choose = async value => {
    await page.locator("#discussion-mode").tap();
    await page.locator('#mode-menu [data-value="' + value + '"]').tap();
  };
  // The draft fits beside Auto, but the wider Thinking button needs the row.
  const text = "读书会明天几点开始";
  await input.fill(text);
  assert.equal(await input.evaluate(n => n.form.classList.contains("is-multiline")), false);
  await page.locator("#discussion-mode").evaluate(button => {
    button.addEventListener("change", () => requestAnimationFrame(() => {
      const field = document.querySelector("#message-input");
      window.draftFitsFirstFrame = field.scrollHeight <= field.clientHeight + 1;
    }), {once: true});
  });
  await choose("roundtable");
  await page.locator("#composer.is-multiline").waitFor();
  await page.waitForFunction(() => window.draftFitsFirstFrame !== undefined);
  assert.equal(await page.evaluate(() => window.draftFitsFirstFrame), true);
  assert.equal(await input.inputValue(), text);
  assert.equal(await input.evaluate(n => n.scrollHeight <= n.clientHeight + 1), true);
  await choose("auto");
  await page.locator("#composer:not(.is-multiline)").waitFor();
  assert.equal(await input.inputValue(), text);

  // A keyboard can reduce height without changing width or firing input.
  const draft = "周六上午读书。\n周六下午讲座。\n周日早上分享。\n写一条通知。";
  await input.fill(draft);
  await page.setViewportSize({width: 390, height: 298});
  assert.equal(await input.evaluate(n => n.scrollHeight > n.clientHeight &&
    ["auto", "scroll"].includes(getComputedStyle(n).overflowY)), true);
  await page.setViewportSize({width: 390, height: 844});
  assert.equal(await input.inputValue(), draft);
  assert.equal(await input.evaluate(n => n.scrollHeight <= n.clientHeight + 1), true);
  await input.fill(draft.repeat(10));
  await input.evaluate(n => { n.setSelectionRange(42, 51); n.scrollTop = 120; });
  const position = () => input.evaluate(n => [n.selectionStart, n.selectionEnd, n.scrollTop]);
  const original = await position();
  await choose("deep");
  assert.deepEqual(await position(), original);
  assert.deepEqual(errors, []);
});

test("a restored group draft respects the visible Auto mode after another tab narrows the roster", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, false);
  const draft = page.locator("#message-input"), trigger = page.locator("#discussion-mode");
  const text = "@Kimi 帮我看看两份读书会方案都忽略了什么。";
  const saved = page.waitForResponse(r => r.url() === origin + "/api/drafts" && r.request().method() === "POST");
  await draft.fill(text);
  await trigger.click();
  await page.locator('#mode-menu [data-value="deep"]').click();
  assert.equal(await trigger.innerText(), "Pro");
  await saved;
  // Model selection is shared across tabs. Draft settings stay in this tab.
  await page.evaluate(() => localStorage.setItem("roundtable:participants:1", JSON.stringify(["a"])));
  await page.reload();
  await page.locator("#message-input:enabled").waitFor();
  assert.equal(await draft.inputValue(), text);
  assert.equal(await trigger.innerText(), "Auto");
  assert.equal(await page.locator("#team-names").innerText(), "DeepSeek");
  await draft.press("Enter");
  await page.locator('#mode-menu[role="dialog"] #participant-alert').waitFor();
  assert.equal(await page.locator("#team-picker[open]").count(), 0);
  assert.match(await page.locator("#participant-alert").innerText(), /Kimi 未选中/);
  assert.equal(await page.locator("#toast").isVisible(), false);
  assert.equal(await page.locator("#ai-consent").isVisible(), false);
  const firstRow = page.locator("#participant-options label").first();
  assert.equal(await firstRow.locator("strong").innerText(), "Kimi");
  await firstRow.click();
  assert.equal(await firstRow.locator("strong").textContent(), "DeepSeek");
  assert.equal(await page.locator("#participant-alert").isVisible(), false);
  assert.equal(await page.locator("#mode-menu").isVisible(), false);
  assert.equal(await page.locator("#message-input:focus").count(), 1);
  assert.equal(await page.locator("#ai-consent").isVisible(), false);
  assert.equal(await trigger.innerText(), "Auto");
  await page.keyboard.press("Enter");
  await page.locator("#ai-consent").waitFor();
  assert.equal(await page.locator("#consent-audience").innerText(), "Instant · Kimi");
  assert.equal(await draft.inputValue(), text);
  assert.deepEqual(errors, []);
});

test("mobile selection feedback stays inside both menus and clears on close", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const draft = page.locator("#message-input"), toast = page.locator("#toast");
  const header = page.locator("#team-picker summary"), notice = page.locator("#participant-alert");
  const count = page.locator("#participant-count-note"), options = page.locator("#participant-options label");
  const first = options.first();
  await page.setViewportSize({width: 320, height: 568});
  await header.tap();
  await first.tap();
  await options.nth(1).tap();
  await header.tap();
  for (const [address, hint] of [["DeepSeek", /DeepSeek 未选中/], ["AI Gateway", /AI Gateway 暂不可用/]]) {
    const text = "@" + address + " 请帮我看一下。";
    await draft.fill(text);
    await draft.press("Enter");
    await notice.waitFor();
    assert.match(await notice.innerText(), hint);
    const tip = await notice.boundingBox(), row = await first.boundingBox();
    assert.ok(tip.y >= 0 && tip.y + tip.height <= row.y && row.y + row.height < 568);
    assert.equal(await toast.isVisible(), false);
    assert.equal(await page.locator("#ai-consent").isVisible(), false);
    await page.locator("#mode-menu .picker-back").tap();
    assert.equal(await page.locator("#message-input:focus").count(), 1);
    await header.tap();
    assert.equal(await notice.isVisible(), false);
    assert.equal(await draft.inputValue(), text);
    await header.tap();
  }
  for (const nested of [false, true]) {
    if (nested) {
      await page.locator("#discussion-mode").tap();
      await page.locator("#mode-menu .mode-models").tap();
    } else await header.tap();
    await options.last().tap();
    assert.equal(await options.last().locator("input").isChecked(), true);
    assert.match(await count.innerText(), /请至少保留一个模型/);
    assert.equal(await toast.isVisible(), false);
    if (nested) await page.locator("#mode-menu .picker-back").tap();
    await page.keyboard.press("Escape");
    await header.tap();
    assert.match(await count.innerText(), /Instant/);
    await header.tap();
  }
  assert.deepEqual(errors, []);
});

test("a selection limit keeps the attempted model and the reason together in a short menu", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const extra = members.map(m => ({...m, id: m.id + "2", model: m.model + "-v2"}));
  const page = await isolatedPage(browser, errors, true, [...members, ...extra]);
  const header = page.locator("#team-picker > summary"), trigger = page.locator("#discussion-mode");
  const rows = page.locator("#participant-options label"), checked = rows.locator("input:checked");
  const hint = page.locator("#participant-count-note"), draft = page.locator("#message-input");
  const text = "我们应该先验证哪一项？";
  await draft.fill(text);
  const key = name => page.keyboard.press(name);
  const verify = async (row, expected, reason) => {
    assert.equal(await checked.count(), expected);
    assert.match(await hint.innerText(), reason);
    assert.ok(await row.evaluate(label => {
      const menu = label.closest("#mode-menu") || label.closest(".team-popover");
      const bounds = menu.getBoundingClientRect();
      return [label, document.getElementById("participant-count-note")].every(node => {
        const r = node.getBoundingClientRect();
        return r.top >= bounds.top && r.bottom <= bounds.bottom && r.height > 1;
      });
    }), "the picker must show both the row and the reason");
    assert.equal(await draft.inputValue(), text);
    assert.equal(await page.locator("#ai-consent").isVisible(), false);
  };
  await page.setViewportSize({width: 850, height: 375});
  await trigger.press("ArrowUp");
  await key("ArrowRight");
  for (let i = 0; i < 4; i++) await key("ArrowDown");
  await key("Space");
  await verify(rows.nth(3), 3, /最多选 3 个模型/);
  assert.equal(await rows.nth(3).locator("input:focus").count(), 1);
  assert.equal(await rows.nth(3).locator("input").isChecked(), false);
  for (const index of [2, 1]) {
    await key("ArrowUp");
    assert.equal(await rows.nth(index).locator("input:focus").count(), 1);
    await key("Space");
    assert.doesNotMatch(await hint.innerText(), /请先取消一个/);
  }
  await key("ArrowUp");
  await key("Space");
  await verify(rows.first(), 1, /请至少保留一个模型/);
  assert.equal(await rows.first().locator("input:focus").count(), 1);
  await key("Escape");
  await page.setViewportSize({width: 540, height: 240});
  await header.tap();
  assert.match(await hint.innerText(), /Instant/);
  await rows.first().tap();
  await verify(rows.first(), 1, /请至少保留一个模型/);
  await rows.nth(1).tap();
  assert.equal(await checked.count(), 2);
  assert.match(await hint.innerText(), /已选 2 个模型/);
  await key("Escape");
  await page.addStyleTag({content: ".team-popover *, #mode-menu * {font-size:28px!important}"});
  await trigger.press("ArrowUp");
  await key("ArrowRight");
  await key("ArrowDown");
  await key("ArrowDown");
  await key("Space");
  await key("ArrowUp");
  await key("Space");
  await verify(rows.first(), 1, /至少选 1 个模型/);
  await key("ArrowDown");
  await key("Space");
  assert.equal(await checked.count(), 2);
  assert.ok(await rows.nth(1).evaluate(label => {
    const box = label.closest("#mode-menu").getBoundingClientRect(), row = label.getBoundingClientRect();
    return label.contains(document.activeElement) && row.top >= box.top && row.bottom <= box.bottom;
  }), "dismissing the hint must not scroll the corrected choice out of view");
  assert.equal(await draft.inputValue(), text);
  assert.match(await hint.innerText(), /已选 2 个模型/);
  await key("Escape");
  assert.deepEqual(errors, []);
});

test("a missing addressee can be fixed beside a wrapped draft without replacing it or consenting", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const draft = page.locator("#message-input"), menu = page.locator("#mode-menu");
  const prompt = menu.locator("#participant-alert"), options = page.locator("#participant-options label");
  const text = "@Kimi 请核对这份通知。\n活动在周日，\n请在周四前报名。";
  await page.locator("#team-picker summary").tap();
  await options.nth(1).tap();
  await options.last().tap();
  await page.locator("#team-picker summary").tap();
  await draft.fill(text);
  for (const [width, height] of [[1280, 800], [768, 490], [390, 844], [320, 568], [390, 355], [540, 240]]) {
    await page.setViewportSize({width, height});
    await draft.press("Enter");
    await prompt.waitFor();
    assert.equal(await menu.locator(".picker-back").innerText(), "返回编辑");
    const field = await draft.boundingBox(), popup = await menu.boundingBox();
    assert.ok(popup.y + popup.height <= field.y || popup.y >= field.y + field.height, width + "×" + height);
    const first = options.first();
    assert.equal(await first.locator("strong").innerText(), "Kimi");
    assert.equal(await first.locator("input:focus").count(), 1);
    const row = await first.boundingBox();
    assert.ok(row.y >= popup.y && row.y + row.height <= popup.y + popup.height);
    await page.keyboard.press("Enter");
    assert.equal(await first.locator("input").isChecked(), false);
    assert.equal(await page.locator("#ai-consent").isVisible(), false);
    await page.keyboard.press("Escape");
    assert.equal(await menu.isVisible(), false);
    assert.equal(await first.locator("strong").textContent(), "DeepSeek");
    assert.equal(await page.locator("#message-input:focus").count(), 1);
    assert.equal(await draft.inputValue(), text);
  }
  await draft.press("Enter");
  await options.last().tap();
  assert.match(await prompt.innerText(), /Kimi 未选中/);
  await page.keyboard.press("Home");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Space");
  assert.equal(await menu.isVisible(), false);
  assert.deepEqual(await page.evaluate(() => JSON.parse(localStorage.getItem("roundtable:participants:1"))), ["a", "b", "c"]);
  assert.equal(await draft.inputValue(), text);
  assert.equal(await page.locator("#ai-consent").isVisible(), false);
  await page.keyboard.press("Enter");
  assert.equal(await page.locator("#consent-audience").innerText(), "Instant · Kimi");
  await page.locator("#ai-consent-cancel").tap();
  await draft.fill("请把下面这句话改得简短一些。");
  await page.locator("#discussion-mode").tap();
  await menu.locator('[data-value="quick"]').tap();
  await draft.press("Enter");
  assert.equal(await page.locator("#consent-audience").innerText(), "Instant · DeepSeek");
  assert.deepEqual(errors, []);
});

test("a provider with multiple models requires a specific choice and preserves the draft", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true,
    [members[0], {...members[1], model:"kimi-2026-example-extended-a"},
      {...members[1], id:"c", model:"kimi-2026-example-extended-b"}]);
  assert.equal(await page.locator("#team-names").innerText(), "DeepSeek + Kimi ×2");
  assert.match(await page.locator("#team-picker summary").getAttribute("aria-label"), /extended-a.*extended-b/);
  const draft = page.locator("#message-input"), menu = page.locator("#mode-menu");
  const audience = page.locator("#consent-audience"), confirm = page.locator("#ai-consent-confirm");
  const note = page.locator("#consent-recipients");
  const text = "@Kimi 先核对书单。";
  await draft.fill(text);
  for (const style of ["auto", "quick"]) {
    await page.setViewportSize(style === "auto" ? {width: 320, height: 280} : {width: 390, height: 844});
    await page.locator("#discussion-mode").tap();
    await menu.locator('[data-value="' + style + '"]').tap();
    await draft.press("Enter");
    await note.waitFor();
    assert.match(await note.innerText(), /Kimi 型号/);
    assert.equal(await confirm.isDisabled(), true);
    assert.equal(await audience.innerText(), "选择型号");
    await audience.tap();
    assert.equal(await menu.locator('[aria-checked="true"]').count(), 0);
    assert.deepEqual(await menu.locator(".mode-name").allInnerTexts(), [
      "Instant · kimi-2026-example-extended-a", "Instant · kimi-2026-example-extended-b",
      "Instant · DeepSeek", "Thinking", "Pro",
    ]);
    await menu.locator('[data-value="c"]').tap();
    assert.equal(await confirm.isEnabled(), true);
    assert.equal(await audience.innerText(), "Instant · kimi-2026-example-extended-b");
    const visibleID = await audience.locator(".mode-current").evaluate(label => {
      const bounds = label.closest(".consent-details").getBoundingClientRect();
      const rect = label.getBoundingClientRect();
      return rect.top >= bounds.top && rect.bottom <= bounds.bottom && label.scrollWidth <= label.clientWidth + 1;
    });
    assert.equal(visibleID, true);
    assert.match(await page.locator("#ai-consent-text").innerText(), /1 次.*\nKimi · kimi-2026-example-extended-b/);
    await audience.tap();
    await menu.locator('[data-value="team"]').tap();
    assert.equal(await note.innerText(), "DeepSeek + Kimi ×2");
    assert.equal(await confirm.innerText(), "发给 3 个模型");
    await page.locator("#ai-consent-cancel").tap();
    assert.equal(await draft.inputValue(), text);
  }
  assert.deepEqual(errors, []);
});

test("the confirmation card shows who receives a named draft on short screens, including at large type", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const draft = page.locator("#message-input"), menu = page.locator("#mode-menu");
  const audience = page.locator("#consent-audience"), note = page.locator("#consent-recipients");
  const confirm = page.locator("#ai-consent-confirm");
  const text = "@Kimi 先帮我看看读书会安排。\n活动在周日。\n每组挑三本书。";
  await page.locator("#team-picker summary").tap();
  await page.locator("#participant-options label").nth(1).tap();
  await page.locator("#team-picker summary").tap();
  await page.locator("#discussion-mode").tap();
  await menu.locator('[data-value="deep"]').tap();
  await draft.fill(text);
  for (const [width, height, px] of [[390, 355, 0], [540, 240, 0], [320, 355, 18], [390, 355, 24]]) {
    await page.setViewportSize({width, height});
    const sheet = px && await page.addStyleTag({content: "#ai-consent,#ai-consent *{font-size:" + px + "px!important}"});
    await draft.press("Enter");
    await note.waitFor();
    assert.match(await note.innerText(), /Kimi 未参与.*DeepSeek、千问/);
    assert.equal(await confirm.innerText(), "发给 2 个模型");
    for (const value of ["deep", "a"]) {
      if (value === "a") {
        await audience.tap();
        await menu.locator('[data-value="a"]').tap();
        assert.equal(await confirm.innerText(), "发给 DeepSeek");
        assert.equal(await note.innerText(), "Kimi 未参与。本轮发给 DeepSeek。");
      }
      const allVisible = await page.locator("#ai-consent").evaluate(card => {
        const pane = card.querySelector(".consent-details").getBoundingClientRect();
        const notice = card.querySelector("#consent-recipients").getBoundingClientRect();
        if (notice.top < pane.top - 1 || notice.bottom > pane.bottom + 1) return false;
        return [...card.querySelectorAll("button")].every(node => {
          const r = node.getBoundingClientRect();
          return node.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
        });
      });
      assert.equal(allVisible, true, [value, width, height, px].join(" "));
    }
    await page.locator("#ai-consent-cancel").tap();
    assert.equal(await draft.inputValue(), text);
    assert.equal(await page.locator("#message-input:focus").count(), 1);
    if (sheet) await sheet.evaluate(el => el.remove());
  }
  assert.deepEqual(errors, []);
});

function checkProviders(panel) {
  const issues = [];
  const rects = node => {
    const text = document.createRange();
    text.selectNodeContents(node);
    return Array.from(text.getClientRects());
  };
  if (panel.scrollWidth > panel.clientWidth + 1) issues.push("horizontal scroll");
  for (const row of panel.querySelectorAll(".participant-option")) {
    const name = row.querySelector("strong"), model = row.querySelector(".participant-model");
    const lines = [...rects(name), ...rects(model)];
    const end = row.querySelector(".picker-check").getBoundingClientRect().left;
    for (const [i, line] of lines.entries()) {
      // Range rectangles include font metrics above/below the ink.
      if (i && lines[i - 1].bottom > line.top + 2) issues.push("overlap at " + name.textContent);
      if (line.right > end + 1) issues.push("check covers " + name.textContent);
    }
  }
  return issues;
}

test("a named answer copies and reviews the visible draft, keeping pending receipts readable", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const draft = "读书会定在周二下午三点，地点为青禾书屋二楼。";
  const full = "已修改地点。\n\n【拟稿】\n" + draft;
  const size = await page.evaluate(({draft, full}) => {
    Object.defineProperty(navigator, "clipboard", {configurable: true,
      value: {writeText: async text => {window.testCopy = text;}}});
    const model = "kimi-" + "x".repeat(80);
    const at = new Date().toISOString();
    const note = {kind:"user", id:"note", content:"@Kimi 改到周二。", target_provider:"kimi",
      status:"pending", created_at:at};
    const run = {id:"notice", status:"completed", decision:{direct_provider:"kimi",
      selected_members:[{provider:"kimi", model}]}, discussion:[note]};
    const answer = {kind:"assistant", id:"latest", role:"quick_p1", content:"已修改地点。",
      provider:"kimi", model, sendable_text:draft, full_text:full, created_at:at};
    const old = {...answer, id:"old", content:"请复制以下内容。", sendable_text:undefined,
      full_text:"【依据补充前的信息】\n请复制以下内容。", later_user_notes:["note"], draft_withheld:true};
    const sample = document.createElement("section");
    sample.id = "sample";
    Object.assign(sample.style, {position:"fixed", top:"4px", left:"4px", width:"280px",
      maxHeight:"98dvh", overflow:"auto", background:"white", zIndex:100});
    sample.append(teamChatMessage(note, run), teamChatMessage(old, run), teamChatMessage(answer, run));
    document.body.append(sample);
    const receipt = sample.querySelector(".team-chat-status");
    return {width:receipt.scrollWidth, available:receipt.clientWidth, label:receipt.textContent};
  }, {draft, full});
  assert.match(size.label, /保留给 Kimi · kimi-/);
  assert.ok(size.available > 0 && size.width <= size.available + 1);
  const turns = page.locator("#sample .team-chat-message:not(.is-user)");
  const old = turns.first(), latest = turns.last();
  assert.equal(await old.locator(".sendable-draft").count(), 0);
  assert.match(await old.innerText(), /旧稿未包含新补充/);
  assert.doesNotMatch(await old.innerText(), /请复制以下内容/);
  await latest.locator(".sendable-copy").click();
  assert.equal(await page.evaluate(() => window.testCopy), draft);
  await latest.locator('[aria-label="复制完整回复"]').click();
  assert.equal(await page.evaluate(() => window.testCopy), full);
  await latest.locator('[aria-controls="review-dialog"]').click();
  await page.locator("#review-dialog").waitFor();
  assert.equal(await page.locator("#review-original").inputValue(), full);
  await page.locator("#review-cancel").click();
  assert.deepEqual(errors, []);
});

test("a short model list shows the first model ID below the back button", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  await page.setViewportSize({width: 320, height: 280});
  await page.locator("#message-input").fill("要如何在两份报价中做选择？".repeat(14));
  await page.locator("#discussion-mode").tap();
  await page.locator(".mode-models").tap();
  const menu = page.locator("#mode-menu");
  const first = menu.locator(".participant-model").first();
  const bounds = await menu.boundingBox(), model = await first.boundingBox();
  assert.ok(model.y + model.height <= bounds.y + bounds.height, JSON.stringify({bounds, model}));
  assert.equal(await menu.getByRole("group", {name: "模型"}).count(), 1);
  await page.setViewportSize({width: 390, height: 844});
  await page.waitForFunction(() => getComputedStyle(document.querySelector("#mode-menu legend")).position !== "absolute");
  assert.deepEqual(errors, []);
});

test("both model lists keep enlarged names and wrapped model IDs separate", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const header = page.locator("#team-picker summary");
  for (const width of [390, 320]) {
    await page.setViewportSize({width, height: 800});
    for (const size of [18, 28]) {
      const sheet = await page.addStyleTag({content: ".team-popover *{font-size:" + size + "px!important}"});
      await page.locator("#discussion-mode").tap();
      await page.locator(".mode-models").tap();
      const choices = page.locator("#mode-menu .participant-option");
      assert.equal(await choices.count(), members.length);
      assert.deepEqual(await page.locator("#mode-menu").evaluate(checkProviders), []);
      await page.keyboard.press("Escape");
      await header.tap();
      const popup = page.locator("#team-picker .team-popover");
      await popup.waitFor();
      assert.equal(await popup.locator(".participant-option").count(), members.length);
      assert.deepEqual(await popup.evaluate(checkProviders), []);
      await header.tap();
      await sheet.evaluate(el => el.remove());
    }
  }
  assert.deepEqual(errors, []);
});
