// Applied before the first paint, including the sign-in screen.
(() => {
  const key = "roundtable:appearance";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const selectors = () => ["appearance", "guest-appearance"].map(id => document.getElementById(id)).filter(Boolean);
  let choice = "system";

  function apply(value) {
    choice = ["light", "dark"].includes(value) ? value : "system";
    const dark = choice === "dark" || (choice === "system" && system.matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.querySelector('meta[name="theme-color"]').content = dark ? "#212121" : "#ffffff";
    for (const selector of selectors()) selector.value = choice;
  }

  try { choice = localStorage.getItem(key); } catch {}
  apply(choice);
  system.addEventListener("change", () => apply(choice));
  window.addEventListener("storage", (event) => {
    if (event.key === key || event.key === null) apply(event.newValue);
  });
  document.addEventListener("DOMContentLoaded", () => {
    for (const selector of selectors()) {
      selector.value = choice;
      selector.addEventListener("change", () => {
        apply(selector.value);
        try { localStorage.setItem(key, choice); } catch {}
      });
    }
  });
})();
