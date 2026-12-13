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
        await navigator.clipboard.writeText(source);
        copy.textContent = "已复制";
      } catch { copy.textContent = "复制失败，请选中文本"; }
      finally {
        copy.disabled = false;
        resetTimer = setTimeout(() => { copy.textContent = label; }, 3000);
      }
    });
    return copy;
  }

  function codeBlock(source, language) {
    const block = node("section", "message-code-block");
    const header = node("div", "message-code-header");
    const copy = copyButton(source, "复制代码", "message-code-copy");
    const label = language.trim().split(/\s+/)[0].slice(0, 40) || "代码";
    header.append(node("span", "message-code-language", label), copy);
    const pre = node("pre");
    pre.setAttribute("tabindex", "0");
    pre.setAttribute("aria-label", `${label}代码`);
    pre.append(node("code", "", source));
    block.append(header, pre);
    return block;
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

  const startsBlock = (line, nextLine = "") => !line.trim() || fence(line) || heading(line) || rule(line) || listItem(line) || quote(line) || Boolean(tableStart(line, nextLine));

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
        references.get(id).push({section:row.section, basisKind:row.basis_kind, line:row.line, entries, suffix, parts});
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
        index += 2;
        const rows = [];
        while (index < lines.length && rows.length < 500) {
          const rowLine = lines[index];
          if (!rowLine.trim() || !rowLine.includes("|") || fence(rowLine) || heading(rowLine) || rule(rowLine) || quote(rowLine) ||
              (!rowLine.trimStart().startsWith("|") && listItem(rowLine))) break;
          const parsed = splitTableRow(rowLine);
          if (!parsed) break;
          rows.push(parsed);
          index++;
        }
        const wrap = node("div", "message-table-wrap");
        const tableEl = node("table", "message-table");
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
              tr.append(td);
            }
            tbody.append(tr);
          }
          tableEl.append(tbody);
        }
        wrap.append(tableEl);
        result.append(wrap);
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

  function checkPreview(checks, add) {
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
      add("补充后的复评", disclosure(label.join(" · "), group));
    }
    if (shared.length) {
      const group = document.createDocumentFragment();
      for (const check of shared) {
        const item = node("div", "report-check-item");
        item.append(node("div", "", "另一种可能 · " + check.alternative),
          node("div", "", "如何验证 · " + check.test), node("div", "", "会改变什么 · " + check.effect),
          node("div", "report-check-original", check.by + " 的判断 · " + check.own_claim),
          node("div", "report-check-original", check.about + " 的判断 · " + check.peer_claim));
        group.append(disclosure(check.by + " 提出 · " + check.premise, item));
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

  function withoutTrailingDraft(text, draft) {
    if (!draft || !text) return text;
    const end = text.trimEnd();
    const suffix = [draft, "“" + draft + "”", "「" + draft + "」", '"' + draft + '"'].find(s => end.endsWith(s));
    if (!suffix) return text;
    const before = end.slice(0, end.length - suffix.length);
    // Remove only an introduction immediately preceding this exact, server-checked draft.
    return before.replace(/(?:可(?:以)?(?:原样发送|直接发送|单独复制这(?:一)?行)|(?:可以|你可以|直接)(?:这样|这么)问)[：:]\s*$/u, "").trimEnd();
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
    const firstText = items => Array.isArray(items) && items.find(item => typeof item === "string" && item.trim());
    const condition = firstText(decision.summary.conditions);
    const next = withoutTrailingDraft(firstText(decision.summary.next_steps), draft);
    if (!explicit && condition && !compact) add("成立条件", blocks(condition.split("\n")));
    if (!explicit && next && !compact) add("下一步", blocks(next.split("\n")));
    // Use an actual matched report citation. A member's stance alone provides no source link.
    // A matched excerpt attached only to a peer review may have been
    // superseded by a correction. It is still accessible in the full report.
    const basisRows = explicit ? cited.filter(row => row.section === "主要依据") : cited;
    if (basisRows.length) {
      const first = basisRows.find(row => row.basisKind === "conflict")
        || basisRows.find(row => row.basisKind === "correction") || basisRows[0];
      const evidence = node("div");
      appendInline(evidence, first.line);
      evidence.append(...first.entries.map(entry => sourceDetail(entry)));
      add(first.basisKind === "conflict" ? "依据有冲突" : "报告依据", evidence);
    } else if (explicit && !compact) {
      const basis = decision.summary.basis?.find(item => item.text && item.text !== decision.summary.recommendation);
      if (basis) {
        const label = ({inference:"模型推断", user_stated:"你提供的信息"})[basis.status] || "待核实的依据";
        add(label, node("div", "", basis.text));
      }
    }
    if (explicit) {
      checkPreview(checks, add);
      const gap = firstText(decision.summary.unknowns);
      if (gap && !compact && gap !== condition && gap !== next) add("尚待核实", node("div", "", gap));
      if (condition && !compact) add("成立条件", blocks(condition.split("\n")));
    }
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
    if (explicit && next && !compact) add("下一步", blocks(next.split("\n")));
    return preview;
  }

  window.RoundtableMessage = Object.freeze({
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
    render(text, decision = null, expanded = false, sendableText = decision?.sendable_text) {
      const source = String(text ?? "").replace(/\r\n?/g, "\n");
      const draft = typeof sendableText === "string" && sendableText.trim() ? sendableText : "";
      const references = decision ? reportSources(decision) : null;
      const recommendation = decision?.summary?.recommendation;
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
          const result = draftFirst ? document.createDocumentFragment() : blocks(withoutTrailingDraft(advice, draft).split("\n"));
          if (draft) result.append(draftCard(draft, decision.draft_from));
          else if (decision.short_delivery) result.append(copyButton(advice, "复制结论", "sendable-copy"));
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
      const result = blocks(withoutTrailingDraft(source, draft).split("\n"), 0, references);
      if (draft) result.append(draftCard(draft));
      return result;
    },
  });
})();
