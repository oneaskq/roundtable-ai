// A local walkthrough. Opening, comparing and closing it never touches a draft.
(() => {
  "use strict";
  const dialog = document.querySelector("#discussion-example");
  const use = dialog.querySelector("#example-use");
  const input = document.querySelector("#message-input");
  const choices = dialog.querySelectorAll(".example-switch button");
  const title = dialog.querySelector("#example-title"), defaultTitle = title.textContent;
  const internship = dialog.querySelector("#example-internship"), study = dialog.querySelector("#example-study");
  const rest = study.querySelector("#example-break"), visual = study.querySelector("#example-visual");
  const selected = () => internship.querySelector("input:checked").value;
  const clock = time => [Math.floor(time/60), time%60].map(n => String(n).padStart(2,"0")).join(":");
  function showStudy() {
    const minutes = Number(rest.value);
    const tasks = [["背单词",30],["复习语法",60],["背单词",30],["复习马原",30],["背单词",30],["背口语",30]];
    const rows = [];
    let start = 14 * 60;
    function append(label, length, pause) {
      rows.push({label,start,end:start + length,rest:pause});
      start += length;
    }
    for (const [label, length] of tasks) {
      if (rows.length) append("休息", minutes, true);
      append(label, length, false);
    }
    const excerpt = rows.map(row => clock(row.start) + "–" + clock(row.end) + " " + row.label).join("\n");
    const plain = text => {
      const node = document.createElement("p");
      node.className = "example-plain";
      node.textContent = text;
      return node;
    };
    const view = visual.querySelector(".answer-chart")?.dataset.view;
    visual.replaceChildren(window.RoundtableCharts?.render(excerpt,{kind:"timeline",excerpt,rows},plain) || plain(excerpt));
    if (view) visual.querySelectorAll(".chart-switch button").forEach(b => {
      if (b.dataset.view === view) b.click();
    });
    const count = tasks.length - 1;
    study.querySelector("#example-finish").textContent = "休息 " + count + " 次，共 " + (count * minutes) +
      " 分钟，" + clock(start) + " 完成。";
  }
  function choose(studying) {
    study.hidden = !studying;
    internship.hidden = studying;
    title.textContent = studying ? "下午两点开始，几点能学完？" : defaultTitle;
    for (const button of choices) {
      button.setAttribute("aria-pressed",String(button.getAttribute("aria-controls") === (studying ? study.id : internship.id)));
    }
    if (studying) showStudy();
    else visual.replaceChildren();
  }
  for (const button of choices) {
    button.addEventListener("click", () => choose(button.getAttribute("aria-controls") === study.id));
  }
  rest.addEventListener("change",showStudy);
  const notes = {
    original: "",
    classes: "每周有两天必须返校，最多只能到岗三天。",
    schedule: "每周有两天必须返校，最多只能到岗三天。A 每周要到岗四天，B 接受三天。",
  };
  function showResult() {
    for (const section of dialog.querySelectorAll("[data-case]")) {
      section.hidden = section.dataset.case !== selected();
    }
  }
  function canUse() {
    return !document.querySelector("#app-shell").hidden && !document.querySelector("#roundtable-view").hidden &&
      !document.querySelector("#chat-empty").hidden && !document.querySelector("#starter-prompts").hidden &&
      !input.disabled && !input.value;
  }
  for (const button of document.querySelectorAll(".example-trigger")) {
    button.addEventListener("click", () => {
      dialog.querySelector('[value="original"]').checked = true;
      rest.value = "10";
      choose(button.dataset.example === "study");
      showResult();
      use.hidden = !canUse();
      // The browser restores the previously focused node when closing.
      // WebKit does not automatically focus a tapped button.
      button.focus({preventScroll:true});
      dialog.showModal();
      dialog.scrollTop = 0;
    });
  }
  internship.addEventListener("change", showResult);
  dialog.addEventListener("close", () => { if (!dialog.open) visual.replaceChildren(); });
  use.addEventListener("click", () => {
    dialog.close();
    if (!canUse()) return;
    const note = study.hidden ? notes[selected()] : "相邻两段之间休息 " + rest.value + " 分钟。请帮我排成时间表。";
    input.value = (study.hidden ? internship : study).querySelector(".example-question").textContent + (note ? "\n" + note : "");
    input.dispatchEvent(new Event("input", {bubbles:true}));
    input.focus();
  });
})();
