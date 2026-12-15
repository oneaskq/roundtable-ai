(() => {
  "use strict";

  // The timeline owns order. Fold only the peer-to-peer turns of the exact
  // completed report. Questions, notes and direct replies stay in place.
  function discussionTurn(entry) {
    const item = entry.item;
    return entry.run && item?.kind === "assistant" && !entry.answer &&
      /^(?:(?:analysis|review|response)_p\d+|opinion_update|extra_review|extra_response)$/.test(item.role) &&
      item.turn?.reply_to?.kind !== "user" && !item.draft_withheld && !item.sendable_text;
  }

  function attach(entries, nodes, {container, switched, el, jump, refresh}) {
    const folded = new Set(switched ? [] : Array.from(
      container.querySelectorAll("article[data-report-id][data-folded]"), node => node.dataset.reportId));
    const groups = new Map();
    entries.forEach((entry, index) => {
      if (!discussionTurn(entry)) return;
      if (!groups.has(entry.run.id)) groups.set(entry.run.id, []);
      groups.get(entry.run.id).push({node:nodes[index], index});
    });
    entries.forEach(({report, message}, index) => {
      if (!report || report.status !== "completed" || report.decision?.result_message_id !== message?.id) return;
      const decision = report.decision;
      if (!decision.summary?.recommendation || !nodes[index].hasAttribute("data-report-id")) return;
      const article = nodes[index];
      // A connected report is retained only with all of its original peers.
      if (article.parentElement === container) return;
      const title = decision.answer_review ? "审查结果" : "圆桌结论";
      const label = el("h3",{class:"report-heading-title",text:title,tabindex:"-1",id:"report-title-" + index});
      article.setAttribute("aria-labelledby",label.id);
      const count = decision.participants?.length;
      const mode = window.RoundtablePicker.modes(count).find(row => row.value === decision.discussion_mode)?.label;
      const metadata = [mode, count > 1 ? count + " 位成员" : ""].filter(Boolean).join(" · ");
      const head = el("header",{class:"report-heading"},[label,
        metadata ? el("span",{class:"report-heading-meta",text:metadata}) : null]);
      article.prepend(head);
      const peers = (groups.get(report.id) || []).filter(row => row.index < index);
      if (peers.length < 2) return;
      const first = peers[0].node;
      const menu = first.querySelector(".team-chat-meta");
      if (!menu) return;
      const skip = el("button",{type:"button",class:"report-jump",text:"跳至结论",
        "aria-controls":label.id,onclick:() => jump(article,label)});
      menu.append(skip);
      const toggle = el("button",{type:"button",class:"report-fold","aria-controls":peers.map(row => {
        row.node.id = "discussion-item-" + row.index;
        return row.node.id;
      }).join(" ")});
      function setFolded(value) {
        for (const row of peers) row.node.hidden = value;
        article.toggleAttribute("data-folded",value);
        toggle.textContent = value ? "展开过程" : "收起过程";
        toggle.setAttribute("aria-expanded",String(!value));
      }
      setFolded(folded.has(report.id));
      toggle.addEventListener("click",() => {
        const expand = article.hasAttribute("data-folded");
        setFolded(!expand);
        refresh();
        if (expand) jump(first,skip);
        else jump(article,toggle);
      });
      head.append(toggle);
    });
  }
  window.RoundtableReportNavigation = {attach};
})();
