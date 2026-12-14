// Offline only. Evaluate the product's suggested workflow, not model quality.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const cases = require("../tests/fixtures/auto_routing.json");

function evaluate(file = path.join(__dirname, "../static/delivery-intent.js"), questions = cases) {
  const context = {window:{}};
  vm.runInNewContext(fs.readFileSync(file, "utf8"), context, {filename:file});
  const {requestedMode, discussionChoice} = context.window.RoundtableDelivery;
  const modes = {quick:"Low", roundtable:"High", deep:"Max"};
  const members = {deepseek:"DeepSeek", kimi:"Kimi", qwen:"千问"};
  const results = questions.map(({request, expected, group, materials=false, followup=false, previousFiles=false}) => {
    const {mode, provider} = discussionChoice(request,"auto",{materials,followup});
    const suggested = requestedMode(request,previousFiles) === "files" ? "文件" :
      mode === "address" ? members[provider] : modes[mode];
    return {group, expected, suggested, request, matched:suggested === expected};
  });
  return results;
}

if (require.main === module) {
  const results = evaluate(process.argv[2], process.argv[3] ? JSON.parse(fs.readFileSync(process.argv[3], "utf8")) : cases);
  const mismatches = results.filter(row => !row.matched);
  for (const label of new Set(results.map(row => row.expected))) {
    const rows = results.filter(row => row.expected === label);
    console.log(label, rows.filter(row => row.matched).length + "/" + rows.length);
  }
  console.log("合计", (results.length - mismatches.length) + "/" + results.length);
  for (const row of mismatches) console.log(row.expected + " → " + row.suggested, row.request.slice(0,64));
  if (mismatches.length) process.exitCode = 1;
}
module.exports = {evaluate};
