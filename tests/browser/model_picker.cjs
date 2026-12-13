// Optional browser check. Run explicitly, outside the dependency-free Node suite.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright-core");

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

async function isolatedPage(browser, errors, mobile) {
  const page = await browser.newPage({
    serviceWorkers: "block", hasTouch: mobile, isMobile: mobile,
    viewport: mobile ? {width: 390, height: 844} : {width: 1280, height: 800},
  });
  const body = renderHome();
  const drafts = [];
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

const launch = () => chromium.launch(process.env.ROUNDTABLE_TEST_CHROMIUM
  ? {executablePath: process.env.ROUNDTABLE_TEST_CHROMIUM}
  : {channel: process.platform === "win32" ? "msedge" : "chromium"});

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
      for (const label of labels.concat("选择模型…")) {
        const focused = menu.locator("button:focus");
        assert.ok((await focused.innerText()).includes(label));
        assert.ok(await focused.evaluate(el => {
          const box = el.getBoundingClientRect(), panel = el.parentElement.getBoundingClientRect();
          return box.top >= panel.top - 1 && box.bottom <= panel.bottom + 1;
        }), "partially visible " + label);
        await page.keyboard.press("ArrowDown");
      }
      await page.keyboard.press("Escape");
      assert.equal(await trigger.evaluate(el => el === document.activeElement), true);
      await sheet.evaluate(el => el.remove());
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
  await page.locator("#team-picker[open]").waitFor();
  assert.match(await page.locator("#participant-alert").innerText(), /Kimi 未选中/);
  assert.equal(await page.locator("#toast").isVisible(), false);
  assert.equal(await page.locator("#ai-consent").isVisible(), false);
  await page.locator("#participant-options label").nth(1).click();
  assert.equal(await page.locator("#participant-alert").isVisible(), false);
  await page.locator("#team-picker summary").click();
  assert.equal(await trigger.innerText(), "Auto");
  await draft.press("Enter");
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
    await header.tap();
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
