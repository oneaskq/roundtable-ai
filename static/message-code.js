/* Read code as untrusted plain text. The copy source is independent of the view. */
(() => {
  "use strict";

  const names = new Map(Object.entries({
    py:"Python",python:"Python",python3:"Python",js:"JavaScript",javascript:"JavaScript",jsx:"JSX",
    ts:"TypeScript",typescript:"TypeScript",tsx:"TSX",json:"JSON",sql:"SQL",css:"CSS",html:"HTML",
    sh:"Shell",bash:"Bash",powershell:"PowerShell",c:"C",cpp:"C++",java:"Java",rust:"Rust",
    txt:"文本",text:"文本",plaintext:"文本",log:"日志",md:"Markdown",markdown:"Markdown"
  }));
  const python = new Set(("False None True and as assert async await break class continue def del elif else " +
    "except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield").split(" "));
  const script = new Set(("async await break case catch class const continue debugger default delete do else " +
    "export extends false finally for from function if import in instanceof interface let new null of return " +
    "static super switch this throw true try type typeof undefined var void while yield").split(" "));
  const json = new Set(["false","true","null"]);
  // This listener holds no message references when a conversation is removed.
  if (typeof document !== "undefined") document.addEventListener("selectionchange", ()=>{
    document.querySelector(".code-viewer[open]")?.dispatchEvent(new Event("codeselection"));
  });

  // Small lexical accents only. Unknown languages, very long samples and
  // excessive token counts keep the exact text without expanding the DOM.
  function linesOf(source, label) {
    if (!source || source.length > 48000) return null;
    const rows = source.split("\n");
    if (rows.length > 600) return null;
    const py = label === "Python";
    const js = ["JavaScript","TypeScript","JSX","TSX"].includes(label);
    const keywords = py ? python : js ? script : label === "JSON" ? json : null;
    let count = 0, finish = "";
    const result = [];
    for (const line of rows) {
      const parts = [];
      let cursor = 0, plain = 0;
      const push = (kind,start) => {
        if (start > plain) parts.push(["",line.slice(plain,start)]);
        parts.push([kind,line.slice(start,cursor)]);
        count++;
        plain = cursor;
      };
      if (keywords) while (cursor < line.length) {
        if (count > 1800) return null;
        const start = cursor, char = line[cursor];
        if (!finish && (py && char === "#" || js && line.startsWith("//",cursor))) {
          cursor = line.length;
          push("comment",start);
        } else if (finish || char === '"' || (py || js) && char === "'" ||
            js && (char === "`" || line.startsWith("/*",cursor))) {
          if (!finish) {
            finish = char === "/" ? "*/" : py && line.startsWith(char.repeat(3),cursor) ? char.repeat(3) : char;
            cursor += finish.length;
          }
          const comment = finish === "*/";
          while (cursor < line.length) {
            if (line.startsWith(finish,cursor)) {
              cursor += finish.length;
              finish = "";
              break;
            }
            if (!comment && line[cursor] === "\\" && cursor+1 < line.length) cursor++;
            cursor++;
          }
          if (finish.length === 1 && finish !== "`") finish = "";
          push(comment ? "comment" : "string",start);
        } else if (/[a-zA-Z_$]/.test(char)) {
          while (cursor < line.length && /[\w$]/.test(line[cursor])) cursor++;
          if (keywords.has(line.slice(start,cursor))) push("word",start);
        } else cursor++;
      }
      if (plain < line.length) parts.push(["",line.slice(plain)]);
      result.push(parts);
    }
    return result;
  }

  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function sourceBlock(source, label) {
    const pre = element("pre");
    pre.dir = "ltr";
    pre.tabIndex = 0;
    pre.setAttribute("role","region");
    pre.setAttribute("aria-label",label === "代码" ? label : label+" 代码");
    const code = element("code");
    const rows = linesOf(source,label);
    if (rows) rows.forEach((parts,index) => {
      const line = element("span","code-line");
      line.dataset.line = String(index+1);
      for (const [kind,text] of parts) line.append(kind ? element("span","syntax-"+kind,text) : text);
      if (index) code.append("\n");
      code.append(line);
    });
    else code.textContent = source;
    pre.append(code);
    return pre;
  }

  // Preserve the first visible source line when wrapping or opening the
  // reader. Use layout positions, not a guessed line height or scroll ratio.
  function anchor(pre, header) {
    const lines = pre.firstElementChild.children;
    const top = header.getBoundingClientRect().bottom;
    let lo = 0, hi = lines.length;
    while (lo < hi) {
      const mid = (lo+hi) >>> 1;
      if (lines[mid].getBoundingClientRect().bottom < top+1) lo = mid+1;
      else hi = mid;
    }
    if (lo === lines.length) return null;
    return {index:lo, offset:lines[lo].getBoundingClientRect().top - top};
  }

  function restore(pre, header, point, host, separate = false) {
    if (!point || !point.index || !host) return;
    const line = pre.firstElementChild.children[point.index];
    if (!line) return;
    const gap = separate ? 10 : point.offset;
    const delta = line.getBoundingClientRect().top - header.getBoundingClientRect().bottom - gap;
    host.scrollTop += delta;
  }

  function lineControls(dialog, body, index, content) {
    const lines = body.firstElementChild.children;
    if (!lines.length) return;
    const footer = element("div","code-location");
    const field = element("label","code-go","第 ");
    const number = element("input");
    number.type = "number";
    number.required = true;
    number.min = "1";
    number.max = String(lines.length);
    number.inputMode = "numeric";
    number.enterKeyHint = "go";
    number.setAttribute("aria-label","转到代码行");
    field.append(number," 行",element("span","","共 "+lines.length+" 行"));
    footer.append(field);
    const hint = element("span","code-line-hint","点按代码行或输入行号");
    footer.append(hint);
    const quote = content && window.RoundtableFollowup?.quoteAnswer && element("button","code-quote");
    let current, selected = "", frame;
    const updateQuote = () => {
      if (!quote) return;
      const value = selected || current?.textContent.trim();
      const long = value && window.RoundtableText.tooLong(value,2000);
      const off = document.querySelector("#message-input")?.disabled;
      quote.textContent = long ? "选段过长" : selected ? "引用选段" : "引用此行";
      quote.disabled = !value || !!long || !!off;
      quote.title = long ? "请选取 2000 字以内的代码" : off ? "输入框暂不可用" :
        !value ? "请选取有内容的行" : "带到输入框，保留已有草稿";
    };
    function choose(i, navigate) {
      if (current) current.classList.remove("current-line");
      current = lines[i];
      if (current) {
        current.classList.add("current-line");
        number.value = String(i+1);
        if (navigate) {
          const relative = current.getBoundingClientRect().top - body.getBoundingClientRect().top;
          body.scrollTop += relative - Math.min(body.clientHeight*.35,140);
        }
      }
      number.setAttribute("aria-invalid",String(!current));
      updateQuote();
    }
    const move = () => {
      selected = "";
      choose(number.valueAsNumber-1,true);
    };
    number.addEventListener("input",move);
    number.addEventListener("focus",()=>number.select());
    number.addEventListener("keydown",event=>{
      if (event.key !== "Enter") return;
      event.preventDefault();
      if (current) { body.focus({preventScroll:true}); move(); }
      else number.reportValidity();
    });
    body.addEventListener("click",event=>{
      const line = event.target.closest(".code-line");
      if (line && window.getSelection()?.isCollapsed) {
        selected = "";
        choose(Number(line.dataset.line)-1,false);
      }
    });
    function followScroll() {
      if (frame) return;
      frame = requestAnimationFrame(()=>{
        frame = null;
        if (!dialog.open || !current || selected || document.activeElement === number) return;
        const bounds = body.getBoundingClientRect(), row = current.getBoundingClientRect();
        if (row.bottom <= bounds.top || row.top >= bounds.bottom) {
          const point = anchor(body,dialog.firstElementChild);
          if (point) choose(point.index,false);
        }
      });
    }
    body.addEventListener("scroll",followScroll,{passive:true});
    if (quote) {
      quote.type = "button";
      const selectionChanged = () => {
        const s = window.getSelection();
        selected = s && !s.isCollapsed && body.contains(s.anchorNode) && body.contains(s.focusNode)
          ? s.toString().trim() : "";
        updateQuote();
      };
      dialog.addEventListener("codeselection",selectionChanged);
      quote.addEventListener("pointerdown",event=>event.preventDefault());
      quote.addEventListener("click",()=>{
        const value = selected || current?.textContent.trim();
        if (!value || !content.isConnected || quote.disabled) return;
        dialog.addEventListener("close",()=>window.RoundtableFollowup.quoteAnswer(content,value),{once:true});
        dialog.close();
      });
      footer.append(quote);
    }
    dialog.append(footer);
    choose(index,false);
  }

  function render(source, language, copyLabel, copyButton) {
    const block = element("section","message-code-block");
    const raw = language.trim().split(/\s+/)[0].slice(0,40);
    const label = names.get(raw.toLowerCase()) || raw || "代码";
    const pre = sourceBlock(source,label);
    const viewer = window.RoundtableViewer;
    const canZoom = viewer && typeof window.HTMLDialogElement?.prototype.showModal === "function";
    const expand = canZoom ? viewer.button(false,"code") : null;

    function controls(body, action, wrapped, reading) {
      const header = element("div","message-code-header");
      const title = element("span","message-code-language",label);
      title.title = label;
      const actions = element("div","message-code-actions");
      const wrap = element("button","message-code-wrap","自动换行");
      wrap.type = "button";
      let left = 0;
      const setWrap = value => {
        wrap.setAttribute("aria-pressed",String(value));
        body.classList.toggle("wrap-code",value);
      };
      setWrap(wrapped);
      wrap.addEventListener("click", () => {
        const point = anchor(body,header);
        const active = !body.classList.contains("wrap-code");
        if (active) left = body.scrollLeft;
        setWrap(active);
        restore(body,header,point,reading ? body : block.closest(".chat-scroll"));
        if (!active) body.scrollLeft = left;
      });
      const copy = copyButton(source,copyLabel,"message-code-copy");
      actions.append(wrap,copy);
      if (action) actions.append(action);
      header.append(title,actions);
      return header;
    }

    const head = controls(pre,expand,/^(?:json|text|txt|plaintext|log)$/i.test(raw),false);
    block.append(head,pre);
    expand?.addEventListener("click", () => {
      const point = anchor(pre,head);
      const body = pre.cloneNode(true);
      const dialog = viewer.open(block,expand,"code","查看代码，"+label,(view,close)=>{
        const compact = window.matchMedia("(max-width: 700px)").matches;
        view.append(controls(body,close,compact || pre.classList.contains("wrap-code"),true),body);
        lineControls(view,body,point?.index || 0,block.closest("#messages [data-quotable]"));
      });
      if (!dialog) return;
      restore(body,dialog.firstElementChild,point,body,true);
      if (!body.classList.contains("wrap-code")) body.scrollLeft = pre.scrollLeft;
    });
    return block;
  }

  window.RoundtableCode = Object.freeze({render,linesOf});
})();
