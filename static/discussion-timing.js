(function () {
  "use strict";
  const time = value => value ? Date.parse(value) : NaN;
  function duration(ms) {
    if (ms < 1000) return "不到 1 秒";
    const seconds = Math.max(0, Math.round(ms / 1000));
    return seconds < 60 ? seconds + " 秒" : Math.floor(seconds / 60) + " 分 " + seconds % 60 + " 秒";
  }
  function elapsed(run, end) {
    const start = time(run.created_at);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
    let pause = Math.max(0, Number(run.decision?.clarification_wait_ms) || 0);
    for (const wait of Array.isArray(run.decision?.resume_waits) ? run.decision.resume_waits : []) {
      if (!Array.isArray(wait)) continue;
      const from = time(wait[0]), to = time(wait[1]);
      if (from >= start && to > from && end > from) pause += Math.min(to, end) - from;
    }
    return Math.max(0,end - start - pause);
  }
  function metrics(run) {
    if (run?.workflow !== "decision_v1") return [];
    const quick = ["quick", "quick_group", "direct_member"].includes(run.decision?.response_kind);
    const first = (run.discussion || []).filter(item => item.kind === "assistant" && item.content &&
      (item.role.startsWith("analysis_") || (quick && (item.role === "clarifier" || item.role.startsWith("quick_")))))
      .map(item => time(item.created_at)).filter(Number.isFinite).sort((a,b) => a-b)[0];
    const result = [];
    const initial = elapsed(run, first);
    if (initial !== null) result.push("首条判断 " + duration(initial));
    const final = run.status === "completed" ? elapsed(run, time(run.finished_at)) : null;
    if (final !== null) result.push((quick ? "整轮回复 " : "最终报告 ") + duration(final));
    return result;
  }
  function pollDelay({quick, hidden, online, failures = 0, immediate}) {
    // Browser connectivity is a hint. Keep a slow fallback in case an event is missed.
    if (hidden) return 15000;
    if (online === false) return 10000;
    if (immediate) return 0;
    return Math.min(10000, (quick ? 450 : 1000) * (1 + failures));
  }
  let timer;
  function monitor(element, run) {
    clearInterval(timer);
    if (!element || element.ownerDocument?.hidden) return;
    element.hidden = !run || run.workflow !== "decision_v1" || !["running","queued"].includes(run.status) || !Number.isFinite(time(run.created_at));
    if (element.hidden) { element.textContent = ""; return; }
    const first = metrics(run);
    const tick = () => {
      if (!element.isConnected || element.closest("[hidden]")) { clearInterval(timer); return; }
      const total = elapsed(run, Date.now());
      // Do not add a second, ticking line for a momentary queue.
      element.textContent = [total >= 5000 && "已用 " + duration(total), ...first].filter(Boolean).join(" · ");
    };
    tick();
    timer = setInterval(tick, 1000);
  }
  window.RoundtableTiming = {metrics, monitor, pollDelay};
})();
