const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const sandbox = {window: {}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../static/delivery-intent.js"), "utf8"), sandbox);
const {discussionChoice} = sandbox.window.RoundtableDelivery;

test("Auto recognizes everyday requests regardless of phrasing and keeps ambiguous follow-ups in context", () => {
  const quick = [
    "今晚吃啥？",
    "3乘以7等于几？",
    "简单介绍一下你自己",
    "给我写一句生日祝福",
    "帮我把「明天会晚点来」改得更礼貌",
    "把「明天见」翻译成英文",
    "今天晚上吃什么？",
    "翻译「明天见」成英文",
    "写一句话感谢同事",
    "你好!",
    "能帮我写一句邀请读书会的短句吗？",
    "再短一点",
    "再来一句",
    "Translate “Hello” into Chinese.",
    "3 × 7 = ？",
    "请问 60 除以 5 是多少？",
    "算一下 1+1",
    "介绍一下你自己"
  ];
  const group = [
    "吃啥药？",
    "比较 Kimi 和千问",
    "@Kimi 和 DeepSeek 一起讨论",
    "请帮我改写原文",
    "请分析这份合同",
    "请你给我写一段投资建议",
    "给我介绍一下你自己，然后联网核实",
    "按新目标比较两种方案",
    "更正，我之前说错了",
    "今晚吃什么，帮我核实热量",
    "这句话能支持我的判断吗？",
    "3+4 对比 5-2",
    "请你计算我预算够不够",
    "先别改写，请检查这段话的证据"
  ];
  for (const goal of quick) {
    assert.equal(discussionChoice(goal, "auto", {followup:true}).mode, "quick", goal);
    assert.equal(discussionChoice(goal, "auto", {materials:true}).mode, "roundtable", goal);
    assert.equal(discussionChoice(goal, "deep").mode, "deep", goal);
  }
  for (const goal of group) assert.equal(discussionChoice(goal,"auto",{followup:true}).mode, "roundtable", goal);
  assert.equal(discussionChoice("请帮我检查两个回答共同默认了哪些前提").mode, "deep");
  assert.equal(discussionChoice("给我写一段" + "好".repeat(160)).mode, "roundtable");
});
test("distinguish addressees from model comparisons, products and quoted material", () => {
  for (const [goal, provider] of [["＠Kimi 能否解释一下","kimi"], ["请问，千问你怎么看？","qwen"], ["DeepSeek，你觉得呢","deepseek"]]) {
    assert.equal(discussionChoice(goal).provider, provider);
  }
  for (const goal of ["Kimi 和千问哪个更好", "Kimi-K3 请介绍", "参考 @Kimi 给的报告", "@Kimi @千问", "@Kimi 你们一起讨论"]) {
    assert.notEqual(discussionChoice(goal).mode, "address", goal);
  }
});
