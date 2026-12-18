(() => {
  "use strict";
  const get = id => document.getElementById(id);
  const installed = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  if (installed) {
    // Older home screen implementations can launch the bookmarked URL.
    location.replace(document.querySelector(".open").href);
    return;
  }
  const ua = navigator.userAgent;
  const ios = /iPhone|iPad|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const android = /Android/i.test(ua);
  const embedded = /MicroMessenger|\bQQ\/|Weibo|; wv\)/i.test(ua);
  get("embedded").hidden = !embedded;
  if (ios || android) document.body.classList.add("on-phone");
  if (ios) document.querySelector('input[value="ios"]').checked = true;

  const status = get("status");
  const install = get("install");
  let prompt;
  function done() {
    get("instructions").hidden = true;
    status.textContent = "安装已确认。完成后，在主屏幕或应用列表中打开圆桌。";
  }
  if (android && !embedded) {
    window.addEventListener("beforeinstallprompt", event => {
      event.preventDefault();
      prompt = event;
      install.hidden = false;
    });
    window.addEventListener("appinstalled", done);
  }
  install.addEventListener("click", async () => {
    if (!prompt) return;
    const current = prompt;
    prompt = null;
    install.hidden = true;
    try {
      await current.prompt();
      if ((await current.userChoice).outcome === "accepted") done();
    } catch {
      status.textContent = "请从浏览器菜单手动安装。";
    }
  });

  const copy = get("copy");
  copy.hidden = false;
  copy.addEventListener("click", async () => {
    const address = get("address");
    try {
      await navigator.clipboard.writeText(address.href);
      status.textContent = "安装链接已复制。";
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(address);
      status.textContent = "请长按链接或使用系统菜单复制。";
    }
  });
})();
