/* Small, DOM-only message formatter. Model output is always untrusted text. */
(() => {
  "use strict";

  const node = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  };

  function safeLink(value) {
    if (!/^https?:\/\//i.test(value) || /[\u0000-\u0020\u007f]/.test(value)) return null;
    try {
      const url = new URL(value);
      if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
      return url.href;
    } catch { return null; }
  }

  function link(label, destination) {
    const href = safeLink(destination);
    if (!href) return null;
    const anchor = node("a", "message-link", label);
    anchor.href = href;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    return anchor;
  }

  function findItalicClose(text, start) {
    let cursor = start;
    while (cursor < text.length) {
      const ch = text[cursor];
      if (ch === "\\" && cursor + 1 < text.length) { cursor += 2; continue; }
      if (ch === "`") {
        let len = 1;
        while (text[cursor + len] === "`") len++;
        const close = text.indexOf("`".repeat(len), cursor + len);
        cursor = close >= 0 ? close + len : cursor + len;
        continue;
      }
      if (ch === "*" && text[cursor + 1] === "*") {
        const close = text.indexOf("**", cursor + 2);
        if (close > cursor + 2) { cursor = close + 2; continue; }
      }
      if (ch === "*" && text[cursor + 1] !== "*" && !/\s/.test(text[cursor - 1] || "")) {
        return cursor;
      }
      cursor++;
    }
    return -1;
  }

  function appendInline(parent, text, depth = 0) {
    if (depth > 8) { parent.append(document.createTextNode(text)); return; }
    let index = 0;
    let plain = "";
    const flush = () => { if (plain) { parent.append(document.createTextNode(plain)); plain = ""; } };
    while (index < text.length) {
      const char = text[index];
      if ((char === "\\" || char === "$") && window.RoundtableMath) {
        if (char === "\\" && text[index+1] === "$") {
          plain += "$"; index += 2; continue;
        }
        const part = window.RoundtableMath.token(text, index);
        if (part) {
          flush();
          const formula = window.RoundtableMath.formula(part);
          index = part.next;
          const suffix = !part.display && text.slice(index,index+4).match(/^[，。、；：！？）》】」』”’]+/u)?.[0];
          if (suffix) {
            // Punctuation must not wrap to a line by itself after an equation.
            const group = node("span","formula-phrase");
            group.append(formula, document.createTextNode(suffix));
            parent.append(group);
            index += suffix.length;
          } else parent.append(formula);
          continue;
        }
        if (char === "\\" && /[\[(]/u.test(text[index+1] || "")) { plain += char; index++; continue; }
      }
      if (char === "\\" && /[\\`*_[\]{}()#+.!>~|-]/.test(text[index + 1] || "")) {
        plain += text[index + 1]; index += 2; continue;
      }
      if (char === "\n") { flush(); parent.append(node("br")); index++; continue; }
      if (char === "`") {
        let length = 1;
        while (text[index + length] === "`") length++;
        const delimiter = "`".repeat(length);
        const end = text.indexOf(delimiter, index + length);
        if (end >= 0) {
          flush();
          let content = text.slice(index + length, end).replace(/\n/g, " ");
          if (/^ .* $/.test(content) && /[^ ]/.test(content)) content = content.slice(1, -1);
          parent.append(node("code", "message-inline-code", content));
          index = end + length; continue;
        }
        plain += delimiter; index += length; continue;
      }
      if (char === "*" && text[index + 1] === "*" && text[index + 2] === "*" && text[index + 3] !== "*") {
        const end = text.indexOf("***", index + 3);
        if (end > index + 3) {
          flush(); const strong = node("strong"); const em = node("em");
          appendInline(em, text.slice(index + 3, end), depth + 1);
          strong.append(em); parent.append(strong); index = end + 3; continue;
        }
      }
      if ((char === "*" || char === "_") && text[index + 1] === char) {
        const delimiter = char + char;
        const end = text.indexOf(delimiter, index + 2);
        if (end > index + 2) {
          flush(); const strong = node("strong");
          appendInline(strong, text.slice(index + 2, end), depth + 1);
          parent.append(strong); index = end + 2; continue;
        }
      }
      if (char === "*" && text[index + 1] !== "*" && !/\s/.test(text[index + 1] || "")) {
        const end = findItalicClose(text, index + 1);
        if (end > index + 1) {
          flush(); const em = node("em");
          appendInline(em, text.slice(index + 1, end), depth + 1);
          parent.append(em); index = end + 1; continue;
        }
      }
      if (char === "~" && text[index + 1] === "~") {
        const end = text.indexOf("~~", index + 2);
        if (end > index + 2) {
          flush(); const del = node("del");
          appendInline(del, text.slice(index + 2, end), depth + 1);
          parent.append(del); index = end + 2; continue;
        }
      }
      // A bounded label scan prevents repeated unmatched '[' from doing quadratic work.
      if (char === "[" && text[index - 1] !== "!") {
        const closing = text.slice(index + 1, index + 2049).indexOf("](");
        if (closing >= 0) {
          const labelEnd = index + 1 + closing;
          let end = labelEnd + 2;
          let nesting = 1;
          while (end < text.length && end - labelEnd < 4096 && nesting) {
            if (text[end] === "(") nesting++;
            if (text[end] === ")") nesting--;
            if (nesting) end++;
          }
          if (!nesting) {
            const anchor = link(text.slice(index + 1, labelEnd), text.slice(labelEnd + 2, end));
            if (anchor) { flush(); parent.append(anchor); index = end + 1; continue; }
          }
        }
      }
      if (char === "<") {
        const end = text.indexOf(">", index + 1);
        if (end >= 0 && end - index < 4096) {
          const destination = text.slice(index + 1, end);
          const anchor = link(destination, destination);
          if (anchor) { flush(); parent.append(anchor); index = end + 1; continue; }
        }
      }
      plain += char; index++;
    }
    flush();
  }

  function copyButton(source, label, className) {
    const copy = node("button", className, label);
    copy.type = "button";
    copy.setAttribute("aria-live", "polite");
    let resetTimer;
    copy.addEventListener("click", async () => {
      if (copy.disabled) return;
      copy.disabled = true;
      clearTimeout(resetTimer);
      try {
        if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable");
        await navigator.clipboard.writeText(typeof source === "function" ? source() : source);
        copy.textContent = "已复制";
        copy.setAttribute("data-copied", "yes");
      } catch {
        copy.textContent = className === "message-code-copy" ? "请手动复制" : "复制失败，请选中文本";
        copy.setAttribute("data-copied", "no");
      }
      finally {
        copy.disabled = false;
        resetTimer = setTimeout(() => { copy.textContent = label; copy.removeAttribute("data-copied"); }, 3000);
      }
    });
    return copy;
  }

  function codeBlock(source, language, copyLabel = "复制代码") {
    if (window.RoundtableCode) return window.RoundtableCode.render(source, language, copyLabel, copyButton);
    const pre = node("pre");
    pre.className = "message-plain-code";
    pre.append(node("code", "", source));
    return pre;
  }

  const fence = (line) => line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
  const listItem = (line) => line.match(/^ {0,3}([-+*]|\d{1,9}[.)])\s+(.+)$/);
  const heading = (line) => line.match(/^ {0,3}(#{1,6})\s+(.+)$/);
  const rule = (line) => /^ {0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$/.test(line);
  const quote = (line) => /^ {0,3}> ?/.test(line);

  function splitTableRow(line) {
    let trimmed = line.trim();
    if (!trimmed || !trimmed.includes("|")) return null;
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|")) {
      let slashes = 0;
      for (let i = trimmed.length - 2; i >= 0 && trimmed[i] === "\\"; i--) slashes++;
      if (slashes % 2 === 0) trimmed = trimmed.slice(0, -1);
    }
    const cells = [];
    let current = "";
    for (let i = 0; i < trimmed.length; i++) {
      if ((trimmed[i] === "$" || trimmed[i] === "\\") && window.RoundtableMath) {
        const math = window.RoundtableMath.token(trimmed, i);
        if (math) { current += math.source; i = math.next-1; continue; }
      }
      if (trimmed[i] === "\\" && trimmed[i + 1] === "|") {
        current += "|"; i++; continue;
      }
      if (trimmed[i] === "|") {
        cells.push(current.trim());
        current = "";
        continue;
      }
      current += trimmed[i];
    }
    cells.push(current.trim());
    return cells;
  }

  function tableAlignments(line) {
    if (!line || !line.includes("|")) return null;
    const cells = splitTableRow(line);
    if (!cells || !cells.length || cells.length > 32) return null;
    const aligns = [];
    for (const cell of cells) {
      if (!/^:?-+:?$/.test(cell)) return null;
      const left = cell.startsWith(":");
      const right = cell.endsWith(":");
      aligns.push(left && right ? "center" : right ? "right" : left ? "left" : "");
    }
    return aligns;
  }

  function tableStart(headerLine, dividerLine) {
    if (!headerLine || !dividerLine || !headerLine.includes("|")) return null;
    if (fence(headerLine) || heading(headerLine) || rule(headerLine) || listItem(headerLine) || quote(headerLine)) return null;
    const aligns = tableAlignments(dividerLine);
    if (!aligns) return null;
    const headers = splitTableRow(headerLine);
    if (!headers || headers.length !== aligns.length) return null;
    return {headers, aligns};
  }

  const startsBlock = (line, nextLine = "") => !line.trim() || fence(line) || heading(line) || rule(line) || listItem(line) || quote(line) ||
    /^ {0,3}(?:\$\$|\\\[)/u.test(line) || Boolean(tableStart(line, nextLine));

  function evidenceIndex(decision) {
    const evidence = new Map();
    for (const entry of decision.evidence || []) {
      if (entry?.id) evidence.set(entry.id, evidence.has(entry.id) ? null : entry);
    }
    return evidence;
  }

  function resolveEvidence(evidence, ids) {
    if (!Array.isArray(ids) || !ids.length) return [];
    // One citation repeated in a reply is still one source. Duplicate source
    // records stay ambiguous in evidenceIndex and invalidate the whole link.
    const entries = Array.from(new Set(ids), id => evidence.get(id));
    return entries.every(entry => entry && (entry.type === "calculation"
      ? entry.status === "executed" && entry.expression && entry.result != null : entry.excerpt)) ? entries : [];
  }

  function reportSources(decision) {
    const evidence = evidenceIndex(decision);
    const references = new Map();
    for (const row of decision.report_references || []) {
      if (!Array.isArray(row?.ids) || typeof row.line !== "string") continue;
      const entries = resolveEvidence(evidence, row.ids);
      if (!entries.length) continue;
      const suffix = "（依据 " + row.ids.join("、") + "）";
      const keys = [row.line + suffix];
      // Older reports identified this same checked claim without printing its IDs.
      if (row.legacy_match) keys.push(row.line);
      for (const key of keys) {
        const parts = key.replace(/\r\n?/g, "\n").split("\n");
        const id = row.section + "\n" + parts[0];
        if (!references.has(id)) references.set(id, []);
        references.get(id).push({section:row.section, basisKind:row.basis_kind, line:row.line, entries, suffix, parts,
          change:row.accepted_change});
      }
    }
    return references;
  }

  function sourceDetail(entry, showResult = false) {
    const calculation = entry.type === "calculation";
    const detail = node("details", "report-evidence");
    const shortResult = showResult && /^-?\d{1,12}(?:\.\d{1,6})?$/.test(String(entry.result));
    const title = shortResult ? "核验算式 · " + entry.result : "计算过程";
    detail.append(node("summary", "", calculation ? title : entry.name || "查看原文"));
    detail.append(node(calculation ? "code" : "blockquote", "", calculation
      ? entry.expression + " = " + entry.result : entry.excerpt));
    if (entry.scope) detail.append(node("p", "", entry.scope));
    if (entry.type === "web" && entry.url) {
      if (entry.retrieved_at) detail.append(node("small", "", "读取时间 " + entry.retrieved_at));
      if (entry.attribution) detail.append(node("small", "", entry.attribution));
      const origin = link("打开原网页", entry.url);
      if (origin) detail.append(origin);
    }
    return detail;
  }

  function blocks(lines, depth = 0, references = null, cited = null) {
    const result = document.createDocumentFragment();
    let section = "";
    for (let index = 0; index < lines.length;) {
      const line = lines[index];
      if (!line.trim()) { index++; continue; }
      const opening = fence(line);
      if (opening) {
        const delimiter = opening[1];
        let end = index + 1;
        while (end < lines.length) {
          const close = lines[end].match(/^ {0,3}(`{3,}|~{3,})\s*$/);
          if (close && close[1][0] === delimiter[0] && close[1].length >= delimiter.length) break;
          end++;
        }
        result.append(codeBlock(lines.slice(index + 1, end).join("\n"), opening[2]));
        index = end < lines.length ? end + 1 : end; continue;
      }
      const formula = window.RoundtableMath?.block(lines, index);
      if (formula) {
        const paragraph = node("p","message-equation");
        paragraph.append(window.RoundtableMath.formula(formula, copyButton));
        result.append(paragraph);
        index = formula.after;
        continue;
      }
      const title = heading(line);
      if (title) {
        section = title[1] === "##" ? title[2] : "";
        const element = node(`h${title[1].length}`);
        const label = references && section === "重要分歧与核验" ? "成员核验记录" : title[2].replace(/\s+#+\s*$/, "");
        appendInline(element, label);
        result.append(element); index++; continue;
      }
      if (rule(line)) { result.append(node("hr")); index++; continue; }
      if (quote(line) && depth < 8) {
        const quoted = [];
        while (index < lines.length && quote(lines[index])) quoted.push(lines[index++].replace(/^ {0,3}> ?/, ""));
        const element = node("blockquote"); element.append(blocks(quoted, depth + 1)); result.append(element); continue;
      }
      const table = tableStart(line, lines[index + 1]);
      if (table) {
        const start = index, overflow = [];
        index += 2;
        const rows = [];
        while (index < lines.length && rows.length < 500) {
          const rowLine = lines[index];
          if (!rowLine.trim() || !rowLine.includes("|") || fence(rowLine) || heading(rowLine) || rule(rowLine) || quote(rowLine) ||
              (!rowLine.trimStart().startsWith("|") && listItem(rowLine))) break;
          const parsed = splitTableRow(rowLine);
          if (!parsed) break;
          // GFM drops excess columns. Preserve non-empty data that would
          // otherwise be invisible both in the table and on the clipboard.
          if (parsed.slice(table.headers.length).some(Boolean)) {
            overflow.push("第 " + (rows.length + 1) + " 行原文\n" + rowLine);
          }
          rows.push(parsed);
          index++;
        }
        const wrap = node("div", "message-table-wrap");
        const tableEl = node("table", "message-table");
        wrap.setAttribute("tabindex", "0");
        wrap.setAttribute("role", "region");
        wrap.setAttribute("aria-label", "表格内容，可横向滚动");
        const thead = node("thead");
        const headRow = node("tr");
        table.headers.forEach((cell, col) => {
          const th = node("th", table.aligns[col] ? `align-${table.aligns[col]}` : "");
          th.setAttribute("scope", "col");
          appendInline(th, cell);
          headRow.append(th);
        });
        thead.append(headRow);
        tableEl.append(thead);
        if (rows.length) {
          const tbody = node("tbody");
          for (const row of rows) {
            const tr = node("tr");
            for (let col = 0; col < table.aligns.length; col++) {
              const td = node("td", table.aligns[col] ? `align-${table.aligns[col]}` : "");
              appendInline(td, row[col] ?? "");
              if ((col === 0 && td.textContent.length <= 6) ||
                  /^\d{1,2}[:：]\d\d\s*[-~～–—至]\s*\d{1,2}[:：]\d\d$/u.test(td.textContent)) {
                td.setAttribute("data-compact", "");
              }
              tr.append(td);
            }
            tbody.append(tr);
          }
          tableEl.append(tbody);
        }
        wrap.append(tableEl);
        const block = node("div", "message-grid");
        if (overflow.length) {
          const warning = node("details", "table-mismatch");
          warning.open = true;
          const original = node("pre", "", overflow.join("\n\n"));
          original.setAttribute("tabindex", "0");
          original.setAttribute("role", "region");
          original.setAttribute("aria-label", "列数不匹配的原文");
          warning.append(node("summary", "", "有 " + overflow.length + " 行超出表头列数，请核对原文"), original);
          block.append(warning);
        }
        block.append(wrap);
        if (window.RoundtableCharts?.tableTools) {
          if (overflow.length) {
            block.append(copyButton(lines.slice(start,index).join("\n"), "复制表格原文", "chart-copy"));
          } else {
            // Retain the exact Markdown for a header + one-row quotation.
            // Never build a quote from rendered labels or padded empty cells.
            const complete = table.headers.every(Boolean) && rows.every(row=>row.length===table.headers.length);
            window.RoundtableCharts.tableTools(block, tableEl, copyButton, complete ? lines.slice(start,index) : null);
          }
        }
        result.append(block);
        continue;
      }
      const first = listItem(line);
      if (first) {
        const ordered = /^\d/.test(first[1]);
        const list = node(ordered ? "ol" : "ul");
        if (ordered && parseInt(first[1], 10) !== 1) list.setAttribute("start", String(parseInt(first[1], 10)));
        while (index < lines.length) {
          const item = listItem(lines[index]);
          if (!item || /^\d/.test(item[1]) !== ordered) break;
          index++;
          const candidates = references?.get(section + "\n" + item[2]) || [];
          const matches = candidates.filter(candidate => candidate.parts.slice(1)
            .every((line, offset) => line === lines[index + offset]));
          const reference = matches.length && matches.every(match => match.line === matches[0].line &&
            match.suffix === matches[0].suffix) ? matches[0] : null;
          if (reference) index += reference.parts.length - 1;
          const content = [reference ? reference.line : item[2]];
          while (index < lines.length && /^ {2,}\S/.test(lines[index]) && !startsBlock(lines[index], lines[index + 1])) content.push(lines[index++].trimStart());
          const element = node("li");
          appendInline(element, content.join("\n"));
          if (reference) {
            element.append(...reference.entries.map(entry => sourceDetail(entry)));
            cited?.push(reference);
          }
          list.append(element);
        }
        result.append(list); continue;
      }
      const paragraph = [line]; index++;
      while (index < lines.length && !startsBlock(lines[index], lines[index + 1])) paragraph.push(lines[index++]);
      const element = node("p"); appendInline(element, paragraph.join("\n")); result.append(element);
    }
    return result;
  }

  const stanceLabels = new Map([["support", "支持"], ["conditional", "有条件支持"], ["oppose", "反对"]]);

  function opinionPreview(decision) {
    const subjects = new Map();
    const missing = [];
    for (const member of decision.participants || []) {
      const opinion = (decision.final_opinions || []).find(row => row?.participant === member.id);
      if (!opinion || !stanceLabels.has(opinion.stance)) {
        missing.push(member.label);
        continue;
      }
      // Members can be speaking about different proposals. Only count votes on the same named subject.
      const subject = opinion.subject || member;
      if (!subjects.has(subject)) subjects.set(subject, []);
      subjects.get(subject).push({...opinion, name: member.label});
    }
    const content = document.createDocumentFragment();
    for (const [subject, opinions] of subjects) {
      const counts = [...stanceLabels].flatMap(([stance, label]) => {
        const count = opinions.filter(row => row.stance === stance).length;
        return count ? [count + " 位" + label] : [];
      });
      const title = typeof subject === "string" ? subject : subject.label + "（未指明方案）";
      content.append(node("div", "report-opinion-tally", title + " · " + counts.join("，")));
      const reasons = new Map();
      for (const opinion of opinions) {
        if (!opinion.reason) continue;
        const warning = opinion.calculation_warning ? " 【算式核对】" + opinion.calculation_warning : "";
        const description = stanceLabels.get(opinion.stance) + "：" + opinion.reason + warning;
        if (!reasons.has(description)) reasons.set(description, []);
        reasons.get(description).push(opinion.name);
      }
      for (const [description, names] of reasons) {
        content.append(node("div", "report-opinion-reason", names.join("、") + " " + description));
      }
    }
    if (missing.length) content.append(node("div", "report-opinion-note", missing.join("、") + "未作最终表态"));
    if (decision.user_updates_during_discussion) content.append(node("div", "report-opinion-note",
      decision.discussion_checks ? "部分意见可能基于补充前的条件，请对照复评。" : "部分意见基于你补充前的条件。"));
    return content;
  }

  function disclosure(label, ...contents) {
    const detail = node("details", "report-check");
    detail.append(node("summary", "", label), ...contents);
    return detail;
  }

  function checkPreview(checks, add, highlight = false) {
    if (!checks) return;
    const {changes = [], missing = [], premises = [], coverage = [], shared = []} = checks;
    // Use only the server's matched note and author's original claim. Model
    // text is never interpreted as a source link, markup, or another vote.
    if (changes.length || missing.length) {
      const group = document.createDocumentFragment();
      const seen = new Set();
      for (const change of changes) {
        if (change.note && !seen.has(change.number)) {
          group.append(node("div", "report-check-note", "你的第 " + change.number + " 条补充 · " + change.note));
          seen.add(change.number);
        }
        const item = node("div", "report-check-item");
        item.append(node("strong", "", change.by + " · " + change.label + "（补充 " + change.number + "）"),
          node("div", "report-check-original", "原判断 · " + change.claim), node("div", "", change.reason));
        group.append(item);
      }
      for (const row of coverage) {
        if (!row.effects.length && !row.missing.length) continue;
        const note = row.note && !seen.has(row.number) ? " · " + row.note : "";
        group.append(node("div", "report-check-note", "你的第 " + row.number + " 条补充" + note));
        for (const item of row.effects) {
          group.append(node("div", "report-check-item", item.by + " · " + item.effect));
        }
        if (row.missing.length) group.append(node("div", "report-opinion-note",
          row.missing.join("、") + "未单独记录这条补充的影响。"));
      }
      if (!coverage.length && missing.length) group.append(node("div", "report-opinion-note",
        missing.join("、") + "没有单独记录对最新补充的复评。"));
      const label = [], grouped = new Set();
      for (const item of changes) {
        if (!item.member_id) label.push(item.by + " " + item.label);
        else if (!grouped.has(item.member_id)) {
          grouped.add(item.member_id);
          label.push(item.by + " 逐项复评");
        }
      }
      const gaps = coverage.filter(row => row.missing.length).map(row => row.number);
      if (gaps.length) label.unshift("第 " + gaps.join("、") + " 条补充缺少部分复评");
      else if (missing.length) label.push(missing.join("、") + " 未记录复评");
      // Never infer that the final decision changed from a vote, or from free
      // text. Only highlight a member's recorded revision tied to the last note.
      const latest = Math.max(0, ...[...changes, ...coverage].map(row => row.number || 0));
      const current = highlight && latest ? changes.filter(item => item.number === latest &&
        item.note && item.by && item.reason) : [];
      const focus = current.find(item => item.decision === "revise") || current.find(item => item.decision === "open");
      if (focus) {
        const value = node("div", "report-revision");
        const who = focus.by + (focus.decision === "revise" ? " 修正了判断" : " 暂时无法确定");
        const summary = gaps.length || missing.length ? label.join(" · ") : "对照你的补充与成员原判断";
        value.append(node("div", "report-revision-text", who + " · " + focus.reason), disclosure(summary, group));
        add("补充后的复评", value);
      } else {
        add("补充后的复评", disclosure(label.join(" · "), group));
      }
    }
    if (shared.length) {
      const group = document.createDocumentFragment();
      for (const [index, check] of shared.entries()) {
        const item = node("div", "report-check-item");
        item.append(node("div", "", "另一种可能 · " + check.alternative),
          node("div", "", "如何验证 · " + check.test), node("div", "", "会改变什么 · " + check.effect),
          node("div", "report-check-original", check.by + " 的判断 · " + check.own_claim),
          node("div", "report-check-original", check.about + " 的判断 · " + check.peer_claim));
        const detail = disclosure(check.by + " 提出 · " + check.premise, item);
        group.append(detail);
        if (highlight && index === 0 && check.test) {
          group.append(node("div", "report-test-teaser", "可先验证 · " + check.test));
        }
      }
      add("可能的盲区", group);
    }
    if (premises.length) {
      const items = premises.map(check => {
        const item = node("div", "report-check-item");
        item.append(node("strong", "", check.premise), node("div", "", check.effect),
          node("div", "report-check-original", check.by + " 核对 " + check.about + " 的判断 · " + check.claim));
        return item;
      });
      add("关键前提", disclosure(premises.length === 1 ? premises[0].premise : "哪些条件会改变建议？", ...items));
    }
  }

  function draftCard(draft, author) {
    const card = node("div", "sendable-draft");
    if (author) card.append(node("small", "report-check-original", "来自 " + author + " 对你的回复"));
    card.append(node("p", "sendable-text", draft), copyButton(draft, "复制这段话", "sendable-copy"));
    return card;
  }

  function showDraftChange(container, item) {
    const {start, before, after} = item.draft_change || {};
    if (!Number.isInteger(start) || start < 0 || typeof before !== "string" || !before ||
        typeof after !== "string" || !after || before === after || before.length > 140 || after.length > 140) return;
    const text = container.querySelector(".sendable-draft .sendable-text");
    if (!text || text.textContent !== item.sendable_text) return;
    const chars = Array.from(text.textContent);
    const next = Array.from(after);
    if (chars.slice(start, start + next.length).join("") !== after) return;
    // Mark just the changed part of a longer name. Keep combined emoji and
    // combining characters intact by comparing complete graphemes.
    let left = start, right = start + next.length;
    if (typeof Intl.Segmenter === "function") {
      const segments = new Intl.Segmenter(undefined, {granularity:"grapheme"});
      const split = value => Array.from(segments.segment(value), part => part.segment);
      const a = split(before), b = split(after);
      let from = 0, end = 0;
      while (from < a.length && from < b.length && a[from] === b[from]) ++from;
      while (end < a.length - from && end < b.length - from && a.at(-1-end) === b.at(-1-end)) ++end;
      if (from + end < b.length) {
        left += Array.from(b.slice(0, from).join("")).length;
        right -= Array.from(b.slice(b.length-end).join("")).length;
      }
    }
    text.replaceChildren(document.createTextNode(chars.slice(0,left).join("")),
      node("mark", "draft-change", chars.slice(left,right).join("")),
      document.createTextNode(chars.slice(right).join("")));
    const detail = node("details", "draft-comparison");
    detail.dataset.analysisKey = item.id + "/edit";
    const diff = node("div");
    for (const [label, value] of [["原文",before],["改为",after]]) {
      diff.append(node("small","",label),node("span","",value));
    }
    detail.append(node("summary","","对照改动"),diff);
    text.parentNode.append(detail);
  }

  function withoutTrailingDraft(text, draft) {
    if (!draft || !text) return text;
    const end = text.trimEnd();
    const suffix = [draft, "“" + draft + "”", "「" + draft + "」", '"' + draft + '"'].find(s => end.endsWith(s));
    if (!suffix) return text;
    const before = end.slice(0, end.length - suffix.length);
    // Remove only an introduction immediately preceding this exact, server-checked draft.
    return before.replace(/(?:可(?:以)?(?:原样发送|直接发送|单独复制这(?:一)?行)|(?:可以|你可以|直接)(?:这样|这么)问)[：:]\s*$/u, "").trimEnd();
  }

  function acceptedPreview(row) {
    const change = row.change;
    const author = change.authors.join("、"), reviewer = change.reviewers.join("、");
    const result = node("div", "accepted-change");
    const primary = row.entries[0];
    if (primary.type === "calculation") {
      const expression = primary.expression.replace(/\*/g, " × ").replace(/\//g, " ÷ ").replace(/ +/g, " ");
      result.append(node("strong", "accepted-math", expression + " = " + primary.result),
        node("div", "accepted-scope", primary.scope));
    } else {
      result.append(node("div", "", change.objection));
    }
    const details = disclosure(author + " 已接受核验意见",
      node("div", "report-check-original", "原主张 · " + change.original),
      node("div", "", reviewer + " · " + change.objection),
      node("div", "", author + " · " + change.response));
    if (primary.type === "calculation")
      details.append(node("small", "report-check-note", "系统核对了算式。输入数字和适用范围仍需对照原始资料。"));
    details.append(...row.entries.slice(1).map(entry => sourceDetail(entry)));
    result.append(details);
    if (primary.type !== "calculation") result.append(sourceDetail(primary));
    return result;
  }

  function reportPreview(decision, cited, draft, compact) {
    const preview = node("dl", "report-preview");
    const add = (title, content) => {
      if (!content) return;
      const value = node("dd");
      value.append(content);
      preview.append(node("dt", "", title), value);
    };
    const checks = decision.discussion_checks;
    const explicit = ["roundtable", "deep"].includes(decision.discussion_mode);
    if (!explicit) checkPreview(checks, add);
    // A repeated line should not displace a distinct condition or action.
    // Compare whole text only. Keep near-matches, qualifiers and contradictory
    // numbers, and retain every original line in the full report.
    const shown = new Set(explicit ? [decision.summary.recommendation.trim()] : []);
    const firstText = (items, stripDraft = false) => {
      for (const item of Array.isArray(items) ? items : []) {
        if (typeof item !== "string") continue;
        const text = (stripDraft ? withoutTrailingDraft(item, draft) : item).trim();
        if (!text || shown.has(text)) continue;
        if (explicit) shown.add(text);
        return text;
      }
      return "";
    };
    const condition = firstText(decision.summary.conditions);
    const next = firstText(decision.summary.next_steps, true);
    if (!explicit && condition && !compact) add("成立条件", blocks(condition.split("\n")));
    if (!explicit && next && !compact) add("下一步", blocks(next.split("\n")));
    // Use an actual matched report citation. A member's stance alone provides no source link.
    // A matched excerpt attached only to a peer review may have been
    // superseded by a correction. It is still accessible in the full report.
    const basisRows = explicit ? cited.filter(row => row.section === "主要依据") : cited;
    const conflict = basisRows.find(row => row.basisKind === "conflict");
    // A correction is tied to the exact rendered finding, matching evidence
    // and the original author's response. Keep uncertain or older cases in
    // the full record, without promoting them to a current recommendation.
    const accepted = explicit && !compact && !conflict && !decision.user_updates_during_discussion &&
      !decision.last_update && cited.find(row => row.change?.authors?.length && row.change.reviewers?.length &&
        row.change.original && row.change.objection && row.change.response);
    if (accepted) add("成员更正", acceptedPreview(accepted));
    const actions = () => {
      if (!explicit || compact) return;
      if (decision.summary.priority_quote && !decision.user_updates_during_discussion)
        add("你补充的偏好", node("div", "", decision.summary.priority_quote));
      if (condition) add("成立条件", blocks(condition.split("\n")));
      if (next) add("下一步", blocks(next.split("\n")));
      const gap = firstText(decision.summary.unknowns);
      if (gap) add("尚待核实", node("div", "", gap));
    };
    if (!conflict) actions();
    if (basisRows.length) {
      const first = conflict || basisRows.find(row => row.basisKind === "correction") || basisRows[0];
      const evidence = node("div");
      appendInline(evidence, first.line);
      evidence.append(...first.entries.map(entry => sourceDetail(entry)));
      add(first.basisKind === "conflict" ? "依据有冲突" : "报告依据", evidence);
    } else if (explicit && !compact && !accepted) {
      const basis = decision.summary.basis?.find(item => typeof item.text === "string" &&
        item.text.trim() && !shown.has(item.text.trim()));
      if (basis) {
        const label = ({inference:"模型推断", user_stated:"你提供的信息"})[basis.status] || "待核实的依据";
        add(label, node("div", "", basis.text));
      }
    }
    if (conflict) actions();
    if (explicit) checkPreview(checks, add, !compact);
    if (decision.participants?.length && Array.isArray(decision.final_opinions)) {
      const current = decision.final_opinions.filter(opinion => opinion.subject && opinion.reason &&
        decision.participants.some(person => person.id === opinion.participant));
      const opposed = current.some(a => a.stance === "oppose" && current.some(b =>
        b.stance === "support" && a.participant !== b.participant && a.subject === b.subject));
      const opinions = opinionPreview(decision);
      if (explicit && opposed) add("意见分歧", opinions);
      else if (!explicit || decision.final_opinions.length) {
        add("成员意见", compact || checks || explicit ? disclosure("查看立场和理由", opinions) : opinions);
      }
    }
    return preview;
  }

  function linkDirectSources(body, references) {
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    const rows = [];
    while (walker.nextNode()) {
      const text = walker.currentNode;
      if (!/[\[【]s\d/i.test(text.data) ||
          text.parentElement?.closest("code, pre, button, a, blockquote, details, .sendable-draft, .message-formula")) continue;
      rows.push(text);
    }
    for (const row of rows) {
      const pieces = [];
      let start = 0;
      for (const match of row.data.matchAll(/\[(S[1-9]\d?)\]|【(S[1-9]\d?)】/gi)) {
        const ref = (match[1] || match[2]).toUpperCase();
        const targets = references.get(ref);
        if (!targets) continue;
        const text = row.data.slice(start, match.index);
        const tail = text.match(/[\p{Script=Han}]{1,4}[，。！？,.!?]?\s*$/u)?.[0] || "";
        pieces.push(document.createTextNode(text.slice(0, text.length - tail.length)));
        const group = node("span", "direct-reference-group", tail);
        const button = node("button", "direct-reference", ref);
        button.type = "button";
        button.title = "查看原文 " + ref;
        button.setAttribute("aria-label", button.title);
        button.setAttribute("aria-controls", targets.map(detail => detail.id).join(" "));
        button.addEventListener("click", () => {
          for (const target of targets) target.open = true;
          targets[0].querySelector("summary").focus({preventScroll: true});
          targets[0].scrollIntoView({block: "nearest"});
        });
        group.append(button);
        pieces.push(group);
        start = match.index + match[0].length;
      }
      if (pieces.length) row.replaceWith(...pieces, document.createTextNode(row.data.slice(start)));
    }
  }

  function directSources(item, body = null) {
    const result = document.createDocumentFragment();
    if (item.source_warning) result.append(node("p", "direct-source-warning", item.source_warning));
    const rows = Array.isArray(item.source_quotes) ? item.source_quotes : [];
    const references = new Map();
    for (const [index, row] of rows.entries()) {
      if (!/^S[1-9]\d?$/.test(row?.source) || typeof row.excerpt !== "string" || !row.excerpt.trim() ||
          !Number.isInteger(row.line) || row.line < 1 || !row.name) continue;
      const detail = node("details", "report-evidence direct-source");
      detail.setAttribute("data-analysis-key", item.id + "/quote/" + index);
      detail.id = "direct-source-" + item.id + "-" + index;
      if (!references.has(row.source)) references.set(row.source, []);
      references.get(row.source).push(detail);
      const quote = node("blockquote");
      quote.append(document.createTextNode(row.prefix || ""), node("mark", "", row.excerpt),
        document.createTextNode(row.suffix || ""));
      const location = Number.isInteger(row.slide) && row.slide > 0 ? "第 " + row.slide + " 页" : "第 " + row.line + " 行";
      detail.append(node("summary", "", "原文 " + row.source + " · " + row.name + " · " + location), quote);
      if (row.extraction_note) detail.append(node("p", "", row.extraction_note));
      detail.append(node("small", "", "已匹配原文，含义请结合上下文判断。"));
      result.append(detail);
    }
    if (body && references.size) linkDirectSources(body, references);
    return result;
  }

  window.RoundtableMessage = Object.freeze({
    directSources, showDraftChange,
    literalJSON(text) { return codeBlock(String(text), "JSON", "复制 JSON"); },
    shortReply(text, draft, detailKey) {
      const result = document.createDocumentFragment();
      result.append(draftCard(draft));
      const original = String(text ?? "").replace(/\r\n?/g, "\n");
      const explanation = withoutTrailingDraft(original, draft).trim();
      if (explanation) {
        const detail = node("details", "full-analysis");
        detail.setAttribute("data-analysis-key", detailKey);
        const body = node("div", "analysis-original");
        body.append(blocks(explanation.split("\n")), copyButton(explanation, "复制说明", "sendable-copy"));
        detail.append(node("summary", "", "查看回复说明"), body);
        result.append(detail);
      }
      return result;
    },
    sourceDetails(decision, ids) {
      if (!decision || !ids?.length) return [];
      return resolveEvidence(evidenceIndex(decision), ids).map(entry => sourceDetail(entry, true));
    },
    render(text, decision = null, expanded = false, sendableText = decision?.sendable_text,
           chart = decision?.answer_chart, key = decision?.result_message_id) {
      const source = String(text ?? "").replace(/\r\n?/g, "\n");
      const draft = typeof sendableText === "string" && sendableText.trim() ? sendableText : "";
      const references = decision ? reportSources(decision) : null;
      const recommendation = decision?.summary?.recommendation;
      const formatAnswer = value => {
        const plain = part => blocks(part.split("\n"), 0, references);
        return (!draft && chart && window.RoundtableCharts?.render(value, chart, plain, key, copyButton)) || plain(value);
      };
      if (typeof recommendation === "string" && recommendation.trim()) {
        const advice = recommendation.replace(/\r\n?/g, "\n").trim();
        const lead = "## 当前建议与条件\n" + advice;
        // Only fold the remainder when the saved advice matches this message.
        if (source.startsWith(lead + "\n\n") && source.slice(lead.length).trim()) {
          const remainder = source.slice(lead.length);
          // Older records can have the saved report without its structured summary fields.
          // Keep their original conditions, steps and opinions visible.
          if ((remainder.includes("\n成立条件：\n") && !Array.isArray(decision.summary.conditions)) ||
              (remainder.includes("\n## 下一步\n") && !Array.isArray(decision.summary.next_steps)) ||
              (remainder.includes("\n## 成员意见分布\n") &&
               (!Array.isArray(decision.final_opinions) || !decision.participants?.length))) {
            const legacy = blocks(source.split("\n"), 0, references);
            if (draft) legacy.append(draftCard(draft));
            return legacy;
          }
          const draftFirst = Boolean(draft && decision.draft_first);
          const result = draftFirst ? document.createDocumentFragment() : formatAnswer(withoutTrailingDraft(advice, draft));
          if (draft) result.append(draftCard(draft, decision.draft_from));
          else if (decision.short_delivery) result.append(copyButton(advice, "复制结论", "sendable-copy"));
          if (!draft && !decision.short_delivery && decision.option_comparison) {
            const comparison = window.RoundtableCharts?.comparison?.(decision, remainder, copyButton);
            if (comparison) result.append(comparison);
          }
          const cited = [];
          const full = blocks((draftFirst ? source : remainder).split("\n"), 0, references, cited);
          const opinions = decision.final_opinions || [];
          const compact = draftFirst && opinions.length === decision.participants?.length &&
            opinions.every(opinion => opinion.stance === "support");
          if (!decision.short_delivery) {
            const preview = reportPreview(decision, cited, draft, compact);
            if (preview.children.length) result.append(preview);
          } else if (decision.discussion_checks?.missing?.length ||
                     decision.discussion_checks?.coverage?.some(row => row.missing.length)) {
            result.append(node("p", "report-opinion-note", "部分补充缺少成员复评，详情见完整报告。"));
          }
          const detail = node("details", "report-details");
          detail.open = expanded;
          const pending = decision.short_delivery && [decision.summary.unknowns, decision.unresolved]
            .some(rows => Array.isArray(rows) && rows.some(row => typeof row === "string" && row.trim()));
          detail.append(node("summary", "", pending ? "查看完整报告 · 含待确认事项" : "查看完整报告"), full);
          result.append(detail);
          return result;
        }
      }
      // A report with a stale summary must not place a chart over unrelated text.
      const result = recommendation ? blocks(withoutTrailingDraft(source, draft).split("\n"), 0, references) :
        formatAnswer(withoutTrailingDraft(source, draft));
      if (draft) result.append(draftCard(draft));
      return result;
    },
  });
})();
