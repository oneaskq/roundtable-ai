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

  // Persist a single, visible Markdown quote with the question. The editor
  // contains only the user's words, so removing the quote never edits them.
  const quoted = document.querySelector("#composer-quote");
  const editor = document.querySelector("#message-input");
  const quoteBlock = excerpt => window.RoundtableDelivery.quoteBlock(excerpt);
  const withoutReport = text => text.replace(/^引用第 [1-9]\d{0,5} 份圆桌报告[：:]\n(?:>[^\n]*\n)+\n/, "");
  let prefix = "";
  function setQuote(excerpt) {
    if (!quoted) return;
    prefix = excerpt ? quoteBlock(excerpt) : "";
    quoted.hidden = !excerpt;
    quoted.querySelector("details").open = false;
    quoted.querySelector("#quote-snippet").textContent = window.RoundtableDelivery.quotePreview(excerpt);
    quoted.querySelector("#quote-passage").textContent = excerpt;
    quoted.querySelector("#quote-status").textContent = excerpt ? "已引用一段回答。" : "";
  }
  function readText() { return prefix + editor.value; }
  function writeText(value) {
    const saved = quoted && window.RoundtableDelivery?.answerQuote(value, true);
    // Never alter a hand-written draft on restore, even if it resembles
    // this format. Only collapse an exact serialization into the preview.
    const match = saved && quoteBlock(saved.excerpt) + saved.question === value;
    setQuote(match ? saved.excerpt : "");
    editor.value = match ? saved.question : value;
  }
  function updateDraft() {
    editor.dispatchEvent(new Event("input", {bubbles:true}));
    window.getSelection()?.removeAllRanges();
    trigger.hidden = true;
    selected = null;
    editor.focus();
    editor.setSelectionRange(editor.value.length, editor.value.length);
  }
  quoted?.querySelector("#remove-quote").addEventListener("click", () => {
    setQuote("");
    updateDraft();
  });

  function quoteAnswer(content, value) {
    if (!quoted || !content.isConnected || !content.closest("#messages") || editor.disabled) return;
    const excerpt = value.replace(/\r\n?/g,"\n").trim();
    if (!excerpt || window.RoundtableText.tooLong(excerpt, 2000)) return;
    // Switching from a report to a reply replaces the earlier quotation
    // while retaining any question the user has typed after it.
    const draft = withoutReport(editor.value);
    const combined = quoteBlock(excerpt) + draft;
    if (window.RoundtableText.tooLong(combined, Number(editor.dataset.limit) || window.RoundtableText.messageLimit)) {
      editor.setCustomValidity("引用与草稿超过当前输入上限，请缩短选段或草稿。");
      editor.reportValidity(); editor.setCustomValidity("");
      return;
    }
    editor.value = draft;
    setQuote(excerpt);
    updateDraft();
  }

  function answerButton(content, text, icon) {
    if (!quoted || !text?.trim()) return null;
    content.dataset.quotable = "";
    const action = button("", "message-action quote-action");
    action.dataset.hint = "引用回答";
    action.setAttribute("aria-label", action.dataset.hint);
    action.append(icon);
    const parts = text.trim().split(/\n\s*\n/u).filter(part => part.trim());
    const picker = parts.length > 1 || window.RoundtableText.tooLong(text, 320);
    if (picker) action.setAttribute("aria-haspopup", "dialog");
    action.addEventListener("click", () => {
      if (!picker) return quoteAnswer(content, text);
      pickPassage(parts, value => quoteAnswer(content, value), action);
    });
    return action;
  }

  // Keep pending edits. Replacing one untouched suggestion with another is
  // local to this report and never submits the question.
  const suggestions = new WeakMap();
  function compose(article, excerpt, suggestion = "") {
    const reports = [...document.querySelectorAll("#messages article[data-report-id]")];
    const number = reports.indexOf(article) + 1;
    const input = document.querySelector("#message-input");
    if (!number || !input || input.disabled) return;
    let draft = withoutReport(input.value);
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
    setQuote("");
    input.value = text;
    updateDraft();
  }

  function updateSelection() {
    const selection = window.getSelection();
    selected = null; trigger.hidden = true;
    if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return;
    const range = selection.getRangeAt(0);
    const parent = node => node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    const start = parent(range.startContainer);
    const end = parent(range.endContainer);
    const content = start?.closest(".report-content, [data-quotable]");
    // Computed durations, axis labels and controls are not verbatim report quotes.
    const computed = ".report-evidence, .chart-warning, .answer-comparison, .chart-heading, .chart-body > :not(.chart-original), " +
      "button:not(.formula-copy,.formula-pan), summary, dialog, .table-tools, .format-feedback, .direct-source-warning, .turn-reference, .review-quoted";
    if (!content || !content.contains(end) || start.closest(computed) || end.closest(computed)) return;
    if ([...content.querySelectorAll(computed)].some(node => range.intersectsNode(node))) return;
    const reply = content.hasAttribute("data-quotable");
    const article = content.closest(reply ? "#messages article[data-message]" : "article[data-report-id]");
    if (start.closest(".formula-copy,.formula-pan") || end.closest(".formula-copy,.formula-pan")) return;
    const excerpt = (window.RoundtableMath?.selectionText(range,selection) ?? selection.toString()).trim();
    if (!article || !excerpt || window.RoundtableText.tooLong(excerpt, 2000)) return;
    const rect = range.getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > window.innerHeight) return;
    selected = {article, excerpt, answer:reply ? content : null};
    trigger.hidden = false;
    trigger.style.left = Math.max(8, Math.min(window.innerWidth - trigger.offsetWidth - 8, rect.left)) + "px";
    const above = rect.top - trigger.offsetHeight - 5;
    trigger.style.top = (above >= 8 ? above : Math.min(rect.bottom + 5, window.innerHeight - trigger.offsetHeight - 8)) + "px";
  }
  document.addEventListener("selectionchange", updateSelection);
  document.addEventListener("scroll", () => { if (!trigger.hidden) updateSelection(); }, true);
  window.addEventListener("resize", () => { if (!trigger.hidden) updateSelection(); });
  trigger.addEventListener("pointerdown", event => event.preventDefault());
  trigger.addEventListener("click", () => {
    if (!selected?.article.isConnected) return;
    if (selected.answer) quoteAnswer(selected.answer, selected.excerpt);
    else compose(selected.article, selected.excerpt);
  });

  // Keep a selectable passage readable on a phone. Prefer a full sentence
  // or line, and never cut a UTF-16 surrogate pair or invent punctuation.
  function* passages(parts) {
    for (const part of parts) {
      const chars = Array.from(part.trim());
      for (let start = 0, end; start < chars.length; start = end) {
        end = Math.min(chars.length, start + 320);
        if (end < chars.length) {
          for (let i = end; i > start + 140; i--) {
            if (/[。？！!?\n]/u.test(chars[i-1]) || (chars[i-1] === "." && /\s/u.test(chars[i]))) {
              end = i;
              break;
            }
          }
        }
        const value = chars.slice(start, end).join("").trim();
        if (value) yield value;
      }
    }
  }
  function pickPassage(parts, onPick, back) {
    const article = back?.closest("#messages article");
    if (!article || !article.isConnected) return;
    const dialog = document.createElement("dialog");
    dialog.className = "report-followup-picker";
    dialog.setAttribute("aria-label", "选择要追问的段落");
    const header = document.createElement("div");
    header.className = "dialog-heading";
    const title = document.createElement("h2");
    title.textContent = "选择要追问的段落";
    const cancel = button("取消", "text-button");
    cancel.addEventListener("click", () => dialog.close());
    const list = document.createElement("div");
    list.className = "passage-list";
    header.append(title, cancel);
    dialog.append(header, list);
    let picked = null;
    for (const part of passages(parts)) {
      const option = button(part, "report-followup-option");
      option.dir = "auto";
      option.addEventListener("click", () => { picked = part; dialog.close(); });
      list.append(option);
    }
    dialog.addEventListener("click", event => {
      if (event.target !== dialog) return;
      const r = dialog.getBoundingClientRect();
      if (event.clientX < r.left || event.clientX > r.right ||
          event.clientY < r.top || event.clientY > r.bottom) dialog.close();
    });
    dialog.addEventListener("close", () => {
      dialog.remove();
      if (!article.isConnected) return;
      if (picked) onPick(picked);
      else back.focus({preventScroll:true});
    }, {once: true});
    // Leaving this conversation or signing out also removes the modal.
    article.append(dialog);
    dialog.showModal();
  }
  function quoteReport(content, value) {
    const article = content.closest("article[data-report-id]");
    if (article?.isConnected) compose(article,value);
  }
  function menuButton(content, back) {
    const action = button("选择一段追问", "text-button");
    action.addEventListener("click", () => {
      const article = content.closest("article[data-report-id]");
      if (!article) return;
      const parts = [];
      for (const paragraph of content.querySelectorAll("p, li, .answer-chart")) {
        const quote = paragraph.dataset.chartQuote;
        if (!quote && (paragraph.closest(".report-evidence, .report-preview, .answer-chart") || paragraph.querySelector("p, li"))) continue;
        const copy = paragraph.cloneNode(true);
        copy.querySelectorAll(".report-evidence").forEach(node => node.remove());
        parts.push(quote || (window.RoundtableMath?.plain(copy) ?? copy.textContent).trim());
      }
      pickPassage(parts, value => compose(article, value), back);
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
  window.RoundtableFollowup = {menuButton, questions, answerButton, readText, writeText, quoteAnswer, quoteReport};
})();
