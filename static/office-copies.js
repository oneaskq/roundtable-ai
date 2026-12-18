"use strict";

// The source library retains extracted text. Ask for the same original at the
// moment of export. Only the open preview holds the optional copy for reuse.
window.RoundtableCopies = (() => {
  const mime = {
    pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    pdf: "application/pdf",
  };
  function save(blob, fmt, filename) {
    if (!blob.size || ![mime[fmt], "application/octet-stream"].includes(blob.type.split(";")[0])) {
      throw new Error("未收到有效的 " + fmt.toUpperCase() + " 文件，请重试。");
    }
    const link = document.createElement("a");
    link.download = filename;
    const url = URL.createObjectURL(blob);
    link.href = url;
    try { link.click(); }
    finally { setTimeout(() => URL.revokeObjectURL(url), 30000); }
  }

  function exportText(content, {openForm, api, el, reflow}) {
    const guidance = {
      DOCX: "可直接粘贴正文，支持 Markdown 标题、列表和表格。",
      PDF: "用单独一行的 --- 分页，前后留空行。请用常用文字替换表情符号。",
      PPTX: "用 # 标题 做封面，用 ## 页标题 开新页。每页写 2 至 4 个短要点，长内容可能自动分页。",
      XLSX: "只保留一张 Markdown 表格，或粘贴用英文逗号或制表符分列的数据。首行填列名。公式保留为文字。",
    };
    const options = [
      ["DOCX","Word 文档（.docx）"], ["PPTX","PowerPoint 演示稿（.pptx）"],
      ["XLSX","Excel 工作簿（.xlsx）"], ["PDF","PDF 文档（.pdf）"],
    ];
    const hint = el("p", {id:"office-format-guide", class:"copy-note", role:"status"});
    const intro = el("div", {class:"office-intro"}, [
      el("p", {text:reflow
        ? "按下方文字生成新文件，不保留原版式、图片和表格结构。请核对识别结果，删除多余的页码和换行。"
        : "确认后由圆桌排版下载。不会调用 AI、核实事实或另存到对话。"}), hint,
    ]);
    openForm(reflow ? "编辑文字并重新排版" : "导出文件", [
      {name:"format", label:"文件格式", value:reflow || "DOCX",
        choices:reflow ? options.filter(([key]) => key === "DOCX" || key === "PDF") : options},
      {name:"content", label:"可修改的正文", value:content, multiline:true, maxLength:30000, placeholder:"在这里粘贴要排版的文字或表格"},
    ], "生成并下载", async values => {
      const fmt = values.format.toLowerCase();
      const body = reflow ? {...values, plain:true} : values;
      const blob = await api("/api/office/export", {method:"POST", binary:mime[fmt], body});
      save(blob, fmt, (reflow ? "圆桌文字重排." : "圆桌导出.") + fmt);
    }, intro);
    const fields = intro.parentElement;
    const select = fields.querySelector("select");
    const text = fields.querySelector("textarea");
    text.rows = 8;
    text.setAttribute("aria-describedby", hint.id);
    select.setAttribute("aria-describedby", hint.id);
    function update() {
      hint.textContent = reflow
        ? "按纯文字排版，空行分段。不调用 AI，不改变原件或对话材料。"
        : guidance[select.value];
      fields.querySelector("textarea").setCustomValidity(
        text.value.length > 30000 ? "请将正文缩短到 30,000 个字符以内。" : "");
    }
    select.addEventListener("change", update);
    text.addEventListener("input", update);
    update();
  }

  function controls({item, make, api, signal, active, onReflow, onUseCopy}) {
    const meta = item.metadata, fmt = meta.format;
    const controls = make("div", "office-copies");
    if (meta.read_only) {
      controls.append(make("p", "copy-note", "只读复核。可检查已提取的文字与图表缓存，底表请另行上传。"));
      return controls;
    }
    const ppt = fmt === "pptx", pdf = fmt === "pdf", excel = fmt === "xlsx";
    const hints = Array.isArray(meta.presentation_checks) ? meta.presentation_checks : [];
    const suggestions = hints.filter(h => h?.kind === "percentage" && typeof h.suggestion?.before === "string" &&
      typeof h.suggestion.after === "string" && Number.isInteger(h.slide) && h.slide >= 1 && h.slide <= meta.slide_count);
    function download(panel, notes, form) {
      const prefix = notes ? "source-notes" : "source-copy";
      const button = make("button", notes ? "button" : "button primary",
        notes ? "下载带版式备注的副本" : "确认修改并选择原件");
      button.type = "button"; button.id = prefix + "-download";
      const input = make("input");
      input.id = prefix + "-file"; input.type = "file"; input.accept = "." + fmt; input.hidden = true;
      const hint = make("p", "copy-note", notes
        ? "请重新选择并上传同一份原稿。只把版式提示写入副本的演讲者备注，正文不变。复杂版式可能有差异，请保留原件。"
        : "确认后重新上传同一份原件，核对一致才会下载副本。原件和对话里的材料保持不变。"
          + (ppt ? "本机版可能用临时副本修改等式，处理后删除。" : "")
          + (pdf ? "批注、书签、表单等可能丢失。" : "复杂版式可能有差异，请保留原件。"));
      hint.id = prefix + "-hint";
      button.setAttribute("aria-describedby", hint.id);
      const status = make("p", "copy-note");
      status.id = prefix + "-status"; status.setAttribute("role", "status");
      if (notes) panel.append(button, input, hint, status);
      else panel.append(hint, button, input, status);
      let pending = null;
      const use = make("button", "button primary", "用修改版继续复核");
      use.type = "button"; use.id = "source-copy-use"; use.hidden = true;
      const discard = () => { pending = null; use.hidden = true; };
      signal?.addEventListener("abort", discard, {once:true});
      if (!notes && onUseCopy) panel.append(use);
      use.addEventListener("click", async () => {
        if (!pending || !active() || use.disabled) return;
        use.disabled = true;
        try {
          if (await onUseCopy(pending)) discard();
        } finally { if (active()) use.disabled = false; }
      });
      let snapshot;
      button.addEventListener("click", () => {
        if (!active() || button.disabled || (form && !form.reportValidity())) return;
        snapshot = form ? new FormData(form) : new FormData();
        if (!notes && !excel && !pdf && snapshot.get("before") === snapshot.get("after")) {
          status.textContent = "原文和新内容相同，请检查。";
          return;
        }
        status.textContent = "";
        input.click();
      });
      form?.addEventListener("input", event => {
        // Selecting the original fires an input event *before* change.
        if (event.target !== input) { snapshot = null; discard(); status.textContent = ""; }
      });
      input.addEventListener("change", async () => {
        const file = input.files[0];
        input.value = "";
        if (!file || !active() || button.disabled || (!notes && !snapshot)) return;
        const type = fmt.toUpperCase();
        const error = file.name.toLowerCase().endsWith("." + fmt)
          ? window.RoundtableAttachments.validate(file, false) : "请选择 " + type + " 原件。";
        if (error) { status.textContent = error; return; }
        const body = snapshot || new FormData();
        snapshot = null;
        const fields = form ? [...form.elements] : [button];
        discard();
        fields.forEach(field => field.disabled = true);
        status.textContent = "正在核对原件并生成副本…";
        try {
          body.append("file", file);
          if (!notes) body.append("confirm", "yes");
          const action = notes ? "presentation-notes" : "revised-copy";
          const binary = mime[fmt];
          const result = await api("/api/sources/" + encodeURIComponent(item.id) + "/" + action,
            {method:"POST", body, signal, binary, withCopyProof:!notes});
          if (!active()) return;
          const blob = notes ? result : result.blob;
          save(blob, fmt, file.name.slice(0, -fmt.length-1) + (notes ? "-检查备注." : "-修改副本.") + fmt);
          status.textContent = notes ? "已请求下载，请在演讲者备注中查看检查结果。" : "已请求下载副本，请打开文件核对效果。";
          if (!notes && result.proof && onUseCopy) {
            pending = {blob, proof:result.proof};
            use.hidden = false;
            status.textContent += "当前仍显示原版。继续复核会上传副本并选用其文字，旧版保留并取消勾选。不会自动发送给模型。";
          }
        } catch (error) {
          if (active()) status.textContent = error.status || error.name === "Error" ? error.message : "未能生成副本，请重试。";
        } finally {
          if (active()) fields.forEach(field => field.disabled = false);
        }
      });
    }

    const title = pdf ? "提取或重排页面" : excel ? "修改一个单元格" : "替换一处文字";
    const details = make("details", "edit-copy");
    const summary = make("summary", "", suggestions.length ? "核对并修改等式" : title);
    summary.id = "source-copy-open";
    const form = make("form", "edit-copy-fields");
    form.id = "source-copy-form";
    form.addEventListener("submit", e => e.preventDefault());
    function field(name, label, props = {}, tag = "input") {
      const wrap = make("label", "edit-copy-field", label);
      const input = make(tag);
      Object.assign(input, {name, id:"source-copy-" + name, required:true, autocomplete:"off", ...props});
      if (tag === "input") input.maxLength = 400;
      wrap.append(input); form.append(wrap);
      return input;
    }
    if (pdf) {
      field("pages", "按希望保留的顺序填写页码，共 " + meta.page_count + " 页", {placeholder:"例如 1,3-5,2"});
    } else if (excel) {
      const sheet = field("sheet", "工作表", {}, "select");
      for (const name of meta.sheets || []) {
        const option = make("option", "", name);
        option.value = name; sheet.append(option);
      }
      const cell = field("cell", "单元格", {placeholder:"例如 B2"});
      const after = field("after", "新内容", {placeholder:"百分比请带 %"});
      for (const hint of meta.share_suggestions || []) {
        if (!hint || !meta.sheets.includes(hint.sheet) || !/^[A-Z]{1,2}[1-9]\d{0,3}$/.test(hint.cell)
          || ![hint.before, hint.after].every(value => /^\d{1,3}(?:\.\d{1,4})?%$/.test(value))) continue;
        const use = make("button", "text-button copy-share", "填入建议　" + hint.sheet + " " + hint.cell +
          "　" + hint.before + " → " + hint.after);
        use.type = "button";
        use.addEventListener("click", () => {
          sheet.value = hint.sheet;
          cell.value = hint.cell;
          after.value = hint.after;
          form.dispatchEvent(new Event("input"));
          after.focus();
        });
        form.append(use);
      }
      form.append(make("p", "copy-note", "只改已有值，沿用单元格类型。含公式或复杂对象的工作簿仅支持读取。"));
    } else {
      const suggest = make("div", "copy-suggestions");
      if (suggestions.length) form.append(suggest);
      const slide = ppt && field("slide", "第几页", {type:"number", min:"1", max:String(meta.slide_count), value:"1"});
      const before = field("before", "原文", {placeholder:"从预览中复制能唯一定位的一段文字"});
      const after = field("after", "改为", {placeholder:"输入新内容"});
      for (const hint of suggestions) {
        const apply = () => {
          slide.value = hint.slide;
          before.value = hint.suggestion.before;
          after.value = hint.suggestion.after;
          form.dispatchEvent(new Event("input"));
        };
        if (hint === suggestions[0]) apply();
        if (suggestions.length > 1) {
          const choice = make("button", "text-button", "第 " + hint.slide + " 页 · " + hint.suggestion.before.slice(0, 40));
          choice.type = "button";
          choice.addEventListener("click", apply);
          suggest.append(choice);
        }
      }
      if (suggestions.length) form.append(make("p", "copy-note", "建议按原式复算得出。请先确认分子和分母，也能手动改为其他文字。"));
    }
    download(form, false, form);
    details.append(summary, form);
    if (!excel || !meta.formula_count) controls.append(details);
    else controls.append(make("p", "copy-note", "这份工作簿有公式。为保留计算缓存，当前仅支持核对内容。"));
    if (onReflow && (pdf || fmt === "docx")) {
      const reflow = make("button", "text-button", "编辑文字并重新排版");
      reflow.id = "source-reflow";
      reflow.type = "button";
      reflow.addEventListener("click", () => {
        if (active()) onReflow(item.content, fmt.toUpperCase());
      });
      controls.append(reflow, make("p", "copy-note", "用提取的文字另存为 Word 或 PDF，不保留原版式。"));
    }
    if (ppt && meta.layout_review === "SlideAudit" && hints.some(h => h?.engine === "SlideAudit")) {
      const panel = make("div", "source-notes-export");
      download(panel, true);
      controls.append(panel);
    }
    return controls;
  }
  function outputFormat(name) {
    const extension = /\.([^.]+)$/.exec(name)?.[1].toLowerCase();
    return Object.hasOwn(mime, extension) ? ({pptx:"PPTX", docx:"Word", xlsx:"Excel", pdf:"PDF"})[extension] : "";
  }
  function revisionPrompt(format) {
    return "根据所选材料，生成一份修订后的 " + format + " 文件。逐项检查数字和结论，只纠正有依据的错误，保留其余内容，并列出未能核实之处。";
  }
  return {supports: fmt => Object.hasOwn(mime, fmt), controls, exportText, outputFormat, revisionPrompt};
})();
