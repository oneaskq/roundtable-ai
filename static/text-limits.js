(() => {
  "use strict";
  // Python accepts Unicode code points. Browser maxlength counts UTF-16
  // units and silently discards part of a paste, including valid emoji.
  function count(value) {
    let total = 0;
    for (const character of value) total++;
    return total;
  }
  // Most short inputs can pass immediately, including IME composition.
  function tooLong(value, limit) {
    return value.length > limit && count(value) > limit;
  }
  function measure(value, limit) {
    const length = count(value);
    const excess = Math.max(0, length - limit);
    const counter = length.toLocaleString("zh-CN") + " / " + limit.toLocaleString("zh-CN");
    return {length, excess, counter};
  }
  function longHistory(messages, question, direct) {
    // An early hint only. The server checks the actual serialized turns,
    // including pending notes and publication corrections, before queuing.
    let size = question?.length || 0, turns = 0;
    for (const row of messages || []) {
      if (row.superseded_by || !row.content || !(row.role === "user" || (direct && row.role === "assistant"))) continue;
      size += row.content.length + 34;
      if (size >= 23000 || ++turns >= 90) return true;
    }
    return false;
  }
  // Use whole question/answer pairs only. IDs are confirmed again on the
  // server. A saved question already appears as the last user message.
  function recentMessages(messages, draft) {
    const turns = (messages || []).filter(row => !row.superseded_by && ["user","assistant"].includes(row.role));
    let question = draft;
    if (question == null) {
      const saved = turns.pop();
      if (!saved || saved.role !== "user" || saved.review_target) return [];
      question = saved.content;
    }
    const ids = [];
    let size = JSON.stringify(question || "").length + 40;
    for (let i = turns.length - 1; i >= 1 && ids.length < 6; i -= 2) {
      const user = turns[i-1], reply = turns[i];
      if (user.role !== "user" || reply.role !== "assistant" || !user.id || !reply.id ||
          !user.content || !reply.content || user.review_target || reply.review_target) break;
      size += JSON.stringify(user.content).length + JSON.stringify(reply.content).length + 80;
      if (size > 24000) break;
      ids.unshift(user.id, reply.id);
    }
    return turns.length > ids.length ? ids : [];
  }
  window.RoundtableText = {count, measure, tooLong, longHistory, recentMessages, messageLimit:12000, supplementLimit:2000};
})();
