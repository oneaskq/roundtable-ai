/* Read-only, local projections of one exact passage in a completed answer. */
(() => {
  "use strict";
  const titles = {timeline:"时间安排", bars:"数值对比", trend:"变化趋势"};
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
  function valid(text, chart) {
    const {kind, rows, unit, excerpt} = chart;
    if (!Object.prototype.hasOwnProperty.call(titles, kind) || typeof excerpt !== "string" || !excerpt.trim() ||
        !text.includes(excerpt) || text.indexOf(excerpt) !== text.lastIndexOf(excerpt) ||
        !Array.isArray(rows) || rows.length < 2 || rows.length > 24 ||
        !rows.every(row => row && labelOK(row.label) && excerpt.includes(row.label))) return false;
    if (kind === "timeline") {
      return rows.length >= 3 && rows.every(({start,end,rest}, i) =>
        Number.isInteger(start) && Number.isInteger(end) && start >= 0 && start < end && end <= 1440 &&
        typeof rest === "boolean" && (!i || start === rows[i - 1].end));
    }
    return labelOK(unit) && rows.length <= 12 && (kind !== "trend" || rows.length >= 3) &&
      rows.every(r => typeof r.value === "string" && /^\d{1,12}(\.\d{1,5})?$/.test(r.value) && excerpt.includes(r.value)) &&
      rows.some(r => Number(r.value) > 0);
  }

  function mark(kind) {
    const icon = svg("svg", {viewBox:"0 0 24 24", "aria-hidden":true, class:"chart-icon", fill:"none",
      stroke:"currentColor", "stroke-width":"1.8", "stroke-linecap":"round", "stroke-linejoin":"round"});
    if (kind === "timeline") icon.append(svg("circle", {cx:12,cy:12,r:9}),svg("path",{d:"M12 6.5V12l4 2.5"}));
    else if (kind === "comparison") icon.append(svg("rect", {x:3,y:4,width:18,height:16,rx:3}),svg("path",{d:"M3 10h18M11 10v10"}));
    else icon.append(svg("path", {d:kind === "bars" ? "M4 4v16m4-14h10M8 12h6M8 18h13" :
      "M3 18l6-7 4 3 8-9m-6 0h6v6"}));
    return icon;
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
  function timeline(rows, view) {
    const first = rows[0].start, last = rows[rows.length - 1].end, total = last - first;
    const panel = el("div", "chart-schedule"), grouped = new Map();
    const strip = el("div", "chart-strip");
    strip.setAttribute("aria-hidden", "true");
    const agenda = el("div", "chart-agenda");
    let pause = 0, colors = 0;
    for (const {label, start, end, rest} of rows) {
      const minutes = end - start;
      if (rest) pause += minutes;
      if (!grouped.has(label)) grouped.set(label, {label, value:0, count:0, color:rest ? "rest" : String(colors++ % 6)});
      const item = grouped.get(label);
      item.value += minutes;
      item.count++;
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
    } else panel.append(agenda);
    return panel;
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

  function render(text, chart, format, key) {
    if (!chart || !valid(text, chart)) return null;
    const {kind, excerpt, rows, unit} = chart;
    const heading = labelOK(chart.title) && excerpt.includes(chart.title) ? chart.title : titles[kind];
    const result = document.createDocumentFragment();
    const [before, after] = text.split(excerpt);
    if (before.trim()) result.append(format(before.trim()));
    const card = el("section", "answer-chart");
    card.dataset.kind = kind;
    card.dataset.chartQuote = excerpt;
    if (key) card.dataset.chartKey = key;
    card.setAttribute("aria-label", heading);
    const header = el("div", "chart-heading");
    const title = el("span", "chart-title");
    title.append(mark(kind), document.createTextNode(heading));
    const choices = el("div", "chart-switch");
    choices.setAttribute("role", "group");
    choices.setAttribute("aria-label", "切换" + titles[kind] + "的显示方式");
    const body = el("div", "chart-body");
    const modes = kind === "timeline" ? [["slots","时段"],["tasks","任务"],["text","原文"]] :
      [["plot","图表"],["text","原文"]];
    function selectView(view) {
      if (card.dataset.view === view) return;
      card.dataset.view = view;
      for (const button of choices.children) button.setAttribute("aria-pressed", String(button.dataset.view === view));
      if (view === "text") {
        const original = el("div", "chart-original");
        original.append(format(excerpt));
        body.replaceChildren(original);
      } else if (kind === "timeline") body.replaceChildren(timeline(rows, view));
      else body.replaceChildren(kind === "trend" ? trend(rows, unit) : bars(rows, unit));
    }
    for (const [view, label] of modes) {
      const button = el("button", "", label);
      button.type = "button";
      button.dataset.view = view;
      button.addEventListener("click", () => selectView(view));
      choices.append(button);
    }
    selectView(modes[0][0]);
    header.append(title, choices);
    card.append(header, body);
    result.append(card);
    if (after.trim()) result.append(format(after.trim()));
    return result;
  }
  // Verify the entire saved list, including its order and qualifiers. A
  // shortened, edited or legacy report may not match the stored summary.
  function comparison(decision, remainder) {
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
    card.append(header, table, el("div","comparison-note",lines[0]));
    return card;
  }
  window.RoundtableCharts = Object.freeze({render, comparison});
})();
