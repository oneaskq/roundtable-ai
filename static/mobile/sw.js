// A failed launch gets a self-contained retry screen. No pages, credentials,
// conversations or attachments are ever written to Cache Storage.
const pages = new Set(["/", "/app/", "/about/", "/download/"]);

self.addEventListener("activate", event => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", event => {
  const {request} = event;
  if (request.method !== "GET" || request.mode !== "navigate") return;
  const {origin, pathname} = new URL(request.url);
  if (origin !== self.location.origin || !pages.has(pathname)) return;
  event.respondWith(fetch(request).catch(() => retryPage(pathname)));
});

function retryPage(pathname) {
  return new Response(`<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>暂时无法连接圆桌</title>
<style>
  :root { color-scheme: light dark; font: 16px/1.6 system-ui, sans-serif; }
  body { display: grid; min-height: 100vh; min-height: 100dvh; margin: 0; place-items: center; }
  main { padding: 24px; text-align: center; }
  main::before { content: ""; display: inline-block; width: 44px; height: 44px; border: 6px solid; border-radius: 50%; }
  h1 { font-size: 1.4rem; margin: 18px 0 8px; }
  p { margin: 0 0 28px; opacity: .8; }
  a { display: inline-block; padding: 10px 24px; border-radius: 30px; color: Canvas; background: CanvasText; text-decoration: none; }
</style>
<main>
  <h1>暂时无法连接圆桌</h1>
  <p>圆桌需要联网使用。请检查网络后重试。</p>
  <a href="${pathname}">重新连接</a>
</main>
</html>`, {
    status: 503,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "Content-Security-Policy": "default-src 'none'; style-src 'sha256-fJ9pkNeTkB3feYz1Rikx8jRUDkecipnAunGwqs4LAhU='; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    }
  });
}
