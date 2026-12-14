(() => {
  "use strict";

  const phases = {analysis: "独立分析", review: "交叉核验", response: "回应质疑"};

  // Keep message IDs linked to their actual decision. Some result messages are
  // stored for export but already appear on screen as individual member turns.
  function timeline(messages, runs, bundles) {
    const results = new Map();
    const decisions = runs.filter(run => run.workflow === "decision_v1");
    const carried = new Set();
    for (const run of decisions) {
      const id = run.decision?.result_message_id;
      if (id && !results.has(id)) results.set(id, run);
      for (const note of run.discussion || []) {
        if (note.kind === "user" && note.forwarded_from) carried.add(note.forwarded_from);
      }
    }
    const entries = [];
    for (const message of messages) {
      if (message.superseded_by) continue;
      const result = results.get(message.id);
      const kind = result?.decision?.response_kind;
      if (kind === "quick_group" || kind === "direct_member") continue;
      const report = message.role === "assistant" && kind !== "quick" ? result : null;
      entries.push({message, report, sendable: result?.decision?.sendable_text, time: message.created_at || "", order: 0});
    }
    for (const bundle of bundles) {
      entries.push({bundle, time: bundle.created_at || "", order: 1});
    }
    for (const run of decisions) {
      if (run.decision?.response_kind === "quick") continue;
      const members = run.discussion || [];
      if (run.decision?.concise_reply && members.length) {
        const item = {...members[0], content: run.decision.concise_reply};
        entries.push({run, item, members, stage: "", time: members[members.length - 1].created_at || run.created_at || "", order: 1});
        continue;
      }
      for (const item of members) {
        // Older transfers have no reliable link. Preserve their single-copy
        // display. Never infer a match from two identical user messages.
        if (!item.content || (item.status === "forwarded" && !carried.has(item.id))) continue;
        if (item.kind !== "user" && item.role === "synthesizer" && item.turn?.reply_to?.kind !== "user") continue;
        entries.push({run, item, time: item.created_at || run.created_at || "", order: item.order || 0});
      }
    }
    entries.sort((a, b) => String(a.time).localeCompare(String(b.time)) || a.order - b.order);
    return groupAdjacent(entries);
  }

  function groupAdjacent(entries) {
    const groups = [];
    let previousPhase;
    let previousIdentity;
    for (const entry of entries) {
      const {run, item} = entry;
      const phase = item && !entry.members && /^(analysis|review|response)_p\d+$/.exec(item.role)?.[1];
      if (!phase) {
        groups.push(entry);
        previousPhase = null;
        continue;
      }
      const identity = phase === "analysis" ? run.steps?.find(step => step.role === item.role)?.output : item.equivalence;
      const last = groups[groups.length - 1];
      const samePhase = previousPhase === phase && last.run === run;
      if (samePhase && identity && previousIdentity === identity && last.item.content === item.content &&
          last.item.sendable_text === item.sendable_text && JSON.stringify(last.item.turn) === JSON.stringify(item.turn) &&
          JSON.stringify(last.item.later_user_notes) === JSON.stringify(item.later_user_notes)) {
        last.members.push(item);
      } else {
        groups.push({...entry, members: [item], stage: samePhase ? "" : phases[phase]});
      }
      previousPhase = phase;
      previousIdentity = identity;
    }
    return groups;
  }

  function waiting(run, submitting, providerName) {
    const notes = (run?.discussion || []).filter(item => item.kind === "user" && item.target_provider);
    const mentions = notes.filter(item => ["mention_queued", "mention_running"].includes(item.status));
    if (run?.status === "awaiting_input" && mentions.length) {
      const people = [...new Set(mentions.map(item => providerName(item.target_provider)))];
      return {busy: true, text: "等待" + people.join("、") + "回应你的提问"};
    }
    if (submitting) return {busy: true, text: "正在提交本轮问题"};
    const direct = run?.decision?.direct_provider;
    if (direct && run.status === "queued") {
      return {busy: true, text: "已排队，本轮只问 " + providerName(direct)};
    }
    if (run?.status === "queued") return {busy: true, text: "已排队，等待团队开始"};
    if (run?.status !== "running") return {busy: false, text: ""};
    if (run.decision?.phase === "research") return {busy: true, text: "正在查阅公开资料"};
    const steps = (run.steps || []).filter(step => step.status === "running");
    if (direct) return {busy: true, text: providerName(direct) + (steps.length ? " 正在回复" : " 的回复正在处理中")};
    const groups = new Map();
    for (const step of steps) {
      const role = step.role || "";
      let action;
      if (role.startsWith("analysis_")) action = phases.analysis;
      else if (role.startsWith("review_") || role === "extra_review") action = phases.review;
      else if (role.startsWith("response_") || role === "extra_response") action = phases.response;
      else if (role.startsWith("mention_") || role.startsWith("quick_")) action = "回复";
      else if (role === "clarifier" || role === "clarifier_peer") action = "梳理问题";
      else if (role === "synthesizer") action = "整理结论";
      else action = (step.label || "处理任务").split(" · ")[0];
      if (!groups.has(action)) groups.set(action, new Set());
      if (step.provider || step.model) groups.get(action).add(step.provider ? providerName(step.provider) : step.model);
    }
    const phrases = [...groups].map(([action, members]) => [...members].join("、") + "正在" + action);
    return {busy: true, text: phrases.join("；") || "团队正在处理本轮问题"};
  }

  function noteReceipt(run, status, providerName, target) {
    const direct = run.decision?.direct_provider;
    if (status === "pending") {
      if (run.decision?.recovery?.kind === "late_update") return "待确认更新建议";
      if (!["queued", "running", "awaiting_input"].includes(run.status)) {
        if (target) {
          const members = run.decision?.selected_members || run.decision?.participants || [];
          const matches = members.filter(member => member.provider === target);
          const model = matches.length === 1 && matches[0].model;
          return "本轮未处理，保留给 " + providerName(target) + (model ? " · " + model : "");
        }
        return "本轮未处理，已留给下一轮";
      }
      // In a single call, only completion tells us which pending notes were
      // captured before dispatch. A saved message is not proof of delivery.
      return direct ? "已保存，等待确认是否随本轮提交" : "等待后续讨论采用";
    }
    if (status === "answered") return direct ? "已随本轮问题发给 " + providerName(direct) : "成员已回应";
    if (status === "forwarded") return "已转入后续提问";
    if (status === "included") return "已送达讨论";
    if (status === "mention_failed") return "点名回复未完成，你的消息已保留。";
    return "";
  }

  function turnPresentation(item) {
    const turn = item.turn;
    if (item.kind !== "assistant" || !turn || typeof turn.text !== "string") return null;
    const reference = turn.reply_to;
    const toUser = reference?.kind === "user";
    const checkOrResponse = /^(?:review_|response_|extra_(?:review|response)$)/.test(item.role);
    let detail = item.content || "";
    if ((checkOrResponse && turn.text) || detail === turn.text) detail = "";
    else if (toUser && detail.startsWith(turn.text + "\n\n")) detail = detail.slice(turn.text.length + 2);
    return {text: turn.text, decision: turn.decision, detail, detailLabel: turn.detail_label,
      reference: reference?.label && reference.text ? {
        label: toUser ? "回复你" : "回应 " + reference.label, text: reference.text,
      } : null};
  }

  function recoveryAvailability(recovery) {
    const {needed, remaining, budget} = recovery;
    const hourly = budget?.unlimited ? "，不限使用次数。" :
      budget ? `，本小时剩 ${budget.remaining} 次。` : "。";
    const allowance = `至少需 ${needed} 次调用，本轮剩 ${remaining} 次` + hourly;
    if (remaining < needed) return {enabled: false, allowance, limit: "round"};
    if (budget && !budget.unlimited && budget.remaining < needed) return {enabled: false, allowance, limit: "hour"};
    return {enabled: true, allowance};
  }

  window.RoundtableDiscussion = {timeline, waiting, noteReceipt, turnPresentation, recoveryAvailability};
})();
