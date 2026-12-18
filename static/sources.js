"use strict";

// Reference text is always rendered as text. Loading a source never starts AI.
(() => {
  const make = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const safeLink = (value) => {
    try {
      const url = new URL(value);
      return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
    } catch { return null; }
  };
  const number = (value) => Number.isFinite(Number(value)) ? Number(value).toLocaleString("zh-CN") : "0";
  const maxSlideNotes = 20;
  const slideCount = (meta) => meta?.format === "pptx" && Number.isInteger(meta.slide_count) &&
    meta.slide_count > 0 ? meta.slide_count : 0;

  function presentationNotes(meta, content) {
    const pages = slideCount(meta);
    const checks = Array.isArray(meta.presentation_checks) ? meta.presentation_checks.filter(check =>
      Number.isInteger(check?.slide) && check.slide > 0 && check.slide <= pages &&
      typeof check.message === "string" && check.message.trim()).slice(0, maxSlideNotes) : [];
    if (!checks.length) return make("p", "source-preview-meta", "暂无逐页提示，请对照原文件核实版式。");

    // A slide may itself contain a page marker. Only link hints to pages
    // if every boundary is unambiguous. Keep the extracted text unchanged.
    const text = content.textContent;
    const marks = Array.from(text.matchAll(/^【第 (\d+) 页】$/gm));
    const headings = [];
    if (marks.length === pages && marks[0].index === 0 && marks.every((match, i) => Number(match[1]) === i + 1)) {
      content.replaceChildren();
      marks.forEach((match, i) => {
        const heading = make("strong", "source-slide", match[0]);
        heading.tabIndex = -1;
        content.append(heading, text.slice(match.index + match[0].length, marks[i + 1]?.index));
        headings.push(heading);
      });
    }
    const total = Number.isInteger(meta.presentation_check_count) ? meta.presentation_check_count : checks.length;
    const count = total > checks.length ? `显示 ${checks.length} / ${number(total)} 条` : `${checks.length} 条`;
    const details = make("details", "source-slide-notes");
    const list = make("ul");
    details.open = true;
    details.append(make("summary", "", "内容与版式提示 · " + count), list);
    for (const {slide, message, engine} of checks) {
      const entry = make("li");
      const target = headings[slide - 1];
      const label = make(target ? "button" : "strong", "", `第 ${slide} 页`);
      if (target) {
        label.type = "button";
        label.title = "查看本页提取的文字";
        label.addEventListener("click", () => {
          target.focus({preventScroll:true});
          target.scrollIntoView({block:"center"});
        });
      }
      entry.append(label, make("span", "", (engine === "SlideAudit" ? "版式 · " : "") + message));
      list.append(entry);
    }
    return details;
  }

  window.RoundtableSources = {
    create({ api, onDraftReady, onReflow, onChange = () => {}, onMutationStart = () => {}, onBusyChange = () => {} }) {
      const byId = (id) => document.getElementById(id);
      const ui = Object.fromEntries([
        "sources-open", "source-chips", "sources-dialog", "sources-close", "sources-done", "sources-description",
        "sources-title", "source-list-heading", "source-dialog-footer", "source-camera", "source-camera-input",
        "source-album", "source-album-input", "sources-library", "source-upload", "source-file", "source-link-toggle", "source-link-form", "source-url", "source-fetch",
        "sources-list", "sources-count", "sources-status", "sources-refresh", "sources-error", "sources-cancel-request",
        "source-paste-toggle", "source-paste-form", "source-paste-name", "source-paste-text", "source-paste-limit", "source-paste-save",
        "source-preview", "source-preview-back", "source-preview-title", "source-preview-meta", "source-preview-link", "source-preview-content",
        "source-correct", "source-correction-form", "source-correction", "source-correction-limit",
        "source-correction-save", "source-correction-cancel",
      ].map((id) => [id, byId(id)]));
      let context = { conversationId: null, revision: null, running: false, blocked: false };
      let sources = [], revision = null, loaded = false, loading = false, busy = false;
      let generation = 0, listSequence = 0, detailSequence = 0, mutationSequence = 0;
      let listController = null, detailController = null, mutationController = null;
      let busySignature = "false:false", previewId = null, deletingId = null;
      let draftId = crypto.randomUUID(), progress = "", photoNote = "", processingPhoto = false;
      let batchSaved = 0, backgroundError = "";
      const pickers = [["source-camera","source-camera-input"],["source-album","source-album-input"],["source-upload","source-file"]];
      const openedFor = new WeakMap();
      // Unsaved corrections live only in this conversation and this page.
      const corrections = new Map();
      const thumbnails = new Map();
      const badge = item => window.RoundtableAttachments.badge(item,thumbnails.get(item.id));
      let editingRevision = "";
      const current = (token) => token === generation && (context.conversationId || context.allowDraft) && !context.blocked;
      const getState = () => ({ revision, sources: sources.map((item) => ({ ...item })), loaded, loading, busy });
      const notifyBusy = () => {
        const signature = `${busy}:${loading}`;
        if (signature !== busySignature) { busySignature = signature; onBusyChange({ busy, loading }); }
      };
      const showError = (text = "") => {
        if (text) ui["sources-dialog"].classList.remove("source-quick");
        ui["sources-error"].textContent = text;
        ui["sources-error"].hidden = !text;
      };
      const editable = () => (context.conversationId || context.allowDraft) && !context.running && !context.blocked && !busy && !loading;
      const addPath = () => context.conversationId ? `/api/conversations/${context.conversationId}/sources`
        : `/api/draft-sources/${draftId}${context.projectId ? "?project=" + encodeURIComponent(context.projectId) : ""}`;
      const sourceLabel = (item) => `${item.name || "未命名材料"} · ${number(item.char_count)} 字符`;
      let copyTools = null;
      const resetPreview = () => {
        detailSequence++; detailController?.abort(); detailController = null; previewId = null;
        copyTools?.remove(); copyTools = null;
        ui["source-preview"].hidden = true; ui["sources-library"].hidden = false;
        ui["source-preview-content"].textContent = ""; ui["source-preview-content"].hidden = false;
        ui["source-correction-form"].hidden = true; ui["source-correction"].value = "";
        ui["source-correct"].hidden = true; editingRevision = "";
        ui["source-preview-title"].textContent = "";
        ui["source-preview-meta"].textContent = ""; ui["source-preview-link"].hidden = true;
        ui["source-preview-link"].removeAttribute("href");
      };

      function render() {
        if (busy || context.running || sources.length || previewId) ui["sources-dialog"].classList.remove("source-quick");
        const selected = sources.filter((item) => item.included);
        ui["sources-open"].disabled = (!context.conversationId && !context.allowDraft) || context.blocked;
        ui["sources-open"].title = "添加或查看参考材料";
        ui["sources-open"].setAttribute("aria-label", selected.length ? `参考材料，已选 ${selected.length} 份` : "添加材料");
        ui["sources-open"].setAttribute("data-selected-count", String(selected.length));
        ui["source-chips"].replaceChildren();
        if (busy || backgroundError) {
          const label = backgroundError ? "材料处理有问题，点此查看" : (progress || "正在处理材料…");
          const activity = make("button", "source-chip pending-source", label);
          activity.type = "button"; activity.title = label;
          activity.addEventListener("click", () => open());
          ui["source-chips"].append(activity);
        }
        for (const item of selected) {
          const chip = make("button", "source-chip");
          const title = item.name || "参考材料";
          const suffix = /^(.+)(\.(?:png|jpe?g|webp|avif|txt|md|csv|json|docx|xlsx|pptx|pdf))$/iu.exec(title);
          const label = make("span","source-chip-title",suffix ? suffix[1] : title);
          if (suffix) label.append(make("span","source-extension",suffix[2]));
          label.dir = "auto";
          chip.append(badge(item),label);
          chip.setAttribute("aria-label",title);
          chip.type = "button"; chip.title = sourceLabel(item); chip.disabled = context.blocked;
          chip.addEventListener("click", () => open(item.id)); ui["source-chips"].append(chip);
        }
        if (selected.length > 3 && !busy && !backgroundError) {
          const remaining = make("button","source-more","+" + (selected.length - 2));
          remaining.type = "button";
          remaining.setAttribute("aria-label","查看已选的 " + selected.length + " 份材料");
          remaining.addEventListener("click",() => open());
          ui["source-chips"].append(remaining);
        }
        ui["source-chips"].hidden = !selected.length && !busy && !backgroundError;
        ui["sources-count"].textContent = sources.length ? `${selected.length} / ${sources.length} 份已选 · ${number(selected.reduce((sum, item) => sum + (Number(item.char_count) || 0), 0))} 字符` : "已添加 0 份";
        ui["sources-title"].textContent = sources.length ? "参考材料" : "添加材料";
        ui["source-list-heading"].hidden = !sources.length && (!context.conversationId || loaded || loading);
        const editing = !ui["source-correction-form"].hidden;
        ui["source-dialog-footer"].hidden = !busy && !loading && (!sources.length || editing);
        ui["source-correct"].disabled = !editable() || sources.length >= 8;
        ui["source-correction"].disabled = !editable();
        ui["source-correction-save"].disabled = !editable();
        ui["source-correction-cancel"].disabled = busy;
        ui["source-preview-back"].disabled = busy;
        ui["source-correct"].title = sources.length >= 8 ? "需空出一份材料的位置" : "";
        if (editing) updateCorrection();
        const status = loading ? "正在读取材料…" : busy ? progress || "正在处理材料…" :
          context.running ? "任务处理期间可预览材料，暂不能更改选择。" :
          sources.length >= 8 ? "已添加 8 份，删除一份后可继续添加。" : sources.length ? photoNote : "";
        ui["sources-status"].textContent = status; ui["sources-status"].hidden = !status;
        for (const [btn] of pickers) ui[btn].disabled = !editable() || sources.length >= 8;
        ui["source-link-toggle"].disabled = !editable() || sources.length >= 8;
        ui["source-paste-toggle"].disabled = !editable() || sources.length >= 8;
        ui["source-paste-save"].disabled = !editable() || sources.length >= 8;
        ui["source-url"].disabled = !editable();
        ui["source-fetch"].disabled = !editable() || sources.length >= 8;
        ui["sources-refresh"].disabled = busy || loading || !context.conversationId || context.blocked;
        ui["sources-cancel-request"].hidden = !busy && !loading;
        ui["sources-cancel-request"].textContent = processingPhoto ? "取消处理" : "停止等待";
        ui["sources-done"].textContent = busy ? "收起" : "完成";
        ui["sources-done"].title = busy ? "收起面板，在当前页面继续处理" : "完成";
        const focusId = document.activeElement?.dataset?.sourceId;
        ui["sources-list"].replaceChildren();
        if (!sources.length && !loading && !busy && context.conversationId && !loaded)
          ui["sources-list"].append(make("p","source-empty","重新载入材料后即可使用。"));
        for (const item of sources) {
          const row = make("div", `source-row${item.included ? "" : " excluded"}`);
          const selectedBox = make("input"); selectedBox.type = "checkbox"; selectedBox.checked = Boolean(item.included);
          selectedBox.dataset.sourceId = item.id; selectedBox.disabled = !editable();
          selectedBox.setAttribute("aria-label", `${item.included ? "本轮不使用" : "本轮使用"}：${item.name || "材料"}`);
          selectedBox.addEventListener("change", () => changeSelection(item, selectedBox.checked));
          const body = make("div", "source-row-body");
          const name = make("button", "source-name", item.name || "未命名材料"); name.type = "button";
          name.addEventListener("click", () => preview(item.id));
          const url = safeLink(item.source_url);
          let origin = item.kind === "web" ? "网页" : item.metadata?.user_corrected ? "用户校正版" :
            item.metadata?.ocr ? "图片识别" : "文件";
          const pages = slideCount(item.metadata);
          if (pages) origin = `演示文稿 · ${pages} 页`;
          if (url) origin = new URL(url).hostname;
          body.append(name, make("span", "source-row-meta", `${origin} · ${number(item.char_count)} 字符${item.included ? "" : " · 本轮未选"}`));
          if (item.metadata?.code_issues) {
            body.append(make("span", "source-row-meta", "代码检查发现问题，点文件名查看。"));
          }
          if (pages && item.metadata.presentation_check_count > 0) {
            const total = item.metadata.presentation_check_count;
            const limit = total > maxSlideNotes ? `前 ${maxSlideNotes} 条` : "";
            body.append(make("span", "source-row-meta", `${number(total)} 条提示，点文件名查看${limit}`));
          }
          if (item.metadata?.incomplete_ocr_pages?.length) {
            body.append(make("span", "source-row-meta", `第 ${item.metadata.incomplete_ocr_pages.join("、")} 页图片文字未识别，请核对原件。`));
          }
          row.append(selectedBox, badge(item), body);
          if (deletingId === item.id) {
            const confirm = make("div", "source-delete-confirm");
            confirm.append(make("span", "source-delete-note", "删除后，历史协作中的来源记录和已生成内容仍保留。"));
            const yes = make("button", "text-button", "确认删除"); yes.type = "button";
            yes.setAttribute("aria-label", `确认删除：${item.name || "材料"}`); yes.disabled = !editable();
            yes.dataset.confirmId = item.id;
            yes.addEventListener("click", () => void mutate(`/api/sources/${encodeURIComponent(item.id)}`, undefined, () => { deletingId = null; }, "DELETE"));
            const cancel = make("button", "text-button", "取消"); cancel.type = "button";
            cancel.disabled = busy; cancel.addEventListener("click", () => {
              deletingId = null; render();
              Array.from(ui["sources-list"].querySelectorAll("button")).find((node) => node.dataset.deleteId === item.id)?.focus();
            });
            confirm.append(yes, cancel); row.append(confirm);
          } else {
            const remove = make("button", "source-remove", "删除"); remove.type = "button"; remove.disabled = !editable();
            remove.setAttribute("aria-label", `删除：${item.name || "材料"}`);
            remove.dataset.deleteId = item.id;
            remove.addEventListener("click", () => {
              deletingId = item.id; render();
              Array.from(ui["sources-list"].querySelectorAll("button")).find((node) => node.dataset.confirmId === item.id)?.focus();
            }); row.append(remove);
          }
          ui["sources-list"].append(row);
        }
        if (focusId) Array.from(ui["sources-list"].querySelectorAll("input")).find((input) => input.dataset.sourceId === focusId)?.focus();
      }

      function apply(data) {
        if (!data || !Array.isArray(data.sources) || typeof data.revision !== "string") throw new Error("材料列表格式无效，请重新载入。");
        sources = data.sources; revision = data.revision; context.revision = revision; loaded = true;
        for (const id of corrections.keys()) {
          if (!sources.some(source => source.id === id)) corrections.delete(id);
        }
        for (const id of thumbnails.keys()) {
          if (!sources.some(source => source.id === id)) thumbnails.delete(id);
        }
        render(); onChange({ ...data, ...getState(), conversationId: context.conversationId });
      }

      async function refresh() {
        if (!context.conversationId || context.blocked || busy) return getState();
        const token = generation, sequence = ++listSequence, conversationId = context.conversationId;
        listController?.abort(); listController = new AbortController();
        const controller = listController;
        loading = true; showError(); render(); notifyBusy();
        try {
          const data = await api(`/api/conversations/${encodeURIComponent(conversationId)}/sources`, { signal: controller.signal });
          if (current(token) && sequence === listSequence) apply(data);
        } catch (error) {
          if (current(token) && sequence === listSequence && error.name !== "AbortError") { loaded = false; showError(error.message || "暂时无法读取材料。"); }
        } finally {
          if (current(token) && sequence === listSequence) { loading = false; listController = null; render(); notifyBusy(); }
        }
        return getState();
      }

      function cancelWaiting(message = true) {
        const saved = busy && batchSaved ? "已添加 " + batchSaved + " 份。" : "";
        listSequence++; mutationSequence++; listController?.abort(); mutationController?.abort();
        listController = null; mutationController = null;
        if (busy && !processingPhoto || loading) loaded = false;
        busy = false; loading = false;
        if (message) {
          showError(saved + (processingPhoto ? "已取消处理这张照片，未上传。" : "已停止等待。重新载入可确认材料是否已保存。"));
        }
        batchSaved = 0;
        processingPhoto = false; progress = "";
        render(); notifyBusy();
      }

      function close() {
        if (!busy) cancelWaiting(false);
        help.open = false;
        resetPreview(); ui["sources-dialog"].close();
        if (!ui["sources-open"].disabled) ui["sources-open"].focus();
      }

      async function open(sourceId = null) {
        if ((!context.conversationId && !context.allowDraft) || context.blocked) return;
        const notice = backgroundError;
        backgroundError = "";
        showError(notice); resetPreview();
        if (!busy && !notice) photoNote = "";
        render();
        const quick = !sourceId && editable() && !sources.length && !notice && !help.open &&
          ui["source-link-form"].hidden && ui["source-paste-form"].hidden;
        dialog.classList.toggle("source-quick", quick);
        dialog.showModal();
        dialog.scrollTop = 0;
        positionPicker();
        if (quick && document.activeElement?.classList.contains("picker-grip")) {
          ui["source-camera"].focus({preventScroll:true});
        }
        const token = generation;
        // setContext already loads the current revision. For a known empty
        // list avoid a second request and a momentarily disabled menu.
        if (!quick || !loaded || !revision || context.revision !== revision) await refresh();
        if (!current(token) || !ui["sources-dialog"].open) return;
        if (notice && !busy) showError(notice);
        else if (sourceId && sources.some((item) => item.id === sourceId)) await preview(sourceId);
      }

      // A corrected copy may be the starting text, but the server always
      // creates a new sibling from the original OCR record and its revision.
      function correctionTarget(id) {
        const meta = sources.find(item => item.id === id)?.metadata;
        if (meta?.ocr) return id;
        if (meta?.user_corrected) {
          return sources.find(item => item.id === meta.corrected_from && item.metadata?.ocr)?.id;
        }
      }
      function updateCorrectButton(id) {
        const target = correctionTarget(id);
        ui["source-correct"].hidden = !target;
        ui["source-correct"].textContent = corrections.has(id) ? "继续校正" :
          target && target !== id ? "再次校正" : "校正文字";
      }

      async function preview(id) {
        if (!context.conversationId || context.blocked) return;
        const token = generation, sequence = ++detailSequence;
        detailController?.abort(); detailController = new AbortController();
        const controller = detailController; previewId = id;
        showError(); ui["sources-library"].hidden = true; ui["source-preview"].hidden = false;
        ui["source-preview-title"].textContent = sources.find((item) => item.id === id)?.name || "参考材料";
        ui["source-preview-meta"].textContent = "正在读取正文…"; ui["source-preview-content"].textContent = "";
        ui["source-preview-link"].hidden = true; ui["source-preview-link"].removeAttribute("href");
        ui["source-preview-back"].focus();
        try {
          const data = await api(`/api/sources/${encodeURIComponent(id)}`, { signal: controller.signal });
          if (!current(token) || sequence !== detailSequence || previewId !== id) return;
          const item = data.source;
          if (!item || typeof item.content !== "string") throw new Error("材料正文格式无效。");
          ui["source-preview-title"].textContent = item.name || "参考材料";
          ui["source-preview-content"].textContent = item.content;
          updateCorrectButton(id);
          const pages = slideCount(item.metadata);
          const scope = item.metadata?.scope || (item.kind === "web" ? "网页正文" : "提取的文字");
          const size = number(item.char_count ?? Array.from(item.content).length);
          ui["source-preview-meta"].textContent = `${pages ? `PPTX · ${pages} 页 · ` : ""}${size} 字符 · ${scope}`;
          if (pages || window.RoundtableCopies.supports(item.metadata?.format)) {
            copyTools = make("div");
            if (pages) copyTools.append(presentationNotes(item.metadata, ui["source-preview-content"]));
            const signal = controller.signal;
            const active = () => !signal.aborted && previewId === id && dialog.open && !context.blocked;
            const previewRevision = revision;
            const onUseCopy = ({blob, proof}) => {
              if (!active() || !editable()) {
                showError("当前暂不能切换材料，请等任务结束或刷新材料列表。"); return false;
              }
              const body = new FormData();
              body.append("file", blob, item.name);
              body.append("revision", previewRevision);
              body.append("use_instead_of", item.id);
              body.append("copy_proof", proof);
              return mutate(addPath(), body, next => {
                if (!active()) return;
                resetPreview();
                void preview(next.id);
              });
            };
            copyTools.append(window.RoundtableCopies.controls({item, make, api, signal, active, onReflow, onUseCopy}));
            ui["source-preview-meta"].after(copyTools);
          }
          const url = safeLink(item.source_url);
          if (url) { ui["source-preview-link"].href = url; ui["source-preview-link"].hidden = false; }
          if (correctionTarget(id) && sources.length >= 8) ui["source-preview-meta"].textContent += " 校正版需空出一份材料的位置。";
        } catch (error) {
          if (current(token) && sequence === detailSequence && error.name !== "AbortError") { ui["source-preview-meta"].textContent = "正文未能载入"; showError(error.message || "暂时无法读取正文。"); }
        }
      }

      async function mutate(path, body, afterSave, method = "POST", errorPrefix = "") {
        if (!editable()) return;
        const token = generation, sequence = ++mutationSequence, conversationId = context.conversationId;
        const previousFocus = document.activeElement, previousSourceId = previousFocus?.dataset?.sourceId;
        listSequence++; listController?.abort(); listController = null; loading = false;
        mutationController = new AbortController(); const controller = mutationController;
        busy = true; backgroundError = ""; showError(); render(); onMutationStart(); notifyBusy();
        try {
          if (typeof body === "function") {
            body = await body(controller.signal);
            if (!current(token) || sequence !== mutationSequence || controller.signal.aborted || context.running) return;
          }
          const result = await api(path, { method, body, signal: controller.signal });
          if (!current(token) || sequence !== mutationSequence) return;
          if (!context.conversationId && result.conversation) {
            context.conversationId = result.conversation.id;
            context.revision = result.revision;
            onDraftReady(result.conversation);
          }
          const data = Array.isArray(result.sources) ? result : await api(`/api/conversations/${encodeURIComponent(conversationId)}/sources`, { signal: controller.signal });
          if (!current(token) || sequence !== mutationSequence) return;
          apply(data); afterSave?.(result.source); return true;
        } catch (error) {
          if (current(token) && sequence === mutationSequence && error.name !== "AbortError") {
            if (!processingPhoto) loaded = false;
            const message = errorPrefix + (error.message || "材料未能保存，请重新载入确认。");
            if (!ui["sources-dialog"].open) backgroundError = message;
            showError(message);
          }
        } finally {
          if (current(token) && sequence === mutationSequence) {
            busy = false; processingPhoto = false; batchSaved = 0; progress = "";
            mutationController = null; render(); notifyBusy();
            if (ui["sources-dialog"].open) {
              const target = previousSourceId ? Array.from(ui["sources-list"].querySelectorAll("input")).find((input) => input.dataset.sourceId === previousSourceId) : previousFocus;
              if (target?.isConnected && !target.disabled) target.focus();
              else if (method === "DELETE") ui["source-upload"].focus();
            }
          }
        }
      }

      function changeSelection(item, included) {
        return mutate(`/api/sources/${encodeURIComponent(item.id)}`, { included });
      }

      function setContext(next) {
        const incoming = { conversationId: next?.conversationId || null, revision: next?.revision ?? null,
          running: Boolean(next?.running), blocked: Boolean(next?.blocked), allowDraft: Boolean(next?.allowDraft),
          projectId: next?.projectId || null };
        const switched = incoming.conversationId !== context.conversationId || (!incoming.conversationId &&
          (incoming.allowDraft !== context.allowDraft || incoming.projectId !== context.projectId));
        const unblocked = context.blocked && !incoming.blocked;
        const changed = incoming.revision !== null && incoming.revision !== context.revision;
        if (switched || incoming.blocked && !context.blocked) {
          generation++; listSequence++; detailSequence++; mutationSequence++;
          listController?.abort(); detailController?.abort(); mutationController?.abort();
          listController = null; detailController = null; mutationController = null;
          sources = []; revision = null; loaded = false; loading = false; busy = false; deletingId = null;
          showError(); resetPreview(); ui["sources-dialog"].close();
          for (const [,id] of pickers) ui[id].value = "";
          progress = ""; photoNote = ""; processingPhoto = false;
          batchSaved = 0; backgroundError = ""; corrections.clear(); thumbnails.clear();
          ui["source-url"].value = "";
          ui["source-link-form"].hidden = true; ui["source-link-toggle"].setAttribute("aria-expanded", "false");
          ui["source-paste-form"].hidden = true; ui["source-paste-toggle"].setAttribute("aria-expanded", "false");
          ui["source-paste-text"].value = ""; ui["source-paste-name"].value = ""; updatePasteLimit();
          draftId = crypto.randomUUID();
        }
        context = incoming; render(); notifyBusy();
        if (context.conversationId && !context.blocked && (switched || changed || unblocked) && !busy) void refresh();
      }

      ui["sources-open"].addEventListener("click", () => open());
      ui["sources-close"].addEventListener("click", close); ui["sources-done"].addEventListener("click", close);
      ui["sources-refresh"].addEventListener("click", () => refresh());
      ui["sources-cancel-request"].addEventListener("click", () => cancelWaiting());
      const dialog = ui["sources-dialog"];
      window.RoundtableAttachments.bindPickerDismiss(dialog, close);
      const help = dialog.querySelector(".source-help");
      function positionPicker() {
        if (dialog.open && dialog.classList.contains("source-quick")) {
          window.RoundtableAttachments.placeMenu(dialog, byId("composer"));
        }
      }
      window.addEventListener("resize", positionPicker);
      window.visualViewport?.addEventListener("resize", positionPicker);
      window.visualViewport?.addEventListener("scroll", positionPicker);
      help.addEventListener("toggle", () => { if (help.open) dialog.classList.remove("source-quick"); });
      dialog.addEventListener("keydown", event => {
        if (!dialog.classList.contains("source-quick") || !["ArrowDown","ArrowUp","ArrowLeft","ArrowRight"].includes(event.key)) return;
        const sideways = event.key === "ArrowLeft" || event.key === "ArrowRight";
        if (sideways && !event.target.closest(".source-add-actions")) return;
        const targets = sideways ? ".source-action:enabled" : "button:enabled:not(.picker-grip), summary";
        const choices = [...dialog.querySelectorAll(targets)].filter(item => item.offsetWidth);
        if (!choices.length) return;
        event.preventDefault();
        const next = choices.indexOf(document.activeElement) + (event.key === "ArrowDown" || event.key === "ArrowRight" ? 1 : -1);
        choices[(next + choices.length) % choices.length].focus();
      });

      async function addFiles(input) {
        const files = Array.from(input.files || []);
        const requested = openedFor.get(input); openedFor.delete(input);
        input.value = "";
        if (!files.length || !editable() || !dialog.open || requested !== undefined && requested !== generation) return;
        return uploadFiles(files, input !== ui["source-file"]);
      }
      // A confirmed visitor draft may only enter the still-current new chat.
      // Paste and drop can also name the active chat. Recheck after refreshing
      // its source list, and never continue on an unknown or changed list.
      async function importFiles(files, conversationId = null) {
        if (!files.length || !editable() || context.conversationId !== conversationId || !context.allowDraft) return;
        const token = generation;
        await open();
        if (current(token) && editable() && dialog.open && context.conversationId === conversationId &&
            (!conversationId || loaded)) return uploadFiles(files, false);
      }
      async function uploadFiles(files, photosOnly) {
        const attachments = window.RoundtableAttachments;
        showError(); photoNote = "";
        if (sources.length + files.length > 8) {
          showError("每个对话最多 8 份材料，这次还可以添加 " + (8 - sources.length) + " 份。"); return;
        }
        for (const file of files) {
          const problem = attachments.validate(file,photosOnly);
          if (problem) { showError(file.name + " · " + problem); return; }
        }
        const token = generation;
        let resized = false;
        for (const [index,file] of files.entries()) {
          if (!current(token) || !editable()) return;
          const prefix = files.length > 1 ? (index + 1) + " / " + files.length + "  " : "";
          const image = attachments.isImage(file);
          let photo;
          const reading = prefix + (image ? "正在识别图片文字…" : "正在提取文件文字…");
          batchSaved = index;
          processingPhoto = image;
          progress = processingPhoto ? prefix + "正在本机处理照片…" : reading;
          const saved = await mutate(addPath(),async signal => {
            const prepared = await attachments.prepare(file,signal);
            if (signal.aborted || !current(token)) return;
            if (image) photo = prepared;
            resized ||= prepared !== file;
            processingPhoto = false; progress = reading; render();
            const body = new FormData(); body.append("file",prepared);
            return body;
          }, source => {
            if (photo && source?.id) thumbnails.set(source.id,attachments.thumbnail(photo));
            if (image) photoNote = (resized ? "已在本机处理照片。" : "") + "已提取图片文字，点击材料名称核对数字和姓名。";
          }, "POST", (index ? "已添加 " + index + " 份。" : "") + file.name + " · ");
          if (!saved || !current(token)) return;
        }
      }
      for (const [action,name] of pickers) {
        const input = ui[name];
        ui[action].addEventListener("click", () => {
          if (!editable() || sources.length >= 8) return;
          openedFor.set(input,generation);
          // Keep the synchronous user activation required by mobile pickers.
          input.click();
        });
        input.addEventListener("change",() => void addFiles(input));
        input.addEventListener("cancel",() => openedFor.delete(input));
      }
      function toggleExtra(kind) {
        if (!editable()) return;
        dialog.classList.remove("source-quick");
        const other = kind === "paste" ? "link" : "paste";
        ui["source-" + other + "-form"].hidden = true;
        ui["source-" + other + "-toggle"].setAttribute("aria-expanded","false");
        const panel = ui["source-" + kind + "-form"];
        panel.hidden = !panel.hidden;
        ui["source-" + kind + "-toggle"].setAttribute("aria-expanded",String(!panel.hidden));
        showError();
        if (!panel.hidden) ui[kind === "paste" ? "source-paste-text" : "source-url"].focus();
      }
      function updatePasteLimit() {
        const input = ui["source-paste-text"];
        const size = window.RoundtableText.count(input.value);
        const over = size > 12000;
        input.setAttribute("aria-invalid", String(over));
        ui["source-paste-limit"].textContent = over ? "超过 " + number(size - 12000) + " 字符，请拆分后添加。" :
          size ? number(size) + " / 12,000 字符" : "每份最多 12,000 字符";
        return !over;
      }
      ui["source-paste-text"].addEventListener("input", updatePasteLimit);
      ui["source-paste-toggle"].addEventListener("click", () => toggleExtra("paste"));
      ui["source-paste-form"].addEventListener("submit", (event) => {
        event.preventDefault(); if (!editable()) return;
        if (!updatePasteLimit()) { ui["source-paste-text"].focus(); return; }
        const content = ui["source-paste-text"].value;
        if (!content.trim()) { showError("请先粘贴要引用的文字。"); return; }
        const name = ui["source-paste-name"].value.trim() || "粘贴的材料";
        const body = new FormData();
        body.append("file", new Blob([content], {type:"text/plain;charset=utf-8"}), name + ".txt");
        void mutate(addPath(), body, () => {
          ui["source-paste-text"].value = ""; ui["source-paste-name"].value = ""; updatePasteLimit();
          ui["source-paste-form"].hidden = true; ui["source-paste-toggle"].setAttribute("aria-expanded", "false");
        });
      });
      ui["source-link-toggle"].addEventListener("click", () => toggleExtra("link"));
      ui["source-link-form"].addEventListener("submit", (event) => {
        event.preventDefault(); if (!editable()) return;
        const url = safeLink(ui["source-url"].value.trim());
        if (!url) { showError("请填写不含登录信息的公开 HTTPS 网页地址。"); return; }
        void mutate(addPath(), { url }, () => {
          ui["source-url"].value = ""; ui["source-link-form"].hidden = true; ui["source-link-toggle"].setAttribute("aria-expanded", "false");
        });
      });
      function updateCorrection() {
        const input = ui["source-correction"];
        const size = window.RoundtableText.count(input.value);
        const original = ui["source-preview-content"].textContent.replace(/\r\n?/g,"\n");
        const over = size > 12000;
        const unchanged = input.value === original;
        input.setAttribute("aria-invalid", String(over));
        ui["source-correction-limit"].textContent = over ? "超过 " + number(size - 12000) + " 字符，请缩短。" :
          number(size) + " / 12,000 字符";
        ui["source-correction-save"].disabled = !editable() || !input.value.trim() || over || unchanged;
        if (previewId && !unchanged) corrections.set(previewId,input.value);
        else corrections.delete(previewId);
      }

      ui["source-correct"].addEventListener("click", () => {
        if (!previewId || !editable() || sources.length >= 8 || ui["source-correct"].hidden) return;
        showError(); editingRevision = revision;
        ui["source-correction"].value = corrections.get(previewId) ?? ui["source-preview-content"].textContent;
        ui["source-preview-content"].hidden = true; ui["source-correct"].hidden = true;
        ui["source-correction-form"].hidden = false;
        render(); ui["source-correction"].focus();
      });
      ui["source-correction"].addEventListener("input",updateCorrection);
      ui["source-correction-cancel"].addEventListener("click", () => {
        corrections.delete(previewId); showError();
        ui["source-correction-form"].hidden = true; ui["source-correction"].value = "";
        ui["source-preview-content"].hidden = false; updateCorrectButton(previewId);
        render(); ui["source-correct"].focus();
      });
      ui["source-correction-form"].addEventListener("submit", event => {
        event.preventDefault();
        if (!previewId || !editable() || ui["source-correction-form"].hidden) return;
        updateCorrection();
        if (ui["source-correction-save"].disabled) return;
        const id = previewId, target = correctionTarget(id);
        if (!target) { showError("原识别内容已移除，请返回列表并重新载入材料。"); return; }
        const body = {correction:ui["source-correction"].value, revision:editingRevision};
        void mutate("/api/sources/" + encodeURIComponent(target),body,() => {
          corrections.delete(id);
          photoNote = target === id ? "已选用校正版，原识别内容已取消勾选。" : "已选用新的校正版，前一版仍保留。";
          if (previewId === id) resetPreview();
          if (dialog.open) ui["sources-done"].focus();
        });
      });
      ui["source-preview-back"].addEventListener("click", () => {
        resetPreview(); showError(); render(); ui["sources-refresh"].focus();
      });
      render();
      return { setContext, refresh, reset: () => setContext(null), getState, importFiles };
    },
  };
})();
