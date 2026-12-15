// Offline only. Evaluate the product's suggested workflow, not model quality.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const cases = require("../tests/fixtures/auto_routing.json");

function allCases() {
  const spoken = require("../tests/fixtures/auto_spoken.json");
  const rephrased = require("../tests/fixtures/auto_rephrased.json");
  // Hold the base request constant while adding a distinct review task.
  // Keep these generated variants separate from the authored cases.
  const checks = [
    ["，再核对原始数据", "High"], ["，但需要查证来源", "High"],
    ["，同时分析风险", "High"], ["，并给出三个模型可能都忽略的前提", "Max"],
  ];
  const challenges = [
    "再帮我查下出处", "先查官方发布", "引用近期权威研究", "帮我查证这个数字",
    "同时对比成本风险", "请全体成员分别讨论", "顺带判断这结论靠谱吗", "结合原始材料重新核对",
    "顺便分析有哪些未知条件", "看看最新版的通知变没变", "另外这个消息是真是假",
  ].map(suffix => ["，" + suffix, "High"]);
  challenges.push(["，并列出三个模型都可能忽略的前提", "Max"]);
  const variants = (rows, suffixes) => rows.filter(row => row.expected === "Low").flatMap(row =>
    suffixes.map(([suffix,expected]) => ({...row, group:"追加核查",
      request:row.request.replace(/[？。?！!.]+$/u, "") + suffix, expected})));
  return [...cases, ...require("../tests/fixtures/auto_conversation.json"),
    ...require("../tests/fixtures/auto_everyday.json"), ...require("../tests/fixtures/auto_boundaries.json"),
    ...spoken, ...variants(spoken, checks), ...rephrased, ...variants(rephrased, challenges)];
}

function evaluate(file = path.join(__dirname, "../static/delivery-intent.js"), questions = cases) {
  const context = {window:{}};
  vm.runInNewContext(fs.readFileSync(file, "utf8"), context, {filename:file});
  const {requestedMode, discussionChoice, continuingMember} = context.window.RoundtableDelivery;
  const modes = {quick:"Low", roundtable:"High", deep:"Max"};
  const members = {deepseek:"DeepSeek", kimi:"Kimi", qwen:"千问"};
  // Exercise the real continuity check, not a pre-computed positive.
  // The previous responder is deliberately not the first model.
  const roster = Object.keys(members).map(provider => ({id:provider,provider,model:"fixture",ready:true}));
  const previous = {status:"completed",decision:{response_kind:"direct_member",selected_members:[roster[1]]}};
  const results = questions.map(({request, expected, group, materials=false, followup=false, directFollowup=false, previousFiles=false}) => {
    const same = directFollowup && continuingMember?.(request,roster,previous) === roster[1];
    const {mode, provider} = discussionChoice(request,"auto",{materials,followup,directFollowup:same});
    const suggested = requestedMode(request,previousFiles) === "files" ? "文件" :
      mode === "address" ? members[provider] : modes[mode];
    return {group, expected, suggested, request, matched:suggested === expected};
  });
  return results;
}

if (require.main === module) {
  const [first, second] = process.argv.slice(2);
  const all = first === "--all";
  const questions = all ? allCases() : second ? JSON.parse(fs.readFileSync(second, "utf8")) : cases;
  const results = evaluate(all ? second : first, questions);
  const mismatches = results.filter(row => !row.matched);
  for (const label of new Set(results.map(row => row.expected))) {
    const rows = results.filter(row => row.expected === label);
    console.log(label, rows.filter(row => row.matched).length + "/" + rows.length);
  }
  console.log("合计", (results.length - mismatches.length) + "/" + results.length);
  for (const row of mismatches) console.log(row.expected + " → " + row.suggested, row.request.slice(0,64));
  if (mismatches.length) process.exitCode = 1;
}
module.exports = {evaluate, allCases};
