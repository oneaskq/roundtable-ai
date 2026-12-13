(() => {
  "use strict";

  // A named input or a request for advice is not a request for a download.
  const questionAboutFiles = /怎么|如何|为什么|什么是|能否介绍|能否解释|\b(?:how (?:to|do|can i)|why|explain how)\b/i;
  const referenceMaterial = /^(?:先|再|简单|详细|帮我|我)?(?:看|读|检查|分析|归纳|总结|解读|解释|介绍)|关于|有关|对于|上传|附上|\b(?:about|summary of|analysis of|attached|uploaded|existing|explain|summari[sz]e|review)\b/i;
  const textOnly = /(?:只要|只需|只用|仅需|直接用|改用|改成)(?:在对话中|在这里)?(?:文字|文本|口头)|(?:不需要|不必|不用|不要|无需).{0,14}(?:文件|附件|下载|导出)|\b(?:text only|no (?:files?|attachments?)|don't (?:create|generate|export))\b/i;
  const editArtifact = /^(?:请|麻烦|帮我|请帮我|再|继续|把|将|\s)*(?:修改|调整|修订|更新|优化|完善|改成|改为|改一下|改掉|改下|增加|添加|加上|删掉|删除|修复|替换|重做|重新打包)|(?:把|将).{1,28}(?:改成|改为|改一下|替换成|换成)|\b(?:update|revise|fix|modify) (?:the|this|that|previous|last) (?:file|page|script|bundle)\b/i;
  const deliveryVerb = /生成|制作|导出|保存[为成]|整理[成为]|转[成为]|转换为|输出|交付|打包|创建|编写|提供|想要|需要|写|给我|发我|发给我|做|\b(?:create|build|generate|write|export|deliver|provide|send|give me|save as|convert to)\b/gi;
  const fileTarget = /可(?:以)?下载|下载版|文件(?!名|中|里|内|格式|内容|清单|大小|类型|结构|区别|用途|列表|路径|上传|下载)|附件|文档|压缩包|网页|脚本|源代码|工作簿|电子表格|演示文稿|幻灯片|(?:^|[^a-z0-9])(?:md|markdown|txt|csv|json|html|css|js|py|zip|pdf|pptx?|docx?|xlsx?|excel|word)(?![a-z0-9])|\b(?:file|spreadsheet|downloadable|script|webpage|website|slides|archive)s?\b/i;
  const formatRequest = /(?:以|用|按|为|成|as(?: an?)?)\s*(?:markdown|csv|json|html|txt|pdf|word|excel|pptx?|docx?|xlsx?)\s*(?:文件|附件|文档|表格|格式)?\s*(?:形式)?\s*(?:下载|交付|导出|发给我|发我|给我)|(?:发|给)(?:我)?(?:个|一份)?可下载/i;

  function requestedMode(content, previousFiles = false) {
    const text = String(content || "").normalize("NFKC")
      .replace(/^\s*\x60\x60\x60[\s\S]*?(?:^\s*\x60\x60\x60|$(?![\s\S]))/gm, "")
      .replace(/^\s*>.*$/gm, "");
    let mode = "text";
    for (const part of text.split(/[，,。；;！？!?\n]|然后|并且|并(?:将|把)|但(?:是)?/)) {
      const clause = part.trim();
      if (!clause) continue;
      if (questionAboutFiles.test(clause)) continue;
      if (textOnly.test(clause) || /(?:不必|不用|不要|无需|不需要)(?:再|专门|额外)?(?:生成|制作|导出|打包|创建)/.test(clause)) {
        mode = "text"; continue;
      }
      if (formatRequest.test(clause) || /打包.{0,6}(?:下载|发给我|给我)/.test(clause) ||
          (previousFiles && editArtifact.test(clause))) {
        mode = "files"; continue;
      }
      for (const verb of clause.matchAll(deliveryVerb)) {
        const object = clause.slice(verb.index + verb[0].length, verb.index + verb[0].length + 65);
        const target = object.match(fileTarget);
        if (!target || /^(?:了|好的|完的|过的|的)/.test(object) ||
            referenceMaterial.test(object.slice(0, target.index).trimStart())) continue;
        if (/^\s*(?:文件|文档)?[里中内]?的(?:摘要|总结|内容|分析|简介|用法|解释|示例)/.test(object.slice(target.index + target[0].length))) continue;
        mode = "files"; break;
      }
    }
    return mode;
  }
  // The server decides whether a format describes an input or a requested output.
  // This inexpensive hint avoids a local preflight for ordinary conversation.
  function mentionsOfficeFormat(content) {
    return /pdf|docx?|xlsx?|pptx?|excel|word|powerpoint|工作簿|电子表格|演示文稿|幻灯片/i.test(String(content || "").normalize("NFKC"));
  }
  // A preference changes the suggestion, never the authorization. Preserve
  // explicit addresses, but a product name in prose is not a request to speak.
  function mentionedProvider(goal) {
    const match = goal.match(/^(?:(?:那么?|请问|我想问问?)[,\s]*)?(@?)\s*(通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)(?![a-z0-9_.@/-])([\s\S]*)$/iu);
    if (!match) return "";
    const [, at, name, rest] = match;
    const question = rest.replace(/^[\s,:.!?。]+/u, "");
    if (/^(?:和|与|、|以及|and\b)\s*@?(?:通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)/iu.test(question) ||
        /@(?:通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)|全[体队]|所有成员|各位|请(?:整个|所有)?团队|(?:一起|大家|你们)(?:都|来|比较|讨论|分析|回答|分别|怎么看)|交叉(?:审查|核验)|\b(?:everyone|whole team)\b/iu.test(rest)) return "";
    if (!at && !/^(?:[呢吗]$|你(?:呢|好|觉得|怎么|认为|来|能|会|对|有|说|的(?:看法|意见))|您|请(?:问|帮|说|给|分析|比较|评价|回答)|怎么看|有(?:什么看法|补充吗)|能否|能不能|帮我|说说|谈谈|(?:what|how|please|can you|could you)\b)/iu.test(question)) return "";
    return ({"通义千问":"qwen", "千问":"qwen", "深度求索":"deepseek", "ai gateway":"gateway"})[name.toLowerCase()] || name.toLowerCase();
  }
  function quickIntent(goal, followup) {
    const short = goal.replace(/^(?:(?:请问|请你?|麻烦你?|能否|能不能|能|可以|帮忙|帮我|给我|再|简单地?|一下|想请你)\s*){1,5}/u, "");
    if (followup && /原文|原资料|全文|上文|上面|前面|文中/.test(short)) return "";
    const wording = /^(?:翻译|译[成为]|润色|改写|缩写|精简|缩短|扩写|取个名字|起个名字|写一?[条句段首](?:话|诗|短句|祝福|问候|邀请|回复|感谢)?|一句话解释|介绍(?:一下)?你自己|自我介绍|你是谁|什么是)|^(?:translate|rewrite|rephrase|introduce yourself)\b/iu;
    const edit = /^(?:(?:把|将|让).{1,120}?)?(?:翻译成|译成|改得|改成|改为|换成|改[写下]|润色|压缩到|精简到).{0,65}$/iu;
    const followupEdit = /^(?:更|换个|换种|语气|说得|写得)?(?:简短|简洁|短|礼貌|口语|自然|正式|委婉|客气|温和|具体)(?:化|些|一点|点|一些|一点儿)?[吧呢吗。!?\s]*$|^(?:再?来|换|重写|换一)(?:一?[句种个]|个说法|种说法)[吧。!?\s]*$/iu;
    if (edit.test(short) || (followup && followupEdit.test(short)) ||
        wording.test(short)) return "简单文字处理，建议先由一个模型回答。";
    const greeting = /^(?:你[好早]|您好|在吗|嗨|哈[喽啰]|早[上安]|晚安|hi\b|hello\b|hey\b|谢谢|多谢)[呀啊哦吗呢好!?.。~\s]*$/iu;
    const meal = /^(?:(?:今天|明天)(?:早上|中午|晚上)?|今[早晚]上?|早[上饭餐]|午[饭餐]|中午|晚[上饭餐])?(?:想|可以|要|该)?吃(?:点|个)?(?:什么|啥)[好呢呀啊吗?!.。\s]*$/iu;
    const arithmetic = /^(?:算一?下|算算|计算|求)?[+-]?\d+(?:\.\d+)?(?:[+*/×÷−-]|加上?|减去?|乘以?|除以?)\d+(?:\.\d+)?(?:=|等于|是)?(?:多少|几)?[?!.。]*$/u;
    if (greeting.test(short) || meal.test(short) || arithmetic.test(short.replace(/\s+/gu, ""))) {
      return "日常小问题，建议先由一个模型回答。";
    }
    return "";
  }
  function discussionChoice(text, preference = "auto", {materials = false, followup = false} = {}) {
    const goal = String(text || "").normalize("NFKC").trim();
    const provider = mentionedProvider(goal);
    const address = Boolean(provider);
    if (["quick", "roundtable", "deep"].includes(preference)) return {mode: preference, address, provider};
    if (address) return {mode: "address", address, provider};
    const deep = /盲[区点]|共同(?:假设|前提)|默认了?哪些前提|隐含(?:假设|前提)|深度(?:审查|核验|分析)|逻辑漏洞|证据.{0,8}推翻|反事实|blind spots?|shared assumptions?/iu;
    if (deep.test(goal)) return {mode:"deep", reason:"你想检查前提或找出遗漏。"};
    const discuss = /比较|对比|选[择哪]|取舍|评估|决策|审查|审阅|讨论|一起|各自|分别|你们|全体|分析|判断|风险|核实|检查|查证|搜[索一下]|联网|最新|实时|预算|投资|合同|药|诊断|治疗|材料|附件|报告|引用|纠正|更正|我说错|条件变|目标变|@|compare|search|verify|review|debate|latest/iu;
    if (!materials && goal.length <= 160 && !discuss.test(goal)) {
      const reason = quickIntent(goal, followup);
      if (reason) return {mode:"quick", reason};
    }
    return {mode:"roundtable", reason: materials ? "结合所选资料，让成员分别判断并交叉核对。" : ""};
  }
  window.RoundtableDelivery = {requestedMode, mentionsOfficeFormat, discussionChoice};
})();
