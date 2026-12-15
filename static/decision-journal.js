(() => {
  "use strict";

  const reactions = {
    blind_spot: "发现新盲点", evidence: "依据更清楚", revised: "改变了判断",
    missed_update: "忽略了纠正", unhelpful: "没有帮助",
  };

  // Keep the journal outside chat state. Only this explicit preview can copy
  // a note into a review, and it must still go through its own consent dialog.
  function reviewFocus(note) {
    return [note.choice && "我的选择是" + note.choice,
      note.outcome && "实际结果是" + note.outcome,
      note.change && "发生的变化是" + note.change,
      "按这些情况重新评估原回答。哪些判断需要改，哪些仍成立？请说明依据。"].filter(Boolean).join("\n");
  }
  function attachAnswers(entries, messages) {
    const byId = new Map(messages.filter(m => m.role === "assistant" && !m.superseded_by).map(m => [m.id, m]));
    // The stored result of a short exchange can be hidden behind a visible
    // member turn. Attach controls only once, never to a user's interjection.
    for (let i = entries.length - 1; i >= 0; --i) {
      const {run, item} = entries[i];
      if (item && item.kind !== "user" && run?.status === "completed" &&
          ["direct_member", "quick_group"].includes(run?.decision?.response_kind)) {
        const id = run.decision.result_message_id;
        if (byId.has(id)) {
          entries[i].answer = byId.get(id);
          byId.delete(id);
        }
      }
    }
    return entries;
  }

  function create({state, $, el, button, api, heading, empty, openForm, showToast, dateText, switchView,
                   openConversation, cancelScroll, review}) {
    const path = (id, kind) => "/api/messages/" + encodeURIComponent(id) + "/" + kind;
    const stamp = () => [state.authVersion, state.viewVersion, state.user?.id].join("/");
    function notify(messageId, kind, record) {
      const message = state.messages.find(m => m.id === messageId);
      if (!message) return;
      if (kind === "note") message.has_note = Boolean(record);
      else message.feedback = record?.kind || "";
      const actions = $("#messages [data-answer='" + CSS.escape(messageId) + "']");
      if (actions && message.superseded_by && !message.has_note && !message.feedback) actions.remove();
      else if (actions) updateMarker(actions,message);
    }
    async function save(id, kind, old, fields) {
      const data = await api(path(id, kind), {method: fields ? "PUT" : "DELETE",
        body:{...fields, revision:old?.updated_at || null}});
      notify(id, kind, data.record);
      if (state.view === "decisions") await switchView("decisions");
      showToast(kind === "note" ? (fields ? "已保存到「决策复盘」" : "复盘记录已删除，原回答保留。")
        : fields ? "已记录反馈，可随时修改或撤回。" : "反馈已撤回。");
    }

    function edit(id, note = null) {
      openForm(note ? "记录后续变化" : "保存到决策复盘", [
        {name:"title", label:"标题", value:note?.title || state.conversation?.title?.slice(0, 100), maxLength:100},
        {name:"choice", label:"我怎么选（选填）", value:note?.choice, placeholder:"还没决定也可以先保存", maxLength:240, required:false},
        {name:"outcome", label:"实际结果（选填）", value:note?.outcome, maxLength:300, multiline:true, required:false},
        {name:"change", label:"哪些条件变了（选填）", value:note?.change, maxLength:300, multiline:true, required:false},
      ], "保存", fields => save(id, "note", note, fields),
      "这条记录仅自己可见，保存时不会发给模型。删除原对话时会一起删除。");
    }

    function rate(id, record) {
      openForm("这个回答带来了什么？", [], "确定", values =>
        save(id, "feedback", record, values.kind ? {kind:values.kind} : null),
        "选一项帮助改进产品。反馈只记录选项并关联这条回答，可修改或撤回。");
      const options = Object.entries(reactions);
      if (record) options.push(["", "撤回这条反馈"]);
      const choices = options.map(([value, label]) => {
        const input = el("input", {type:"radio", name:"kind", value, required:""});
        input.checked = record?.kind === value;
        return el("label", {class:"feedback-choice"}, [input, label]);
      });
      $("#dialog-fields").append(el("div", {role:"radiogroup", "aria-label":"回答反馈"}, choices));
    }

    function updateMarker(host, message) {
      host.toggleAttribute("data-saved",Boolean(message.has_note));
      host.toggleAttribute("data-rated",Boolean(message.feedback));
      const trigger = host.querySelector(".answer-menu-trigger");
      const markers = [message.has_note && "已保存复盘",message.feedback && "已评价"].filter(Boolean);
      if (markers.length) trigger.setAttribute("aria-description",markers.join("，"));
      else trigger.removeAttribute("aria-description");
    }
    function controls(message, context) {
      const host = el("span",{class:"answer-actions",dataset:{answer:message.id}});
      const trigger = window.RoundtableAnswerTools.trigger(context,()=>{
        const live = state.messages.find(m=>m.id===message.id) || message;
        return actions(live,host);
      });
      host.append(trigger);
      updateMarker(host,message);
      return host;
    }
    function actions(message,host) {
      const action = (kind, label, glyph, on, handler) => {
        const node = button("", async () => {
          const before = stamp();
          const result = await api(path(message.id, kind));
          if (host.isConnected && before === stamp() && !document.querySelector("dialog[open]"))
            handler(message.id, result.record);
        }, "message-action answer-" + kind);
        node.title = label;
        node.setAttribute("aria-label", label);
        node.setAttribute("aria-haspopup", "dialog");
        node.setAttribute("aria-pressed", String(Boolean(on)));
        const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        icon.setAttribute("viewBox", "0 0 24 24");
        icon.setAttribute("aria-hidden", "true");
        const stroke = document.createElementNS(icon.namespaceURI, "path");
        stroke.setAttribute("d", glyph);
        icon.append(stroke);
        node.append(icon);
        return node;
      };
      return [
        message.superseded_by && !message.has_note ? null : action("note", message.has_note ? "修改复盘记录" : "保存到决策复盘",
          "M6 5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16l-6-4-6 4Z", message.has_note, edit),
        message.superseded_by && !message.feedback ? null : action("feedback", reactions[message.feedback] ? "修改反馈 · " + reactions[message.feedback] : "评价这个回答",
          "M20 14a3 3 0 0 1-3 3h-6l-6 4v-4a3 3 0 0 1-2-3V7a3 3 0 0 1 3-3h11a3 3 0 0 1 3 3ZM8 9v.2m7-.2v.2m-6 3q2.5 2 5 0",
          message.feedback, rate),
      ].filter(Boolean);
    }

    async function revisit(note, prepare = false) {
      const auth = state.authVersion;
      await openConversation(note.conversation_id);
      if (auth !== state.authVersion || state.view !== "roundtable" || state.conversation?.id !== note.conversation_id) return;
      const message = state.messages.find(row => row.id === note.message_id && row.role === "assistant");
      if (!message) return showToast("未找到原回答，请刷新记录。", true);
      const id = CSS.escape(message.id);
      const target = $("#messages [data-message='" + id + "']") ||
        $("#messages [data-answer='" + id + "']")?.closest("article") || $("#messages [data-archived='" + id + "']");
      if (target) {
        const history = target.closest(".message-history");
        if (history) history.open = true;
        cancelScroll();
        state.followLatest = false;
        target.tabIndex = -1;
        target.focus({preventScroll:true});
        target.scrollIntoView({block:target.clientHeight > $("#chat-scroll").clientHeight ? "start" : "center"});
      }
      if (!prepare) return;
      if (message.superseded_by) return showToast("这条回答已归入编辑历史，请核对当前对话。", true);
      const version = stamp();
      const result = await api(path(message.id, "note"));
      if (version !== stamp()) return;
      if (result.record?.updated_at !== note.updated_at) return showToast("复盘记录已变化，请重新打开。", true);
      review({kind:"message", id:message.id, text:message.content}, reviewFocus(note));
    }

    function card(note) {
      const stage = note.archived ? "原回答已归入编辑历史" : note.outcome ? "已记录结果" : note.choice ? "已做选择" : "待复盘";
      const lines = [["我的选择", note.choice], ["实际结果", note.outcome], ["变化", note.change]];
      const details = lines.filter(([, value]) => value).flatMap(([label, value]) =>
        [el("dt", {text:label}), el("dd", {text:value, dir:"auto"})]);
      const remove = () => openForm("删除这条复盘记录？", [], "删除记录",
        () => save(note.message_id, "note", note, null), "原对话和回答会保留。删除的记录无法撤销。");
      return el("article", {class:"card decision-note"}, [
        el("small", {text:stage + " · " + dateText(note.updated_at)}),
        el("h2", {text:note.title, dir:"auto"}),
        details.length ? el("dl", {}, details) : null,
        el("div", {class:"card-footer"}, [
          button("查看原回答", () => revisit(note), "text-button"),
          el("div", {}, [
            button("删除", remove, "text-button"),
            button("修改记录", () => edit(note.message_id, note)),
            note.archived ? null : button("带入审查…", () => revisit(note, true), "button primary"),
          ]),
        ]),
      ]);
    }
    async function page() {
      const before = stamp();
      const head = heading("决策复盘", "记录自己的选择和结果。选择「带入审查」可先核对内容，确认后才发给模型。");
      const group = el("div", {class:"decision-notes"});
      const more = button("加载更多", () => load(number + 1));
      let number = 0;
      const shown = new Set();
      async function load(n) {
        const data = await api("/api/decision-notes?page=" + n);
        if (before !== stamp()) return;
        number = n;
        for (const note of data.notes) {
          if (!shown.has(note.id)) group.append(card(note));
          shown.add(note.id);
        }
        more.hidden = !data.has_more;
      }
      await load(1);
      return shown.size ? [head, group, more] : [head, empty("还没有复盘记录",
        "在回答下方点击书签图标。可以先收藏，等有结果了再回来记录。")];
    }
    return {page, controls};
  }
  window.RoundtableJournal = {create, attachAnswers, reviewFocus};
})();
