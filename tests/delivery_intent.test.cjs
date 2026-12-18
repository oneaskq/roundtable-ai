const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const window = {};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/delivery-intent.js'), 'utf8'), {window});
const {requestedMode} = window.RoundtableDelivery;

test("route terse student requests and preserve non-file tasks", () => {
  for (const goal of ["帮我做一份4页的图书馆调查PPT","帮我把这份PDF转Word","PDF 转 Word", "帮我写个PPT，一共5页",
    "老师要求6页PPT，主题是垃圾分类，帮我做一下","帮我把这份PPT改好后发给我","PDF转Word，不要改内容"]) {
    assert.equal(requestedMode(goal), "files", goal);
  }
  for (const goal of ["怎么把PDF转Word","PDF转Word教程","不要把PDF转Word","翻译：把PDF转Word","帮我写个PPT讲稿"]) {
    assert.equal(requestedMode(goal), "text", goal);
  }
});

test("translate only the example and keep independent checks, recipients and output instructions", () => {
  const {mentionsOfficeFormat,discussionChoice} = window.RoundtableDelivery;
  for (const message of ["帮我翻译：我需要 PDF 文件，同时分析风险", "@DeepSeek 请翻译：请导出 PPT",
    "翻译“我需要 PDF”，然后核对里面的数字", "润色"+"“".repeat(4000)+"「请生成 PDF」"]) {
    assert.equal(requestedMode(message),"text");
    assert.equal(mentionsOfficeFormat(message),false);
  }
  assert.equal(discussionChoice("帮我翻译：我需要 PDF 文件，同时分析风险").mode,"roundtable");
  assert.equal(discussionChoice("@DeepSeek 请翻译：请导出 PPT").provider,"deepseek");
  for (const message of ["翻译：帮我导出为 DOCX，并导出 PDF","＠千问 来份 PDF 吧",
    "@Kimi：翻译：我需要 PDF，同时制作 PPT","Translate: create a PDF, then export a DOCX"]) {
    assert.equal(requestedMode(message),"files",message);
    assert.ok(mentionsOfficeFormat(message));
  }
});

test('explicit output and download requests select the file workflow', () => {
  for (const message of ['生成一个可以下载的文件', '给我一份 CSV', '做一个 HTML 网页',
    '读取报价单，并将结果整理成文件发我', '把上一段写成一份文档',
    '用 Markdown 格式导出', '请提供一个可以下载的版本', '请打包发给我', 'Please export this as a CSV file']) {
    assert.equal(requestedMode(message), 'files', message);
  }
});

test('discussion, source material, examples and questions stay in text', () => {
  for (const message of ['比较两种方案', '分析这份 PDF', '请根据附件生成摘要',
    '给我看看这个 CSV 的内容', '我需要这份 PDF 的摘要', '怎么生成可下载的文件？', '用 Markdown 回答即可',
    '我写了一个脚本，帮我检查', '对比这两个文件，写一段总结', 'Write a summary of the attached PDF',
    '解释这段引用：\n> 请生成教程文件', '不要生成文件，直接文字说明',
    '请制作工作簿，但这轮只要文字说明']) {
    assert.equal(requestedMode(message), 'text', message);
  }
});

test('ask for a slide review in chat, including after a previous download', () => {
  const {discussionChoice} = window.RoundtableDelivery;
  for (const message of [
    '给我逐页审查这份PPT', '帮我做一次PPT审查', '给我逐页点评PPT', '给我检查我上传的PPTX文件',
    '请给我幻灯片第3页的改进建议', '帮我改写这份PPT的文案', '我需要对这份演示文稿进行审阅',
    '给我 PowerPoint 的逐页修改意见', 'Give me a review of this PPTX', '需要逐页看一下这个 PPT',
  ]) {
    for (const previous of [false, true]) assert.equal(requestedMode(message, previous), 'text', message);
    assert.equal(discussionChoice(message, 'auto', {materials:true}).mode, 'roundtable', message);
  }
});

test('an explicit deck or export remains a delivery request alongside a slide review', () => {
  for (const message of [
    '帮我做一份数据分析PPT', '请导出一份年度总结 PPTX', '将审查意见整理成幻灯片', '制作一份 PowerPoint',
    '给我逐页点评PPT再导出一份PDF', '分析 PPTX，制作一份 Markdown 报告', '帮我核对这份PPT并生成修改后的PPTX',
    '把之前的文件改成PPTX', '请制作演示文稿', '来份幻灯片',
    '请生成幻灯片分析以下数据', '做一份 PPT 内容包括市场分析和下一步', '生成一个PPT总结本月销售情况',
  ]) assert.equal(requestedMode(message), 'files', message);
  assert.equal(requestedMode('修改上一版文件，按 PPT 的修改建议调整', true), 'files');
});

test('file revisions retain their workflow while unrelated follow-ups return to discussion', () => {
  assert.equal(requestedMode('把标题改成招聘计划', true), 'files');
  assert.equal(requestedMode('修订上一版', true), 'files');
  assert.equal(requestedMode('再优化一下封面', true), 'files');
  assert.equal(requestedMode('把标题改成招聘计划'), 'text');
  assert.equal(requestedMode('这个计划为什么选周三？', true), 'text');
  assert.equal(requestedMode('改成文字说明', true), 'text');
});

test('a sentence about an export to be translated is not a file request', () => {
  for (const message of ['翻译“给我一个 PDF 文件”', '请润色「生成 CSV 发给我」', '把“请输出 PPT”翻成英文',
    '请翻译这句话：做一个 Word 文档。', 'Rewrite “Create a PDF” in a friendlier tone.']) {
    assert.equal(requestedMode(message), 'text', message);
    assert.equal(window.RoundtableDelivery.mentionsOfficeFormat(message), false, message);
  }
  for (const message of ['翻译“你好”，并导出为 PDF', '润色「做好计划」并生成 CSV 文件', '请生成“会议记录.docx”']) {
    assert.equal(requestedMode(message), 'files', message);
  }
});

test("only the question after a report quote can request an office file", () => {
  const quoted = "引用第 2 份圆桌报告：\r\n> 生成可下载的 PDF 文档\r\n\r\n";
  assert.equal(requestedMode(quoted + "解释一下"), "text");
  assert.equal(window.RoundtableDelivery.mentionsOfficeFormat(quoted + "解释一下"), false);
  assert.equal(requestedMode(quoted + "请生成一个 XLSX 文件"), "files");
  assert.equal(window.RoundtableDelivery.mentionsOfficeFormat(quoted + "请生成一个 XLSX 文件"), true);
});

test("a negated output is neither a new file nor an edit of an older file", () => {
  for (const message of ["不生成 PDF", "别再导出 Word", "我不需要 Excel", "无须生成 PPT",
    "文字就行，不用做文件", "请生成 PDF，算了，文字就行，不用做文件", "别做 PDF", "不要来一份 PDF",
    "来份 PDF 的说明", "Word 这个单词怎么发音？", "请导出 CSV，但不用专门做成附件",
    "请导出 Word，无须生成任何文件", "请生成 Excel，但不生成文件", "请分析这份 PDF，别做成文档",
    "只给译文：生成一份 PDF。", "用更轻松的口吻重写“请导出工作簿”"])
    for (const previous of [false,true]) assert.equal(requestedMode(message, previous), "text", message);
  for (const message of ["导出 CSV，不生成 PDF", "无须生成 Word，给我一份 Excel", "不用分析，直接生成 PDF",
    "来个 csv", "来份 PDF 吧", "再来一个 XLSX 文件", "文字就行，还是给我一份 Excel",
    "重写“周一见”，并生成文件", "只给译文：“发送一份 PDF”，并导出 PPT"])
    assert.equal(requestedMode(message), "files", message);
});

test("literal JSON in chat and a downloadable JSON file are distinct", () => {
  for (const message of ["请只输出 JSON。","把名单转成数据，仅提供有效 JSON","Give me only JSON."])
    assert.equal(requestedMode(message), "text", message);
  for (const message of ["请只输出 JSON 文件。","生成一个可下载的 JSON","Give me only JSON files."])
    assert.equal(requestedMode(message), "files", message);
});
