// A local walkthrough. Opening, comparing and closing it never touches a draft.
(() => {
  "use strict";
  const demo = document.querySelector(".conversion-demo");
  if (!demo) return;
  const steps = demo.querySelector(".demo-steps");
  const radios = Array.from(steps.querySelectorAll("input"));
  const panels = Array.from(demo.querySelectorAll("[data-case]"));
  const nav = demo.querySelector(".demo-nav");
  const next = nav.querySelector(".demo-next");
  const share = demo.querySelector("#demo-share");
  const selected = () => steps.querySelector("input:checked").value;
  const shareOfSearch = () => Number(share.value);
  const count = number => number.toLocaleString("zh-CN");
  // Each version is reweighted to the same mix of search and recommendation traffic.
  function compare() {
    const search = shareOfSearch(), feed = 100 - search;
    const old = search * 20 + feed * 5, current = search * 19 + feed * 4;
    demo.querySelector('[data-share="search"]').textContent = search + "%";
    demo.querySelector('[data-share="feed"]').textContent = feed + "%";
    for (const [key, paid] of [["old",old],["new",current]]) {
      demo.querySelector('[data-rate="' + key + '"]').textContent = paid / 100 + "%";
      demo.querySelector('[data-count="' + key + '"]').textContent = count(paid);
    }
    share.setAttribute("aria-valuetext", "搜索 " + search + "%，推荐 " + feed +
      "%。旧版付费率 " + old / 100 + "%，新版 " + current / 100 + "%");
  }
  function showResult() {
    const stage = selected();
    const index = radios.findIndex(radio => radio.checked);
    for (const panel of panels) {
      panel.setAttribute("aria-hidden", String(panel.dataset.case !== stage));
    }
    const active = panels.find(panel => panel.dataset.case === stage);
    nav.querySelector(".demo-page").textContent = "0" + (index + 1) + " / 0" + radios.length;
    nav.querySelector('[role="status"]').textContent = active.querySelector("h3").textContent;
    next.querySelector("span").textContent = ["查看渠道明细","按相同比例重算","回到初步判断"][index];
  }
  next.addEventListener("click", () => {
    const index = radios.findIndex(radio => radio.checked);
    radios[(index + 1) % radios.length].checked = true;
    showResult();
  });
  steps.addEventListener("change",showResult);
  share.addEventListener("input",compare);
  function resetDemo() {
    radios[0].checked = true;
    share.value = share.defaultValue;
    compare();
    showResult();
  }
  resetDemo();
  steps.hidden = nav.hidden = demo.querySelector(".demo-mix").hidden = false;

  // The public product page and the application share the same walkthrough.
  const dialog = document.querySelector("#discussion-example");
  if (!dialog) return;
  const use = dialog.querySelector("#example-use");
  const input = document.querySelector("#message-input");
  const choices = dialog.querySelectorAll(".example-switch button");
  const title = dialog.querySelector("#example-title"), defaultTitle = title.textContent;
  const product = dialog.querySelector("#example-product"), study = dialog.querySelector("#example-study");
  const rest = study.querySelector("#example-break"), visual = study.querySelector("#example-visual");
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
    product.hidden = studying;
    title.textContent = studying ? "下午两点开始，几点能学完？" : defaultTitle;
    for (const button of choices) {
      button.setAttribute("aria-pressed",String(button.getAttribute("aria-controls") === (studying ? study.id : product.id)));
    }
    if (studying) showStudy();
    else visual.replaceChildren();
  }
  for (const button of choices) {
    button.addEventListener("click", () => choose(button.getAttribute("aria-controls") === study.id));
  }
  rest.addEventListener("change",showStudy);
  function productQuestion() {
    const lines = [product.querySelector(".example-question").textContent];
    if (selected() !== "overview") {
      lines.push("旧版用户中，主动搜索占 20%，付费率为 20%。其余用户来自内容推荐，付费率为 5%。新版搜索用户占 80%，付费率为 19%，推荐用户的付费率为 4%。");
    }
    if (selected() === "decision") {
      lines.push("请把两版的搜索用户占比都调整为 " + shareOfSearch() + "%，其余为推荐用户，重算付费率，并设计一个能验证改版效果的实验。");
    }
    lines.push("现在该全面上线吗？请说明判断依据和仍然存在的不确定性。");
    return lines.join("\n");
  }
  function canUse() {
    return !document.querySelector("#app-shell").hidden && !document.querySelector("#roundtable-view").hidden &&
      !document.querySelector("#chat-empty").hidden && !document.querySelector("#starter-prompts").hidden &&
      !input.disabled && !input.value;
  }
  for (const button of document.querySelectorAll(".example-trigger")) {
    button.addEventListener("click", () => {
      resetDemo();
      rest.value = "10";
      choose(button.dataset.example === "study");
      use.hidden = !canUse();
      // The browser restores the previously focused node when closing.
      // WebKit does not automatically focus a tapped button.
      button.focus({preventScroll:true});
      dialog.showModal();
      dialog.scrollTop = 0;
    });
  }
  dialog.addEventListener("close", () => { if (!dialog.open) visual.replaceChildren(); });
  use.addEventListener("click", () => {
    dialog.close();
    if (!canUse()) return;
    input.value = study.hidden ? productQuestion() : study.querySelector(".example-question").textContent +
      "\n相邻两段之间休息 " + rest.value + " 分钟。请帮我排成时间表。";
    input.dispatchEvent(new Event("input", {bubbles:true}));
    input.focus();
  });
})();
