const {execFileSync} = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const {chromium, firefox, webkit} = require("playwright-core");

const root = path.resolve(__dirname, "../..");
const origin = "https://roundtable.invalid";
const appPath = "/app/";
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

let cachedHome;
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

async function isolatedPage(browser, errors, mobile, roster = members, options = {}) {
  const page = await browser.newPage({
    serviceWorkers: "block", hasTouch: mobile,
    // Playwright supports touch in Firefox, but not its mobile viewport flag.
    isMobile: mobile && browser.browserType().name() !== "firefox",
    viewport: mobile ? {width: 390, height: 844} : {width: 1280, height: 800},
  });
  const body = (cachedHome ??= renderHome());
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
      if (key === appPath) return route.fulfill({body, contentType: "text/html; charset=utf-8"});
      if (options.guest && key === "/api/auth/me") {
        return route.fulfill({json:{authenticated:false, registration_mode:"open"}});
      }
      if (options.responses?.has(key)) return route.fulfill({json:options.responses.get(key)});
      if (key === "/api/capabilities") return route.fulfill({json: {team, ...options.capabilities}});
      if (fixtures.has(key)) return route.fulfill({json: fixtures.get(key)});
      if (/^\/static\/[\w/-]+\.(css|js|svg|png)$/.test(key) || /^\/static\/examples\/library\.(pptx|xlsx)$/.test(key)) {
        const file = path.join(root, key);
        if (fs.existsSync(file)) return route.fulfill({path: file});
      }
    }
    errors.push(req.method() + " " + url.origin + key);
    return route.abort();
  });
  if (options.clock) await page.clock.install({time:options.clock});
  await page.goto(origin + appPath);
  if (options.guest) {
    await page.locator("#auth-screen").waitFor();
  } else {
    await page.locator("#message-input:enabled").waitFor();
    if (roster.some(m => m.ready)) await page.locator("#discussion-mode").waitFor();
    else await page.locator("#home-team-settings").waitFor();
  }
  return page;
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

module.exports = {root, origin, appPath, members, isolatedPage, launch};
