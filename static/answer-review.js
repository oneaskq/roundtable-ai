(() => {
  "use strict";
  const QUESTION = "请独立审查这个回答。";

  function defaults(ready, selected) {
    const chosen = ready.filter(member => selected.includes(member.id));
    for (const member of ready) {
      if (chosen.length >= 2) break;
      if (!chosen.includes(member)) chosen.push(member);
    }
    return chosen.map(member => member.id).slice(0, 3);
  }

  function pending(messages, task) {
    if (!["waiting", "failed"].includes(task?.status)) return null;
    const message = messages.findLast(item => item.role === "user" && !item.superseded_by);
    return message?.review_target && message.content === task.goal ? message : null;
  }

  function create({$, el, state, avatar, providerName, selectedMembers, currentTask, blocked,
                   deliveryLimit, activeHourlyBudget, submit, showToast, closeMenus, switchView, refreshCapabilities}) {
    const dialog = $("#review-dialog"), form = $("#review-form"), original = $("#review-original");
    const focus = $("#review-focus"), members = $("#review-members"), start = $("#review-start");
    let draft = null, pendingSetup = null;
    const scopeId = () => JSON.stringify([state.user?.id, state.authVersion, state.conversation?.id,
      currentTask()?.id, $("#composer-project").value]);
    const stamp = () => JSON.stringify([state.user?.id, state.authVersion, state.viewVersion, state.view,
      state.conversation?.id, state.conversation?.updated_at, state.conversation?.sources_revision,
      state.conversation?.acceptance_revision, currentTask()?.id, currentTask()?.updated_at,
      state.capabilities?.team?.revision, state.capabilities?.key_source, deliveryLimit("text"),
      $("#composer-project").value]);
    function close(keepSetup = false) {
      if (keepSetup !== true) pendingSetup = null;
      draft = null;
      if (dialog.open) dialog.close();
      form.reset();
      members.replaceChildren();
      $("#review-error").hidden = true;
      $("#review-scope").textContent = "";
    }
    const ids = () => [...members.querySelectorAll("input:checked")].map(box => box.value);
    function fieldCount(field, value, limit) {
      const {counter, excess} = window.RoundtableText.measure(value, limit);
      $("#" + field.id + "-count").textContent = counter;
      field.setAttribute("aria-invalid", String(excess > 0));
      return excess;
    }
    function refresh() {
      if (!draft) return;
      const boxes = [...members.querySelectorAll("input")];
      const questionOnly = !$("#review-history").hidden && $("#review-current").checked;
      if (draft.questionOnly !== questionOnly) {
        draft.questionOnly = questionOnly;
        const count = state.conversation?.included_sources_count || 0;
        const cost = state.capabilities?.key_source === "personal"
          ? "使用个人密钥，服务商可能收费。" : "使用站点默认模型，无需个人密钥。";
        $("#review-scope").textContent = draft.setup ? "此时不会调用模型。关闭审查或刷新页面会清空未提交的文字。" :
          "原文会保存在对话中。所选模型会收到原文、审查重点"
          + (state.conversation && !questionOnly ? "和本对话的相关内容" : "")
          + (count ? "及已选的 " + count + " 份材料" : "") + "。"
          + (questionOnly ? "不带历史消息和待处理补充。" : "")
          + "本轮不联网检索，暂停个人记忆。最多调用 " + deliveryLimit("text") + " 次。" + cost;
      }
      const n = ids().length, busy = draft.busy;
      const bound = draft.target;
      const text = bound ? bound.text : original.value.trim();
      const overText = fieldCount(original, text, bound && bound.kind !== "pasted" ? 24000 : 12000);
      const overFocus = fieldCount(focus, focus.value.trim(), 1000);
      const lengths = [overText && "原文超出 " + overText + " 字", overFocus && "审查重点超出 " + overFocus + " 字"].filter(Boolean);
      const warning = $("#review-length-note");
      warning.hidden = !lengths.length;
      const notice = lengths.length ? lengths.join("，") + "。已保留全文，请缩短后再开始。" : "";
      if (warning.textContent !== notice) warning.textContent = notice;
      for (const box of boxes) box.disabled = n >= 3 && !box.checked;
      const modelHint = n < 2 ? "请至少选择 2 个模型" : n === 3 && boxes.length > 3
        ? "已选 3 个，先取消一个再换" : "已选 " + n + " 个 · 仅本次生效";
      const note = $("#review-model-note");
      if (note.textContent !== modelHint) note.textContent = modelHint;
      const budget = activeHourlyBudget();
      const availability = $("#review-availability");
      const limited = !draft.setup && budget && budget.remaining < deliveryLimit("text");
      const when = limited ? new Date(budget.resets_at).toLocaleTimeString("zh-CN", {hour:"2-digit", minute:"2-digit"}) : "";
      const reason = !limited ? "" : budget.remaining === 0 ? "本小时调用次数已用完，" + when + " 恢复。可以先填写内容。"
        : "本小时还可调用 " + budget.remaining + " 次，审查可能提前结束。" + when + " 恢复。";
      availability.hidden = !reason;
      if (availability.textContent !== reason) availability.textContent = reason;
      start.disabled = busy || draft.setup || budget?.remaining === 0 || !text || n < 2 || n > 3 || lengths.length > 0;
      start.textContent = busy ? "正在保存…" : "开始审查";
      $("#review-cancel").disabled = $("#review-close").disabled = busy;
      $("#review-fields").disabled = busy;
    }
    function open(target = null, saved = null, focusText = "") {
      const error = blocked(saved, true);
      if (error) return showToast(error, true);
      if (target && window.RoundtableText.count(target.text) > 24000) return showToast("回答较长。请复制要审查的段落，在对话设置里选择「粘贴回答并审查」。", true);
      closeMenus();
      const team = state.capabilities?.team;
      const ready = (team?.members || []).filter(member => member.ready);
      const setup = !team?.revision || ready.length < 2;
      draft = {target, saved, stamp: stamp(), scope: scopeId(), busy: false, setup};
      $("#review-setup").hidden = !setup;
      $("#review-model-title").hidden = members.hidden = start.hidden = setup;
      if (setup) {
        const hint = ready.length === 1 ? "还需接入一个模型才能交叉核对。" : "独立审查需要至少两个可用模型。";
        $("#review-setup-note").textContent = hint + "从设置返回时，本页会保留你填写的内容。";
      }
      const selected = defaults(ready, selectedMembers().map(member => member.id));
      original.readOnly = Boolean(target);
      original.value = target?.text || "";
      focus.value = saved ? saved.content.slice(QUESTION.length).trim() : focusText;
      focus.readOnly = Boolean(saved);
      focus.rows = focus.value ? Math.min(6, 1 + focus.value.split("\n").length + Math.floor(focus.value.length / 34)) : 2;
      focus.setSelectionRange(0, 0);
      $("#review-source-label").textContent = target ? "待审查的原文" : "粘贴一段回答";
      members.replaceChildren(...ready.map(member => {
        const box = el("input", {type: "checkbox", value: member.id});
        box.checked = selected.includes(member.id);
        return el("label", {class: "review-member", title: member.model}, [
          box, avatar(member.provider), el("span", {text: ready.some(other =>
            other.provider === member.provider && other.id !== member.id) ? member.model : providerName(member.provider)}),
        ]);
      }));
      $("#review-current").checked = false;
      $("#review-history").hidden = setup || !state.conversation?.id;
      $("#review-long").hidden = !window.RoundtableText.longHistory(state.messages);
      refresh();
      dialog.showModal();
      (setup ? $("#review-configure") : saved ? start : target ? focus : original).focus();
      focus.scrollTop = original.scrollTop = dialog.scrollTop = 0;
    }
    function passage(item) {
      const span = item.review_passage;
      if (!span) return null;
      if (span.unmatched) {
        return el("p", {class:"direct-source-warning", text:"这条发言的摘句未能准确定位，请先核对原回答。"});
      }
      const original = state.messages.find(row => row.role === "user" && row.id === span.question_id)?.review_target?.text;
      if (typeof original !== "string") return null;
      // These are Python offsets into the original snapshot. Never use a
      // substring, line number or link provided by the model as UI markup.
      const chars = Array.from(original), {start, end} = span;
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end > chars.length ||
          end - start < 4 || end - start > 240) return null;
      const line = chars.slice(0, start).filter(char => char === "\n").length + 1;
      const mark = el("mark", {text:chars.slice(start, end).join("")});
      const quote = el("blockquote", {dir:"auto"});
      function render(expanded) {
        const left = expanded ? 0 : Math.max(0, start - 48);
        const right = expanded ? chars.length : Math.min(chars.length, end + 48);
        quote.replaceChildren(document.createTextNode((left ? "…" : "") + chars.slice(left, start).join("")), mark,
          document.createTextNode(chars.slice(end, right).join("") + (right < chars.length ? "…" : "")));
        quote.scrollTop = mark.getBoundingClientRect().top - quote.getBoundingClientRect().top + quote.scrollTop - 48;
      }
      render(false);
      const detail = el("details", {class:"report-evidence direct-source review-passage",
        dataset:{analysisKey:item.id + "/passage"}}, [
        el("summary", {text:"对照原回答 · 第 " + line + " 行"}), quote,
        el("small", {text:"高亮处是被审查的原话，内容仍需核实。"}),
      ]);
      if (start > 48 || end + 48 < chars.length) {
        const toggle = el("button", {type:"button", class:"text-button", text:"查看完整原回答", "aria-expanded":"false"});
        toggle.addEventListener("click", () => {
          const expanded = toggle.getAttribute("aria-expanded") !== "true";
          toggle.setAttribute("aria-expanded", String(expanded));
          toggle.textContent = expanded ? "只看相关段落" : "查看完整原回答";
          render(expanded);
        });
        quote.tabIndex = 0;
        detail.append(toggle);
      }
      return detail;
    }
    function attachReport(content, report) {
      const decision = report?.decision;
      if (report?.status !== "completed" || !decision?.answer_review) return;
      const preview = content.querySelector(".report-preview");
      const panel = el("div", {class:"review-summary-origin"});
      const question = decision.answer_review.question_id;
      const linked = [];
      const locate = (span, key) => {
        if (!span || span.unmatched || span.question_id !== question) return null;
        const detail = passage({id:report.id + "/" + key,review_passage:span});
        if (detail) linked.push(span);
        return detail;
      };
      const original = locate(decision.review_passage, "conclusion");
      if (original) panel.append(original);
      const checks = Array.isArray(decision.review_arithmetic) ? decision.review_arithmetic : [];
      for (const [index, check] of checks.slice(0,2).entries()) {
        if (!check || check.question_id !== question || typeof check.line !== "string" ||
            typeof check.formula !== "string" || !check.line.includes(check.formula)) continue;
        const duplicate = linked.some(span => span.start <= check.start && span.end >= check.end);
        const anchor = duplicate ? null : locate(check,"math" + index);
        if (!duplicate && !anchor) continue;
        const accepted = preview?.querySelector(".accepted-change");
        const math = accepted?.querySelector(".accepted-math");
        // An identical calculation in a member correction only needs one
        // formula. Keep the author, scope and response attached to that claim.
        if (math && math.textContent === check.formula && !accepted.querySelector(".review-comparison")) {
          const rest = check.line.slice(check.line.indexOf(check.formula) + check.formula.length).replace(/^\s*元。/,"");
          const comparison = el("div",{class:"review-comparison", text:rest});
          (accepted.querySelector(".accepted-scope") || math).after(comparison);
          if (anchor) comparison.after(anchor);
        } else {
          const item = el("div",{class:"review-comparison"},[
            el("strong",{text:"原回答复算"}), el("p",{text:check.line}),
          ]);
          if (anchor) item.append(anchor);
          panel.append(item);
        }
      }
      if (panel.children.length) {
        const before = preview || content.querySelector(".report-details");
        if (before) before.before(panel);
        else content.append(panel);
      }
    }
    function action(target) {
      if (!target?.text) return null;
      const label = "审查这个回答";
      const button = el("button", {type:"button", class:"message-action review-action", dataset:{hint:label},
        "aria-label":label, "aria-haspopup":"dialog", "aria-controls":"review-dialog"});
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      const path = document.createElementNS(svg.namespaceURI, "path");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("aria-hidden", "true");
      path.setAttribute("d", "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0ZM16 16l5 5M7.5 10.5l2 2 4-4");
      svg.append(path);
      button.append(svg);
      button.addEventListener("click", () => open(target));
      return button;
    }

    // Carry a review only through a direct trip to settings. Never persist
    // pasted text or a member selection in storage, or submit on return.
    $("#review-configure").addEventListener("click", () => {
      if (!draft?.setup || draft.scope !== scopeId()) return;
      pendingSetup = {scope:draft.scope, target:draft.target, saved:draft.saved, text:original.value, focus:focus.value};
      void switchView("models");
    });
    function returnAction() {
      if (!pendingSetup) return null;
      const back = el("button", {type:"button", class:"text-button review-return", text:"← 返回审查"});
      back.addEventListener("click", async () => {
        const saved = pendingSetup;
        if (!saved || saved.scope !== scopeId()) return;
        back.disabled = true;
        await refreshCapabilities().catch(() => {});
        if (pendingSetup !== saved || saved.scope !== scopeId() || state.view !== "models") return;
        await switchView("roundtable");
        if (state.view !== "roundtable" || saved.scope !== scopeId()) return;
        open(saved.target, saved.saved, saved.focus);
        if (draft && !saved.target) {
          original.value = saved.text;
          refresh();
        }
      });
      return back;
    }

    dialog.addEventListener("cancel", event => { event.preventDefault(); if (!draft?.busy) close(); });
    $("#review-close").addEventListener("click", close);
    $("#review-cancel").addEventListener("click", close);
    $("#review-paste").addEventListener("click", () => open());
    $("#review-starter").addEventListener("click", () => open());
    form.addEventListener("input", refresh);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (!draft || draft.busy || start.disabled) return;
      const current = draft, chosen = ids();
      const error = $("#review-error");
      error.hidden = true;
      try {
        const reason = blocked(current.saved);
        if (reason) throw new Error(reason);
        const valid = () => draft === current && current.stamp === stamp();
        if (!valid()) throw new Error("对话、材料或模型已变化。请关闭后重新核对。");
        const target = current.target || {kind: "pasted", text: original.value.trim()};
        const content = current.saved?.content || [QUESTION, focus.value.trim()].filter(Boolean).join("\n");
        current.busy = true;
        refresh();
        await submit({content, target, models: chosen, saved: current.saved, valid, close, questionOnly:current.questionOnly});
      } catch (ex) {
        if (draft !== current) return;
        error.textContent = ex.message || "无法保存审查，请稍后重试。";
        error.hidden = false;
        current.busy = false;
        refresh();
      }
    });
    return {open, close, action, passage, attachReport, returnAction, refresh};
  }
  window.RoundtableReview = {create, defaults, pending};
})();
