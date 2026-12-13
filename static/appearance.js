// Applied before the first paint, including the sign-in screen.
(() => {
  const key = "roundtable:appearance";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let choice = "system";

  function apply(value) {
    choice = ["light", "dark"].includes(value) ? value : "system";
    const dark = choice === "dark" || (choice === "system" && system.matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.querySelector('meta[name="theme-color"]').content = dark ? "#212121" : "#ffffff";
    const selector = document.getElementById("appearance");
    if (selector) selector.value = choice;
  }

  try { choice = localStorage.getItem(key); } catch {}
  apply(choice);
  system.addEventListener("change", () => apply(choice));
  window.addEventListener("storage", (event) => {
    if (event.key === key || event.key === null) apply(event.newValue);
  });
  document.addEventListener("DOMContentLoaded", () => {
    const selector = document.getElementById("appearance");
    selector.value = choice;
    selector.addEventListener("change", () => {
      apply(selector.value);
      try { localStorage.setItem(key, choice); } catch {}
    });
  });
})();
