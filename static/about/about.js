(() => {
  "use strict";

  const header = document.querySelector(".masthead");
  const menu = document.getElementById("nav-button");
  const links = [...document.querySelectorAll("#navigation a")];
  const sections = links.map(link => document.querySelector(link.hash));
  const small = window.matchMedia("(max-width: 760px)");
  menu.hidden = false;

  function toggleMenu(open) {
    menu.setAttribute("aria-expanded", String(open));
    menu.querySelector("path").setAttribute("d", open ? "M5 5l14 14M5 19 19 5" : "M2 8h20M2 16h20");
    if (open) links[0].focus({preventScroll: true});
  }

  menu.addEventListener("click", () => toggleMenu(menu.getAttribute("aria-expanded") !== "true"));
  header.addEventListener("click", event => {
    if (event.target.closest("a")) toggleMenu(false);
  });
  document.addEventListener("click", event => {
    if (!header.contains(event.target)) toggleMenu(false);
  });
  header.addEventListener("keydown", event => {
    if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
      toggleMenu(false);
      menu.focus();
    }
  });
  header.addEventListener("focusout", event => {
    if (event.relatedTarget && !header.contains(event.relatedTarget)) toggleMenu(false);
  });
  small.addEventListener("change", () => toggleMenu(false));

  function markCurrentSection() {
    const threshold = header.offsetHeight + 40;
    let current = 0;
    sections.forEach((section, i) => {
      if (section.getBoundingClientRect().top <= threshold) current = i;
    });
    if (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1) {
      current = sections.length - 1;
    }
    if (links[current].hasAttribute("aria-current")) return;
    links.forEach(link => link.removeAttribute("aria-current"));
    links[current].setAttribute("aria-current", "location");
  }

  window.addEventListener("scroll", markCurrentSection, {passive: true});
  window.addEventListener("resize", markCurrentSection);
  markCurrentSection();

  const copy = document.getElementById("copy");
  const status = document.getElementById("copy-status");
  const email = document.getElementById("email");
  let timer;
  copy.hidden = false;
  copy.addEventListener("click", async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(email.textContent.trim());
      status.textContent = "邮箱地址已复制";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(email.firstChild);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = "已选中邮箱地址，请手动复制";
    }
    timer = setTimeout(() => { status.textContent = ""; }, 3200);
  });
})();
