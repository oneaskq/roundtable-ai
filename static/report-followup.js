(() => {
  "use strict";
  let selected = null;
  function button(label, className) {
    const node = document.createElement("button");
    node.type = "button"; node.className = className; node.textContent = label;
    return node;
  }
  const trigger = button("追问选中内容", "selection-followup");
  trigger.hidden = true;
  document.body.append(trigger);

  // Keep pending edits. Replacing one untouched suggestion with another is
  // local to this report and never submits the question.
  const suggestions = new WeakMap();
  function compose(article, excerpt, suggestion = "") {
    const reports = [...document.querySelectorAll("#messages article[data-report-id]")];
    const number = reports.indexOf(article) + 1;
    const input = document.querySelector("#message-input");
    if (!number || !input || input.disabled) return;
    let draft = input.value.replace(/^引用第 [1-9]\d* 份圆桌报告[：:]\n(?:>[^\n]*(?:\n|$))+\n?/, "");
    const previous = suggestions.get(article);
    if (suggestion && previous?.text === input.value) draft = previous.draft;
    const prior = draft;
    if (suggestion && !draft.trim()) draft = suggestion;
    else if (suggestion && !draft.endsWith(suggestion)) draft += "\n" + suggestion;
    const text = "引用第 " + number + " 份圆桌报告：\n" +
      excerpt.trim().split("\n").map(line => "> " + line).join("\n") + "\n\n" + draft;
    if (window.RoundtableText.tooLong(text, Number(input.dataset.limit) || window.RoundtableText.messageLimit)) {
      input.setCustomValidity("引用与草稿超过当前输入上限，请缩短选段或草稿。");
      input.reportValidity(); input.setCustomValidity("");
      return;
    }
    if (suggestion && prior !== draft) suggestions.set(article, {text, draft: prior});
    else suggestions.delete(article);
    input.value = text;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    window.getSelection()?.removeAllRanges();
    trigger.hidden = true;
    input.focus();
    input.setSelectionRange(text.length, text.length);
  }

  function updateSelection() {
    const selection = window.getSelection();
    selected = null; trigger.hidden = true;
    if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return;
    const range = selection.getRangeAt(0);
    const parent = node => node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    const start = parent(range.startContainer);
    const end = parent(range.endContainer);
    const content = start?.closest(".report-content");
    // Computed durations, axis labels and controls are not verbatim report quotes.
    const computed = ".report-evidence, .chart-warning, .answer-comparison, .chart-heading, .chart-body > :not(.chart-original)";
    if (!content || !content.contains(end) || start.closest(computed) || end.closest(computed)) return;
    if ([...content.querySelectorAll(".chart-body > :not(.chart-original)")].some(node => range.intersectsNode(node))) return;
    const article = content.closest("article[data-report-id]");
    const excerpt = selection.toString().trim();
    if (!article || !excerpt || window.RoundtableText.tooLong(excerpt, 2000)) return;
    const rect = range.getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > window.innerHeight) return;
    selected = {article, excerpt};
    trigger.hidden = false;
    trigger.style.left = Math.max(8, Math.min(window.innerWidth - trigger.offsetWidth - 8, rect.left)) + "px";
    const above = rect.top - trigger.offsetHeight - 5;
    trigger.style.top = (above >= 8 ? above : Math.min(rect.bottom + 5, window.innerHeight - trigger.offsetHeight - 8)) + "px";
  }
  document.addEventListener("selectionchange", updateSelection);
  document.addEventListener("scroll", () => { if (!trigger.hidden) updateSelection(); }, true);
  window.addEventListener("resize", () => { if (!trigger.hidden) updateSelection(); });
  trigger.addEventListener("pointerdown", event => event.preventDefault());
  trigger.addEventListener("click", () => { if (selected) compose(selected.article, selected.excerpt); });

  function menuButton(content) {
    const action = button("选择一段追问", "text-button");
    action.addEventListener("click", () => {
      const menu = action.closest("details");
      if (menu) menu.open = false;
      const article = content.closest("article[data-report-id]");
      if (!article) return;
      const dialog = document.createElement("dialog");
      dialog.className = "report-followup-picker";
      dialog.setAttribute("aria-label", "选择要追问的段落");
      const header = document.createElement("div");
      header.className = "dialog-heading";
      const title = document.createElement("h2");
      title.textContent = "选择要追问的段落";
      const cancel = button("取消", "text-button");
      cancel.addEventListener("click", () => dialog.close());
      header.append(title, cancel); dialog.append(header);
      let picked = null;
      for (const paragraph of content.querySelectorAll("p, li, .answer-chart")) {
        const quote = paragraph.dataset.chartQuote;
        if (!quote && (paragraph.closest(".report-evidence, .report-preview, .answer-chart") || paragraph.querySelector("p, li"))) continue;
        const copy = paragraph.cloneNode(true);
        copy.querySelectorAll(".report-evidence").forEach(node => node.remove());
        const value = Array.from(quote || copy.textContent.trim());
        // Long paragraphs stay selectable on touchscreens and with the keyboard.
        for (let index = 0; index < value.length; index += 1800) {
          const option = button(value.slice(index, index + 1800).join(""), "report-followup-option");
          option.addEventListener("click", () => { picked = option.textContent; dialog.close(); });
          dialog.append(option);
        }
      }
      dialog.addEventListener("close", () => {
        dialog.remove();
        if (picked) compose(article, picked);
        else menu?.querySelector("summary")?.focus();
      }, {once: true});
      document.body.append(dialog); dialog.showModal();
    });
    return action;
  }
  function questions(content, decision) {
    const excerpt = decision?.summary?.recommendation?.trim();
    if (!excerpt || window.RoundtableText.tooLong(excerpt, 2000) || decision.short_delivery || decision.draft_first) return null;
    const actions = document.createElement("div");
    actions.className = "report-questions";
    actions.setAttribute("role", "group");
    actions.setAttribute("aria-label", "引用当前建议追问，可编辑后发送");
    for (const [label, prompt] of [
      ["解释依据", "这条建议的依据是什么？"],
      ["什么会改变结论", "哪些条件一变，建议就会改变？请给出具体的界限或例子。"],
      ["查找盲点", "这条建议可能遗漏了什么共同假设？给出一个反例和可行的核实办法。"],
    ]) {
      const action = button(label, "report-question");
      action.title = "填入提问框，编辑后发送";
      action.addEventListener("click", () => {
        const article = content.closest("article[data-report-id]");
        if (article) compose(article, excerpt, prompt);
      });
      actions.append(action);
    }
    return actions;
  }
  window.RoundtableFollowup = {menuButton, questions};
})();
