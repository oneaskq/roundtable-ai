(() => {
  "use strict";

  function create({state, $, api, csrfToken, resizeComposer, renderModelControls, roundOptions, applyRoundOptions,
                   readText = () => $("#message-input").value, writeText = value => { $("#message-input").value = value; }}) {
    // Duplicated tabs inherit sessionStorage but must use distinct writer identities.
    const writer = crypto.randomUUID();
    let sequence = 0;
    let ready = false;
    const drafts = new Map();
    const revisions = new Map();
    const conflicts = new Map();
    const pending = new Map();
    const saving = new Map();
    const timers = new Map();
    const activeKey = () => state.conversation?.id || "new";
    const canSync = edit => !window.RoundtableText.tooLong(edit.payload.content, window.RoundtableText.messageLimit);
    const storageKey = (userId, key) => `roundtable:pending-draft:${userId}:${key}`;

    // An unsent first message has no conversation ID yet. Keep its settings in
    // this tab, bound to the pending write or its acknowledged revision.
    const optionsKey = userId => `roundtable:draft-options:${userId}`;
    function newDraftVersion() {
      const edit = pending.get("new")?.payload;
      return edit ? `${edit.writer_id}:${edit.sequence}` : revisions.get("new");
    }

    function storedOptions() {
      try {
        const saved = JSON.parse(sessionStorage.getItem(optionsKey(state.user.id)));
        if (saved?.version && saved.version === newDraftVersion()) return saved.options;
      } catch { /* Missing or corrupt storage leaves the defaults in place. */ }
      return null;
    }

    function rememberOptions(options) {
      if (!state.user) return;
      try {
        const key = optionsKey(state.user.id);
        const version = newDraftVersion();
        if (options && version && drafts.get("new")?.text) {
          sessionStorage.setItem(key, JSON.stringify({version, options}));
        } else sessionStorage.removeItem(key);
      } catch { /* Draft sync still works without browser storage. */ }
    }

    function persist(key, edit) {
      try { sessionStorage.setItem(storageKey(edit.userId, key), JSON.stringify(edit.payload)); }
      catch { /* Server save remains available. */ }
    }

    function discardStored(key, edit) {
      try {
        const name = storageKey(state.user.id, key);
        if (edit) {
          const saved = JSON.parse(sessionStorage.getItem(name) || "null");
          if (saved?.writer_id !== edit.payload.writer_id || saved?.sequence !== edit.payload.sequence) return;
        }
        sessionStorage.removeItem(name);
      } catch { /* Storage may be unavailable. */ }
    }

    function clearStorage(userId) {
      try {
        sessionStorage.removeItem(optionsKey(userId));
        const prefix = storageKey(userId, "");
        for (let index = sessionStorage.length - 1; index >= 0; index--) {
          const key = sessionStorage.key(index);
          if (key?.startsWith(prefix) || key?.startsWith(`roundtable:draft-seq:${userId}:`)) sessionStorage.removeItem(key);
        }
      } catch { /* Browser storage may be unavailable. */ }
    }

    function status(text = "") {
      const node = $("#draft-status");
      if (!node) return;
      node.textContent = text;
      node.hidden = !text;
    }

    function renderConflict() {
      const panel = $("#draft-conflict");
      if (!panel) return;
      const key = activeKey();
      panel.hidden = !conflicts.has(key);
      if (panel.hidden) { $("#draft-conflict-preview").textContent = ""; return; }
      const other = conflicts.get(key);
      const project = state.projects.find(item => item.id === other?.project_id);
      const location = key === "new" ? (project?.title || "未归入项目") + "\n" : "";
      $("#draft-conflict-preview").textContent = location + (other?.content || "（空草稿）");
    }

    function restore() {
      const draft = drafts.get(activeKey());
      writeText(draft?.text || "");
      if (!state.conversation) {
        $("#composer-project").value = draft?.project || "";
        applyRoundOptions?.(draft?.text ? storedOptions() : null);
      }
      resizeComposer();
      renderConflict();
    }

    function cancelTimer(key) {
      clearTimeout(timers.get(key));
      timers.delete(key);
    }

    function schedule(key, delay) {
      cancelTimer(key);
      if (!conflicts.has(key)) timers.set(key, setTimeout(() => { void flush(key); }, delay));
    }

    function remove(key) {
      cancelTimer(key);
      drafts.delete(key);
      pending.delete(key);
      revisions.delete(key);
      conflicts.delete(key);
      discardStored(key);
    }

    function reset() {
      ready = false;
      for (const timer of timers.values()) clearTimeout(timer);
      for (const map of [timers, drafts, pending, revisions, conflicts, saving]) map.clear();
      renderConflict();
      status();
    }

    function queue(key, draft) {
      if (!state.user || !ready) return;
      const previous = pending.get(key);
      const payload = {
        conversation_id: key === "new" ? null : key,
        project_id: key === "new" ? draft.project || null : null,
        content: draft.text,
        writer_id: writer,
        sequence: ++sequence,
        base_revision: previous ? previous.payload.base_revision : revisions.get(key) || null,
      };
      const edit = {userId: state.user.id, payload};
      pending.set(key, edit);
      persist(key, edit);
      if (key === "new") rememberOptions(draft.text ? roundOptions?.() : null);
      // Keep an oversize edit bound to the same base revision in this tab.
      // It must not replace a valid server copy, even on pagehide or reload.
      if (canSync(edit)) schedule(key, 400);
      else cancelTimer(key);
    }

    function remember() {
      if (!state.user || !ready) return;
      const key = activeKey();
      const draft = {text: readText(), project: state.conversation ? "" : $("#composer-project").value};
      const prior = drafts.get(key);
      if ((!prior && !draft.text && !draft.project) || (prior?.text === draft.text && prior?.project === draft.project)) return;
      drafts.set(key, draft);
      queue(key, draft);
    }

    function forget(key, expectedText) {
      const draft = drafts.get(key);
      if (!draft || (expectedText !== undefined && draft.text !== expectedText)) return;
      drafts.delete(key);
      queue(key, {text: "", project: ""});
    }

    function resolveConflict(useLocal) {
      const key = activeKey();
      if (!conflicts.has(key)) return;
      const other = conflicts.get(key);
      conflicts.delete(key);
      revisions.set(key, other?.updated_at || null);
      const edit = pending.get(key);
      pending.delete(key);
      if (useLocal) {
        queue(key, drafts.get(key) || {text: "", project: ""});
        void flush(key);
        renderConflict();
      } else {
        discardStored(key, edit);
        drafts.set(key, {text: other?.content || "", project: other?.project_id || ""});
        if (key === "new") rememberOptions(null);
        restore();
        renderModelControls();
      }
      $("#message-input").focus();
    }

    function rebase(key, revision) {
      const latest = pending.get(key);
      latest.payload.base_revision = revision;
      persist(key, latest);
    }

    async function save(key, edit) {
      const version = state.authVersion;
      const current = () => state.authVersion === version && state.user?.id === edit.userId && pending.has(key);
      try {
        const result = await api("/api/drafts", {method: "POST", body: edit.payload});
        if (!current()) return;
        if (!result.saved || !result.revision) throw new Error("无法确认草稿版本。");
        revisions.set(key, result.revision);
        if (pending.get(key) === edit) {
          const settings = key === "new" && storedOptions();
          discardStored(key, edit);
          pending.delete(key);
          // The user may already be editing another conversation. Migrate only
          // the acknowledged write's settings, never read live controls here.
          if (settings) rememberOptions(settings);
        } else rebase(key, result.revision);
        if (!pending.size) status();
      } catch (error) {
        if (!current()) return;
        if (error.code !== "draft_conflict") {
          status("草稿暂未保存，请检查网络；系统会继续尝试保存。");
          if (pending.get(key) === edit) schedule(key, 5000);
          return;
        }
        const other = error.draft;
        // A previous save from this document may have succeeded just before its response was lost.
        if (other && other.writer_id === edit.payload.writer_id && other.sequence < edit.payload.sequence && "base_revision" in edit.payload) {
          rebase(key, other.updated_at);
          schedule(key, 0);
          return;
        }
        conflicts.set(key, other);
        cancelTimer(key);
        status();
        renderConflict();
      }
    }

    async function drain(key) {
      const version = state.authVersion;
      let edit = pending.get(key);
      while (edit && canSync(edit) && state.authVersion === version && state.user?.id === edit.userId && !conflicts.has(key)) {
        cancelTimer(key);
        await save(key, edit);
        if (pending.get(key) === edit) break;
        edit = pending.get(key);
      }
    }

    async function flush(key) {
      if (saving.has(key)) return saving.get(key);
      const request = drain(key);
      saving.set(key, request);
      try { await request; }
      finally { if (saving.get(key) === request) saving.delete(key); }
    }

    function flushAll() {
      return Promise.all([...pending.keys()].map(flush));
    }

    function restorePending(userId) {
      // Replay each unacknowledged payload with its original base, even after another tab has saved.
      try {
        const prefix = storageKey(userId, "");
        for (let index = 0; index < sessionStorage.length; index++) {
          const name = sessionStorage.key(index);
          if (!name?.startsWith(prefix)) continue;
          let payload;
          try { payload = JSON.parse(sessionStorage.getItem(name)); }
          catch { continue; }
          if (typeof payload?.content !== "string") continue;
          const key = name.slice(prefix.length);
          drafts.set(key, {text: payload.content, project: payload.project_id || ""});
          pending.set(key, {userId, payload});
        }
      } catch { /* The server copy still works. */ }
    }

    async function load() {
      const userId = state.user.id;
      const version = state.authVersion;
      let data, readError;
      try { data = await api("/api/drafts?include_cleared=1"); }
      catch (error) { readError = error; }
      if (state.user?.id !== userId || state.authVersion !== version) return;
      drafts.clear();
      revisions.clear();
      if (data?.drafts && !Array.isArray(data.drafts)) {
        ready = false;
        status("暂时无法读取或保存草稿，请检查网络后刷新。");
        return;
      }
      for (const item of data?.drafts || []) {
        const key = item.conversation_id || "new";
        revisions.set(key, item.updated_at);
        if (item.content || item.project_id) drafts.set(key, {text: item.content, project: item.project_id || ""});
      }
      restorePending(userId);
      if (readError?.status === 404) {
        ready = false;
        status("草稿更新需要重启圆桌服务后生效，当前输入不会自动保存。");
        return;
      }
      ready = true;
      if (readError) {
        status("暂时无法读取服务器草稿。此页的输入会在连接恢复后同步。");
        for (const key of pending.keys()) schedule(key, 5000);
        return;
      }
      await flushAll();
    }

    function saveOnPageHide() {
      remember();
      for (const [key, edit] of pending) {
        if (edit.userId !== state.user?.id || conflicts.has(key) || !canSync(edit)) continue;
        void fetch("/api/drafts", {method: "POST", credentials: "same-origin", keepalive: true,
          headers: {"Content-Type": "application/json", "X-CSRFToken": csrfToken()}, body: JSON.stringify(edit.payload)}).catch(() => {});
      }
    }

    return {load, text: key => drafts.get(key)?.text, remember, rememberOptions, forget, restore, flushAll,
      resolveConflict, remove, reset, clearStorage, saveOnPageHide};
  }

  window.RoundtableDrafts = {create};
})();
