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
                   deliveryLimit, submit, showToast, closeMenus}) {
    const dialog = $("#review-dialog"), form = $("#review-form"), original = $("#review-original");
    const focus = $("#review-focus"), members = $("#review-members"), start = $("#review-start");
    let draft = null;
    const stamp = () => JSON.stringify([state.user?.id, state.authVersion, state.viewVersion, state.view,
      state.conversation?.id, state.conversation?.updated_at, state.conversation?.sources_revision,
      state.conversation?.acceptance_revision, currentTask()?.id, currentTask()?.updated_at,
      state.capabilities?.team?.revision, state.capabilities?.key_source, deliveryLimit("text"),
      $("#composer-project").value]);
    function close() {
      draft = null;
      if (dialog.open) dialog.close();
      form.reset();
      members.replaceChildren();
      $("#review-error").hidden = true;
      $("#review-scope").textContent = "";
    }
    const ids = () => [...members.querySelectorAll("input:checked")].map(box => box.value);
    function refresh() {
      const n = ids().length, busy = Boolean(draft?.busy);
      start.disabled = busy || !original.value.trim() || n < 2 || n > 3;
      start.textContent = busy ? "正在保存…" : "开始审查";
      $("#review-model-note").textContent = n < 2 ? "请至少选择两个模型" : "仅本次生效";
      $("#review-cancel").disabled = $("#review-close").disabled = busy;
      $("#review-fields").disabled = busy;
    }
    function open(target = null, saved = null, focusText = "") {
      const error = blocked(saved);
      if (error) return showToast(error, true);
      if (target?.text.length > 24000) return showToast("回答较长。请复制要审查的段落，在对话设置里选择「粘贴回答并审查」。", true);
      closeMenus();
      draft = {target, saved, stamp: stamp(), busy: false};
      const team = state.capabilities.team;
      const ready = team.members.filter(member => member.ready);
      const selected = defaults(ready, selectedMembers().map(member => member.id));
      original.readOnly = Boolean(target);
      original.maxLength = target ? 24000 : 12000;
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
      const count = state.conversation?.included_sources_count || 0;
      const cost = state.capabilities.key_source === "personal"
        ? "使用个人密钥，服务商可能收费。" : "使用站点默认模型，无需个人密钥。";
      $("#review-scope").textContent = "原文会保存在对话中。所选模型会收到原文、审查重点"
        + (state.conversation ? "和本对话的相关内容" : "") + (count ? "，包括已选的 " + count + " 份材料" : "")
        + "。本轮不联网检索，暂停个人记忆。最多调用 " + deliveryLimit("text") + " 次。" + cost;
      refresh();
      dialog.showModal();
      (saved ? start : target ? focus : original).focus();
      focus.scrollTop = original.scrollTop = dialog.scrollTop = 0;
    }
    function action(target) {
      if (!target?.text) return null;
      const label = "审查这个回答";
      const button = el("button", {type:"button", class:"message-action review-action", title:label,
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
        await submit({content, target, models: chosen, saved: current.saved, valid, close});
      } catch (ex) {
        if (draft !== current) return;
        error.textContent = ex.message || "无法保存审查，请稍后重试。";
        error.hidden = false;
        current.busy = false;
        refresh();
      }
    });
    return {open, close, action};
  }
  window.RoundtableReview = {create, defaults, pending};
})();
