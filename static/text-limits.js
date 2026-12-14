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
  window.RoundtableText = {count, measure, tooLong, longHistory, messageLimit:12000, supplementLimit:2000};
})();
