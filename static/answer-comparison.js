(() => {
  "use strict";
  // Only a completed single-member run can attest that its prompt actually
  // contained the earlier question. Never group by title, time or similar text.
  function groups(messages, entries) {
    const result = new Map();
    if (!entries.some(x=>x.answer && x.run?.decision?.question_turns_back)) return result;
    const byId = new Map();
    for (const {run,answer,item} of entries) {
      if (!answer?.id || answer.review_target || answer.superseded_by || run?.status!=="completed" ||
          run.decision?.response_kind!=="direct_member" || run.decision.result_message_id!==answer.id ||
          run.delivery_mode==="files" || run.sources?.length || item?.kind!=="assistant" ||
          !item.content?.trim() || item.turn || item.review_passage || item.draft_withheld ||
          item.later_user_notes?.length || item.source_warning || item.source_quotes?.length ||
          run.discussion?.some(t=>t.kind==="user")) continue;
      byId.set(answer.id,{id:answer.id, item, decision:run.decision});
    }
    const rows = messages.filter(m=>!m.superseded_by);
    for (let i=1; i<rows.length; i++) {
      const last = byId.get(rows[i].id);
      const count = last?.decision.question_turns_back;
      if (!Number.isInteger(count) || count<1 || count>3 || i<2*count+1) continue;
      const answers = [];
      const start = i - 2*count;
      for (let j=start; j<=i; j+=2) {
        const q = rows[j-1], a = rows[j], current = byId.get(a.id);
        if (!current || q.role!=="user" || q.review_target || !q.content?.trim() ||
            a.role!=="assistant" || a.review_target || answers.some(x=>x.id===a.id)) break;
        const d = current.decision;
        if (j===start ? d.question_turns_back!==undefined :
            d.question_only || d.question_turns_back!==answers.length ||
            (d.recent_pairs!==undefined && d.recent_pairs<answers.length)) break;
        answers.push(current);
      }
      if (answers.length!==count+1) continue;
      result.delete(answers[count-1].id);
      result.set(last.id,{question:rows[start-1].content, answers});
    }
    return result;
  }

  const element = (tag,cls,text) => {
    const node = document.createElement(tag);
    node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  function button(cls,text,handler) {
    const control=element("button",cls,text);
    control.type="button";
    control.addEventListener("click",handler);
    return control;
  }
  function compare(anchor, group, {providerName, jump}) {
    const opened=window.RoundtableAnswerTools.surface(anchor,"answer-comparison","对照回答");
    if (!opened) return;
    const {dialog,signal}=opened;
    const {answers,question}=group;
    const header=element("div","compare-header");
    const close=button("answer-square","",()=>dialog.close());
    close.append(window.RoundtableAnswerTools.icon("close"));
    close.setAttribute("aria-label","关闭回答对照");
    header.append(element("h2","","对照回答"),close);
    const origin=element("details","compare-question");
    const quoted=window.RoundtableDelivery.answerQuote(question);
    const text=window.RoundtableDelivery.addressedBody((quoted?.question || question).replace(/^＠/u,"@"));
    const title=element("summary","");
    const label=element("span","",text);
    label.dir="auto";
    title.append(element("b","","原题"),label);
    origin.append(title);
    if (quoted) {
      const excerpt=element("blockquote","",quoted.excerpt);
      excerpt.dir="auto";
      origin.append(excerpt);
    }
    const tabs=element("div","compare-tabs");
    tabs.setAttribute("role","tablist");
    tabs.setAttribute("aria-label","切换回答");
    const columns=element("div","compare-columns");
    const narrow=matchMedia("(max-width:"+(answers.length===2 ? 759 : answers.length===3 ? 989 : 1279)+"px)");
    const status=element("div","sr-only");
    status.setAttribute("role","status");
    const panels=[];
    let selected=answers.length-1;
    const named=answers.map(({item})=>providerName(item.provider));
    const names=named.map((name,i)=>named.indexOf(name)===named.lastIndexOf(name) ?
      name : name+" "+named.slice(0,i+1).filter(x=>x===name).length);
    function reveal(i,focus=false) {
      selected=i;
      tabs.hidden=!narrow.matches;
      for(const [n,{tab,panel}] of panels.entries()) {
        tab.setAttribute("aria-selected",String(n===i));
        tab.tabIndex=n===i?0:-1;
        panel.hidden=narrow.matches && i!==n;
        panel.setAttribute("role",narrow.matches?"tabpanel":"region");
        panel.setAttribute("aria-label",names[n]+" 的回答");
      }
      if(focus) panels[i].tab.focus();
    }
    function leave(action) {
      dialog.addEventListener("close",()=>{
        if (anchor.isConnected) action();
      },{once:true});
      dialog.close();
    }
    for (const [index,{item,id}] of answers.entries()) {
      const name=names[index];
      const tab=button("compare-tab",name,()=>reveal(index));
      tab.setAttribute("role","tab");
      const panel=element("section","compare-panel");
      panel.id="comparison-panel-"+index;
      tab.setAttribute("aria-controls",panel.id);
      const byline=element("div","compare-byline");
      const model=element("span","",item.model);
      model.title=item.model || "";
      byline.append(element("strong","",name),model);
      const body=element("div","compare-body");
      body.tabIndex=0;
      body.setAttribute("role","region");
      body.setAttribute("aria-label","阅读 "+name+" 的回答");
      const format=item.output_format;
      for (const note of [item.schedule_warning,item.number_warning,format?.calculation_warning,...(format?.issues || [])]) {
        if (note) body.append(element("p","compare-note",note));
      }
      const render=window.RoundtableMessage;
      body.append(format?.type==="json" ? render.literalJSON(item.content) :
        render.render(item.content,null,false,item.sendable_text));
      const actions=element("div","compare-actions");
      const article = ()=>[...document.querySelector("#messages").children].find(n=>n.dataset.message===id);
      const copy=button("compare-tool","复制",async()=>{
        const original=item.sendable_text && !item.content.includes(item.sendable_text)
          ? item.content+"\n\n"+item.sendable_text : item.content;
        let message;
        try { await navigator.clipboard.writeText(original); message="已复制"; }
        catch { message="请手动复制"; }
        copy.textContent=message;
        status.textContent=name+" · "+message;
        setTimeout(()=>{copy.textContent="复制";},1700);
      });
      copy.setAttribute("aria-label","复制 "+name+" 的回答");
      const locate=button("compare-tool","定位原文",()=>leave(()=>{
        const row=article();
        if (row) jump(row,row.querySelector(".answer-menu-trigger"));
      }));
      locate.setAttribute("aria-label","定位 "+name+" 的原文");
      actions.append(copy);
      if (article()?.querySelector(".quote-action") && !document.querySelector("#message-input")?.disabled) {
        const quote=button("compare-tool","引用",()=>leave(()=>article()?.querySelector(".quote-action")?.click()));
        quote.setAttribute("aria-label","引用 "+name+" 的回答");
        actions.append(quote);
      }
      actions.append(locate);
      panel.append(byline,body,actions);
      panels.push({tab,panel});
      tabs.append(tab);
      columns.append(panel);
    }
    tabs.addEventListener("keydown",event=>{
      const key=event.key;
      if (!["Home","End","ArrowRight","ArrowLeft"].includes(key)) return;
      event.preventDefault();
      const step=key==="ArrowRight"?1:-1;
      reveal(key==="Home"?0:key==="End"?panels.length-1:(selected+step+panels.length)%panels.length,true);
    });
    narrow.addEventListener("change",()=>{
      const oldTab=tabs.contains(document.activeElement);
      const active=panels.findIndex(({panel})=>panel.contains(document.activeElement));
      reveal(active<0 ? selected : active);
      if (oldTab && !narrow.matches) panels[selected].panel.querySelector(".compare-body").focus({preventScroll:true});
    },{signal});
    // Tapping a button in WebKit does not necessarily focus it before showModal.
    // Restore it on ordinary dismissal. Quote and locate then choose their own target.
    dialog.addEventListener("close",()=>{
      if (anchor.isConnected && !document.querySelector("dialog[open]")) anchor.focus({preventScroll:true});
    },{once:true});
    dialog.append(header,origin,tabs,columns,status);
    reveal(selected);
    dialog.showModal();
    if (narrow.matches) panels[selected].tab.focus({preventScroll:true});
  }

  const context=new WeakMap();
  function attach(messages, entries, nodes, actions) {
    const links=groups(messages,entries);
    for(const [i,{answer,run}] of entries.entries()) {
      if (!answer || !run?.decision?.question_turns_back) continue;
      const host=nodes[i].querySelector(".team-chat-meta");
      if (!host) continue;
      const group=links.get(answer.id);
      let open=host.querySelector(".compare-open");
      if (!group) { open?.remove(); continue; }
      if (!open) {
        open=button("compare-open","",()=>compare(open,context.get(open),actions));
        open.setAttribute("aria-haspopup","dialog");
        open.append(window.RoundtableAnswerTools.icon("compare"), document.createTextNode("对照 "+group.answers.length+" 份回答"));
        host.append(open);
      }
      context.set(open,group);
    }
  }
  window.RoundtableComparison=Object.freeze({groups,attach});
})();
