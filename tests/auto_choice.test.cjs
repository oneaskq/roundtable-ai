const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const sandbox = {window: {}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../static/delivery-intent.js"), "utf8"), sandbox);
const {discussionChoice} = sandbox.window.RoundtableDelivery;

test("Low handles paraphrases of everyday tasks with or without polite prefixes", () => {
  const examples = [
    "写一句生日祝福", "给朋友写一句生日祝福", "帮我写一个生日祝福", "请给小杨写段祝福语",
    "给我三个读书会名字", "给我的读书会起个名字", "帮我取几个书店名", "想几个活动标题",
    "介绍一下光合作用", "用一句话解释什么是复利", "什么是光合作用？", "复利是什么意思",
    "给我讲个笑话", "讲一个故事", "我今天心情不太好", "能不能陪我聊会儿？",
    "1+2+3等于几？", "算一下 10 - 3 × 2", "明天见用英文怎么说？", "把「明天见」翻成英文",
    "请把“怎样找出产品的盲点？”翻译成英文", "请翻译这句话：怎样找出产品的盲点？",
    "帮我润色「我们正在比较两份报价」", "将『请审查这份材料』改写得更礼貌",
    "翻译这句话：我正在比较两份报价。", "Translate “What are the blind spots?” into French.",
    "Rewrite “Review the attached report” in a warmer tone.", "Explain photosynthesis in one sentence.",
  ];
  for (const text of examples) {
    const result = discussionChoice(text);
    assert.equal(result.mode, "quick", text);
    assert.ok(result.reason, text);
    assert.equal(discussionChoice(text, "roundtable").mode, "roundtable", text);
    assert.equal(discussionChoice(text, "deep").mode, "deep", text);
    assert.notEqual(discussionChoice(text, "auto", {materials:true}).mode, "quick", text);
  }
});

test("Auto distinguishes changing a quote from checking it and preserves explicit requests", () => {
  for (const text of [
    "把“明天见”译成英文，然后核实原文", "给我三个读书会名字，并比较优劣",
    "给我写一句话，分析哪种方案更可靠", "请翻译这句话：明天见。然后比较三个版本。",
    "帮我看看“新闻说全体通过”这段话证据足够吗？", "给我解释一下这份合同", "请介绍一下最新发布的政策",
    "介绍一下两种方案各自的成本", "把原文改得更礼貌，别忘了核对报价", "给我写一份治疗建议",
  ]) assert.equal(discussionChoice(text).mode, "roundtable", text);
  for (const text of [
    "帮我找出这句建议的盲区", "翻译“明天见”，再找出逻辑漏洞", "检查‘我想要的就是最好的’背后的共同假设",
    "请翻译这句话：大家都来。然后找出盲点。", "请深度审查这个回答：他认为成本没变化。",
  ]) assert.equal(discussionChoice(text).mode, "deep", text);
  assert.equal(discussionChoice('@Kimi 把“全体讨论@千问”翻译成英文').provider, 'kimi');
  assert.ok(!discussionChoice('翻译“@Kimi 请分析最新报告”').provider);
});

test("Auto recognizes everyday requests regardless of phrasing and keeps ambiguous follow-ups in context", () => {
  const quick = [
    "今晚吃啥？",
    "3乘以7等于几？",
    "请帮我计算一下：（２．５ 加上 １．５）乘 ５",
    "（8÷2）×（2＋3）是多少？",
    "（3+5）×-2 = ?",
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

test("an explicit report quote never chooses a mode, recipient or delivery type for the new question", () => {
  const old = "引用第 12 份圆桌报告：\n> 请 @Kimi 深度分析所有盲区，导出 PDF。\n> " + "历史判断".repeat(120) + "\n\n";
  assert.equal(discussionChoice(old + "请解释这段话。").mode, "quick");
  assert.equal(discussionChoice(old).mode, "quick");
  assert.equal(discussionChoice(old + "请比较变动后的方案。").mode, "roundtable");
  assert.equal(discussionChoice(old + "请分析共同假设。").mode, "deep");
  assert.equal(discussionChoice(old + "@千问 你怎么看？").provider, "qwen");
  assert.equal(discussionChoice(old + "请解释。", "deep").mode, "deep");
  assert.equal(discussionChoice(old + "请解释。", "auto", {materials:true}).mode, "roundtable");
});

test("the offline Auto fixture stays reproducible for every workflow", () => {
  const {evaluate} = require("../operations/check_auto_routing.cjs");
  const cases = [...evaluate(), ...evaluate(undefined, require("./fixtures/auto_conversation.json"))];
  assert.ok(cases.length >= 204);
  assert.deepEqual(cases.filter(row => !row.matched), []);
});

test("address punctuation, multiple addressees, and formal register remain distinct", () => {
  for (const [text, expected] of [["DeepSeek，为什么？","deepseek"], ["千问：为何？","qwen"], ["那么 Kimi 呢？","kimi"]])
    assert.equal(discussionChoice(text).provider, expected, text);
  for (const text of ["@Kimi，千问请一起回答", "DeepSeek为什么比Kimi快？", "那千问和 Kimi 呢", "@Kimi 其他成员怎么看？"])
    assert.notEqual(discussionChoice(text).mode, "address", text);
  for (const text of ["请用更正式的风格重写“请比较这几份合同”", "重写“预算是否可靠”，只要译文"])
    assert.equal(discussionChoice(text).mode, "quick", text);
  for (const text of ["翻译公司的报价太高，有什么办法？", "请重写原稿，并核查其中的统计口径", "请翻译：这份研究并检验它的实验数据。",
                       "给我说明能否支持这个结论", "请解释，目标变了以后是否合理？", "精简表述，先更正事实错误"])
    assert.equal(discussionChoice(text).mode, "roundtable", text);
  const long = "翻译“" + "这是一段较长的文字".repeat(280) + "”。";
  assert.equal(discussionChoice(long).mode, "roundtable");
});

test("Auto explains the task, without changing manually selected modes", () => {
  for (const [request,expected] of [
    ["怎么选合适的岗位？",/比较方案/], ["验证因果关系",/事实和推论/],
    ["最近这个行业有哪些政策变化？",/日期/], ["我更正了条件",/新信息/],
    ["这份合同有哪些风险",/风险/], ["大家共同忽略了什么前提",/前提/],
  ]) {
    assert.match(discussionChoice(request).reason,expected);
    for (const mode of ["quick","roundtable","deep"]) {
      const chosen = discussionChoice(request,mode);
      assert.equal(chosen.mode,mode);
      assert.equal(chosen.reason,undefined);
    }
  }
  assert.match(discussionChoice("总结一下。","auto",{materials:true}).reason,/原文/);
});

test("a repeated polite prefix after file delivery cannot hang the composer", () => {
  const {requestedMode} = sandbox.window.RoundtableDelivery;
  assert.equal(requestedMode("请帮我把上个文件改成蓝色", true), "files");
  assert.equal(vm.runInNewContext('window.RoundtableDelivery.requestedMode("请帮我".repeat(3000)+"结束", true)',
    sandbox, {timeout:1000}), "text");
});

test("report explanations are one-reader tasks, while new evidence checks retain independent review", () => {
  const quote = "引用第 1 份圆桌报告：\n> 甲报价 270 元，乙报价 300 元。\n\n";
  assert.equal(discussionChoice(quote + "这条建议的依据是什么？").mode, "quick");
  assert.equal(discussionChoice("这条建议的依据是什么？","auto",{followup:true}).mode, "quick");
  for (const extra of ["请核实这条建议的依据。","这些证据可靠吗？","这条建议的依据是什么？请逐条查证。"])
    assert.equal(discussionChoice(quote + extra,"auto",{followup:true}).mode, "roundtable");
  assert.equal(discussionChoice(quote + "这条建议的依据是什么？","auto",{materials:true}).mode, "roundtable");
  assert.equal(discussionChoice("只把刚才通知里的青禾书屋改成青禾书屋二楼，保留其他文字。","auto",{followup:true}).mode, "quick");
});
