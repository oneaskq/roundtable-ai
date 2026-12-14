(() => {
  "use strict";

  // A named input or a request for advice is not a request for a download.
  const questionAboutFiles = /怎么|如何|为什么|什么是|能否介绍|能否解释|\b(?:how (?:to|do|can i)|why|explain how)\b/i;
  const referenceMaterial = /^(?:先|再|简单|详细|帮我|我)?(?:看|读|检查|分析|归纳|总结|解读|解释|介绍)|关于|有关|对于|上传|附上|\b(?:about|summary of|analysis of|attached|uploaded|existing|explain|summari[sz]e|review)\b/i;
  const textOnly = /(?:只要|只需|只用|仅需|直接用|改用|改成)(?:在对话中|在这里)?(?:文字|文本|口头)|(?:不需要|不必|不用|不要|无需|无须|别|不)\s*(?:再|专门|额外)?\s*(?:生成|制作|创建|下载|输出|导出|提供|交付|打包)?\s*(?:任何|可下载的?|新的?|单独的?)?\s*(?:文件|附件|(?:下载|导出)\s*$)|\b(?:text only|no (?:files?|attachments?)|don't (?:create|generate|export))\b/i;
  const editArtifact = /^(?:请|麻烦|帮我|再|继续|把|将|\s){0,20}(?:修改|调整|修订|更新|优化|完善|改成|改为|改一下|改掉|改下|增加|添加|加上|删掉|删除|修复|替换|重做|重新打包)|(?:把|将).{1,28}(?:改成|改为|改一下|替换成|换成)|\b(?:update|revise|fix|modify) (?:the|this|that|previous|last) (?:file|page|script|bundle)\b/i;
  const deliveryVerb = /生成|制作|导出|保存[为成]|整理[成为]|转[成为]|转换为|输出|交付|打包|创建|编写|提供|想要|需要|写|给我|发我|发给我|做|改成|改为|\b(?:create|build|generate|write|export|deliver|provide|send|give me|save as|convert to)\b/gi;
  const fileTarget = /可(?:以)?下载|下载版|文件(?!名|中|里|内|格式|内容|清单|大小|类型|结构|区别|用途|列表|路径|上传|下载)|附件|文档|压缩包|网页|脚本|源代码|工作簿|电子表格|演示文稿|幻灯片|(?:^|[^a-z0-9])(?:md|markdown|txt|csv|json|html|css|js|py|zip|pdf|pptx?|docx?|xlsx?|excel|word)(?![a-z0-9])|\b(?:file|spreadsheet|downloadable|script|webpage|website|slides|archive)s?\b/i;
  const formatRequest = /(?:以|用|按|为|成|as(?: an?)?)\s*(?:markdown|csv|json|html|txt|pdf|word|excel|pptx?|docx?|xlsx?)\s*(?:文件|附件|文档|表格|格式)?\s*(?:形式)?\s*(?:下载|交付|导出|发给我|发我|给我)|(?:发|给)(?:我)?(?:个|一份)?可下载/i;

  // Only the outer instruction chooses the workflow. Keep the complete user
  // text for the actual request, including quotes, model names and file names.
  const quoted = /“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"\n]*"/gu;
  const transform = /翻译|翻[成为]|译[成为]|改写|重写|润色|精简|缩写|改得|压缩[成到为]|整理[成为]|只(?:给|要|保留)译文|只改(?:标点|错别字|语气)|说得|换(?:个|种)说法|(?:用|换成).{1,6}(?:文|语)怎么说|\b(?:translate|rewrite|rephrase|summari[sz]e)\b/iu;
  const colonTransform = /^(?:请|麻烦|请你|帮我|给我|直接|只需|只要|只){0,4}(?:翻译|翻成|译成|改写|重写|润色|精简|只(?:给|要|保留)译文|只改(?:标点|错别字|语气))(?:一下)?(?:这句(?:话)?|这段(?:话|文字)?|以下(?:内容|文字)?|下文|成?(?:中|英|日|法|德|西班牙)(?:文|语))?\s*:\s*[^。!?\n]+[。!?]?\s*$/u;
  function questionText(content) {
    // Same bounded report header as report_followups.split_report_quote.
    // Old excerpts can contain other model names, export requests and modes.
    const text = String(content || "").replace(/\r\n?/g, "\n").normalize("NFKC").trim();
    const header = text.match(/^引用第 [1-9]\d{0,5} 份圆桌报告:\n(?:>[^\n]*(?:\n|$))+\n?/u);
    return header ? text.slice(header[0].length).trim() || "请解释这一段。" : text;
  }
  // Django supplies the same preference patterns it uses at save and run
  // time. Never send a preview request to interpret a private draft.
  function scopeLimits(content, patterns = {}) {
    const question = questionText(content);
    const noSearch = Boolean(patterns.noSearch && new RegExp(patterns.noSearch, "i").test(question));
    const ownWords = patterns.quotePattern ? String(content || "").replace(new RegExp(patterns.quotePattern, "gm"), " ") : question;
    const noMemory = noSearch || Boolean(patterns.noMemory && new RegExp(patterns.noMemory, "i").test(ownWords));
    return {noSearch, noMemory};
  }
  function instruction(content) {
    const text = questionText(content);
    // Preserve a quoted delivery target such as 生成“会议记录.docx”.
    const outer = text.replace(quoted, (quote, offset) =>
      /(?:生成|创建|制作|导出|保存|输出|交付|命名|打包|写入|export|create|save)(?:为|成| as)?\s*$/iu.test(text.slice(Math.max(0, offset - 20), offset)) ? quote : "…");
    if (!transform.test(outer)) return text;
    const translation = /^(?:请|请你|麻烦|帮我|请帮我)?(?:把|将)?(?:下文|以下(?:内容|文字)?|这段(?:话|文字)?|这句(?:话)?)?(?:翻译?|译)[成为](?:中|英|日|韩|法|德|西班牙|葡萄牙)(?:文|语)\s*:\s*[^。!?\n]+[。!?]?$/u;
    const english = /^(?:please\s+)?(?:translate|rewrite|rephrase|summari[sz]e)(?:\s+(?:this|the following)(?:\s+(?:sentence|text|line|passage))?)?(?:\s+(?:(?:in|into|to)\s+[a-z]{3,16}|politely|clearly|briefly|formally))?\s*:\s*[^。!?\n]+[。!?]?$/iu;
    const mixed = /然后|并且|之后|同时|再请|并(?:请|帮|导出|生成|输出|制作|核对|确认|检查|检验|解释|分析|验证)|\b(?:then|and also|and (?:verify|explain|check|review|export|make|create))\b/iu;
    if ((colonTransform.test(outer) || translation.test(outer) || english.test(outer)) && !mixed.test(outer)) {
      return outer.slice(0, outer.indexOf(":") + 1) + "…";
    }
    return outer;
  }
  function requestedMode(content, previousFiles = false) {
    const text = instruction(content)
      .replace(/^\s*\x60\x60\x60[\s\S]*?(?:^\s*\x60\x60\x60|$(?![\s\S]))/gm, "")
      .replace(/^\s*>.*$/gm, "");
    let mode = "text";
    for (const part of text.split(/[，,。；;！？!?\n]|然后|并且|并(?:将|把)|但(?:是)?/)) {
      const clause = part.trim();
      if (!clause) continue;
      if (questionAboutFiles.test(clause)) continue;
      // JSON as the entire chat answer is not an attachment request.
      if (/(?:只|仅)(?:需|要|能|允许|可以)?(?:输出|返回|给我?|提供|用)?\s*(?:(?:合法|有效|标准|严格|可解析)的?|纯)?\s*json\b|\b(?:return|output|respond with|give me)\s+(?:only\s+(?:valid\s+)?json|(?:valid\s+)?json\s+only)\b/iu.test(clause)
          && !/文件|附件|下载|导出|交付|\b(?:files?|downloads?|attachments?)\b/iu.test(clause)) continue;
      if (textOnly.test(clause)) {
        mode = "text"; continue;
      }
      // A negated format is not a deliverable. Preserve any other, explicitly
      // requested format (e.g. “导出 CSV，不生成 PDF”).
      if (/(?:不必|不用|不要|无需|无须|不需要|别|不)\s*(?:再|专门|额外)?\s*(?:生成|制作|导出|打包|输出|提供|创建|交付|做成|需要|想要|给我|发我)/u.test(clause)) continue;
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
    return /pdf|docx?|xlsx?|pptx?|excel|word|powerpoint|工作簿|电子表格|演示文稿|幻灯片/i.test(instruction(content));
  }
  // A preference changes the suggestion, never the authorization. Preserve
  // explicit addresses, but a product name in prose is not a request to speak.
  function mentionedProvider(goal) {
    const match = goal.match(/^(?:(?:那么?|请问|我想问问?)[,\s]*)?(@?)\s*(通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)(?![a-z0-9_.@/-])([\s\S]*)$/iu);
    if (!match) return "";
    const [, at, name, rest] = match;
    const question = rest.trim().replace(/^[,:.!?。]+|[,:.!?。]+$/gu, "").trim();
    const directQuestion = /^\s*[,:]/u.test(rest) && /^(?:为什么|为何|怎么回事|有道理吗|why\b)/iu.test(question);
    if (/^(?:和|与|、|以及|and\b)?\s*@?(?:通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)(?![a-z0-9_.@/-])/iu.test(question) ||
        /@(?:通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)|全[体队]|请(?:整个|所有)?团队|大家(?:都|来|一起|怎么看|讨论|回答)|(?:你们|各位|所有成员|其他成员)(?:一起|都|来|分别|怎么看|讨论|回答)|一起(?:讨论|回答|比较|分析)|交叉(?:审查|核验)|\b(?:everyone|whole team)\b/iu.test(rest)) return "";
    if (!at && !directQuestion && !/^(?:[呢吗]$|你(?:呢|好|觉得|怎么|认为|来|能|会|对|有|说|的(?:看法|意见))|您|请(?:问|帮|说|给|分析|比较|评价|回答)|怎么看|有(?:什么看法|补充吗)|能否|能不能|能帮我|可以帮|帮我|说说|谈谈|(?:what|how|please|can you|could you)\b)/iu.test(question)) return "";
    return ({"通义千问":"qwen", "千问":"qwen", "深度求索":"deepseek", "ai gateway":"gateway"})[name.toLowerCase()] || name.toLowerCase();
  }
  function quickIntent(goal, followup) {
    const short = goal.replace(/^(?:(?:请问|请你?|麻烦你?|能否|能不能|能|可以|帮忙|帮我|给我|再|简单地?|一下|想请你)\s*){1,5}/u, "");
    const styleEdit = /^(?:(?:上面|前面)?这[句段](?:话)?|上一句)?(?:再|换[一个种]{1,2}|语气|说得|写得)?(?:更|再)?(?:简短|简洁|短|礼貌|口语|自然|正式|委婉|客气|温和|柔和|具体)(?:化|些|一点|点|一些|一点儿)?(?:的?(?:语气|说法|表达|版本))?[吧呢吗。!?\s]*$/u;
    if (followup && styleEdit.test(short)) return "继续调整上一版的语气或长度。";
    if (followup && /^(?:只|仅)?(?:把|将)(?:刚才|刚刚|上面|上次|上一[条份版段]|之前)的?(?:通知|公告|消息|拟稿|文案|回复|草稿|邮件|邀请函|短信|原文|文字).{1,80}(?:改[为成]|换成|替换[成为]).{1,70}$/u.test(short))
      return "继续修改上一版的文字。";
    if (followup && (
      /^来\s*[一二两三四五六七八九十\d]{1,2}\s*[个条种句](?:版本|说法|例子|标题|名字|同类的)?[吧。!?\s]*$/u.test(short) ||
      /^(?:更像|改得像|用)(?:普通人|朋友|同学|日常|平时|口语).{0,12}(?:聊[天聊]|说话|说法|表达).{0,5}$/u.test(short) ||
      /^(?:不用解释,?\s*)?只(?:给我?|保留|要|返回)(?:译文|正文|改写后的(?:内容|句子))[吧。!?\s]*$/u.test(short) ||
      /^(?:换|再举)(?:一?个|种)(?:例子|比喻|说法)(?:再)?(?:解释|讲|说)?(?:一遍|一次|一下)?[吧。!?\s]*$/u.test(short) ||
      /^(?:把|将)(?:刚才|刚刚|上面|前面|之前)(?:那|这)?[一二两三四五六七八九十\d]{0,2}个?(?:标题|名字|短句|版本|例子|段落|祝福)(?:改成|换成|写得|改得)/u.test(short)
    )) return "继续修改上一版的文字。";
    if (/(?:整理|改|转)[成为](?:一个)?表格/.test(short) && /(?:聊天|对话|这里)(?:里|中|内)?/.test(short))
      return "这次直接在对话里整理成表格。";
    if ((followup && /原文|原资料|全文|上文|上面|前面|文中/.test(short)) ||
        /刚[刚才]|上一[次轮份条]|文件|表格|\b(?:csv|docx?|pdf|pptx?|xlsx?)\b/i.test(short)) return "";
    const wording = /^(?:翻译(?!公司|机构|报价|价格|服务|平台|工具|软件|水平|工作|行业|人员|招聘|岗位|费用|质量|能力|家|官|员|师|器)|翻[成为]|译[成为]|只(?:给|要|保留)译文|只改(?:标点|错别字|语气)|润色|改写|重写|缩写|精简|缩短|扩写|取个名字|起个名字|自我介绍|你是谁)|^(?:translate|rewrite|rephrase|summari[sz]e (?:this|the following) (?:sentence|line|passage|text)|introduce yourself)\b/iu;
    const edit = /^(?:(?:把|将|让).{1,120}?|用.{1,20}(?:语气|口吻|风格|方式)|保留(?:内容|原意|意思),\s*)?(?:翻译?[成为]|译[成为]|改得|改成|改为|换成|改[写下]|重写|润色|说得|换[个种]说法|压缩[成到为]|整理[成为](?=\s*[一二两三四五六七八九十几\d]+[点条句段])|精简到).{0,65}$|(?:用|换成).{1,6}(?:文|语)怎么说/iu;
    const followupEdit = /^(?:再?来|换|重写|换一)(?:一?[句种个]|个说法|种说法)[吧。!?\s]*$/iu;
    if (edit.test(short) || (followup && followupEdit.test(short)) || wording.test(short))
      return "这次主要是翻译或改写，先由一个模型完成。";
    const writing = /^(?:(?:给|为|替|帮).{1,20}?)?(?:写|拟|起草|讲|来)(?:一?[个条句段首封则篇]|几[条句个段]|点|个)?(?:简短的?)?.{0,20}(?:祝福|问候|邀请|回复|感谢|诗|笑话|故事|短句|短信|通知|贺词|文案|邮件|标语|宣传语|开场白|结束语|道歉|感谢信)|^写一?[条句段首]|^(?:送|给|发给).{1,16}的(?:一[句话段条]话?)?(?:祝福|问候|贺词|感谢)/u;
    const naming = /^(?:.{0,28}?(?:起|取|想|拟|推荐|来|列)(?:一|几|[两二三四五六七八九十\d]{1,2})?个?|(?:几|[两二三四五六七八九十\d]{1,2})个).{0,24}(?:名字|名称|标题|昵称|店名|网名|书名|口号)/u;
    const briefNote = /^用(?:不超过|最多|至多)?[一二两三四五六七八九十百\d]{1,4}个?(?:汉?字|句(?:话)?)(?:以内|左右)?(?:向|给|替|对).{1,18}(?:道歉|祝贺|问好|邀请|致谢|感谢|回复|问候)/u;
    const englishWriting = /^(?:please\s+)?(?:give me|suggest|write|compose|draft|tell me|come up with)\b.{0,48}\b(?:names?|slogans?|headlines?|titles?|poems?|stories|story|jokes?|messages?|emails?|greetings?|wishes|captions?)\b/iu;
    if (writing.test(short) || naming.test(short.replace(/\s+/gu, "")) || briefNote.test(short) || englishWriting.test(short))
      return "先给你一版可用的文字，之后可以继续修改。";
    const explanation = /^(?:(?:给|向).{1,16}?)?(?:用?[一两二三123][段句](?:话)?|(?:用|举)[一两二三123]?个例子|用(?:大白话|白话|通俗的?语言|简单的?话)|通俗地?|简短地?)?(?:什么是|介绍(?:一下)?|解释|说明|科普|讲讲|讲一下|讲清楚?|说说)|(?:是什么意思|是什么|是干[嘛吗]的|是做什么的|怎么读)[?。!呀啊呢\s]*$|^(?:explain|what (?:is|are)|define)\b|^what does .{1,48} mean\b/iu;
    const why = /^[\p{Script=Han}a-z\d\s]{1,16}为什么(?:会|能|要|是|有|可以)[^,，;；]{1,42}[?。!呢呀啊\s]*$/iu;
    if (explanation.test(short) || why.test(short)) return "先由一个模型解释这个问题。";
    const greeting = /^(?:你[好早]|您好|在吗|嗨|哈[喽啰]|早[上安]|(?:晚上|中午|下午)好|晚安|hi\b|hello\b|hey\b|谢谢|多谢|谢啦)[呀啊哦吗呢好!?.。~\s]*(?:,?\s*(?:(?:今天|最近|现在)(?:怎么样|好吗|过得如何|过得怎么样)|你?在吗|能聊两句吗|你(?:讲|说)得很(?:清楚|好))[呀啊呢!?.。~\s]*)?$/iu;
    const meal = /^(?:(?:今天|明天)(?:早上|中午|晚上)?|今[早晚]上?|早[上饭餐]|午[饭餐]|中午|晚[上饭餐])?(?:想|可以|要|该)?吃(?:点|个)?(?:什么|啥)[好呢呀啊吗?!.。\s]*$/iu;
    const casual = /^(?:(?:(?:我)?(?:最近|现在|今天)?(?:有点|有些)?(?:没精神|累了?|无聊|不开心|心情不好),?\s*)?陪我(?:随便)?聊(?:一?会儿?|聊天?|天)|聊聊天|我(?:今天|现在|最近)?(?:有点|有些|感觉)?(?:累了?|心情不太好|心情不好|不开心|很开心|好无聊))[呀啊呢吧吗!?。.\s]*$/u;
    const arithmetic = /^(?:(?:算算|算|计算|求)(?:一下|下)?[:]?)?[+−(-]*\d+(?:\.\d+)?\)*(?:(?:[+*/×÷−-]|加上?|减去?|乘以?|除以?)[+−(-]*\d+(?:\.\d+)?\)*){1,12}(?:=|等于|是)?(?:多少|几)?[?!.。]*$/u;
    const calculation = short.replace(/\s+/gu, "").replace(/^(?:把|将)(.+?)(?:的)?(?:结果)?告诉我[?。!]*$/u, "$1");
    if (greeting.test(short) || meal.test(short) || casual.test(short) || arithmetic.test(calculation)) {
      return "日常小问题，建议先由一个模型回答。";
    }
    return "";
  }
  // Evaluate review signals before brevity, greeting and writing cues.
  // For example, “用一句话解释我该不该辞职” is still a decision.
  const needsDiscussion = [
    /比较|对比|选[择哪谁]|怎么选|哪[个家种份]更|取舍|优劣|利弊|优缺点|权衡|评估|评价|决策|审查|审阅|讨论|一起|各自|分别|你们|全体|分析|判断|风险|@/u,
    /(?:应该|适不适合|(?:更|最|是否)适合|适合(?:我|自己|我们|哪|谁)|建议我|值得(?:买|去|做|选|接)|值不值|要不要|该不该|是否|能否(?!帮|讲|解释|写|翻译|介绍|改写|给|用)|是不是该|怎样选|该选|更划算)|还是.{0,30}(?:好|合适|适合|便宜|划算|理由)|可行[性吗]/u,
    /核实|核对|核验|核查|检查|查证|检验|验证|因果|推断|推理|证据|依据|能(?:不能)?(?:说明什么|证明|推出)|代表(?:性|全国|总体|所有)|抽样|样本偏差|可信[吗度]|可靠[吗性]/u,
    /搜[索一下]|联网|最新|实时|近期|最近(?:一|这|几|[0-9]|的|有)|现行|当前(?:政策|行情|价格|利率)|今日|这周|本周|最近.{0,8}(?:变化|政策|情况)|报价|价格|费用|预算|调查|合同/u,
    /投资|药|诊断|治疗|病情|就医|保险|贷款|房贷|借款|法律|违约|税务|财务|现金流|公司.{0,10}(?:撑|资金|收入|破产|亏损)|辞职|离职|跳槽|裁员|辞退|录用|签约|仲裁|安全性/u,
    /材料|附件|报告|引用|纠正|更正(?!式)|我说错|条件变|目标变|先.{0,5}(?:算算|计算|查一下)|\boffers?\b/iu,
    /\b(?:compar(?:e|ing|ison)|search|verify|review|debate|latest|recent|today|current|risks?|whether|should|report|evidence|recommend(?:ation)?s?|medical|legal|investment|financial|loans?|borrow|mortgage|contract|safe|safety|diagnos\w*)\b/iu,
  ];
  const lookForBlindSpots = [
    /盲[区点]|(?:共同|隐藏|隐含|遗漏|忽略|忽视|漏掉|未经验证|理所当然|相反|共同接受|都接受).{0,5}(?:假设|前提)|默认了?哪些前提|(?:都|共同)默认了?/u,
    /(?:大家|所有人|我们|你们|所有成员).{0,16}(?:都|一起|同时)(?:错|漏掉|看漏|忽略)|都(?:没|没有|未)(?:考虑|想到|注意到|纳入).{0,5}(?:变量|条件|问题|因素|前提)/u,
    /深度(?:审查|核验|分析)|逻辑漏洞|证据.{0,8}推翻|反事实|\b(?:blind spots?|shared assumptions?|assumptions?.{0,35}(?:in common|taking for granted))\b/iu,
  ];

  function discussionReason(task, materials) {
    if (materials) return "有选定资料，成员将分别判断并核对原文。";
    if (/更正(?!式)|纠正|条件变|目标变|我说错|改主意|重新评估/u.test(task))
      return "条件有变化，成员将按新信息重新核对。";
    if (/最新|实时|现行|最近|本周|这周|今日|政策变化|\b(?:latest|recent|current|today)\b/iu.test(task))
      return "问题涉及时间变化，需要核对信息的日期和适用范围。";
    if (/证据|判断依据|核实|核对|核验|核查|查证|检验|因果|推断|样本|是否成立|\b(?:verify|evidence)\b/iu.test(task))
      return "需要核实依据，成员将交叉检查事实和推论。";
    if (/比较|对比|选[择哪谁]|取舍|权衡|哪个|优劣|利弊|怎么选|该不该|要不要|还是|辞职|跳槽|\b(?:compare|should|whether)\b/iu.test(task))
      return "涉及取舍，成员将分别比较方案，再核对关键条件。";
    if (/风险|合同|投资|治疗|用药|药物|仲裁|贷款|违约|\b(?:medical|legal|financial|risks?)\b/iu.test(task))
      return "需要权衡风险，成员将核对适用条件和证据缺口。";
    return "先独立判断，再交叉核对依据。";
  }

  function discussionChoice(text, preference = "auto", {materials = false, followup = false} = {}) {
    const goal = questionText(text);
    const task = instruction(text);
    const provider = mentionedProvider(task);
    const address = Boolean(provider);
    if (["quick", "roundtable", "deep"].includes(preference)) return {mode: preference, address, provider};
    if (address) return {mode: "address", address, provider};
    if (lookForBlindSpots.some(pattern => pattern.test(task)))
      return {mode:"deep", reason:"你在查找盲点，成员将检查共同忽略的前提和验证方法。"};
    // Explaining an existing recommendation needs one reader. Checking
    // whether the evidence is reliable, or adding new sources, stays High.
    if (!materials && (followup || /^引用第 [1-9]\d{0,5} 份圆桌报告[：:]\r?\n>/u.test(String(text).trim())) &&
        /^(?:请(?:解释(?:一下)?)?)?(?:这(?:条|个|段)|刚才的|上面的)(?:建议|结论|判断)(?:的)?(?:依据|理由)(?:是什么|有哪些)[?。!]*$/u.test(task))
      return {mode:"quick", reason:"先由一个模型解释上一份建议的依据。"};
    // A short instruction around a longer quotation is still a rewrite.
    // Keep a bound on the original as well as the visible instruction.
    if (!materials && goal.length <= 2400 && task.length <= 160 && !needsDiscussion.some(pattern => pattern.test(task))) {
      const reason = quickIntent(task, followup);
      if (reason) return {mode:"quick", reason};
    }
    return {mode:"roundtable", reason:discussionReason(task, materials)};
  }
  window.RoundtableDelivery = {requestedMode, mentionsOfficeFormat, discussionChoice, scopeLimits};
})();
