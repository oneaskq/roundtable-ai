(() => {
  "use strict";
  const node = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  };
  function icon(key) {
    const d = {
      more:"M5 12h.1m6.9 0h.1m6.9 0h.1",
      close:"M6 6l12 12M18 6 6 18",
      search:"M17.5 10a7.5 7.5 0 1 1-15 0a7.5 7.5 0 1 1 15 0ZM16 16l5 5",
      up:"m6 15 6-6 6 6",
      down:"m6 9 6 6 6-6",
      download:"M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4",
      compare:"M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM12 4v16",
      quote:"m10 6-6 6 6 6M4 12h9a7 7 0 0 1 7 7",
    }[key];
    const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
    const path = document.createElementNS(svg.namespaceURI,"path");
    svg.setAttribute("viewBox","0 0 24 24");
    svg.setAttribute("aria-hidden","true");
    path.setAttribute("d",d);
    if (key==="more") path.setAttribute("stroke-width","3.25");
    svg.append(path);
    return svg;
  }
  function button(key, label, cls, action, visible=false) {
    const control = node("button",cls);
    control.type = "button";
    if (key) control.append(icon(key));
    if (visible) control.append(node("span","",label));
    else {
      control.setAttribute("aria-label",label);
      control.title = label;
    }
    if (action) control.addEventListener("click",action);
    return control;
  }

  // Dialogs belong to the message. If a refresh removes it, release every
  // viewport and selection listener along with it, including in another chat.
  function surface(anchor, className, label) {
    const article = anchor.closest("#messages article");
    if (!article?.isConnected) return null;
    const dialog = node("dialog",className);
    dialog.setAttribute("aria-label",label);
    const controller = new AbortController();
    const observer = new MutationObserver(()=>{
      if (!dialog.isConnected || !anchor.isConnected) destroy();
    });
    function destroy() {
      observer.disconnect();
      controller.abort();
      if (dialog.open) dialog.close();
      dialog.remove();
    }
    if (className!=="answer-options") dialog.addEventListener("click",event=>{
      if (event.target !== dialog) return;
      const {left,right,top,bottom} = dialog.getBoundingClientRect();
      if (event.clientX<left || event.clientX>right || event.clientY<top || event.clientY>bottom) dialog.close();
    });
    dialog.addEventListener("close",destroy,{once:true});
    article.append(dialog);
    observer.observe(document.querySelector("#messages"),{subtree:true,childList:true});
    return {dialog,signal:controller.signal};
  }

  // Match literal text, including punctuation. Escape the whole needle, and
  // preserve UTF-16 source offsets even when case folding changes characters.
  function occurrences(source, needle) {
    if (!needle || needle.length>150) return [];
    const pattern = new RegExp(needle.replace(/[.*+?^${}()|[\]\\]/g,"\\$&"),"giu");
    return Array.from(source.matchAll(pattern),m=>[m.index,m.index+m[0].length]);
  }
  function reader(anchor, {source,content,report}) {
    const opened = surface(anchor,"answer-reader","查找原文");
    if (!opened) return;
    const {dialog,signal} = opened;
    const input = node("input","answer-find");
    input.type = "search";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.placeholder = report ? "在报告中查找" : "在回答中查找";
    input.setAttribute("aria-label",input.placeholder);
    input.maxLength = 150;
    const location = node("span","answer-hit-count");
    location.setAttribute("role","status");
    const header = node("div","answer-read-head");
    const previous = button("up","上一处","answer-square",()=>move(-1));
    const next = button("down","下一处","answer-square",()=>move(1));
    const close = button("close","关闭原文","answer-square",()=>dialog.close());
    const search = node("label","answer-search");
    search.append(icon("search"),input,location);
    header.append(search,previous,next,close);
    const paper = node("div","answer-read-body",source);
    paper.dir = "auto";
    paper.tabIndex = 0;
    paper.setAttribute("role","region");
    paper.setAttribute("aria-label",report?"报告原文":"回答原文");
    const footer = node("div","answer-read-footer");
    const caption = node("span","answer-read-caption","可选择文字");
    caption.setAttribute("role","status");
    const select = button(null,"全选","answer-text-action",selectAll,true);
    let value = "", statusTimer;
    const copy = button(null,"复制全文","answer-text-action",async ()=>{
      try {
        await navigator.clipboard.writeText(value || source);
        notice("已复制");
      } catch {
        notice("请手动复制");
      }
    },true);
    const quote = content && (report || content.hasAttribute("data-quotable")) ?
      button(null,"引用选段","answer-text-action answer-read-quote",()=>{
        if (!value || quote.disabled) return;
        const excerpt = value;
        dialog.addEventListener("close",()=>{
          if (!content.isConnected) return;
          if (report) window.RoundtableFollowup.quoteReport(content,excerpt);
          else window.RoundtableFollowup.quoteAnswer(content,excerpt);
        },{once:true});
        dialog.close();
      },true) : null;
    footer.append(caption,select,copy);
    if (quote) footer.append(quote);
    for (const control of footer.querySelectorAll("button")) {
      control.addEventListener("pointerdown",event=>event.preventDefault());
    }
    function notice(text) {
      clearTimeout(statusTimer);
      caption.textContent = text;
      statusTimer = setTimeout(()=>selectionStatus(),1700);
    }
    function selectionStatus() {
      clearTimeout(statusTimer);
      const count = value ? Array.from(value).length : 0;
      caption.textContent = count ? "已选 " + count + " 字" : "可选择文字";
      copy.querySelector("span").textContent = count ? "复制选段" : "复制全文";
      if (quote) {
        const off = document.querySelector("#message-input")?.disabled;
        quote.disabled = !value.trim() || count>2000 || off;
        quote.title = count>2000 ? "请选取 2000 字以内的原文" : off ? "输入框暂不可用" :
          value ? "将选段带入输入框" : "先在原文中选择文字";
        quote.querySelector("span").textContent = count>2000 ? "选段过长" : "引用选段";
      }
    }
    function selectionChanged() {
      const s = window.getSelection();
      const current = s && !s.isCollapsed && paper.contains(s.anchorNode) && paper.contains(s.focusNode)
        ? s.toString() : "";
      if (current === value) return;
      value = current;
      selectionStatus();
    }
    function selectAll() {
      paper.focus({preventScroll:true});
      const range = document.createRange();
      range.selectNodeContents(paper);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      selectionChanged();
    }

    let matches = [], index = -1, active = null;
    const allLimit = 200;
    function draw() {
      const fragment = document.createDocumentFragment();
      let from = 0;
      // A repeated single character can occur thousands of times. All hits
      // remain navigable, but only the current one needs a node in that case.
      const shown = matches.length<=allLimit ? matches : matches.slice(index,index+1);
      for (const [start,end] of shown) {
        fragment.append(source.slice(from,start), node("mark","",source.slice(start,end)));
        from = end;
      }
      fragment.append(source.slice(from));
      paper.replaceChildren(fragment);
      active = null;
    }
    function showMatch() {
      previous.disabled = next.disabled = matches.length<2;
      location.textContent = !input.value ? "" : matches.length ? (index+1)+" / "+matches.length : "无结果";
      if (!matches.length) return;
      active?.removeAttribute("aria-current");
      active = paper.children[matches.length<=allLimit ? index : 0];
      active.setAttribute("aria-current","true");
      const rect = active.getBoundingClientRect(), container = paper.getBoundingClientRect();
      if (rect.top<container.top+28 || rect.bottom>container.bottom-28) {
        paper.scrollTop += rect.top - container.top - Math.max(0,(paper.clientHeight-rect.height)/2);
      }
    }
    function move(step) {
      if (!matches.length) return;
      index = (index + step + matches.length) % matches.length;
      if (matches.length>allLimit) draw();
      showMatch();
    }
    function find() {
      matches = occurrences(source,input.value);
      index = matches.length ? 0 : -1;
      if (value) window.getSelection()?.removeAllRanges();
      selectionChanged();
      draw();
      showMatch();
    }
    input.addEventListener("input",event=>{if(!event.isComposing) find();});
    input.addEventListener("compositionend",find);
    dialog.addEventListener("keydown",event=>{
      if (event.isComposing || event.keyCode===229) return;
      if (event.key==="Enter" && event.target===input) {
        event.preventDefault();
        move(event.shiftKey ? -1 : 1);
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==="a" && event.target===paper) {
        event.preventDefault();
        selectAll();
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==="f") {
        event.preventDefault();
        input.focus(); input.select();
      } else if (event.key==="Escape") {
        event.preventDefault(); event.stopPropagation();
        dialog.close();
      }
    });
    document.addEventListener("selectionchange",selectionChanged,{signal});
    signal.addEventListener("abort",()=>clearTimeout(statusTimer),{once:true});
    dialog.addEventListener("close",()=>{
      if (anchor.isConnected) anchor.focus({preventScroll:true});
    },{once:true});
    dialog.append(header,paper,footer);
    selectionStatus(); showMatch();
    // A touch keyboard should appear only if the user taps the search field.
    if (matchMedia("(max-width: 760px), (pointer: coarse)").matches) close.autofocus=true;
    else input.autofocus=true;
    dialog.showModal();
  }

  function openMenu(anchor, context, saved) {
    const name = anchor.getAttribute("aria-label");
    const opened = surface(anchor,"answer-options",name);
    if (!opened) return;
    const {dialog,signal} = opened;
    const grip = button(null,"收起操作菜单","picker-grip");
    const header = node("div","answer-menu-head dialog-heading");
    header.append(node("h2","",context?.report ? "报告操作" : "回答操作"),
      button("close","关闭操作","answer-square",()=>dialog.close()));
    const list = node("div","answer-menu-list");
    if (context?.source) {
      list.append(button("search","查找原文","answer-option",()=>reader(anchor,context),true));
    }
    if (context?.report) {
      const followup = window.RoundtableFollowup.menuButton(context.content,anchor);
      followup.prepend(icon("quote"));
      followup.className="answer-option";
      list.append(followup,button("download","下载这份报告","answer-option",()=>{
        const url = URL.createObjectURL(new Blob([context.source],{type:"text/markdown;charset=utf-8"}));
        const link = node("a");
        link.href = url;
        link.download = "圆桌报告.md";
        document.body.append(link); link.click(); link.remove();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
      },true));
    }
    const controls = saved();
    for (const action of controls) {
      action.classList.remove("message-action");
      action.classList.add("answer-option");
      action.removeAttribute("title");
      action.append(node("span","",action.getAttribute("aria-label")));
      list.append(action);
    }
    if (!list.firstElementChild) {
      dialog.remove();
      return;
    }
    list.firstElementChild.autofocus = true;
    dialog.append(grip,header,list);
    window.RoundtableAttachments.bindPickerDismiss(dialog,()=>dialog.close());
    const rows = [...list.querySelectorAll("button")];
    const mq = matchMedia("(max-width: 760px), (pointer: coarse) and (max-width: 980px)");
    function place() {
      if (mq.matches) {
        dialog.style.removeProperty("top");
        dialog.style.removeProperty("left");
        return;
      }
      const rect = anchor.getBoundingClientRect();
      const height = dialog.offsetHeight;
      const above = rect.top - height - 6;
      const top = rect.bottom+height+12<=innerHeight || above<6 ? rect.bottom+6 : above;
      dialog.style.top = Math.max(6,Math.min(top,innerHeight-height-6))+"px";
      dialog.style.left = Math.max(8,Math.min(rect.left-6,innerWidth-dialog.offsetWidth-8))+"px";
    }
    list.addEventListener("click",event=>{
      if (!event.target.closest("button")) return;
      dialog.close();
      anchor.focus({preventScroll:true});
    },true);
    dialog.addEventListener("keydown",event=>{
      const step = {ArrowDown:1,ArrowUp:-1}[event.key];
      if (!step && !["Home","End"].includes(event.key)) return;
      event.preventDefault();
      const i = rows.indexOf(document.activeElement);
      rows[event.key==="Home" ? 0 : event.key==="End" ? rows.length-1 : (i+step+rows.length)%rows.length].focus();
    });
    signal.addEventListener("abort",()=>anchor.setAttribute("aria-expanded","false"),{once:true});
    window.addEventListener("resize",place,{signal});
    dialog.addEventListener("close",()=>{
      if (anchor.isConnected && !document.querySelector("dialog[open]")) anchor.focus({preventScroll:true});
    },{once:true});
    anchor.setAttribute("aria-expanded","true");
    dialog.showModal();
    place();
  }

  function trigger(context, saved) {
    const control = button("more",context?.report ? "报告操作" : "更多回答操作",
      "message-action answer-menu-trigger",()=>openMenu(control,context,saved));
    control.removeAttribute("title");
    control.dataset.hint = "更多";
    control.setAttribute("aria-haspopup","dialog");
    control.setAttribute("aria-expanded","false");
    return control;
  }

  window.RoundtableAnswerTools = Object.freeze({trigger,occurrences,surface,icon});
})();
