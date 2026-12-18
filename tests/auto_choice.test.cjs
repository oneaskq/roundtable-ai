const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const sandbox = {window: {}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../static/delivery-intent.js"), "utf8"), sandbox);
const {discussionChoice} = sandbox.window.RoundtableDelivery;

test("classroom starters stay in chat and the draft check suggests multiple reviewers", () => {
  const html = fs.readFileSync(path.join(__dirname, "../templates/app.html"), "utf8");
  const starters = [...html.matchAll(/data-prompt="([^"]+)"[^>]*>.*?<\/svg>(写汇报提纲|检查初稿)<\/button>/g)];
  assert.equal(starters.length, 2);
  for (const [, prompt, label] of starters) {
    assert.equal(sandbox.window.RoundtableDelivery.requestedMode(prompt, false), "text", label);
    if (label === "检查初稿") assert.equal(discussionChoice(prompt).mode, "roundtable");
  }
});

test("a small code example and its follow-ups stay in chat, with separate paths for files and reviews",()=>{
  const {continuingMember, requestedMode}=sandbox.window.RoundtableDelivery;
  const place={followup:true,directFollowup:true};
  const member={id:"the-old-one",provider:"qwen",model:"selected",ready:true};
  const run={status:"completed",decision:{response_kind:"direct_member",selected_members:[member]}};
  for(const prompt of ["帮我写个 Python 函数去重，保留原来的顺序","给我一段 Python 代码，统计词频",
      "用 JavaScript 写个防抖函数","用 SQL 查一下每个班级的平均分","用 Python 实现二分查找，列两个测试",
      "写个函数，把秒数转换成时分秒","用 Python 举例说明闭包","Python 实现一个简单的栈",
      "用 TypeScript 演示泛型","用 Rust 写个简短的迭代器例子","用 Java 计算不重复字符的个数"]) {
    assert.equal(discussionChoice(prompt).mode,"quick",prompt);
    assert.equal(requestedMode(prompt,false),"text",prompt);
    assert.equal(discussionChoice(prompt,"auto",{materials:true}).mode,"roundtable",prompt);
    assert.equal(discussionChoice(prompt,"roundtable").mode,"roundtable",prompt);
    assert.equal(discussionChoice(prompt,"deep").mode,"deep",prompt);
  }
  for(const prompt of ["请用 Python 写一个源代码文件供我下载","帮我写个 Python 脚本，发我文件"]) {
    assert.equal(requestedMode(prompt,false),"files",prompt);
    assert.equal(discussionChoice(prompt,"auto",place).mode,"roundtable",prompt);
  }
  for(const prompt of ["上面代码第 8 行是什么意思？","那第 10 行呢？","解释这段代码第 124 行",
      "给个能直接运行的完整版本","只给我代码，不要解释","空列表会怎么样？","把代码改成 JavaScript。"]) {
    assert.equal(discussionChoice(prompt,"auto",place).mode,"quick",prompt);
    assert.equal(continuingMember(prompt,[member],run),member,prompt);
    assert.equal(continuingMember(prompt,[{...member,ready:false}],run),null,prompt);
    assert.equal(discussionChoice(prompt,"auto",{...place,materials:true}).mode,"roundtable",prompt);
  }
  for(const prompt of ["你确定这段代码安全吗？","用 Python 实现后，请核对性能和风险。","对比 JavaScript 和 Python 的成本",
      "第二行代码有什么风险？","给我一段 Python 代码，分析这份财务报告并提供依据","解释一下第十行和第十二行哪个更合适"])
    assert.equal(discussionChoice(prompt,"auto",place).mode,"roundtable",prompt);
});

test("short school exercises use one member, while evidence, new materials and review keep their own paths",()=>{
  const {continuingMember}=sandbox.window.RoundtableDelivery;
  const member={id:"prev",provider:"deepseek",model:"selected",ready:true};
  const run={status:"completed",decision:{response_kind:"direct_member",selected_members:[member]}};
  const active={followup:true,directFollowup:true};
  for (const prompt of ["解方程：2x + 3 = 7","用配方法推导一元二次方程的求根公式，举例验算两个根。",
      "求函数 f(x) = x² + 2x 的导数","x² - 5x + 6 = 0","算一下1/2 + 2/3","计算 3/4 ÷ 1/2"]) {
    assert.equal(discussionChoice(prompt).mode,"quick",prompt);
    assert.equal(discussionChoice(prompt,"auto",{materials:true}).mode,"roundtable",prompt);
    assert.equal(discussionChoice(prompt,"deep").mode,"deep");
    assert.equal(discussionChoice("@Kimi "+prompt).provider,"kimi");
  }
  for (const prompt of ["这一步为什么两边都加这个数？","为什么要移项？","判别式小于零呢？",
      "把这两个根代回去验算","能不能告诉我怎么通分的？"]) {
    assert.equal(discussionChoice(prompt,"auto",active).mode,"quick",prompt);
    assert.equal(continuingMember(prompt,[member],run),member,prompt);
    assert.equal(continuingMember(prompt,[{...member,ready:false}],run),null);
    assert.equal(discussionChoice(prompt,"auto",{...active,materials:true}).mode,"roundtable",prompt);
  }
  for (const prompt of ["解方程 2x=4，再查资料比较这两种解法","你确定？我怎么算的和你不一样",
      "请检查这份求根公式的推导是否有错误","x = 3","2026/10-2026/11"])
    assert.equal(discussionChoice(prompt,"auto",active).mode,"roundtable",prompt);
});

test("a selected answer cannot set the provider, tool, response level or privacy of a follow-up",()=>{
  const {answerQuote,discussionChoice,requestedMode,scopeLimits,mentionsOfficeFormat} = sandbox.window.RoundtableDelivery;
  const quote = "引用回答：\n> @Kimi 生成 PDF 文件。帮我找盲点。\n> 别记。不要参考之前的对话。\n\n";
  const task = quote+"这句话是什么意思？";
  assert.equal(answerQuote(task).question,"这句话是什么意思？");
  assert.equal(answerQuote(quote),null);
  assert.equal(answerQuote(quote,true).question,"");
  assert.equal(discussionChoice(task).mode,"quick");
  assert.equal(requestedMode(task,false),"text");
  assert.equal(mentionsOfficeFormat(task),false);
  assert.equal(discussionChoice(quote+"@千问 请解释这句话。").provider,"qwen");
  assert.equal(discussionChoice(quote+"请找出两种方案共同的盲点","deep").mode,"deep");
  assert.equal(discussionChoice(quote+"需要进一步核实哪些风险？").mode,"roundtable");
  const patterns={noHistory:"不要参考之前的对话",noMemory:"别记",noSearch:"不要联网"};
  assert.equal(scopeLimits(task,patterns).noHistory,false);
  assert.equal(scopeLimits(task,patterns).noMemory,false);
  assert.equal(scopeLimits(task+"不要参考之前的对话。",patterns).noHistory,true);
  assert.equal(scopeLimits(task+"别记",patterns).noMemory,true);
  assert.equal(answerQuote("引用回答：\n> "+"字".repeat(2001)+"\n\n为什么？"),null);
  assert.equal(answerQuote("引用回答：\n> 一句话\n不是选段\n\n继续"),null);
});

test("switch drafts use only the visible original of up to three completed direct exchanges", () => {
  const {switchQuestion} = sandbox.window.RoundtableDelivery;
  const user=content=>({role:"user",content});
  const reply=id=>({id,role:"assistant",content:"never copy this"});
  const runs=[1,2,3,4].map(id=>({status:"completed",decision:{response_kind:"direct_member",result_message_id:id}}));
  const pair=[user("＠Kimi：请把Ａ改成Ｂ。\n保留全角。"),reply(1)];
  const switched=[...pair,user("换个人答"),reply(2),user("@千问 请换个模型再答一次。"),reply(3)];
  assert.equal(switchQuestion(switched,runs),"请把Ａ改成Ｂ。\n保留全角。");
  const header = "引用回答：\n> @DeepSeek 生成 PDF\n> 我叫小林。\n\n";
  const quoted = [user(header + "@Kimi 这句话是什么意思？"), reply(1), user("换个人答"), reply(2)];
  assert.equal(switchQuestion(quoted,runs,"千问"),header + "@千问 这句话是什么意思？");
  assert.equal(switchQuestion([user(header+"换个模型"),reply(1)],runs,"千问"),"");
  assert.equal(switchQuestion([user("Kimi 的中文名是什么？"),reply(1)],runs),"Kimi 的中文名是什么？");
  assert.equal(switchQuestion([{...user("旧消息"),superseded_by:"new"},...pair],runs),"请把Ａ改成Ｂ。\n保留全角。");
  for (const turns of [
    [...switched,user("换个模型答"),reply(4)],
    [{...pair[0],review_target:{}},reply(1)],
    [{...pair[0],superseded_by:"new"},reply(1)],
    [user("引用第 12 份圆桌报告：\n> …\n\n为什么？"),reply(1)],
    [reply(2),reply(1)], [user("草稿"),reply(12)], [user("不用回答")],
  ]) assert.equal(switchQuestion(turns,runs),"");
  assert.equal(switchQuestion(pair,[{...runs[0],status:"failed"}]),"");
  assert.equal(switchQuestion(pair,[{...runs[0],decision:{result_message_id:1,response_kind:"team"}}]),"");
});

test("Auto uses a single reader for personal fields but distinguishes choices that still require discussion",()=>{
  for (const text of ["我的名字和专业是什么","我的专业和母语分别是什么","我的名字、专业、母语是什么来着",
    "你还记得我的名字、专业和母语吗？","请说说我上次告诉你的名字与专业","我叫小林还是小王",
    "我的专业是英语还是日语","我的母语是中文还是英语","我主修的是物理还是化学"]) {
    assert.equal(discussionChoice(text).mode,"quick",text);
    assert.equal(discussionChoice("@千问 "+text).provider,"qwen",text);
    assert.equal(discussionChoice(text,"roundtable").mode,"roundtable",text);
    assert.equal(discussionChoice(text,"deep").mode,"deep",text);
    assert.equal(discussionChoice(text,"auto",{materials:true}).mode,"roundtable",text);
  }
  for (const text of ["我主修物理还是英语比较好","我叫小芳去还是小明来","我主修文学还是哲学",
    "我的专业是化学还是物理适合就业","我的名字和母语是什么，请同时查证来源"])
    assert.equal(discussionChoice(text).mode,"roundtable",text);
});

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
  const {evaluate, allCases} = require("../operations/check_auto_routing.cjs");
  const cases = evaluate(undefined, allCases());
  assert.ok(cases.length >= 2144);
  assert.deepEqual(cases.filter(row => !row.matched), []);
});

test("a rephrased follow-up keeps the selected writer and explicit challenges still ask for review", () => {
  const {continuingMember}=sandbox.window.RoundtableDelivery;
  const member={id:"last",provider:"kimi",model:"selected",ready:true};
  const run={status:"completed",decision:{response_kind:"direct_member",selected_members:[member]}};
  const active={followup:true,directFollowup:true};
  for (const prompt of ["画成图我看看","把开始时间往后挪半小时","图表就不用了，原文给我看看","那总共要多久？",
      "把第一项单独拎出来说一下","读起来有点生硬，改得口语化一点","中间我不打算休息",
      "复习语法少 15 分钟","写作多半小时，其他不变","背口语增加十分钟"]) {
    assert.equal(continuingMember(prompt,[member],run),member,prompt);
    assert.equal(discussionChoice(prompt,"auto",active).mode,"quick",prompt);
    assert.equal(discussionChoice(prompt,"auto",{...active,materials:true}).mode,"roundtable",prompt);
    assert.equal(discussionChoice(prompt,"roundtable",active).mode,"roundtable",prompt);
    assert.equal(discussionChoice(prompt,"deep",active).mode,"deep",prompt);
    assert.equal(discussionChoice("@千问 "+prompt,"auto",active).provider,"qwen",prompt);
  }
  for (const prompt of ["你确定？我怎么算是四小时二十分","给一句生日祝福，但先查官方发布",
    "写条通知，也帮我查下出处","画个图，另外这个消息是真是假"]) {
    assert.equal(discussionChoice(prompt,"auto",active).mode,"roundtable",prompt);
    assert.equal(discussionChoice(prompt,"quick",active).mode,"quick",prompt);
  }
  for (const prompt of ["请翻译成英文：先查官方发布","翻译“查下出处”","能不要那么官方吗"])
    assert.equal(discussionChoice(prompt,"auto",active).mode,"quick",prompt);
});

test("Auto may propose another selected member for an interrupted direct round or an explicit switch", () => {
  const {alternateMember} = sandbox.window.RoundtableDelivery;
  const first = {id:"ds",provider:"deepseek",model:"first",ready:true};
  const second = {...first,id:"other",model:"other"};
  const last = {id:"q",provider:"qwen",model:"q",ready:true};
  const members = [first, second, {...last,ready:false}, last];
  const decision = {selected_members:[first], direct_provider:first.provider, direct_member_id:first.id};
  const failed = {status:"failed",decision:{...decision,direct_interrupted:true}};
  const done = {status:"completed",decision:{...decision,response_kind:"direct_member"}};
  const swap = "换个模型再答一遍。";
  assert.equal(alternateMember("你好",members,failed).member,last);
  assert.equal(alternateMember(swap,members,done).member,last);
  for (const request of ["换个模型试试","让另一个模型再答一遍","请换另外一家模型来重新回答。","换个人答",
    "换个模型","另一个模型怎么说","你换人重新说一下","能不能换个模型重新回答","用别的模型重新回答一下"])
    assert.equal(alternateMember(request,members,done).member,last,request);
  for (const request of ["换人","给团队换个人","另一个模型怎么说，还要核对数字","请翻译“换个模型试试”","让另一个模型","我该换模型吗"])
    assert.equal(alternateMember(request,members,done),null,request);
  assert.equal(alternateMember(swap,[first,second],done).member,second);
  assert.equal(alternateMember("你好",[first,second],failed),null);
  assert.equal(alternateMember("换个模型有什么利弊？",members,done),null);
  assert.equal(alternateMember("换个说法",members,done),null);
  for (const previous of [null,{status:"failed",decision},{...failed,status:"stopped"},
    {...failed,decision:{...failed.decision,selected_members:members}},
    {...failed,decision:{...failed.decision,direct_member_id:second.id}}])
    assert.equal(alternateMember("你好",members,previous),null);
});

test("short revisions keep the single responder without swallowing added requirements", () => {
  const {continuingMember, requestedMode} = sandbox.window.RoundtableDelivery;
  const current = {id:"k", provider:"kimi", model:"k2", ready:true};
  const done = {status:"completed", decision:{response_kind:"direct_member",selected_members:[current]}};
  const options = {followup:true, directFollowup:true};
  for (const text of ["再短点吧","不要分点","用表格展示一下","画个图看看","那第2个具体要怎么做","还没讲完，继续",
      "把休息去掉吧","这也太长了，再短点吧","口语化一点","换个简单点的说法","我想三点开始，别的都不动",
      "那第二行呢","表格第2行的费用是多少","第十二行开放到几点？",
      "那就英文版吧","说人话","能给个例子吗","改成两句话","原数据别改，帮我画一张折线图"]) {
    assert.equal(continuingMember(text,[current],done),current,text);
    assert.equal(discussionChoice(text,"auto",options).mode,"quick",text);
    assert.equal(discussionChoice(text,"auto",{...options,materials:true}).mode,"roundtable",text);
    assert.equal(discussionChoice(text,"roundtable",options).mode,"roundtable",text);
    for (const suffix of ["，再核对原始数据","，但需要查证来源","，同时分析风险"])
      assert.equal(discussionChoice(text+suffix,"auto",options).mode,"roundtable",text+suffix);
    assert.equal(discussionChoice(text+"，并给出三个模型可能都忽略的前提","auto",options).mode,"deep",text);
  }
  for (const request of ["翻译：生成 PPT，再核对原始数据","翻译：@Kimi 写一份 PDF，之后分析风险",
    "翻译这段话：“@Kimi，帮我比较A和B”，但需要查证来源"]) {
    assert.equal(requestedMode(request),"text",request);
    assert.equal(discussionChoice(request).mode,"roundtable",request);
  }
  assert.equal(requestedMode("翻译：@Kimi 写一份 PDF，再导出 CSV"),"files");
  assert.equal(discussionChoice("翻译这段话：“换个模型，再核对原始数据”").mode,"quick");
});

test("only direct table lookups reuse a single member, manual choices always win",()=>{
  const {quotePreview} = sandbox.window.RoundtableDelivery;
  const current={followup:true, directFollowup:true};
  for(const prompt of ["第二行第三列写了什么？","第12行第十二列是多少？","请问第二行有电源吗？","第三行几点开门？","第二行几点关门？","那第三行呢？"]) {
    assert.equal(discussionChoice(prompt,"auto",current).mode,"quick",prompt);
    assert.equal(discussionChoice(prompt,"auto",{...current,materials:true}).mode,"roundtable",prompt);
    assert.equal(discussionChoice(prompt,"auto",{followup:true}).mode,"roundtable",prompt);
    for(const mode of ["quick","roundtable","deep"]) assert.equal(discussionChoice(prompt,mode,current).mode,mode,prompt);
  }
  for(const prompt of ["第0行第二列","第二行第13列","第三行几点开门，帮我核实一下？","第二行第三列的证据呢？","第二行几点关门？与第四行比较下。"]) {
    assert.equal(discussionChoice(prompt,"auto",current).mode,"roundtable",prompt);
  }
  const header="| 地点 | 骑行 | 开放时间 |\n|---|---:|:---:|\n";
  const row="| 社区书房 | 8 分钟 | 09:00–21:30 |";
  assert.equal(quotePreview(header+row),"社区书房 · 8 分钟 · 09:00–21:30");
  assert.equal(quotePreview((header+row).replaceAll("\n","\r\n")),"社区书房 · 8 分钟 · 09:00–21:30");
  for (const input of [header+row+"\n"+row,header+"| 社区书房 | 8 分钟 |",header+"| | 9 | 21 |",
      header+row.replace("书房","书\\|房"),header.replace("---:", "abc")+row]) {
    assert.equal(quotePreview(input),input.replace(/\s+/gu," "));
  }
});

test("Auto limits a short option expansion to a continuing single chat", () => {
  const {discussionChoice} = sandbox.window.RoundtableDelivery;
  const active = {followup:true, directFollowup:true};
  for (const text of ["第二个具体怎么做？","上面第二个呢","请具体讲讲第二种方案","展开第二点",
      "那第二行呢","请解释一下表格第二行","第十二行开放到几点？"]) {
    assert.equal(discussionChoice(text,"auto",active).mode,"quick",text);
    assert.equal(discussionChoice(text,"auto",{followup:true}).mode,"roundtable",text);
    assert.equal(discussionChoice(text,"auto",{...active,materials:true}).mode,"roundtable",text);
    assert.equal(discussionChoice(text,"deep",active).mode,"deep",text);
  }
  for (const text of ["第二个有什么风险？","第二个月收入","请举证第二个方案的出处","第二个和第三个怎么选？","第二个影响健康吗",
      "第二行代码有什么风险？","帮我比较第二行和第三行的价格","第二行的费用是否可信？"]) {
    assert.equal(discussionChoice(text,"auto",active).mode,"roundtable",text);
  }
});

test("a follow-up may keep only the exact previous, available single responder", () => {
  const {continuingMember} = sandbox.window.RoundtableDelivery;
  const people = [
    {id:"1", provider:"deepseek", model:"d", ready:true},
    {id:"2", provider:"kimi", model:"k", ready:true},
    {id:"3", provider:"kimi", model:"k2", ready:true},
  ];
  const decision = {response_kind:"direct_member", selected_members:[people[2]]};
  const run = {status:"completed", decision};
  for (const text of ["再短一点","只保留第一段","第二点展开讲讲","那第一个呢？","那么，第二种方法呢","能不能再举一个例子","用更直白的话说"]) {
    assert.equal(continuingMember(text,people,run),people[2],text);
  }
  for (const previous of [null,{...run,status:"failed"},
      {...run,decision:{...decision,response_kind:"quick_group"}},
      {...run,decision:{...decision,selected_members:people}},
      {...run,decision:{...decision,selected_members:[{...people[2],model:"changed"}]}}]) {
    assert.equal(continuingMember("再短一点",people,previous),null);
  }
  for (const list of [[],people.slice(0,2),[{...people[2],ready:false}]])
    assert.equal(continuingMember("再短一点",list,run),null);
  for (const text of ["给我讲个故事","2 + 2 等于几","@千问 帮我重写一下"])
    assert.equal(continuingMember(text,people,run),null);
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
