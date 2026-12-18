(() => {
  "use strict";

  // The visitor editor is deliberately independent of the signed-in draft
  // store. Only a confirmed transfer may cross that boundary.
  function create({state, setAuthMode, clearPasswordFields, importFiles}) {
    const id = name => document.getElementById(name);
    const home = id("guest-home"), nav = id("guest-nav"), shade = home.querySelector(".guest-shade");
    const body = home.querySelector(".guest-body"), expand = id("guest-expand"), back = id("guest-back");
    const form = id("guest-form"), question = id("guest-question"), notice = id("guest-notice");
    const more = id("guest-more"), pickers = id("guest-pickers");
    const review = id("guest-review"), edit = id("guest-edit"), resume = id("guest-resume");
    const input = id("message-input"), accept = id("guest-accept");
    const small = matchMedia("(max-width: 760px)");
    const {messageLimit, measure} = window.RoundtableText;
    let files = [], owner = null, collapsed = false;
    const hasDraft = () => Boolean(files.length || question.value.trim());

    function toggleNav(open) {
      nav.hidden = !open;
      expand.hidden = !small.matches && open;
      expand.setAttribute("aria-expanded", String(open));
      shade.hidden = !small.matches || !open;
      body.inert = !shade.hidden;
      if (!small.matches) collapsed = !open;
    }
    function closeNav() {
      toggleNav(false);
      expand.focus({preventScroll:true});
    }
    expand.addEventListener("click", () => {
      toggleNav(true);
      id("guest-collapse").focus({preventScroll:true});
    });
    id("guest-collapse").addEventListener("click", closeNav);
    shade.addEventListener("click", closeNav);
    small.addEventListener("change", () => {
      if (!home.hidden) toggleNav(!small.matches && !collapsed);
    });
    id("guest-new").addEventListener("click", () => {
      if (small.matches) toggleNav(false);
      question.focus();
    });

    function placePickers() {
      if (pickers.open) window.RoundtableAttachments.placeMenu(pickers, form);
    }
    function togglePickers(open, focus = false) {
      if (open) pickers.showModal();
      else pickers.close();
      more.setAttribute("aria-expanded", String(open));
      placePickers();
      if (focus) (open ? pickers.querySelector("[data-picker]") : more).focus({preventScroll:true});
    }
    more.addEventListener("click", () => togglePickers(!pickers.open, true));
    window.RoundtableAttachments.bindPickerDismiss(pickers, () => togglePickers(false, true));
    window.addEventListener("resize", placePickers);
    window.visualViewport?.addEventListener("resize", placePickers);
    window.visualViewport?.addEventListener("scroll", placePickers);
    home.querySelector(".guest-stage").addEventListener("scroll", placePickers);
    home.addEventListener("keydown", e => {
      if (e.key === "Escape" && !pickers.open && !shade.hidden) closeNav();
    });
    pickers.addEventListener("keydown", e => {
      if (!["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
      e.preventDefault();
      const entries = [...pickers.querySelectorAll("[data-picker]")];
      const step = e.key === "ArrowDown" || e.key === "ArrowRight" ? 1 : -1;
      entries.at((entries.indexOf(e.target) + step) % entries.length).focus();
    });

    function renderFiles(container, onChange) {
      container.hidden = !files.length;
      container.replaceChildren(...files.map((file, index) => {
        const remove = document.createElement("button"), name = document.createElement("span");
        name.dir = "auto";
        name.textContent = file.name;
        remove.type = "button";
        remove.title = "移除 " + file.name;
        remove.setAttribute("aria-label", remove.title);
        const attachments = window.RoundtableAttachments;
        remove.append(attachments.badge(file,attachments.thumbnail(file)),name);
        remove.addEventListener("click", () => {
          files.splice(index, 1);
          renderFiles(container, onChange);
          onChange();
          (container.children[index] || container.lastElementChild || (review.open ? edit : more)).focus();
        });
        return remove;
      }));
    }
    function render(error = "") {
      const active = hasDraft();
      id("guest-tasks").hidden = active;
      id("guest-task-help").hidden = active;
      const excess = measure(question.value, messageLimit).excess;
      question.style.height = "auto";
      question.style.height = question.scrollHeight + "px";
      notice.textContent = error || (excess ? "超过 " + excess + " 个字符，请精简后再继续。" :
        active ? "登录后可继续编辑。草稿仅保留在此页面。" : "");
      notice.hidden = !notice.textContent;
      question.setAttribute("aria-invalid", String(excess > 0));
      id("guest-continue").disabled = !active || excess > 0;
      id("guest-new").querySelector("span").textContent = active ? "继续提问" : "新对话";
      more.disabled = files.length >= 8;
    }
    function add(selection, photosOnly) {
      if (!selection.length || home.hidden) return;
      if (files.length + selection.length > 8) return render("每个对话最多添加 8 份材料。");
      for (const file of selection) {
        const problem = window.RoundtableAttachments.validate(file, photosOnly);
        if (problem) return render(file.name + " · " + problem);
      }
      files.push(...selection);
      renderFiles(id("guest-files"), render);
      render();
      return true;
    }
    function start(prompt) {
      question.value = prompt;
      render();
      question.focus();
    }
    const taskFile = id("guest-task-file");
    const example = id("classroom-example"), toggle = id("classroom-toggle");
    function showRevision(show) {
      id("classroom-mode").textContent = show ? "修改版" : "初稿";
      id("classroom-slide").textContent = show ? "80 人中有 60 人支持，占 75%。" : "全校 75% 的同学支持延时开放。";
      id("classroom-count").textContent = show ? "60" : "48";
      id("classroom-rate").textContent = show ? "75%" : "60%";
      id("classroom-result").hidden = !show;
      toggle.setAttribute("aria-expanded", String(show));
      toggle.textContent = show ? "再看初稿" : "看检查结果和修改版";
      example.scrollTop = 0;
    }
    id("guest-see-files").addEventListener("click", () => {
      showRevision(false);
      example.showModal();
      toggle.focus({preventScroll:true});
    });
    id("classroom-close").addEventListener("click", () => example.close());
    toggle.addEventListener("click", () => showRevision(id("classroom-result").hidden));
    id("guest-tasks").addEventListener("click", event => {
      const task = event.target.closest("button[data-task]")?.dataset.task;
      if (!task || home.hidden || hasDraft()) return;
      if (task === "classwork") {
        start("帮我做一份4页的课堂汇报PPT，附一份Excel统计表。图书馆调查共80人，其中60人支持延时开放。请说明调查范围，核对各页数字和表格是否一致。");
        question.select();
        return;
      }
      taskFile.dataset.task = task;
      taskFile.click();
    });
    taskFile.addEventListener("change", () => {
      const file = taskFile.files[0];
      taskFile.value = "";
      if (!file || hasDraft() || home.hidden) return;
      const format = window.RoundtableCopies.outputFormat(file.name);
      if (!format) return render("请选择 PPTX、DOCX、XLSX 或 PDF 文件。");
      if (!add([file], false)) return;
      start(taskFile.dataset.task === "check"
        ? "请检查这份 AI 制作的文件。逐项核对原始要求、关键数字和结论依据，标明具体位置、原文和改法。缺少原始要求或依据时，请列出还无法确认的内容。"
        : window.RoundtableCopies.revisionPrompt(format));
    });
    for (const button of pickers.querySelectorAll("[data-picker]")) {
      const field = id(button.dataset.picker);
      button.addEventListener("click", () => {
        togglePickers(false, true);
        field.click();
      });
      field.addEventListener("change", () => {
        add([...field.files], field.id !== "guest-file");
        field.value = "";
      });
    }
    const resetDrop = window.RoundtableAttachments.bindTransfers(body,question,{
      hint:"仅在本页暂存，登录后由你确认导入。",
      blocked:() => home.hidden || body.inert ? "请先返回提问页。" : "",
      receive:selection => { togglePickers(false); add(selection,false); },
      notify:render,
    });
    question.addEventListener("input", () => render());
    question.addEventListener("keydown", e => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (!id("guest-continue").disabled) login("login");
    });
    form.addEventListener("submit", e => {
      e.preventDefault();
      if (!id("guest-continue").disabled) login("login");
    });

    function show() {
      home.hidden = false;
      back.hidden = true;
      id("guest-register").hidden = state.registrationMode === "closed";
      id("guest-register").textContent = state.registrationMode === "invite" ? "邀请注册" : "免费注册";
      toggleNav(!small.matches && !collapsed);
      render();
    }
    function login(mode) {
      togglePickers(false);
      home.hidden = true;
      back.hidden = false;
      id("guest-draft-note").hidden = !hasDraft();
      setAuthMode(mode);
      id("auth-email").focus();
    }
    for (const button of home.querySelectorAll("[data-auth]")) {
      button.addEventListener("click", () => login(button.dataset.auth));
    }
    function goBack() {
      if (state.user || id("auth-submit").disabled || id("recovery-request-submit").disabled) return;
      clearPasswordFields();
      for (const key of ["auth-email","auth-code","auth-invite","auth-name","recovery-email"]) id(key).value = "";
      setAuthMode("login");
      show();
      question.focus();
    }
    back.addEventListener("click", goBack);
    id("auth-screen").addEventListener("keydown", e => {
      if (!back.hidden && e.key === "Escape" && !document.querySelector("dialog[open]")) goBack();
    });

    function reset() {
      if (example.open) example.close();
      resetDrop();
      owner = null;
      files = [];
      home.hidden = back.hidden = resume.hidden = id("guest-draft-note").hidden = true;
      togglePickers(false);
      if (review.open) review.close();
      question.value = edit.value = "";
      notice.textContent = id("guest-target").textContent = id("guest-merge-note").textContent = "";
      for (const key of ["guest-files","guest-review-files"]) {
        id(key).replaceChildren();
        id(key).hidden = true;
      }
    }
    function valid() {
      return owner !== null && owner === state.authVersion && state.user && state.view === "roundtable" &&
        !state.conversation && !state.activeSave && !input.disabled;
    }
    function merged() {
      return [input.value, edit.value].filter(value => value.trim()).join("\n\n");
    }
    function preview() {
      const existing = Boolean(input.value.trim()), excess = measure(merged(), messageLimit).excess;
      const action = existing && edit.value.trim() ? "追加到草稿" : "带入提问框";
      accept.textContent = files.length ? (edit.value.trim() ? "带入并上传" : "上传材料") : action;
      accept.disabled = !valid() || Boolean(excess || (!files.length && !edit.value.trim()));
      id("guest-merge-note").textContent = excess ? "合并后超过 " + excess + " 个字符。请缩短提问或稍后处理。" :
        (existing ? "会保留原草稿，新增内容放在末尾。" : "") +
        (files.length ? "确认后上传 " + files.length + " 份材料并提取文字。" : "") + "不会自动发送给模型。";
    }
    function offer() {
      if (!hasDraft() || !state.user) return false;
      if (owner === null) { owner = state.authVersion; edit.value = question.value; }
      if (!valid()) return false;
      resume.hidden = false;
      const project = id("composer-project");
      id("guest-target").textContent = "带入 " + (state.user.email || state.user.display_name || "当前账号") +
        " 的新对话" + (project.value ? " · " + project.selectedOptions[0].textContent : "");
      renderFiles(id("guest-review-files"), preview);
      preview();
      review.showModal();
      return true;
    }
    resume.addEventListener("click", offer);
    edit.addEventListener("input", preview);
    id("guest-discard").addEventListener("click", () => { reset(); input.focus(); });
    id("guest-later").addEventListener("click", () => review.close());
    accept.addEventListener("click", () => {
      preview();
      if (accept.disabled) return;
      const batch = files, value = merged();
      reset();
      input.value = value;
      input.dispatchEvent(new Event("input", {bubbles:true}));
      if (batch.length) void importFiles(batch);
      else input.focus();
    });
    return {show, reset, offer};
  }
  window.RoundtableGuest = {create};
})();
