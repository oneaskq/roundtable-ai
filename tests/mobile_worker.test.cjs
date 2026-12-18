const {test} = require("node:test");
const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = readFileSync(path.join(__dirname, "../static/mobile/sw.js"), "utf8");
const origin = "https://roundtable.invalid";

function worker(fetch) {
  const handlers = {};
  const self = {location: {origin}, addEventListener(type, handler) { handlers[type] = handler; }};
  vm.runInNewContext(source, {self, fetch, URL, Response});
  return (url, options = {}) => {
    let response;
    handlers.fetch({
      request: {url: new URL(url, origin).href, mode: "navigate", method: "GET", ...options},
      respondWith(promise) { response = promise; },
    });
    return response;
  };
}

test("the worker never handles API calls, uploads, downloads, assets or external pages", () => {
  const dispatch = worker(() => assert.fail("unexpected network call"));
  for (const url of ["/api/auth/me", "/api/drafts", "/download/android.apk", "/static/app.js",
                     "https://elsewhere.invalid/"]) {
    assert.equal(dispatch(url), undefined);
  }
  for (const url of ["/", "/app/"]) {
    assert.equal(dispatch(url, {method: "POST"}), undefined);
    assert.equal(dispatch(url, {mode: "cors"}), undefined);
  }
});

test("successful and error responses pass through unchanged", async () => {
  for (const status of [200, 403, 503]) {
    const network = new Response("network", {status});
    for (const url of ["/", "/app/"]) {
      assert.equal(await worker(async () => network)(url), network);
    }
  }
});

test("failed navigation returns a private, self-contained retry screen", async () => {
  const dispatch = worker(async () => { throw new TypeError("offline"); });
  for (const url of ["/", "/app/", "/download/", "/about/"]) {
    const page = await dispatch(url + "?private=123");
    assert.equal(page.status, 503);
    assert.equal(page.headers.get("Cache-Control"), "no-store");
    const html = await page.text();
    assert.ok(html.includes(`href="${url}"`));
    assert.doesNotMatch(html, /private|<script|<link|src=/);
    const css = html.match(/<style>([\s\S]+?)<\/style>/)[1];
    const digest = createHash("sha256").update(css).digest("base64");
    assert.ok(page.headers.get("Content-Security-Policy").includes(`'sha256-${digest}'`));
  }
});
