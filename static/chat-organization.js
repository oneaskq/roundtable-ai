// Organising a chat never opens it, submits a draft or changes its model scope.
(() => {
  "use strict";
  function create({$, el, api, state, openForm, showToast, renderList, refresh, renderProjectChoices, afterForm}) {
    const dialog = $("#chat-actions");
    const sidebar = $("#sidebar");
    const mobile = matchMedia("(max-width:760px)");
    let selected, anchor, saving = false;
    const buttons = [...dialog.querySelectorAll("button[data-action]")];
    const changes = new Map();

    // A poll can already be in flight when the user edits a chat. Merge just
    // the acknowledged fields, so the reply, sources and cases still arrive.
    // Django serializes these timestamps in UTC at microsecond precision.
    function reconcile(chat) {
      const edit = changes.get(chat?.id);
      if (!edit || !chat.updated_at || chat.updated_at >= edit.at) return;
      Object.assign(chat,edit.fields);
      if (chat.updated_at === edit.before) chat.updated_at = edit.at;
    }

    function wrap(link, chat) {
      const more = el("button", {type:"button", class:"conversation-tools", "aria-haspopup":"dialog",
        "aria-controls":dialog.id, "aria-label":"整理「" + chat.title + "」", title:"整理对话"});
      more.append($("#conversation-menu > summary svg").cloneNode(true));
      return el("div",{class:"conversation-row",dataset:{chatId:chat.id}},[link, more]);
    }

    function place() {
      if (!dialog.open || mobile.matches || !anchor?.isConnected) {
        dialog.style.removeProperty("left");
        dialog.style.removeProperty("top");
        return;
      }
      const rect = anchor.getBoundingClientRect();
      const left = rect.right + 6 + dialog.offsetWidth < innerWidth ?
        rect.right + 6 : rect.left - dialog.offsetWidth - 6;
      const clamp = (value, max) => Math.max(8, Math.min(value, max - 8)) + "px";
      dialog.style.left = clamp(left, innerWidth - dialog.offsetWidth);
      dialog.style.top = clamp(rect.top - 6, innerHeight - dialog.offsetHeight);
    }

    function show(item, target) {
      if (!item || saving || dialog.open || !state.user) return;
      selected = {id:item.id, title:item.title, pinned:Boolean(item.pinned), project_id:item.project_id || null,
        group:target.closest(".project-group")?.dataset.id, fromHeader:!sidebar.contains(target)};
      anchor = target;
      anchor.closest(".conversation-row")?.classList.add("organizing");
      $("#chat-actions-title").textContent = selected.title;
      $("#pin-title").textContent = selected.pinned ? "取消置顶" : "置顶对话";
      $("#move-title").textContent = selected.project_id ? "更改所属项目" :
        state.projects.length ? "移入项目" : "新建项目并移入";
      $("#chat-actions-error").hidden = true;
      dialog.showModal();
      place();
      buttons[0].focus({preventScroll:true});
    }

    function focusAfterChange(item) {
      const rows = [...sidebar.querySelectorAll(".conversation-row")].filter(row =>
        row.dataset.chatId === item.id && !row.closest("details:not([open]),[hidden]") && row.getClientRects().length);
      const row = rows.find(node => node.closest(".project-group")?.dataset.id === item.group) || rows[0];
      if (!item.fromHeader && !sidebar.inert && row) {
        row.querySelector(".conversation-tools").focus({preventScroll:true});
        row.scrollIntoView({block:"nearest"});
      } else if (!$("#main-content").inert && !$("#conversation-heading").hidden) {
        $("#conversation-menu > summary").focus({preventScroll:true});
      } else if (!sidebar.inert) {
        $("#new-conversation").focus({preventScroll:true});
      }
    }

    async function update(item, field, value) {
      if (item[field] === value) return;
      const previous = field === "new_project" ? item.project_id : item[field];
      const result = await api("/api/conversations/" + encodeURIComponent(item.id),
        {method:"PATCH",body:{[field]:value,previous}});
      const chat = result.conversation;
      if (result.project && !state.projects.some(project => project.id === result.project.id))
        state.projects.unshift(result.project);
      // Keep the active thread, in-flight answers, attachments and drafts intact.
      const fields = {title:chat.title, project_id:chat.project_id, pinned:chat.pinned};
      const last = changes.get(item.id);
      const before = last && last.at === result.previous_updated_at ? last.before : result.previous_updated_at;
      changes.set(item.id,{fields,before,at:chat.updated_at});
      if (state.conversation?.id === item.id) {
        Object.assign(state.conversation, fields);
        // Do not acknowledge unseen edits made in a different tab.
        if (state.conversation.updated_at === result.previous_updated_at) state.conversation.updated_at = chat.updated_at;
        $("#conversation-title").textContent = $("#menu-chat-title").textContent = chat.title;
      }
      if (state.conversation?.id === item.id || result.project) renderProjectChoices();
      state.workspaceVersion++;
      // The server orders pinned chats by pin time, others by last modification.
      // Use the acknowledged row, avoiding two more round trips per edit.
      const links = state.conversations.filter(row => row.id !== item.id);
      if (field === "pinned" && value) $("#sidebar-pinned").open = true;
      if (field === "pinned" && !value) $("#sidebar-chats").open = true;
      const index = fields.pinned ? (item.pinned ? state.conversations.findIndex(row => row.id === item.id) : 0)
        : links.filter(row => row.pinned).length;
      links.splice(Math.max(0,index),0,{id:item.id,...fields});
      state.conversations = links;
      renderList();
    }

    async function choose(action) {
      if (!selected || saving || !state.user) return;
      const item = selected;
      if (action === "pin") {
        saving = true;
        buttons.forEach(button => {button.disabled = true;});
        try {
          await update(item,"pinned",!item.pinned);
          dialog.close();
          focusAfterChange(item);
          showToast(item.pinned ? "已取消置顶" : "对话已置顶");
        } catch (error) {
          $("#chat-actions-error").textContent = error.message;
          $("#chat-actions-error").hidden = false;
          if (error.status === 409 || error.status === 404) void refresh().catch(() => {});
        } finally {
          saving = false;
          buttons.forEach(button => {button.disabled = false;});
          place();
        }
        return;
      }
      dialog.close();
      const rename = action === "rename";
      const create = !rename && !state.projects.length && !item.project_id;
      const field = rename || create ?
        {name:"title",label:rename ? "对话名称" : "新项目名称",value:rename ? item.title : "",autocomplete:"off"} :
        {name:"project",label:"所属项目",value:item.project_id || "",required:false,
          choices:[["","不归入项目"], ...state.projects.map(project=>[project.id,project.title])]};
      const title = rename ? "重命名对话" : create ? "新建项目并移入" : "移动对话";
      openForm(title, [field], create ? "创建并移入" : "保存", async values => {
        const value = rename || create ? values.title.trim() : values.project || null;
        if ((rename || create) && (!value || Array.from(value).length > 120)) throw new Error("请输入 1 到 120 个字符。");
        try {
          await update(item, rename ? "title" : create ? "new_project" : "project_id", value);
        } catch (error) {
          if (error.status === 409 || error.status === 404) void refresh().catch(() => {});
          throw error;
        }
        afterForm(() => {
          focusAfterChange(item);
          showToast(rename ? "对话名称已保存" : "所属项目已保存");
        });
      }, rename ? null : item.title);
      const input = $("#dialog-fields [name]");
      input.focus();
      if (rename) input.select();
    }

    sidebar.addEventListener("click", e => {
      const target = e.target.closest(".conversation-tools");
      if (!target) return;
      const id = target.closest(".conversation-row").dataset.chatId;
      show(state.conversations.find(chat=>chat.id === id),target);
    });
    $("#organize-current").addEventListener("click", () => {
      $("#conversation-menu").open = false;
      show(state.conversation,$("#conversation-menu > summary"));
    });
    for (const button of buttons) button.addEventListener("click",()=>choose(button.dataset.action));
    dialog.addEventListener("keydown", event => {
      if (!["ArrowDown","ArrowUp","Home","End"].includes(event.key)) return;
      event.preventDefault();
      const at = buttons.indexOf(document.activeElement);
      const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length-1 :
        (at + (event.key === "ArrowUp" ? -1 : 1) + buttons.length) % buttons.length;
      buttons[next].focus();
    });
    dialog.addEventListener("cancel",e=>{if (saving) e.preventDefault();});
    dialog.addEventListener("click",e=>{
      if (saving) return;
      const rect=dialog.getBoundingClientRect();
      if (e.target === dialog && (e.clientX < rect.left || e.clientX > rect.right ||
          e.clientY < rect.top || e.clientY > rect.bottom)) dialog.close();
    });
    $("#chat-actions-close").addEventListener("click",()=>{if(!saving) dialog.close();});
    dialog.addEventListener("close",()=>{
      if (dialog.open) return;
      anchor?.closest(".conversation-row")?.classList.remove("organizing");
      selected = anchor = null;
      $("#chat-actions-title").textContent = "";
    });
    window.addEventListener("resize",()=>{if(dialog.open) place();});
    return {wrap, reconcile, reset:() => changes.clear()};
  }
  window.RoundtableOrganization = {create};
})();
