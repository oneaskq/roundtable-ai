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
      const quick = kind === "quick" ? result?.discussion?.find(row => row.role === "clarifier") : null;
      entries.push({message, report, sendable: result?.decision?.sendable_text, time: message.created_at || "", order: 0,
        ...(quick?.answer_chart ? {chart:quick.answer_chart} : {}),
        ...(quick?.schedule_warning ? {scheduleWarning:quick.schedule_warning} : {}),
        ...(quick?.number_warning ? {numberWarning:quick.number_warning} : {})});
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
      else if (role.startsWith("reassess_")) action = "根据你的补充复核";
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

  // Stage labels reflect actual saved steps. A 14-call ceiling is not a
  // progress denominator: author replies and additional checks are optional.
  function stageProgress(run) {
    if (run?.workflow !== "decision_v1" || run.status !== "running" || run.decision?.direct_provider ||
        !["deep", "roundtable"].includes(run.decision?.discussion_mode)) return [];
    const steps = run.steps || [];
    const group = pattern => steps.filter(step => pattern.test(step.role));
    const groups = [
      ["独立分析", group(/^analysis_p\d+$/), ["analysis"]],
      ["交叉核验", group(/^review_p\d+$/), ["review"]],
      ["按需回应", group(/^(?:response_p\d+|extra_review|extra_response|reassess_.+)$/), ["response", "extra_review"]],
      ["整理建议", group(/^synthesizer$/), ["synthesis"]],
    ];
    if (!groups[0][1].length || !groups[1][1].length || !groups[3][1].length) return [];
    const running = groups.findIndex(([, rows]) => rows.some(row => row.status === "running"));
    const phase = running >= 0 ? running : groups.findIndex(([, , names]) => names.includes(run.decision.phase));
    if (phase < 0) return [];
    return groups.map(([title, rows], index) => {
      const saved = rows.filter(row => row.status === "completed").length;
      const total = rows.filter(row => row.status !== "skipped").length;
      const complete = saved === total && total > 0;
      const status = complete ? "done" : !total ? "skipped" : phase === index ? "active" : "pending";
      if (status === "skipped" && index === 2) title = "无需回应";
      if (index === 2 && rows.some(r => r.status === "running" && /^reassess_|^extra_review$/.test(r.role))) title = "补充复核";
      return {title, status, count: index < 2 && status === "active" && total > 1 ? saved + "/" + total : ""};
    });
  }

  function renderStages(element, run) {
    if (!element) return;
    const rows = stageProgress(run);
    const key = JSON.stringify(rows);
    if (element.dataset.progress === key) return;
    element.dataset.progress = key;
    element.hidden = !rows.length;
    const statusLabel = {done:"已完成", active:"进行中", pending:"未开始", skipped:"已跳过"};
    element.replaceChildren(...rows.map(({title, status, count}) => {
      const item = document.createElement("li");
      item.dataset.state = status;
      if (status === "active") item.setAttribute("aria-current", "step");
      item.setAttribute("aria-label", [title, statusLabel[status], count && "已完成 " + count].filter(Boolean).join("，"));
      item.textContent = title;
      if (count) {
        const amount = document.createElement("span");
        amount.textContent = count;
        item.append(amount);
      }
      return item;
    }));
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
    const hourly = budget?.unlimited ? "，本小时不限使用次数。" :
      budget ? `，本小时剩 ${budget.remaining} 次。` : "。";
    const allowance = `至少需 ${needed} 次调用，本轮剩 ${remaining} 次` + hourly;
    if (remaining < needed) return {enabled: false, allowance, limit: "round"};
    if (budget && !budget.unlimited && budget.remaining < needed) return {enabled: false, allowance, limit: "hour"};
    return {enabled: true, allowance};
  }

  function resumeInfo(run) {
    const recovery = run.decision.recovery;
    const updating = recovery.kind === "late_update";
    const label = recovery.label || "中断步骤";
    const review = Boolean(run.decision.answer_review);
    const names = (run.decision.participants || []).map(person => person.label || person.model).filter(Boolean);
    const saved = recovery.saved || [];
    const title = updating ? "已收到补充，建议待更新" : label + " 未完成";
    const description = updating ? "旧建议已撤下。确认后，会结合你的补充重新整理。" :
      recovery.kind === "temporary_provider" ?
        (run.error || "模型连接中断。") + "已发出的请求可能计费，建议稍后再继续。" :
      (run.error || "").replace(label, "").trim().replace(/^的/, "").replace(/[，,。]?本轮未标记完成。$/, "。") ||
        "这一步中断了，确认后可以继续。";
    const reuse = updating ? (run.decision.discussion_mode
      ? "沿用原分析，请成员按最新补充复评。次数不足时优先保留一次总结，并标明未完成的复评。"
      : "沿用原分析和核验，按最新补充重新给出建议。点名可能增加一次回复。")
      : "从「" + label + "」核对并继续。" + (saved.length ? "沿用已保存的 " + saved.length + " 步。" : "");
    const scope = review ? "沿用原回答和资料，不联网检索，暂停个人记忆。" : "沿用原成员和资料。";
    const variable = /^(?:analysis_|review_|extra_review)/.test(recovery.stage) ?
      "如有质疑，可能需要成员再回应。" : "";
    return {title, description, reuse, scope, variable, names, saved,
      action:updating ? "按补充更新建议" : review ? "继续审查" : "继续讨论"};
  }

  window.RoundtableDiscussion = {timeline, waiting, stageProgress, renderStages, noteReceipt, turnPresentation,
    recoveryAvailability, resumeInfo};
})();
