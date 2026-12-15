/* Read-only, local projections of one exact passage in a completed answer. */
(() => {
  "use strict";
  const titles = {timeline:"时间安排", bars:"数值对比", trend:"变化趋势", share:"各项占比"};
  const el = (name, cls, value) => {
    const node = document.createElement(name);
    node.className = cls;
    if (value !== undefined) node.textContent = value;
    return node;
  };
  const svg = (name, attrs) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  };
  const clock = minutes => [Math.floor(minutes / 60), minutes % 60].map(v => String(v).padStart(2, "0")).join(":");
  const duration = minutes => {
    const hours = Math.floor(minutes / 60), remain = minutes % 60;
    return [hours && hours + " 小时", remain && remain + " 分"].filter(Boolean).join(" ") || "0 分";
  };
  const labelOK = s => typeof s === "string" && s.trim().length > 0 && s.length <= 72;
  const validTimeline = rows => Array.isArray(rows) && rows.length >= 3 && rows.length <= 24 &&
    rows.every((row, i) => row && labelOK(row.label) && Number.isInteger(row.start) && Number.isInteger(row.end) &&
      row.start >= 0 && row.start < row.end && row.end <= 1440 && typeof row.rest === "boolean" &&
      (!i || row.start === rows[i - 1].end));
  function valid(text, chart) {
    const {kind, rows, unit, excerpt} = chart;
    if (!Object.prototype.hasOwnProperty.call(titles, kind) || typeof excerpt !== "string" || !excerpt.trim() ||
        !text.includes(excerpt) || text.indexOf(excerpt) !== text.lastIndexOf(excerpt) ||
        !Array.isArray(rows) || rows.length < 2 || rows.length > 24 ||
        !rows.every(row => row && labelOK(row.label) && excerpt.includes(row.label))) return false;
    if (kind === "timeline") return validTimeline(rows);
    return labelOK(unit) && rows.length <= 12 && (kind !== "trend" || rows.length >= 3) &&
      rows.every(r => typeof r.value === "string" && /^\d{1,12}(\.\d{1,5})?$/.test(r.value) && excerpt.includes(r.value)) &&
      rows.some(r => Number(r.value) > 0) &&
      (kind !== "share" || (rows.length <= 6 && Boolean(breakdown(rows,unit))));
  }

  function mark(kind) {
    const icon = svg("svg", {viewBox:"0 0 24 24", "aria-hidden":true, class:"chart-icon", fill:"none",
      stroke:"currentColor", "stroke-width":"1.8", "stroke-linecap":"round", "stroke-linejoin":"round"});
    if (kind === "timeline") icon.append(svg("circle", {cx:12,cy:12,r:9}),svg("path",{d:"M12 6.5V12l4 2.5"}));
    else if (kind === "share") icon.append(svg("path",{d:"M10 3a9 9 0 1 0 11 11H10V3Zm4 0v7h7a9 9 0 0 0-7-7Z"}));
    else if (kind === "comparison") icon.append(svg("rect", {x:3,y:4,width:18,height:16,rx:3}),svg("path",{d:"M3 10h18M11 10v10"}));
    else icon.append(svg("path", {d:kind === "bars" ? "M4 4v16m4-14h10M8 12h6M8 18h13" :
      "M3 18l6-7 4 3 8-9m-6 0h6v6"}));
    return icon;
  }
  function percentage(tenths, positive, partial) {
    return !tenths && positive ? "<0.1%" : tenths === 1000 && partial ? ">99.9%" : String(tenths/10)+"%";
  }
  // Decimal input has at most 12 integer and 5 fraction digits. Keep integer
  // arithmetic through totaling and rounding. Only the drawing uses floats.
  function breakdown(rows, unit) {
    if (!Array.isArray(rows) || rows.length < 2 || rows.length > 7 ||
        !rows.every(row=>row && labelOK(row.label) && /^(?:0|[1-9]\d{0,11})(?:\.\d{1,5})?$/.test(String(row.value))) ||
        new Set(rows.map(row=>row.label.trim().toLowerCase())).size !== rows.length) return null;
    const values = rows.map(({value})=>{
      const [whole, decimals=""] = String(value).split(".");
      return BigInt(whole + decimals.padEnd(5,"0"));
    });
    const sum = values.reduce((a,b)=>a+b,0n);
    if (values.filter(v=>v>0n).length < 2 || (unit === "%" && sum !== 10000000n)) return null;
    const raw = sum.toString().padStart(6,"0");
    const total = raw.slice(0,-5) + ("." + raw.slice(-5)).replace(/0+$/u,"").replace(/\.$/u,"");
    const tenths = values.map(v=>Number((v*2000n+sum)/(sum*2n)));
    const parts = rows.map((row,i)=>{
      const ratio = Number(values[i])/Number(sum);
      const percent = percentage(tenths[i],values[i]>0n,values[i]<sum);
      return {...row, ratio, percent, color:row.color ?? String(i)};
    });
    const largest = values.reduce((best,v,i)=>v>values[best] ? i : best,0);
    return {total, parts, largest, rounded:values.some(v=>(v*1000n)%sum!==0n)};
  }

  const figures = value => String(value).replace(/\d+/u, digits=>digits.replace(/\B(?=(?:\d{3})+(?!\d))/g,","));
  function ringSegment(radius, width, start, portion, name) {
    const length = 2*Math.PI*radius;
    return svg("circle",{class:name,cx:76,cy:76,r:radius,fill:"none",transform:"rotate(-90 76 76)",
      "stroke-width":width, "stroke-dasharray":(portion*length)+" "+length, "stroke-dashoffset":-start*length});
  }

  // A schedule has two useful denominators. Only include breaks by request.
  function sharePanel(card, rows, unit, copy, schedule = false) {
    const panel = el("div","share-panel");
    const meta = el("div","share-meta"), total = el("div","share-total");
    meta.append(total);
    let items = rows, rest = 0, group;
    if (schedule) {
      items = [...taskTotals(rows).values()].filter(r=>r.color!=="rest");
      rest = rows.reduce((n,r)=>n+(r.rest ? r.end-r.start : 0),0);
      if (rest) {
        const toggle = el("label","share-toggle");
        const check = el("input","");
        check.type = "checkbox";
        check.checked = card.dataset.shareRest === "yes";
        check.addEventListener("change",()=>{
          card.dataset.shareRest = check.checked ? "yes" : "no";
          draw();
        });
        toggle.append(check,"计入休息");
        meta.append(toggle);
      }
    }
    panel.append(meta);
    function draw() {
      const include = rest > 0 && card.dataset.shareRest === "yes";
      const data = breakdown(include ? [...items,{label:"休息",value:rest,color:"rest"}] : items,unit);
      if (!data) return;
      const {total:sum, parts, largest, rounded} = data;
      const scope = !schedule ? "所列合计" : include ? "全程" : "任务合计";
      total.replaceChildren(el("span","",scope),el("strong","",schedule ? duration(Number(sum)) :
        figures(sum)+(unit === "%" ? "" : " ")+unit));
      const view = el("div","share-view");
      const legend = el("div","share-list");
      legend.setAttribute("role","group");
      legend.setAttribute("aria-label","选择项目查看占比");
      const plot = el("div","share-ring");
      plot.setAttribute("aria-hidden","true");
      const graph = svg("svg",{viewBox:"0 0 152 152",width:152,height:152});
      const inner = el("div","share-center");
      const name = el("span","share-name"), fraction = el("strong","share-fraction");
      inner.append(fraction,name);
      plot.append(graph,inner);
      const buttons = [], marks = [];
      function select(index) {
        card.dataset.shareSelected = String(index);
        name.textContent = parts[index].label;
        fraction.textContent = parts[index].percent;
        buttons.forEach((button,i)=>{
          button.setAttribute("aria-pressed",String(i===index));
          marks[i]?.classList.toggle("chosen",i===index);
        });
      }
      let start = 0;
      for (const [i,row] of parts.entries()) {
        const control = el("button","share-choice");
        control.type = "button";
        control.dataset.color = row.color;
        const label = el("span","share-label",row.label);
        const percent = unit === "%" ? row.value+"%" : row.percent;
        const point = el("span","share-swatch");
        point.setAttribute("aria-hidden","true");
        control.append(point,label);
        if (unit !== "%") control.append(el("span","share-number",figures(row.value)+" "+unit));
        control.append(el("strong","share-percent",percent));
        control.addEventListener("click",()=>select(i));
        control.addEventListener("keydown",event=>{
          const step = {ArrowDown:1,ArrowRight:1,ArrowUp:-1,ArrowLeft:-1}[event.key];
          if (!step && !["Home","End"].includes(event.key)) return;
          event.preventDefault();
          const next = step ? (i+step+parts.length)%parts.length : event.key === "Home" ? 0 : parts.length-1;
          select(next);
          buttons[next].focus({preventScroll:true});
        });
        buttons.push(control);
        legend.append(control);
        if (row.ratio>0) {
          const segment = ringSegment(56,18,start,row.ratio,"share-arc");
          segment.setAttribute("data-color",row.color);
          segment.addEventListener("click",()=>select(i));
          const rim = ringSegment(70,2.5,start,row.ratio,"share-rim");
          marks[i] = rim;
          graph.append(segment,rim);
          start += row.ratio;
        }
      }
      const previous = Number(card.dataset.shareSelected);
      select(Number.isInteger(previous) && parts[previous] ? previous : largest);
      view.append(plot,legend);
      const foot = el("div","share-foot");
      if (rounded) foot.append(el("span","share-note",unit === "%" ? "圆心占比保留一位小数" : "占比按合计计算，四舍五入"));
      if (copy) {
        const head = unit==="%" ? ["项目","占比"] : [schedule ? "任务" : "项目",unit,"占比"];
        const values = parts.map(r=>unit==="%" ? [r.label,r.value+"%"] : [r.label,r.value,r.percent]);
        foot.append(copy(tableText([head,...values]),"复制占比表","chart-copy"));
      }
      const next = el("div","share-content");
      next.append(view,foot);
      if (group) group.replaceWith(next);
      else panel.append(next);
      group = next;
    }
    draw();
    return panel;
  }

  function meter(ratio) {
    const track = el("div", "chart-track");
    track.setAttribute("aria-hidden", "true");
    const fill = el("div", "chart-fill");
    fill.style.width = 100 * ratio + "%";
    track.append(fill);
    return track;
  }
  function bars(rows, unit) {
    const list = el("div", "chart-bars");
    const maximum = Math.max(...rows.map(item => Number(item.value)));
    for (const {label, value, color, count} of rows) {
      const row = el("div", "chart-bar");
      if (color) row.dataset.color = color;
      const name = el("span", "chart-label", label);
      if (count > 1) name.append(el("span", "chart-count", count + " 段"));
      row.append(name, el("span", "chart-number", value + " " + unit), meter(Number(value) / maximum));
      list.append(row);
    }
    return list;
  }
  // Paste as a grid. Keep every label in one cell, even if a model returned
  // a separator, an initial quote or something a spreadsheet might evaluate.
  function tableText(rows) {
    function cell(value) {
      const text = String(value).replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, " ").trim();
      return /^[\p{Cf}\s]*["'=+\-@＝＋－＠]/u.test(text) ? "'" + text : text;
    }
    return rows.map(row => row.map(cell).join("\t")).join("\n");
  }
  function taskTotals(rows) {
    const grouped = new Map();
    let colors = 0;
    for (const {label,start,end,rest} of rows) {
      if (!grouped.has(label)) grouped.set(label, {label, value:0, count:0, color:rest ? "rest" : String(colors++ % 6)});
      const item = grouped.get(label);
      item.value += end - start;
      item.count++;
    }
    return grouped;
  }
  const shareQuery = /^(?:(算上|计入|加上|含|包括|不计入|不算|不含|去掉|扣除)休息(?:时间)?,?)?([\u3400-\u9fffA-Za-z]{2,16}?)(?:用时|时间)?占了?(总?学习时间|任务时间|总时间|总时长|全程(?:时间)?)?的?(?:百分之多少|多少|多大比例|比(?:有|是)?多少)$/u;
  function lookupText(question) {
    const text = question.normalize("NFKC").trim();
    return (window.RoundtableDelivery?.addressedBody?.(text) ?? text).replace(/\s+/gu,"")
      .replace(/^(?:请问|那(?:么)?|所以)?,?(?:按(?:照)?(?:上面|刚才|这份|上一?[张版份])的?(?:安排|时间表|日程),?)?我?/u,"")
      .replace(/[呢呀啊。!?]+$/u,"");
  }
  function shareHint(match, change, rows, total, rest) {
    const [,choice,label,scope] = match;
    const basisOf = word => /^(?:不|去|扣)/u.test(word) ? "tasks" : "elapsed";
    let basis = choice ? basisOf(choice) : "";
    if (scope) {
      const explicit = /学习|任务/u.test(scope) ? "tasks" : "elapsed";
      if (basis && basis !== explicit) return "";
      basis = explicit;
    }
    if (change) basis = basisOf(change[1]);
    let minutes;
    if (label === "休息") {
      if (basis === "tasks" || !rest) return "";
      basis = "elapsed";
      minutes = rest;
    } else {
      const item = taskTotals(rows).get(label);
      if (!item || item.color === "rest") return "";
      minutes = item.value;
    }
    const pct = n => {
      const tenths = Math.floor((2000*minutes+n)/(2*n));
      return percentage(tenths,minutes>0,minutes<n);
    };
    const parts = [];
    if (basis !== "elapsed") parts.push("任务 " + (total-rest) + " 分钟的 " + pct(total-rest));
    if (basis !== "tasks" && (basis || rest)) parts.push("全程 " + total + " 分钟的 " + pct(total));
    return "按上张时间表，" + label + " " + minutes + " 分钟，占" + parts.join("，占") + "。";
  }
  function visibleReply(run, id) {
    if (!id || run?.status !== "completed" || run.decision?.response_kind !== "direct_member" ||
        run.decision.result_message_id !== id || !Array.isArray(run.discussion)) return null;
    const replies = run.discussion.filter(item => item.kind === "assistant");
    return replies.length === 1 && !replies[0].schedule_warning ? replies[0] : null;
  }
  // Only the displayed table supplies times. A short follow-up can change
  // the denominator once, without reading numbers from an intervening reply.
  function scheduleHint(question, run, lastId, history) {
    if (typeof question !== "string" || question.length > 100) return "";
    let reply = visibleReply(run,lastId);
    if (!reply) return "";
    let text = lookupText(question);
    const change = text.match(/^(算上|计入|加上|含|包括|不计入|不算|不含|去掉|扣除)休息(?:时间)?$/u);
    if (change) {
      if (!history || reply.answer_chart) return "";
      const {messages,runs} = history();
      const turns = messages.filter(m=>!m.superseded_by).slice(-4);
      if (turns.length !== 4 || turns.some((m,i)=>m.role !== (i%2 ? "assistant" : "user") ||
          m.review_target || m.quoted_answer || typeof m.content !== "string" || /^引用.*[：:]\s*>\s*/u.test(m.content))) return "";
      const [,table,prior,last] = turns;
      if (last.id !== lastId || prior.content.length > 100 || last.content.length > 240 ||
          !/[%％]|百分之/u.test(last.content) || /\d[:：]\d|[|`>]/u.test(last.content)) return "";
      text = lookupText(prior.content);
      if (!shareQuery.test(text)) return "";
      reply = visibleReply(runs.find(r=>r.decision?.result_message_id===table.id),table.id);
    }
    const chart = reply?.answer_chart;
    if (chart?.kind !== "timeline" || !validTimeline(chart.rows)) return "";
    const rows = chart.rows;
    if (rows[0].rest || rows.at(-1).rest || rows.some((r,i) => r.rest && rows[i-1]?.rest)) return "";
    const finish = rows.at(-1).end;
    const total = finish - rows[0].start;
    const breaks = rows.filter(r => r.rest);
    const rest = breaks.reduce((sum,r) => sum + r.end - r.start, 0);
    const share = text.match(shareQuery);
    if (share) return shareHint(share,change,rows,total,rest);
    const prefix = "按上张时间表，";
    if (/^(?:几点(?:能|可以)?(?:结束|完成|做完)|(?:什么时候|到几点)(?:能|可以)?结束|(?:能|要)?(?:学|做)到几点)$/u.test(text))
      return prefix + clock(finish) + " 结束。";
    if (/^(?:一共|总共|合计)?(?:要|能|可以)?休息(?:时间)?(?:一共|总共|合计)?(?:是|有)?(?:几次|多少次|多久|多长时间|多少(?:分钟|时间|小时))$/u.test(text))
      return prefix + (rest ? "休息 " + breaks.length + " 次，共 " + rest + " 分钟。" : "没有单列休息时间。");
    if (/^(?:(?:不算|不含|除去|去掉|扣除)休息(?:时间)?,?|(?:学习|任务)时间)(?:一共|总共|合计)?(?:是|有|要)?(?:多久|多长时间|多少(?:分钟|时间|小时))$/u.test(text))
      return prefix + "任务共 " + (total - rest) + " 分钟，不含休息。";
    if (/^(?:算上休息,?|包括休息,?)?(?:一共|总共|加起来|全程)(?:是|有|要)?(?:多久|多长时间|多少(?:分钟|时间|小时))$/u.test(text))
      return prefix + "全程 " + total + " 分钟，休息 " + rest + " 分钟。";
    const named = text.match(/^([\p{Script=Han}A-Za-z]{2,16}?)(?:一共|总共|合计)(?:是|有|要)?(?:多久|多长时间|多少(?:分钟|时间|小时))$/u);
    if (!named) return "";
    const item = taskTotals(rows).get(named[1]);
    return item && item.color !== "rest" ? prefix + item.label + "共 " + item.value + " 分钟。" : "";
  }
  const scheduleText = rows => tableText([["开始","结束","任务","分钟"], ...rows.map(
    ({start,end,label}) => [clock(start),clock(end),label,end-start])]);
  function timeline(rows, view, copy, host) {
    const first = rows[0].start, last = rows[rows.length - 1].end, total = last - first;
    const panel = el("div", "chart-schedule"), grouped = taskTotals(rows);
    const strip = el("div", "chart-strip");
    strip.setAttribute("aria-hidden", "true");
    const agenda = el("div", "chart-agenda");
    let pause = 0;
    for (const {label, start, end, rest} of rows) {
      const minutes = end - start;
      if (rest) pause += minutes;
      const item = grouped.get(label);
      const segment = el("span", "chart-segment");
      segment.dataset.color = item.color;
      segment.style.flexGrow = String(minutes);
      segment.title = clock(start) + "–" + clock(end) + " " + label;
      strip.append(segment);
      const row = el("div", "chart-slot");
      row.dataset.color = item.color;
      row.append(el("span", "chart-time", clock(start) + "–" + clock(end)),
        el("span", "chart-task", label), el("span", "chart-minutes", minutes + " 分"));
      agenda.append(row);
    }
    const metrics = el("div", "chart-metrics");
    metrics.append(el("strong", "chart-range", clock(first) + " – " + clock(last)),
      el("span", "chart-elapsed", "共 " + duration(total)));
    const detail = el("div", "chart-summary", pause ?
      "任务 " + duration(total - pause) + "  ·  休息 " + pause + " 分" :
      rows.length + " 个时段");
    panel.append(metrics, detail, strip);
    if (view === "tasks") {
      const values = [...grouped.values()].sort((a,b) => Number(a.color === "rest") - Number(b.color === "rest"));
      panel.append(bars(values, "分钟"));
      if (copy) panel.append(copy(tableText([["任务","分钟","段数"], ...values.map(
        ({label,value,count}) => [label,value,count])]), "复制任务统计", "chart-copy"));
    } else {
      panel.append(agenda);
      if (copy) panel.append(copy(scheduleText(rows), "复制时间表", "chart-copy"));
    }
    if (copy && host && typeof window.HTMLDialogElement?.prototype.showModal === "function" &&
        rows.filter(row => !row.rest).length >= 2) {
      const actions = el("div", "schedule-actions");
      const edit = el("button", "schedule-try", "试排时间");
      edit.type = "button";
      edit.setAttribute("aria-haspopup", "dialog");
      edit.addEventListener("click", () => openSchedule(host, edit, rows, copy));
      actions.append(edit, panel.lastElementChild);
      panel.append(actions);
    }
    return panel;
  }

  // Only an alternating, uniform series has an unambiguous "each break".
  // Preserve irregular breaks and their exact positions when shifting a day.
  function regularPause(rows) {
    if (rows.every(row => !row.rest)) return rows.length <= 12 ? 0 : null;
    if (rows.length % 2 === 0 || rows.length < 3) return null;
    const first = rows[1], minutes = first.end - first.start;
    return minutes <= 60 && rows.every((row, i) => i % 2 ?
      row.rest && row.label === first.label && row.end - row.start === minutes : !row.rest) ? minutes : null;
  }
  function trialSchedule(rows, start, pause) {
    if (!validTimeline(rows) || !Number.isInteger(start) || start < 0 || start >= 1440 ||
        (pause !== null && (!Number.isInteger(pause) || pause < 0 || pause > 60 || regularPause(rows) === null))) return null;
    const result = [];
    let cursor = start;
    const append = (label, minutes, rest) => {
      result.push({label, start:cursor, end:cursor + minutes, rest});
      cursor += minutes;
    };
    const pauseLabel = rows.find(row => row.rest)?.label || "休息";
    for (const row of rows) {
      if (pause !== null && row.rest) continue;
      if (pause && result.length) append(pauseLabel, pause, true);
      append(row.label, row.end - row.start, row.rest);
    }
    return cursor > 1440 ? {overflow:cursor - 1440} : {rows:result, end:cursor};
  }
  function openSchedule(host, edit, rows, copy) {
    viewer(host, edit, "chart", "试排时间", (dialog, close) => {
      dialog.classList.add("schedule-trial");
      dialog.style.setProperty("--trial-lines", String(rows.length));
      close.title = "关闭试排";
      close.setAttribute("aria-label", close.title);
      const header = el("div", "chart-heading");
      header.append(el("h2", "chart-title", "试排时间"), close);
      const body = el("div", "chart-body");
      body.setAttribute("role", "region");
      body.setAttribute("aria-label", "试排设置与结果");
      body.tabIndex = 0;
      const start = rows[0].start, end = rows.at(-1).end, pause = regularPause(rows);
      const controls = el("div", "trial-controls");
      const note = el("p", "trial-note", pause === null ?
        "保留各段时长，只移动起点。不会修改原回答。" :
        "任务顺序和时长不变。试排不会修改原回答。");
      const status = el("p", "trial-status");
      status.setAttribute("role", "status");
      const result = el("div", "trial-result");
      const footer = el("div", "trial-actions");
      const reset = el("button", "trial-reset", "恢复原计划");
      reset.type = "button";
      const copied = el("span", "trial-copy");
      footer.append(reset, copied);
      function field(title, type, initial, step, limit) {
        const line = el("div", "trial-field"), group = el("div", "trial-stepper");
        const isTime = type === "time";
        const input = el("input", isTime ? "trial-start" : "trial-pause");
        input.type = type;
        input.required = true;
        input.setAttribute("aria-label", title);
        if (!isTime) {
          input.min = "0"; input.max = String(limit); input.step = "1"; input.inputMode = "numeric";
        }
        const label = el("span", "", title);
        const read = () => {
          const v = input.value;
          if (isTime && /^\d{2}:\d{2}$/.test(v)) return Number(v.slice(0,2)) * 60 + Number(v.slice(3));
          if (!isTime && /^\d{1,2}$/.test(v) && Number(v) <= limit) return Number(v);
          return null;
        };
        const write = value => { input.value = isTime ? clock(value) : String(value); };
        const action = direction => {
          const button = el("button", "trial-step", direction < 0 ? "−" : "+");
          button.type = "button";
          const verb = direction < 0 ? "减少" : "增加";
          button.title = (isTime ? direction < 0 ? "提前" : "推迟" : "每次休息" + verb) + step + "分钟";
          button.setAttribute("aria-label", button.title);
          button.addEventListener("click", () => {
            const value = read() ?? initial;
            write(value + direction * step);
            update();
          });
          return button;
        };
        const minus = action(-1), plus = action(1);
        group.append(minus, input);
        if (!isTime) group.append(el("span", "trial-unit", "分钟"));
        group.append(plus);
        line.append(label, group);
        controls.append(line);
        write(initial);
        input.addEventListener("input", update);
        return {
          restore() { write(initial); },
          value() {
            const amount = read();
            input.setAttribute("aria-invalid", String(amount === null));
            minus.disabled = amount === null || amount < step;
            plus.disabled = amount === null || amount > limit - step;
            return amount;
          },
        };
      }
      const first = field("开始时间", "time", start, 15, 1439);
      const gap = pause === null ? null : field("每次休息", "number", pause, 5, 60);
      function update() {
        const from = first.value(), minutes = gap ? gap.value() : null;
        const attempt = gap && minutes === null ? null : trialSchedule(rows, from, minutes);
        reset.disabled = from === start && minutes === pause;
        if (!attempt || attempt.overflow) {
          const latest = attempt && from - attempt.overflow;
          status.textContent = !attempt ? (from === null ? "请输入有效的开始时间。" : "每次休息可填 0 到 60 的整数分钟。") :
            "超出当天 " + attempt.overflow + " 分钟。" + (latest >= 0 ?
              "要在当天完成，最晚 " + clock(latest) + " 开始。" : "请缩短休息时间。");
          result.replaceChildren(el("p", "trial-fallback", "暂时无法试排，以下为原安排"), timeline(rows, "slots"));
          copied.replaceChildren();
          return;
        }
        const delta = attempt.end - end;
        status.textContent = delta ? clock(attempt.end) + " 结束，比原计划" +
          (delta < 0 ? "提前 " : "推迟 ") + Math.abs(delta) + " 分钟" :
          (reset.disabled ? "原计划 " + clock(end) + " 结束" : "仍在 " + clock(end) + " 结束");
        result.replaceChildren(timeline(attempt.rows, "slots"));
        copied.replaceChildren(copy(scheduleText(attempt.rows), "复制试排结果", "trial-copy-action"));
      }
      reset.addEventListener("click", () => {
        first.restore(); gap?.restore(); update();
        body.scrollTop = 0;
        controls.querySelector("input").focus({preventScroll:true});
      });
      body.append(note, controls, status, result);
      dialog.append(header, body, footer);
      update();
    });
  }
  function trend(rows, unit) {
    // The server only enables this for successive periods. The value axis begins at zero.
    const panel = el("div", "chart-trend");
    const maximum = Math.max(...rows.map(item => Number(item.value)));
    const coords = rows.map(({value},i) => [100*i/(rows.length-1),100-100*Number(value)/maximum]);
    const plot = el("div", "chart-plot");
    plot.setAttribute("aria-hidden", "true");
    const line = svg("svg", {viewBox:"0 0 100 100",preserveAspectRatio:"none"});
    line.append(svg("polyline", {points:coords.map(p=>p.join(",")).join(" "), fill:"none",
      stroke:"currentColor", "stroke-width":2.4, "stroke-linejoin":"round", "vector-effect":"non-scaling-stroke"}));
    plot.append(line);
    const top = el("div", "chart-trend-readout");
    const bottom = el("div", "chart-axis");
    bottom.append(el("span","",rows[0].label), el("span","",rows[rows.length - 1].label));
    const table = el("div", "chart-values");
    table.setAttribute("role", "group");
    table.setAttribute("aria-label", "点选数据可在趋势图中定位");
    const dots = [], cells = [];
    const pick = index => {
      const row = rows[index];
      top.replaceChildren(el("span", "chart-label", row.label), el("strong", "chart-number", row.value + " " + unit));
      cells.forEach((cell,i) => {
        cell.setAttribute("aria-pressed", String(index === i));
        dots[i].classList.toggle("selected", index === i);
      });
    };
    rows.forEach(({label, value}, i) => {
      const dot = el("span", "chart-point");
      dot.style.left = coords[i][0] + "%";
      dot.style.top = coords[i][1] + "%";
      dots.push(dot);
      plot.append(dot);
      const button = el("button", "chart-value");
      button.type = "button";
      button.append(el("span", "", label), el("strong", "", value + " " + unit));
      button.addEventListener("click", () => pick(i));
      button.addEventListener("focus", () => pick(i));
      cells.push(button);
      table.append(button);
    });
    const frame = el("div", "chart-frame");
    const scale = el("div", "chart-scale");
    scale.setAttribute("aria-hidden", "true");
    scale.append(el("span", "", String(maximum)), el("span", "", "0"));
    frame.append(scale, plot);
    plot.addEventListener("click", event => {
      const bounds = plot.getBoundingClientRect();
      const portion = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width));
      pick(Math.round(portion * (rows.length - 1)));
    });
    pick(rows.length - 1);
    panel.append(top, frame, bottom, table);
    return panel;
  }

  function viewerButton(close, type = "chart") {
    const button = el("button", type + "-zoom");
    button.type = "button";
    button.title = type === "code" ? (close ? "关闭代码" : "放大代码")
      : type === "table" ? (close ? "关闭表格" : "放大表格") : (close ? "关闭大图" : "放大查看");
    button.setAttribute("aria-label", button.title);
    if (!close) button.setAttribute("aria-haspopup", "dialog");
    const icon = svg("svg", {viewBox:"0 0 24 24", "aria-hidden":true, fill:"none",
      stroke:"currentColor", "stroke-width":"1.8", "stroke-linecap":"round", "stroke-linejoin":"round"});
    icon.append(svg("path", {d:close ? "M6 6l12 12M18 6L6 18" : "M14 4h6v6M20 4l-6 6M10 20H4v-6M4 20l6-6"}));
    button.append(icon);
    return button;
  }
  // Dialogs live with the source message. Replacing the conversation removes
  // the open viewer too, without moving the original table or chart.
  function viewer(host, expand, type, label, fill) {
    if (host.querySelector("dialog")) return;
    const dialog = el("dialog", type + "-viewer");
    dialog.setAttribute("aria-label", label);
    const close = viewerButton(true, type);
    let source = null;
    close.autofocus = true;
    close.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
      dialog.remove();
      if (source?.isConnected) source.click();
      else if (expand.isConnected) expand.focus({preventScroll:true});
    });
    dialog.addEventListener("click", event => {
      if (event.target !== dialog) return;
      const r = dialog.getBoundingClientRect();
      if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) dialog.close();
    });
    fill(dialog, close, reference => { source = reference; dialog.close(); });
    host.append(dialog);
    dialog.showModal();
    return dialog;
  }

  function rowCards(table, quote) {
    const list = el("div", "table-cards");
    const headers = table.rows[0].cells;
    for (const row of table.tBodies[0].rows) {
      const fields = el("dl", "table-fields");
      const title = el("h3", "table-row-number", "第 " + row.rowIndex + " 行");
      if (quote) {
        const header = el("div", "table-card-heading");
        header.append(title,quote(row.rowIndex));
        list.append(header,fields);
      } else list.append(title,fields);
      for (const cell of row.cells) {
        const heading = headers[cell.cellIndex];
        const key = el("dt", "");
        if (heading.textContent.trim()) key.append(...heading.cloneNode(true).childNodes);
        else key.textContent = "第 " + (cell.cellIndex + 1) + " 列";
        const value = el("dd", "");
        if (cell.textContent.trim()) value.append(...cell.cloneNode(true).childNodes);
        else value.append(el("span", "table-empty", "空白"));
        fields.append(key, value);
      }
    }
    return list;
  }

  function scrollingTable(table) {
    const wrap = table.parentElement;
    const first = table.rows[0].cells[0];
    const overflow = () => wrap.classList.toggle("more-columns",
      wrap.scrollWidth > wrap.clientWidth + wrap.scrollLeft + 1);
    wrap.addEventListener("scroll", overflow, {passive:true});
    if (!window.ResizeObserver) return;
    const observer = new ResizeObserver(() => {
      if (!wrap.isConnected) return observer.disconnect();
      const wide = wrap.scrollWidth > wrap.clientWidth + 1;
      wrap.classList.toggle("pin-first", wide && first.offsetWidth < wrap.clientWidth * .4);
      wrap.tabIndex = wide ? 0 : -1;
      wrap.setAttribute("aria-label", wide ? "表格内容，可横向滚动" : "表格内容");
      overflow();
    });
    observer.observe(wrap);
    observer.observe(table);
  }

  function tableTools(block, table, copyButton, original = null) {
    const rows = table.rows.length - 1, columns = table.rows[0].cells.length;
    const count = rows + " 行 · " + columns + " 列";
    // Always copy the original displayed cells. Reader labels, missing-cell
    // hints and viewer controls must never become part of the spreadsheet.
    const grid = () => tableText(Array.from(table.rows, row => Array.from(row.cells,
      cell => window.RoundtableMath?.plain(cell) ?? cell.textContent)));
    const copy = () => {
      const button = copyButton(grid, "复制表格", "chart-copy");
      button.title = "按行列复制，可粘贴到电子表格";
      return button;
    };
    const tools = el("div", "table-tools");
    tools.append(el("span", "table-count", count), copy());
    block.prepend(tools);
    scrollingTable(table);
    if (typeof window.HTMLDialogElement?.prototype.showModal !== "function") return;
    const expand = viewerButton(false, "table");
    tools.append(expand);
    expand.addEventListener("click", () => {
      const wrap = table.parentElement;
      const narrow = window.innerWidth <= 640 && wrap.scrollWidth > wrap.clientWidth + 1;
      viewer(block, expand, "table", "查看表格，" + count, (dialog, close, follow) => {
        const header = el("div", "table-tools");
        const choices = el("div", "chart-switch");
        choices.setAttribute("role", "group");
        choices.setAttribute("aria-label", "表格显示方式");
        const body = el("div", "table-reader");
        body.tabIndex = 0;
        body.setAttribute("role", "region");
        body.setAttribute("aria-label", "表格内容，" + count);
        header.append(choices, el("span", "table-count", count), copy(), close);
        dialog.append(header, body);
        const snapshots = new Map();
        const answer = block.closest("[data-quotable]");
        const quote = original?.length === rows+2 && answer && window.RoundtableFollowup?.quoteAnswer ?
          position => {
            const text = [original[0],original[1],original[position+1]].join("\n");
            const tooLong = window.RoundtableText.tooLong(text,2000);
            const button = el("button","table-quote",tooLong ? "此行过长" : "引用此行");
            button.type = "button";
            button.setAttribute("aria-label",tooLong ? "第 " + position + " 行过长" : "引用第 " + position + " 行和表头");
            button.title = tooLong ? "表头和原文超过 2000 字，可查找原文并选取一段" : "将表头和这一行带入输入框";
            button.disabled = tooLong || document.querySelector("#message-input")?.disabled;
            button.addEventListener("click",()=>{
              if (!answer.isConnected || button.disabled) return;
              dialog.addEventListener("close",()=>window.RoundtableFollowup.quoteAnswer(answer,text),{once:true});
              dialog.close();
            });
            return button;
          } : null;
        const sources = new Map(Array.from(table.querySelectorAll(".direct-reference"),
          button => [button.getAttribute("aria-controls"), button]));
        // Row view repeats header references. Match targets, never clone order.
        body.addEventListener("click", event => {
          const button = event.target.closest(".direct-reference");
          if (button) follow(sources.get(button.getAttribute("aria-controls")));
        });
        function pinHeaders() {
          const head = body.querySelector("thead");
          if (!head || !body.clientWidth) return;
          body.classList.toggle("pin-first", head.rows[0].cells[0].offsetWidth < body.clientWidth * .45);
          body.classList.toggle("pin-heading", head.offsetHeight < body.clientHeight * .4);
        }
        function select(view) {
          if (body.dataset.view === view) return;
          if (body.firstChild) snapshots.get(body.dataset.view).position = [body.scrollLeft, body.scrollTop];
          if (!snapshots.has(view)) {
            const content = view === "rows" ? rowCards(table,quote) : table.cloneNode(true);
            snapshots.set(view, {content, position:[0,0]});
          }
          for (const b of choices.children) b.setAttribute("aria-pressed", String(b.dataset.view === view));
          const {content, position} = snapshots.get(view);
          body.dataset.view = view;
          body.replaceChildren(content);
          pinHeaders();
          body.scrollTo(...position);
        }
        for (const [view, name] of [["grid","表格"],["rows","逐行"]]) {
          if (!rows && view === "rows") continue;
          const button = el("button", "", name);
          button.type = "button";
          button.dataset.view = view;
          button.addEventListener("click", () => select(view));
          choices.append(button);
        }
        select(rows && narrow ? "rows" : "grid");
        // Never cover the rest of a row with an unusually wide first column.
        if (window.ResizeObserver) {
          const observer = new ResizeObserver(pinHeaders);
          observer.observe(body);
          dialog.addEventListener("close", () => observer.disconnect(), {once:true});
        }
      });
    });
  }
  function panel(card, {chart, heading, format, copy}, initial, action) {
    const {kind, excerpt, rows, unit} = chart;
    const header = el("div", "chart-heading");
    const title = el("span", "chart-title");
    title.append(mark(kind), document.createTextNode(heading));
    const choices = el("div", "chart-switch");
    choices.setAttribute("role", "group");
    choices.setAttribute("aria-label", "切换" + titles[kind] + "的显示方式");
    const body = el("div", "chart-body");
    if (initial) {
      body.setAttribute("role", "region");
      body.setAttribute("aria-label", heading + "内容");
      body.tabIndex = 0;
    }
    const modes = kind === "timeline" ? [["slots","时段"],["tasks","任务"],["text","原文"]] :
      kind === "share" ? [["share","占比"],["plot","条形"],["text","原文"]] : [["plot","图表"],["text","原文"]];
    if (kind === "timeline") {
      const count = new Set(rows.filter(r=>!r.rest).map(r=>r.label)).size;
      if (count>=2 && count<=6 && breakdown([...taskTotals(rows).values()].filter(r=>r.color!=="rest"),"分钟")) {
        modes.splice(2,0,["share","占比"]);
        header.classList.add("chart-four");
        title.replaceChildren(mark(kind),el("span","chart-full-heading",heading),el("span","chart-short-heading","日程"));
      }
    }
    function selectView(view) {
      if (card.dataset.view === view) return;
      card.dataset.view = view;
      body.scrollTop = 0;
      for (const button of choices.children) button.setAttribute("aria-pressed", String(button.dataset.view === view));
      if (view === "text") {
        const original = el("div", "chart-original");
        original.append(format(excerpt));
        body.replaceChildren(original);
      } else if (view === "share") {
        const schedule = kind === "timeline";
        body.replaceChildren(sharePanel(card,rows,schedule ? "分钟" : unit,copy,schedule));
      } else if (kind === "timeline") body.replaceChildren(timeline(rows, view, copy, card));
      else {
        body.replaceChildren(kind === "trend" ? trend(rows, unit) : bars(rows, unit));
        if (copy) body.append(copy(tableText([[kind === "trend" ? "时间" : "项目", unit],
          ...rows.map(({label,value}) => [label,value])]), "复制数据表", "chart-copy"));
      }
    }
    for (const [view, label] of modes) {
      const button = el("button", "", label);
      button.type = "button";
      button.dataset.view = view;
      button.addEventListener("click", () => selectView(view));
      choices.append(button);
    }
    selectView(initial || modes[0][0]);
    const tools = el("div", "chart-tools");
    tools.append(choices);
    if (action) tools.append(action);
    header.append(title, tools);
    card.append(header, body);
  }
  function render(text, chart, format, key, copy) {
    if (!chart || !valid(text, chart)) return null;
    const {kind, excerpt} = chart;
    const heading = labelOK(chart.title) && excerpt.includes(chart.title) ? chart.title : titles[kind];
    const result = document.createDocumentFragment();
    const [before, after] = text.split(excerpt);
    if (before.trim()) result.append(format(before.trim()));
    const card = el("section", "answer-chart");
    card.dataset.kind = kind;
    card.dataset.chartQuote = excerpt;
    if (key) card.dataset.chartKey = key;
    card.setAttribute("aria-label", heading);
    const data = {chart, heading, format, copy};
    const expand = typeof window.HTMLDialogElement?.prototype.showModal === "function" ? viewerButton(false) : null;
    panel(card, data, null, expand);
    expand?.addEventListener("click", () => {
      const selected = [...card.querySelectorAll(".chart-value")].findIndex(b=>b.getAttribute("aria-pressed")==="true");
      viewer(card, expand, "chart", heading + "大图", (dialog, close) => {
        for (const name of ["shareSelected","shareRest"]) {
          if (card.dataset[name] !== undefined) dialog.dataset[name] = card.dataset[name];
        }
        panel(dialog, data, card.dataset.view, close);
        if (selected >= 0) dialog.querySelectorAll(".chart-value")[selected]?.click();
      });
    });
    result.append(card);
    if (after.trim()) result.append(format(after.trim()));
    return result;
  }
  // Verify the entire saved list, including its order and qualifiers. A
  // shortened, edited or legacy report may not match the stored summary.
  function comparison(decision, remainder, copy) {
    const rows = decision?.summary?.options;
    if (!decision?.option_comparison || !Array.isArray(rows) || rows.length < 2 || rows.length > 4) return null;
    const section = remainder.split("\n## 方案比较\n");
    if (section.length !== 2) return null;
    const lines = section[1].split("\n## ",1)[0].trimEnd().split("\n");
    if (lines.length !== rows.length + 1) return null;
    for (const [index, row] of rows.entries()) {
      if (!row || typeof row.name !== "string" || !row.name.trim() || typeof row.tradeoffs !== "string" ||
          !row.tradeoffs.trim() || (row.conditions != null && typeof row.conditions !== "string")) return null;
      let line = "- " + row.name + "：" + row.tradeoffs;
      if (row.conditions) line = line.replace(/[。；]+$/u,"") + "；适用条件或未知项：" + row.conditions;
      if (lines[index + 1] !== line) return null;
    }
    const card = el("details", "answer-comparison");
    if (decision.result_message_id) card.dataset.analysisKey = decision.result_message_id + "/comparison";
    card.open = decision.option_comparison.expanded === true;
    const header = el("summary", "comparison-heading");
    header.append(mark("comparison"), document.createTextNode("方案对照"), el("span","comparison-count",rows.length + " 个方案"));
    const table = el("table", "comparison-table");
    table.setAttribute("aria-label","各方案的取舍与适用条件");
    const fields = [["name","方案"],["tradeoffs","取舍"]];
    if (rows.some(row => row.conditions)) fields.push(["conditions","适用条件或未知项"]);
    const head = table.createTHead().insertRow();
    for (const [,label] of fields) {
      const title = el("th","",label);
      title.scope = "col";
      head.append(title);
    }
    const group = table.createTBody();
    for (const row of rows) {
      const tr = group.insertRow();
      for (const [field,label] of fields) {
        const cell = el(field === "name" ? "th" : "td","");
        if (field === "name") cell.scope = "row";
        else {
          const tag = el("span","comparison-label",label);
          tag.setAttribute("aria-hidden","true");
          cell.append(tag);
        }
        cell.append(document.createTextNode(row[field] || "报告未说明"));
        tr.append(cell);
      }
    }
    const note = el("div","comparison-note",lines[0]);
    if (copy) note.append(copy(tableText([fields.map(([,label]) => label),
      ...rows.map(row => fields.map(([field]) => row[field] || "报告未说明")), ["说明", lines[0]]]),
      "复制对照表", "chart-copy"));
    card.append(header, table, note);
    return card;
  }
  window.RoundtableViewer = Object.freeze({open:viewer, button:viewerButton});
  window.RoundtableCharts = Object.freeze({render, comparison, tableText, tableTools, trialSchedule, scheduleHint, breakdown});
})();
