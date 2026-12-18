(() => {
  "use strict";

  // A named input or a request for advice is not a request for a download.
  const questionAboutFiles = /怎么|如何|为什么|什么是|能否介绍|能否解释|\b(?:how (?:to|do|can i)|why|explain how)\b/i;
  const referenceMaterial = /^(?:先|再|简单|详细|帮我|我)?(?:看|读|检查|分析|归纳|总结|解读|解释|介绍)|关于|有关|对于|上传|附上|\b(?:about|summary of|analysis of|attached|uploaded|existing|explain|summari[sz]e|review)\b/i;
  const textOnly = /(?:只要|只需|只用|仅需|直接用|改用|改成)(?:在对话中|在这里)?(?:文字|文本|口头)(?!文件|附件|文档)|(?:纯?(?:文字|文本)|原文)就(?:好|行)|(?:不需要|不必|不用|不要|无需|无须|别|不)\s*(?:再|专门|额外)?\s*(?:生成|制作|创建|下载|输出|导出|提供|交付|打包|做成?|弄成?)?\s*(?:任何|可下载的?|新的?|单独的?)?\s*(?:文件|文档|附件|(?:下载|导出)\s*$)|\b(?:text only|no (?:files?|attachments?)|don't (?:create|generate|export))\b/i;
  const editArtifact = /^(?:请|麻烦|帮我|再|继续|把|将|\s){0,20}(?:修改|调整|修订|更新|优化|完善|改成|改为|改一下|改掉|改下|增加|添加|加上|删掉|删除|修复|替换|重做|重新打包)|(?:把|将).{1,28}(?:改成|改为|改一下|替换成|换成)|\b(?:update|revise|fix|modify) (?:the|this|that|previous|last) (?:file|page|script|bundle)\b/i;
  const deliveryVerb = /生成|制作|导出|保存[为成]|整理[成为]|转[成为]|转换为|输出|交付|打包|创建|编写|提供|想要|需要|写|给我|发我|发给我|做|改成|改为|\b(?:create|build|generate|write|export|deliver|provide|send|give me|save as|convert to)\b/gi;
  const fileTarget = /可(?:以)?下载|下载版|文件(?!名|中|里|内|格式|内容|清单|大小|类型|结构|区别|用途|列表|路径|上传|下载)|附件|文档|压缩包|网页|脚本|源代码|工作簿|电子表格|演示文稿|幻灯片|(?:^|[^a-z0-9])(?:md|markdown|txt|csv|json|html|css|js|py|zip|pdf|pptx?|powerpoint|docx?|xlsx?|excel|word)(?![a-z0-9])|\b(?:file|spreadsheet|downloadable|script|webpage|website|slides|archive)s?\b/i;
  const formatRequest = /(?:以|用|按|为|成|as(?: an?)?)\s*(?:markdown|csv|json|html|txt|pdf|word|excel|pptx?|powerpoint|幻灯片|演示文稿|docx?|xlsx?)\s*(?:文件|附件|文档|表格|格式)?\s*(?:形式)?\s*(?:下载|交付|导出|发给我|发我|给我)|(?:发|给)(?:我)?(?:个|一份)?可下载/i;

  // Only hide a deck being reviewed, leaving any separate export visible.
  // Keep these phrases aligned with delivery/delivery_formats.py.
  const reviewSlides = /(?:^|我|你|要|请|先|再|进行|逐页|按页|详细|仔细|认真|简单|直接|重新|帮忙)(?:审查|审阅|审核|评审|复核|点评|检查|核对|核查|校对|评估|评价|解读|分析|改写|润色|重写|总结|提炼|看看?)(?:一下|一遍)?(?:\s*(?:(?:这|那|此|该|整|每|各)(?:份|个|套|页)?|我?上传的?|所选的?|已有的?|当前的?)){0,3}\s*$|\b(?:review|critique|check|feedback on)(?:\s+(?:of|the|this|my|these|attached|uploaded)){0,3}\s*$/iu;
  const slideCommentary = /^\s*(?:(?:的|里|中)\s*)?(?:(?:逐页|按页|每页|各页|第[一二三四五六七八九十\d]+页)的?)?(?:进行|做(?:一次|一个|一下)?)?(?:审查|审阅|审核|评审|复核|点评|检查|核对|核查|校对|评估|评价|解读|反馈|问题|(?:分析|总结|内容)(?=\s*(?:$|报告|要点|意见|建议|反馈|结果|清单|和|并|然后|再))|(?:修改|改进|优化|调整)?(?:意见|建议)|文案|文字|讲稿|演讲稿|提纲|大纲|摘要)/u;
  function maskSlideInputs(clause) {
    return clause.replace(/(?:pptx?|powerpoint|幻灯片|演示文稿)(?![a-z0-9])(?:\s*(?:文件|文档|附件))?/giu, (name, i) => {
      if (i && /[a-z0-9]/i.test(clause[i - 1])) return name;
      return reviewSlides.test(clause.slice(0, i)) || slideCommentary.test(clause.slice(i + name.length)) ? "…" : name;
    });
  }

  // Only the outer instruction chooses the workflow. Keep the complete user
  // text for the actual request, including quotes, model names and file names.
  const quoteEnds = {"“":"”","「":"」","『":"』","‘":"’",'"':'"'};
  function maskExamples(text) {
    // A pasted document can contain thousands of opening marks without
    // a closing one. Search at most once per missing quote type.
    const missing = new Set(), parts = [];
    let start = 0, until = 0;
    for (const {0:open, index} of text.matchAll(/[“「『‘"]/gu)) {
      if (index < until || missing.has(open)) continue;
      const end = text.indexOf(quoteEnds[open], index+1);
      if (end < 0) { missing.add(open); continue; }
      if (open === '"' && text.slice(index+1, end).includes("\n")) continue;
      until = end+1;
      // Preserve a quoted delivery target such as 生成“会议记录.docx”.
      if (/(?:生成|创建|制作|导出|保存|输出|交付|命名|打包|写入|export|create|save)(?:为|成| as)?\s*$/iu.test(text.slice(Math.max(0, index - 20),index))) continue;
      parts.push(text.slice(start,index), "…");
      start = until;
    }
    return parts.length ? parts.join("") + text.slice(start) : text;
  }
  const transform = /翻译|翻[成为]|译[成为]|改写|重写|润色|精简|缩写|改得|压缩[成到为]|整理[成为]|只(?:给|要|保留)译文|只改(?:标点|错别字|语气)|说得|换(?:个|种)说法|(?:用|换成).{1,6}(?:文|语)怎么说|\b(?:translate|rewrite|rephrase|summari[sz]e)\b/iu;
  const colonTransform = /^(?:请|麻烦|请你|帮我|给我|直接|只需|只要|只){0,4}(?:翻译|翻成|译成|改写|重写|润色|精简|只(?:给|要|保留)译文|只改(?:标点|错别字|语气))(?:一下)?(?:这句(?:话)?|这段(?:话|文字)?|以下(?:内容|文字)?|下文|成?(?:中|英|日|法|德|西班牙)(?:文|语))?\s*:\s*[^。!?\n]+[。!?]?\s*$/u;
  function quoteBlock(excerpt) {
    return "引用回答：\n" + excerpt.split("\n").map(line => "> " + line).join("\n") + "\n\n";
  }
  function answerQuote(content, draft = false) {
    const raw = String(content || "").replace(/\r\n?/g, "\n");
    if (!raw.startsWith("引用回答")) return null;
    const hit = raw.match(/^引用回答[：:]\n((?:> [^\n]*\n)+)\n([\s\S]*)$/u);
    if (!hit || (!draft && !hit[2].trim())) return null;
    const excerpt = hit[1].slice(0,-1).split("\n").map(line => line.slice(2)).join("\n").trim();
    if (!excerpt || Array.from(excerpt).length > 2000) return null;
    return {excerpt, question:hit[2]};
  }
  function quotePreview(excerpt) {
    // A one-row table repeats its full header when expanded or sent.
    // Keep the specific row in view while the quote is collapsed.
    const lines = excerpt.trim().split(/\r?\n/u);
    if (lines.length===3 && lines.every(line=>line.includes("|") && !line.includes("\\|"))) {
      const cells = lines.map(line=>line.trim().replace(/^\||\|$/gu,"").split("|").map(x=>x.trim()));
      const [head,divider,row] = cells;
      if (head.length>1 && divider.length===head.length && row.length===head.length && row[0] &&
          divider.every(cell=>/^:?-{3,}:?$/u.test(cell))) {
        return row.filter(Boolean).join(" · ");
      }
    }
    return excerpt.replace(/\s+/gu," ");
  }
  function questionText(content) {
    // Same bounded report header as report_followups.split_report_quote.
    // Old excerpts can contain other model names, export requests and modes.
    const raw = String(content || "").replace(/\r\n?/g, "\n").trim();
    const quote = answerQuote(raw);
    if (quote) return quote.question.normalize("NFKC").trim();
    const text = raw.normalize("NFKC");
    const header = text.match(/^引用第 [1-9]\d{0,5} 份圆桌报告:\n(?:>[^\n]*(?:\n|$))+\n?/u);
    return header ? text.slice(header[0].length).trim() || "请解释这一段。" : text;
  }
  // Django supplies the same preference patterns it uses at save and run
  // time. Never send a preview request to interpret a private draft.
  function scopeLimits(content, patterns = {}) {
    const question = questionText(content);
    const ownWords = patterns.quotePattern ? String(content || "").replace(new RegExp(patterns.quotePattern, "gm"), " ") : question;
    const noHistory = Boolean(patterns.noHistory && new RegExp(patterns.noHistory, "i").test(ownWords));
    const noSearch = noHistory || Boolean(patterns.noSearch && new RegExp(patterns.noSearch, "i").test(question));
    const memoryRequest = Boolean(patterns.noMemory && new RegExp(patterns.noMemory, "i").test(ownWords));
    return {noHistory, noSearch, noMemory: noSearch || memoryRequest, memoryRequest};
  }
  function instruction(content) {
    const text = questionText(content);
    if (!transform.test(text)) return text;
    const masked = maskExamples(text);
    if (masked !== text && !transform.test(masked)) return text;
    const outer = addressedBody(masked);
    const prefix = masked.slice(0, masked.length - outer.length);
    const translation = /^(?:请|请你|麻烦|帮我|请帮我)?(?:把|将)?(?:下文|以下(?:内容|文字)?|这段(?:话|文字)?|这句(?:话)?)?(?:翻译?|译)[成为](?:中|英|日|韩|法|德|西班牙|葡萄牙)(?:文|语)\s*:\s*[^。!?\n]+[。!?]?$/u;
    const english = /^(?:please\s+)?(?:translate|rewrite|rephrase|summari[sz]e)(?:\s+(?:this|the following)(?:\s+(?:sentence|text|line|passage))?)?(?:\s+(?:(?:in|into|to)\s+[a-z]{3,16}|politely|clearly|briefly|formally))?\s*:\s*[^。!?\n]+[。!?]?$/iu;
    // A second instruction outside the quote still applies. Strip only the
    // translation input so its file names and addressees cannot select tools.
    const colon = outer.indexOf(":");
    if (colon > 0 && colon <= 50) {
      const header = outer.slice(0, colon + 1) + "…";
      const extra = outer.slice(colon + 1).match(/[,;。!?\n]\s*((?:但(?:是)?(?:需要|要|请)?|再|并且?|还(?:要|请)|同时|然后|之后)(?:请|帮我|需要)?(?:核[对验查实]|查证|验[算证]|审查|检查|分析|评估|比较|对比|联网|搜索|指出|找出|给出|导出|生成|制作|创建)|(?:and(?: also)?|then)\s+(?:verify|explain|check|review|export|make|create)\b)/iu);
      if (extra && (colonTransform.test(header) || translation.test(header) || english.test(header)))
        return prefix + header + "," + outer.slice(colon + 2 + extra.index).trimStart();
    }
    const mixed = /然后|并且|之后|同时|再请|并(?:请|帮|导出|生成|输出|制作|核对|确认|检查|检验|解释|分析|验证)|\b(?:then|and also|and (?:verify|explain|check|review|export|make|create))\b/iu;
    if ((colonTransform.test(outer) || translation.test(outer) || english.test(outer)) && !mixed.test(outer)) {
      return prefix + outer.slice(0, outer.indexOf(":") + 1) + "…";
    }
    return masked;
  }
  function requestedMode(content, previousFiles = false) {
    const text = addressedBody(instruction(content))
      .replace(/^\s*\x60\x60\x60[\s\S]*?(?:^\s*\x60\x60\x60|$(?![\s\S]))/gm, "")
      .replace(/^\s*>.*$/gm, "");
    let mode = "text";
    if (/^\s*(?:老师|课程|作业)要求(?:做|制作|交)?\s*(?:一份)?\s*[0-9一二两三四五六七八九十]{1,3}\s*页\s*的?\s*(?:PPTX?|幻灯片|演示文稿)\s*[,，。]\s*(?:主题(?:是|为)[^，,。!?！？\n]{1,40}[,，。]\s*)?(?:请)?帮我(?:做|制作|生成)(?:一下|一份|出来)?[吧。!！]?\s*$/iu.test(text) ||
        /^\s*(?:请|帮我|麻烦){0,2}(?:把|将)?(?:这|那|我上传的|选中的)(?:份|个|张)?\s*(?:pdf|docx?|word|xlsx?|excel|pptx?|powerpoint|工作簿|电子表格|演示文稿|幻灯片)\s*(?:文件|文档|表格)?\s*(?:改好|修改好|修订好|改完|修改完)(?:后|之后)?(?:再)?(?:发给我|发我|给我下载)[吧。!！]?\s*$/iu.test(text)) return "files";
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
      if (!/不|无需|无须|别|翻译/u.test(clause) &&
          /(?:^|[^a-z0-9])(?:pdf|docx?|word|xlsx?|excel|pptx?|powerpoint|工作簿|电子表格|演示文稿|幻灯片)\s*转\s*(?:pdf|docx?|word|xlsx?|excel|pptx?|powerpoint|工作簿|电子表格|演示文稿|幻灯片)\s*(?:文件|文档|格式)?$/iu.test(clause)) {
        mode = "files"; continue;
      }
      // Short standalone requests. A format name in prose or a question
      // about a file must not be enough to switch the whole conversation.
      if (/^(?:请|再|给我|帮我){0,2}来一?[个份]\s*(?:csv|docx?|word|xlsx?|excel|pptx?|powerpoint|幻灯片|演示文稿|pdf|zip)\s*(?:文件|附件|文档)?[吧呀呗]?$/iu.test(clause)) {
        mode = "files"; continue;
      }
      // A negated format is not a deliverable. Preserve any other, explicitly
      // requested format (e.g. “导出 CSV，不生成 PDF”).
      if (/(?:不必|不用|不要|无需|无须|不需要|别|不)\s*(?:再|专门|额外)?\s*(?:生成|制作|导出|打包|输出|提供|创建|交付|做成?|弄成?|需要|想要|给我|发我)/u.test(clause)) continue;
      if (formatRequest.test(clause) || /打包.{0,6}(?:下载|发给我|给我)/.test(clause) ||
          (previousFiles && editArtifact.test(clause))) {
        mode = "files"; continue;
      }
      const request = maskSlideInputs(clause);
      for (const verb of request.matchAll(deliveryVerb)) {
        const object = request.slice(verb.index + verb[0].length, verb.index + verb[0].length + 65);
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
  const addressee = /^(?:(?:那么?|请问|我想问问?)[,\s]*)?(@?)\s*(通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)(?![a-z0-9_.@/-])([\s\S]*)$/iu;
  function mentionedProvider(goal) {
    const match = goal.match(addressee);
    if (!match) return "";
    const [, at, name, rest] = match;
    const question = rest.trim().replace(/^[,:.!?。]+|[,:.!?。]+$/gu, "").trim();
    const directQuestion = /^\s*[,:]/u.test(rest) && /^(?:为什么|为何|怎么回事|有道理吗|请(?:你|换|改|写|翻译|继续|解释|检查|总结)|why\b)/iu.test(question);
    if (/^(?:和|与|、|以及|and\b)?\s*@?(?:通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)(?![a-z0-9_.@/-])/iu.test(question) ||
        /@(?:通义千问|千问|深度求索|qwen|deepseek|kimi|ai gateway)|全[体队]|请(?:整个|所有)?团队|大家(?:都|来|一起|怎么看|讨论|回答)|(?:你们|各位|所有成员|其他成员)(?:一起|都|来|分别|怎么看|讨论|回答)|一起(?:讨论|回答|比较|分析)|交叉(?:审查|核验)|\b(?:everyone|whole team)\b/iu.test(rest)) return "";
    if (!at && !directQuestion && !/^(?:[呢吗]$|你(?:呢|好|觉得|怎么|认为|来|能|会|对|有|说|的(?:看法|意见))|您|请(?:问|帮|说|给|分析|比较|评价|回答)|怎么看|有(?:什么看法|补充吗)|能否|能不能|能帮我|可以帮|帮我|说说|谈谈|(?:what|how|please|can you|could you)\b)/iu.test(question)) return "";
    return ({"通义千问":"qwen", "千问":"qwen", "深度求索":"deepseek", "ai gateway":"gateway"})[name.toLowerCase()] || name.toLowerCase();
  }
  function addressedBody(text) {
    if (!text.includes("@")) return text;
    const address = text.match(addressee);
    return address?.[1] && mentionedProvider(text) ? address[3].replace(/^[\s，,：:]+/u, "") : text;
  }
  // Also used by direct_reference in delivery/report_followups.py. "换人"
  // needs an explicit answer verb: it may be about staffing in a new task.
  function switchMember(task) {
    if (task.length > 72) return false;
    const change = task.replace(/\s+/gu, "").replace(/^(?:请你?|麻烦你?|帮我|能不能|可以|你){0,2}/u, "")
      .replace(/[吧吗呢。!?]*$/u, "");
    if (/^(?:另外?|其他)一?[个家位]?(?:模型|成员|助手)怎么说$/u.test(change)) return true;
    const head = change.match(/^(?:换(?:成|用)?(?:另外?|其他|别的)?|(?:让|用)(?:另外?|其他|别的))一?[个家位]?(模型|成员|助手|人)/u);
    if (!head) return false;
    const rest = change.slice(head[0].length);
    if (!rest) return head[1] !== "人" && change.startsWith("换");
    return /^,?(?:来|帮我)?(?:再|重新)?(?:答|回答|说|讲|试试?)(?:一[下次遍]|刚才的问题|上[一面]个?问题)?$/u.test(rest);
  }
  // Asking for one's own saved name, major or native language does not
  // need a panel. Do not infer anything about whether memory is enabled.
  function askingAboutSelf(task) {
    if (task.length > 72) return false;
    // Match a compact profile question, not a request for advice on a
    // career choice or a request to call someone over.
    const plain = task.replace(/[。!?\s]+$/u, "");
    if (/^(?:请问|请说说|请告诉我|你还记得|还记得|你记得)?我(?:(?:上次|之前)?(?:和你|跟你)?(?:说过?|提过|告诉过?你))?的(?:名字|专业|母语)(?:(?:[、,]|和|与|及|以及|还有)(?:我的)?(?:名字|专业|母语)){1,2}(?:分别)?(?:是什么(?:来着)?|有哪些|是啥|吗|呢)?$/u.test(plain)) return true;
    if (!/更好|较好|好点|合适|适合|推荐|怎么选|该选|应该|建议|想选|打算|选择|值得|毕业后|要不要|就业|更有|比较|更容易/u.test(plain)) {
      const choose = plain.replace(/^(?:请问|你还记得|还记得|你记得)/u, "");
      if (/^(?:我的(?:名字|专业|母语)(?:是|叫)|我主修的是)[\u3400-\u9fffA-Za-z]{1,18},?还是[\u3400-\u9fffA-Za-z]{1,18}$/u.test(choose)) return true;
      if (/^我叫[\u3400-\u9fff]{1,5},?还是[\u3400-\u9fff]{1,5}$/u.test(choose) &&
          !/[去来帮做把给]|吃饭|出门|开会|上车|负责|送餐|一下|一声/u.test(choose)) return true;
    }
    const question = task.replace(/^(?:请问|请|麻烦|你|还|能不能|可以|记得|知道|告诉我|上次|之前){1,5}/u, "")
      .replace(/^我(?:刚才?|以前|之前|上次)?(?:跟你|和你)?(?:说过?|提过|告诉过?你)(?:的(?=专业|母语|名字))?/u, "");
    return /^(?:我叫(?:什么|啥)(?:名字?)?|(?:我主修|我(?:学|读)的是?)(?:什么|啥|哪[个门])(?:专业)?|(?:我的)?(?:名字|专业|母语)(?:是|叫)?(?:什么|啥|哪种语言)?)(?:来着)?[吗呢呀啊。!?\s]*$/u.test(question)
      && /我|你/u.test(task)
      || /^(?:(?:what(?:['’]s| is| was)|do you (?:still )?(?:know|remember)|did i (?:tell you|mention)) my (?:name|major|native language)(?: again)?|do you remember what my (?:name|major|native language) is)[.!?\s]*$/iu.test(task);
  }
  // A change of presentation has a clear referent only after a direct
  // answer. Match the entire request: extra constraints or checks stay
  // on the normal discussion path.
  function presentationEdit(task) {
    if (task.length > 80) return false;
    if (/^(?:纯?(?:文字|文本)|原文)(?:就好|就行)(?:,\s*(?:别|不要|不用|不必|无需)(?:再|专门)?(?:做成?|生成|制作|导出)?(?:文件|附件|文档))?[吧。!?\s]*$/u.test(task)) return true;
    const edit = task.replace(/^(?:原?数据(?:别改|不变)|(?:不[要用]|别画|去掉)图了?|(?:图表?|表格)就?不[用要]了|看得?头有点大|不用讲大道理),\s*/u,"")
      .replace(/^(?:请你?|麻烦你?|能不能|可以|帮我|再|这次|直接){1,3}/u, "")
      .replace(/(?:就行|就好|(?:给?我)?看看|试试)?[吧吗呢。!?\s]*$/u, "")
      .replace(/^(?:把|将)?(?:刚才|刚刚|上面|前面|上一条|上一版|这段|这个|这些|它们?)(?:的)?(?:回答|回复|内容|文字|安排|计划|数据|结果|表格)?,?\s*(?:我想|能)?/u, "");
    if (/^(?:可视化(?:一下)?|(?:理成|换成|改成|用|画成?)?(?:一?张)?(?:横向|纵向)?(?:柱状图|条形图|折线图|趋势图|饼图|饼状图|环形图|扇形图|表格)|只看(?:原文|文字|文本)|原文(?:给我)?|每(?:个|项)任务一行|就给数字,别加别的)$/u.test(edit)) return true;
    return /^(?:整理成|改成|换成|变成|做成|列成|转成|写成|排成|按时间排成|用|改用|给我|我想看|只要|只用|画成?)(?:一?[份张个])?(?:表格?|清单|列表|时间表|时间轴|图表?|柱状图|条形图|折线图|趋势图|纯?文字|纯?文本)(?:展示|显示|表示|呈现|列出|说|写)?(?:一下)?$/u.test(edit)
      || /^(?:用|改用)(?:柱状图|条形图|折线图|趋势图)(?:展示|对比|比较)(?:一下)?(?:这几|上述|上面几)(?:个?月|年|天|周|季度)的(?:人数|数量|次数|数据|销量)$/u.test(edit)
      || /^(?:还是|就用|(?:图表?|表格)(?:不要了|去掉),?就?用)纯?(?:文字|文本)(?:说|写|回答|说明)?$/u.test(edit)
      || /^(?:表格|文字|文本)(?:就行|就好)?,(?:不用|不要)图了?$/u.test(edit)
      || /^(?:(?:翻译?|译|改|换)[成为]|(?:那就|换|要|用)(?=.+版$))(?:中|英|日|韩|法|德|俄|西班牙|葡萄牙)[文语]版?$/u.test(edit)
      || /^(?:改短|写短|写得短|说短|说简单|说得简单|说得直白|通俗)(?:一?[点些])(?:,?我没听懂)?$/u.test(edit)
      || /^(?:(?:can|could) you |please )?(?:(?:put|turn|make|format) (?:this|that|it|the above) (?:(?:in|into|as) )?a (?:table|list|checklist|timeline|chart)|(?:in|translate (?:that|it|this) (?:to|into)) (?:english|chinese|french|spanish|japanese)|(?:plain )?text only)(?:,? please)?\.?$/iu.test(edit);
  }
  // Only a request to expand one item, with no new claims or comparison.
  const explainItem = /^(?:那(?:么)?,?\s*)?(?:请你?|帮我|能不能|麻烦你?|可以)?\s*(?:上面|刚才|前面|上一条)?的?(?:再|具体|详细)?(?:展开|说说|解释一下|讲讲)?第\s*[1-9一二三四五六七八九]\s*[个项条种点套款家](?:方案|选项|任务|方法|步骤|路线)?(?:,?\s*(?:能否|能不能|能|再)?(?:展开|具体|详细)?(?:要?怎么做|怎么用|怎么安排|是什么意思|解释一下|说说|讲讲|讲一下|展开一下|举个例子|展开讲讲|展开说说))?[呢吗吧。!?\s]*$/u;
  const explainTableRow = /^(?:那(?:么)?,?\s*)?(?:请问|请你?|帮我|能不能|麻烦你?|可以)?(?:再|详细|具体)?(?:解释一下|说说|看看|讲讲|展开)?(?:上面|刚才|前面|上一条)?的?(?:(?:这张|上张)?表格?[里中的]?)?第\s*(?:[1-9][0-9]?|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])\s*行,?\s*(?:具体|详细)?(?:展开|怎么做|怎么安排|什么意思|是什么意思|说说|讲讲|解释一下|开放到几点|几点关门|几点开门|几点开放|有插座吗|有电源吗|的?(?:开放时间|营业时间|骑行时间|时间|费用|价格|成本|金额|地点|时长|备注|条件|环境|插座|数量|人数|日期|第\s*(?:[1-9]|1[0-2]|[一二三四五六七八九]|十[一二]?)\s*列)(?:是多少|是什么|多少|写的是什么|写了什么|是什么内容)?)?[呢吗吧。!?\s]*$/u;
  // These are complete, closed requests, not keywords in a longer task.
  // A new constraint, comparison or request for evidence must not be lost.
  function shortRevision(task) {
    if (task.length > 80) return "";
    const body = task.replace(/\s+/gu,"")
      .replace(/^(?:这也?太长了|还是太(?:长|正式)了|(?:(?:上面|前面|刚才)那个)?我?没(?:听|看|弄)懂|看不懂|还没(?:说|讲)完|读起来有点生硬|跟刚才差不多|我改主意了|下次会用到),?/u, "")
      .replace(/^(?:请你?|麻烦你?|你能?|能不能|能|可以|帮我|直接|再){0,3}/u,"")
      .replace(/(?:行吗|可以吗)?[吧吗呢呀啊。!?]*$/u,"");
    const rewrite = body.replace(/^(?:把|将)?(?:这段|这句|它|上面这段)(?:话|文字)?/u,"");
    if (/^(?:那(?:么)?,?)?(?:解释(?:一下)?|讲讲|说说|看看)?(?:上面|刚才|前面|上一条)?的?(?:(?:这段)?代码[里中的]?)?第(?:[1-9][0-9]{0,2}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])行(?:的?代码)?,?(?:具体|详细)?(?:什么意思|是什么意思|的?作用(?:是什么)?|做了什么|在做什么|是干什么的|为什么这[么样]写|怎么理解|解释一下|讲讲|做什么用的)?$/u.test(body))
      return "接着上一条回答，说明你问的那一行。";
    if (/^(?:只给我?代码,?(?:不要解释|不用解释)?|给(?:我)?一?个能直接运行的完整版本|(?:空列表|空数组|输入为空)(?:会怎么样|怎么办|怎么处理)|把代码改成(?:python3?|java|javascript|typescript|sql|rust))$/iu.test(body))
      return "在上一版代码的基础上继续。";
    if (/^(?:这一步)?为什么(?:要?(?:通分|约分|移项)|两边都(?:加|减|乘|除)(?:以)?这个数|移项要变号|有两个根|只有一个根)$/u.test(body) ||
        /^(?:(?:告诉我)?(?:这一步)?怎么(?:通分|约分)(?:的)?|(?:判别式|公分母|最小公倍数)(?:是)?怎么(?:算|得|找)到?的|判别式(?:小于|大于|等于|[<>=])(?:零|0)(?:时|怎么办)?)$/u.test(body) ||
        /^(?:把|将)?(?:这|那)?(?:两|2|一)?个?(?:解|根|答案|结果)?代(?:回去|入(?:原式|原方程)?)(?:验算|算|看)(?:一下|下|看)?$/u.test(body))
      return "沿着上一题，讲清这一步。";
    if (/^(?:继续|接着)(?:写|讲|说),?(?:不用|不要|别)从头(?:来|写|讲|说)$/u.test(body) ||
        /^(?:写|来|给|换)(?:一|两|[二三四五六七八九十\d]{1,2})(?:版|种|个)(?:说法|写法|版本)?$/u.test(body))
      return "接着上一条回答补充说明。";
    if (/^(?:(?:换个)?语气,?|(?:开头|结尾)(?:写得?|改得?))?(?:能不能|可以|再)?(?:友好|强硬|柔和|轻松|亲切|客气|随意|温和|自然|委婉|简洁|口语化|活泼)(?:一?[些点])$/u.test(rewrite) ||
        /^(?:不[要用]那么(?:正式|官方|生硬|严肃|客气)|(?:压|缩|压缩|精简|缩短)(?:到|成|为)\d{1,4}字(?:以内|左右)?|(?:转换?|换|改)成(?:繁|简)体(?:中文|字)?|(?:要|写|给我|改成)(?:一?个)?适合(?:小学生|中学生|孩子|老人|新手)看的?版本)$/u.test(rewrite) ||
        /^(?:把|将)?(?:(?:删掉|删除|去掉)(?:第[一二三四五六七八九十\d]{1,2}|最后一)[句段行条]|(?:第[一二三四五六七八九十\d]{1,2}|最后一)[句段行条](?:删[了掉]|去掉|补上|加上))$/u.test(body) ||
        /^(?:漏了(?:最后一|第[一二三四五六七八九十\d])[句段行条],?一起加上|按第[一二三四五六七八九十\d]个格式来)$/u.test(body) ||
        /^(?:按(?:照)?(?:你)?(?:上面|前面|刚才)说的,?)?给我(?:一?个)?可以(?:直接)?(?:复制|发送|转发)的(?:版本|那一版|那版)$/u.test(body))
      return "继续调整上一版的文字。";
    if (!needsDiscussion.some(pattern=>pattern.test(body)) &&
        /^(?:把|将)?(?:“[^”]{1,16}”|…|[\p{Script=Han}]{1,8})(?:换成|改成|替换为)(?:“[^”]{1,16}”|…|[\p{Script=Han}]{1,8}),其[他余](?:别改|不变|不动)$/u.test(body))
      return "只修改指定的用词。";
    if (/^(?:(?:继续|接着)(?:说|写|讲)?(?:下去)?|(?:说|讲)一遍|(?:给|举|来)一?个(?:身边的|简单的|具体的)?例子|换[一二两三四五六七八九十\d]{1,2}个)$/u.test(body))
      return "接着上一条回答补充说明。";
    if (/^(?:(?:说得?|写得?|改得?|换个|来个)?(?:更|再)?(?:活泼|简单|口语化|自然|随意|简短|短|委婉|正式)(?:一?[点些])?(?:的(?:说法|版本)?)?|说人话|像(?:发微信|聊天)那样(?:写|说)?(?:就行|就好)?|(?:合起来|合并)(?:写|改)?成一段|(?:不用|不要|别)分(?:点|段)|(?:不要|不用)解释,?直接给我(?:改好|改写后)的(?:那句话|文字|原文))$/u.test(body))
      return "继续调整上一版的语气或长度。";
    const edit = body.replace(/^(?:那就|那?(?:如果|要是)我?|我想|把|将|只){0,2}/u,"")
      .replace(/^(?:其[他余]|别的)(?:安排)?不变,/u,"")
      .replace(/,?(?:其[他余]|别的|剩下的)(?:安排)?(?:不变|照旧|都不动|别动)$/u,"")
      .replace(/,(?:几点(?:能)?结束|给(?:我)?个新版)$/u,"");
    const moveStart = /^(?:从|改[到成为]|换成|调到)?(?:上午|早上|中午|下午|晚上)?[一二两三四五六七八九十\d]{1,3}(?::[0-5]\d|点(?:半|\d{1,2}分?)?)才?开始$/u;
    const changeBreak = /^(?:(?:每次|每段之?间的?|中间)?休息(?:时间)?(?:改[成为]|换成|调[到成]|缩短到|延长到|只要)[一二两三四五六七八九十\d]{1,3}分钟|(?:去掉|取消|(?:中间)?我?不(?:用|要|打算))休息|休息(?:去掉|取消))$/u;
    const reorder = /^第[一二两三四五六七八九十\d]{1,2}个任务[和与]第[一二两三四五六七八九十\d]{1,2}个任务(?:交换|互换|对调)(?:一下|顺序)?$/u;
    const resize = /^(?:阅读|练琴|读书|作业|听力|背单词|复习语法|口语|做题)(?:时间)?(?:改[成为]|缩短到|延长到)[一二两三四五六七八九十半个小时分钟\d.]{2,10}$/u;
    const replaceBreak = /^(?:不用|不要)每次休息[一二两三四五六七八九十\d]{1,3}分钟,(?:改成|改为)?[一二两三四五六七八九十\d]{1,3}分钟(?:就好|就行)$/u;
    const shift = /^(?:(?:开始)?时间(?:往[前后]挪|提前|推迟|推后)[一二两三四五六七八九十半个\d.]{1,5}(?:小时|分钟)|(?:开始)?时间从(?:上午|下午)?[一二两三四五六七八九十\d]{1,3}点半?改[到成为](?:上午|下午)?[一二两三四五六七八九十\d]{1,3}点半?)$/u;
    const order = /^(?:第[一二两三四五六七八九十\d]{1,2}[个项段](?:任务)?(?:换到(?:最[前后]面|最后)|(?:能不能)?缩短一?点)|不要改顺序,保持原来的任务)$/u;
    const study = /^(?:阅读|练琴|读书|作业|写作|听力|背单词|单词|语法|复习语法|口语|背口语|做题)(?:我?只(?:复习|练|背)|增加|减少|多[加用]?|少[用花]?)?[一二两三四五六七八九十半个\d.]{1,5}(?:小时|分钟)$/u;
    if (moveStart.test(edit) || changeBreak.test(edit) || replaceBreak.test(edit) || resize.test(edit) ||
        reorder.test(edit) || shift.test(edit) || order.test(edit) || study.test(edit) ||
        /^先(?:复习|练习|背|做)(?:听力|单词|语法|口语|阅读|题|作业)$/u.test(edit))
      return "按上一版日程调整时间。";
    if (/^那?(?:总共|一共|加起来)(?:要|有|是)?(?:多久|多少(?:时间|分钟|小时))$/u.test(body))
      return "汇总前一轮给出的时长。";
    if (/^(?:刚才|刚刚|上面|前面)?[这那]几项(?:各|分别)占多少(?:,按(?:比例|占比)列一下)?$/u.test(body))
      return "根据上一轮的数值列出占比。";
    if (/^(?:把|将)?第[一二三四五六七八九\d][个项条点](?:选项|方案|方法)?单独(?:拎|拿|列)出来(?:说说|讲讲|说一下|讲一下|解释一下)$/u.test(body))
      return "只解释上一条回答里的一个选项。";
    return "";
  }
  // Conversions need only the supplied quantities. A price, comparison,
  // medical unit, extra sentence or request for sources falls through.
  const quantity = String.raw`(?:(?:[0-9]{1,9}(?:\.[0-9]{1,6})?|[一二两三四五六七八九十百半]{1,4})(?:个?半)?(?:小时|分钟|秒钟?|公里|千米|米|厘米|毫米|千克|公斤|克))`;
  const conversion = new RegExp('^' + quantity + '(?:(?:加上?|减去?|[+−-])' + quantity + ')?(?:等于|是|有|合|换算成)?(?:多久|(?:多少|几)(?:个?小时|分钟|秒钟?|公里|千米|米|厘米|毫米|千克|公斤|克|时间))[?!.。]*$',"u");
  const clockQuestion = /^(?:如果)?(?:从)?(?:上午|下午|早上|晚上|中午)?[一二两三四五六七八九十\d]{1,3}(?::[0-5]\d|点(?:半|\d{1,2}分?)?)(?:开始)?,?(?:[一二两三四五六七八九十半\d]{1,4}(?:个?半?)?(?:小时|分钟)){1,2}(?:之|以)?后是?几点[?!.。]*$/u;
  const revision = [
    /^(?:用|举|给)(?:一?[个种]|两[个种])[^,。!?]{0,10}(?:例子|比喻)(?:再)?(?:解释|说明|讲讲)(?:一下|一遍)?[吧。!?\s]*$/u,
    /^(?:把|将)?(?:刚才|上一版|前面|上面)的?(?:回答|内容|文字|说明|回复)?(?:整理|缩|改|压缩)[成为到]\s*[一二两三四五六七八九十\d]{1,3}\s*[行句段条点][吧。!?\s]*$/u,
    /^(?:上一版|上面|刚才)(?:(?:的)?(?:口吻|语气|表达).{0,8},?\s*(?:能|改得)?(?:更|再)?(?:自然|委婉|温柔|正式|口语化)[点些一吗吧]*|中?的?第[一二两三四五六七八九十\d]{1,3}[点段条句](?:单独|再)?(?:说说|解释|讲讲|展开))[。!?\s]*$/u,
    /^(?:继续|接着)(?:上面|刚才|之前)(?:没说完|没讲完|未完)的?(?:部分)?[吧。!?\s]*$/u,
    /^(?:(?:精简|压缩|缩短)(?:一点|一些|一下),?\s*(?:保留|留下)(?:原意|数字|关键数据|重点)|用(?:简体|繁体)?(?:中文|英文|英语|汉语)(?:再)?(?:说|讲|写)(?:一遍|一次))[吧。!?\s]*$/u,
    /^(?:please\s+)?(?:make it (?:shorter|simpler|clearer|more formal)|give (?:me )?(?:one more|another|an) example)(?:,?\s*please)?[.!?\s]*$/iu,
    /^(?:(?:沿用|按|根据).{0,7}(?:时间表|日程|安排),?\s*)?(?:把|将)?(?:开始时间|休息(?:时间)?)(?:改成|改为|改到|推迟到|提前到|缩短到|延长到)\s*(?:[0-2]?\d:[0-5]\d|[一二两三四五六七八九十\d]{1,3}\s*(?:点半?|分钟))(?:,?\s*其[余他]不变)?[。!?\s]*$/u,
  ];
  // Small programming examples in the chat. Explicit deliverables, reviews,
  // infrastructure and troubleshooting do not enter this shortcut.
  function codeExample(text) {
    if (text.length > 90 || /附件|脚本|文档|文件|下载|导出|表格|源码包|网页|服务器|安全|漏洞|密钥|口令|密码|生产|上线|部署|性能|架构|并发|权限|删除|报错|排错|故障|为何|为什么|(?:是否|能否|可靠|可用|有错)吗|https?:|[;。!?]/iu.test(text))
      return false;
    return /^(?:(?:用|使用)?(?:python3?|javascript|java|typescript|js|ts|rust|c\+\+)(?:写|实现|举例说明|演示|计算|汇总|统计)|(?:写|给我?)?(?:一?[个段])?(?:python3?|javascript|java|typescript|js|ts|rust|c\+\+)(?:函数|代码|示例)|写(?:一?个)?函数|(?:用|使用)?sql(?:查一下|查询|统计|计算))[^,;。!?]{0,50}(?:,[^,;。!?]{2,30})?$/iu.test(text);
  }

  function quickIntent(goal, followup) {
    const short = goal.replace(/^(?:(?:请问|请你?|麻烦你?|能否|能不能|能|可以|帮忙|帮我|给我|再|简单地?|一下|想请你)\s*){1,5}/u, "");
    const exercise = short.replace(/\s+/gu, "").replace(/[。!?]+$/u, "");
    if (codeExample(exercise)) return "先由一个模型给出代码示例。";
    // A self-contained exercise or standard derivation. Do not shorten a
    // larger task just because one of its premises contains an equation.
    if (/^(?:x=-?\d+|-?\d+=x|\d+\/\d+[-−]\d+\/\d+)$/iu.test(exercise)) return "";
    if (/^(?:用配方法)?(?:推导|讲解|解释)(?:一下)?(?:一元二次方程的?)?求根公式(?:,?(?:并)?举例验算(?:两个根)?)?$/u.test(exercise) ||
        /^(?:(?:解|求解)(?:一下)?(?:这道)?(?:一元[一二]次)?(?:方程)?:?)?(?=[^,]*x)[0-9x^+*×−-]{1,36}=[0-9x^+*×−-]{1,36}(?:,?(?:并)?(?:写出步骤|给出步骤|说明步骤|写出解题过程|验算|求x|只给提示))?$/iu.test(exercise) ||
        /^(?:求|计算)(?:函数)?(?:f\(x\)=)?[0-9x^+*×−()-]{1,48}的?(?:一阶|二阶)?导数$/iu.test(exercise) ||
        /^(?:(?:计算|算算|算)(?:一下)?:?)?-?\d{1,6}\/\d{1,6}[+*×÷−-]\d{1,6}\/\d{1,6}(?:=|等于多少|是多少|,?用分数表示)?$/u.test(exercise))
      return "这道题可以由一个模型直接解答。";
    if (followup && switchMember(goal)) return "换一位已选成员回答上一题。";
    if (followup && revision.some(pattern => pattern.test(short))) return "接着上一版修改，不需要重新讨论。";
    if (followup && (
      /^(?:把|将)?第\s*[一二三四五六七八九十\d]{1,3}\s*[条段点个项].{0,6}(?:展开|细说|讲细|多说|解释|详细说).{0,8}$/u.test(short) ||
      /^(?:举|换|给|来).{0,10}(?:例子|例句|比喻|反例)[吧。!?\s]*$|^(?:继续|接着)(?:说|讲|写)(?:下去)?[吧。!?\s]*$/u.test(short)
    )) return "接着上一条回答补充说明。";
    if (followup && (
      /^只(?:保留|留|要)(?:第|前|后|最后)[一二三四五六七八九十\d]{1,3}[条段点个项句][吧。!?\s]*$/u.test(short) ||
      /^(?:把|将)?(?:上一版|刚才的?|上面那条|前面那段|还是太长了).{0,16}(?:缩[成到]|压[成到]|换个|改成|改得|换成).{0,18}(?:字|句|行|语气|口吻|风格).{0,4}$/u.test(short) ||
      /^(?:用|换成?|说得|讲得)(?:更|再)?(?:直白|口语|简单|亲切|自然|正式|通俗|好懂).{0,12}$/u.test(short)
    )) return "继续调整上一版的语气或长度。";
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
    const language = /^(?:(?:这[句个段])?(?:英文|英语|中文)(?:单词|句子)?(?:怎么读|怎么发音|如何发音)[?:]\s*[a-zA-Z\p{Script=Han} .'-]{1,55}|[a-zA-Z'-]{1,32}\s*(?:这个)?(?:单词|词)(?:怎么读|怎么发音|如何发音)|[‘“'"]?[\p{Script=Han}a-zA-Z ]{1,28}[’”'"]?\s*怎么(?:翻|翻译|译)成(?:中|英|法|德|西班牙|日|韩)(?:语|文)|(?:错别字|语病)(?:帮我)?(?:找|挑|标)(?:一下|出来):[^。!?,;]{1,68})[。.!?\s]*$/u;
    if (language.test(short) || /^…怎么(?:翻译?|译)成(?:中|英|日|韩|法|德)(?:语|文)[。!?]*$/u.test(short))
      return "这是简短的语言问题，先由一个模型回答。";
    if (/^(?:帮我)?发一?[个条份]?(?:群通知|通知|群消息|提醒)[,:][^,:;!?。]{1,48}[。!]?$/u.test(short))
      return "先拟好文字，由你决定如何发送。";
    if (/^(?:给[一二两三四五\d]句(?:给|送给)[\p{Script=Han}]{1,6}的(?:生日|新年|节日)?(?:祝福|贺词)|(?:我想要|我需要|需要|给|要|说|讲)(?:一?[封句个条份段])(?:简短的?|短一点的?)?(?:请假邮件|请假条|邀请函|祝福语?|生日祝福|问候语?|(?:睡前)?小?故事|笑话)(?:,别太(?:长|肉麻|正式))?)[呗吧呀。!?]*$/u.test(short))
      return "先拟一版，再按需要调整。";
    if (/^(?:(?:把|将)?这[句段](?:话|通知|文字|消息)?.{0,8}(?:写得|说得|压成|缩成)|(?:概括|总结)(?:一下)?这[句段]|一[条句段封].{0,20}(?:短信|消息|通知|邮件|文案))/u.test(short))
      return "先按你的要求整理文字。";
    const writing = /^(?:(?:给|为|替|帮).{1,20}?)?(?:写|拟|起草|讲|来)(?:一?[个条句段首封则篇]|几[条句个段]|点|个)?(?:简短的?)?.{0,20}(?:祝福|问候|邀请|回复|感谢|诗|笑话|故事|短句|短信|通知|贺词|文案|邮件|标语|宣传语|开场白|结束语|道歉|感谢信)|^写一?[条句段首]|^(?:送|给|发给).{1,16}的(?:一[句话段条]话?)?(?:祝福|问候|贺词|感谢)/u;
    const naming = /^(?:.{0,28}?(?:起|取|想|拟|推荐|来|列)(?:一|几|[两二三四五六七八九十\d]{1,2})?个?|(?:几|[两二三四五六七八九十\d]{1,2})个).{0,24}(?:名字|名称|标题|昵称|店名|网名|书名|口号)/u;
    const briefNote = /^用(?:不超过|最多|至多)?[一二两三四五六七八九十百\d]{1,4}个?(?:汉?字|句(?:话)?)(?:以内|左右)?(?:向|给|替|对).{1,18}(?:道歉|祝贺|问好|邀请|致谢|感谢|回复|问候)/u;
    const englishWriting = /^(?:please\s+)?(?:give me|suggest|write|compose|draft|tell me|come up with)\b.{0,48}\b(?:names?|slogans?|headlines?|titles?|poems?|stories|story|jokes?|messages?|emails?|greetings?|wishes|captions?)\b/iu;
    const request = short.replace(/^(?:今天|今儿|现在)?我?(?:想听|想看|想请你)?(?:讲|说)?(?=一?[个则](?:简短的?)?(?:睡前)?小?(?:笑话|故事))/u,"讲");
    if (writing.test(request) || /^(?:写|拟)(?:一?[条句个])[^,。!?:;]{1,18}的提醒[吧。!?]*$/u.test(short) ||
        naming.test(short.replace(/\s+/gu, "")) || briefNote.test(short) || englishWriting.test(short))
      return "先给你一版可用的文字，之后可以继续修改。";
    const explanation = /^(?:(?:给|向).{1,16}?)?(?:用?[一两二三123][段句](?:话)?|(?:用|举)[一两二三123]?个例子|用(?:大白话|白话|通俗的?语言|简单的?话)|通俗地?|简短地?)?(?:什么是|介绍(?:一下)?|解释|说明|科普|讲讲|讲一下|讲清楚?|说说)|(?:是什么意思|是什么|是干[嘛吗]的|是做什么的|怎么读)[?。!呀啊呢\s]*$|^(?:explain|what (?:is|are)|define)\b|^what does .{1,48} mean\b/iu;
    const why = /^[\p{Script=Han}a-z\d\s]{1,16}为什么(?:会|能|要|是|有|可以)[^,，;；]{1,42}[?。!呢呀啊\s]*$/iu;
    if (explanation.test(short) || why.test(short)) return "先由一个模型解释这个问题。";
    const greeting = /^(?:你[好早]|您好|在吗|嗨|哈[喽啰]|早[上安]|(?:晚上|中午|下午)好|晚安|hi\b|hello\b|hey\b|谢谢|多谢|谢啦)[呀啊哦吗呢好!?.。~\s]*(?:,?\s*(?:(?:今天|最近|现在)(?:怎么样|好吗|过得如何|过得怎么样)|你?在吗|能聊两句吗|你(?:讲|说)得很(?:清楚|好))[呀啊呢!?.。~\s]*)?$/iu;
    const meal = /^(?:(?:今天|明天)(?:早上|中午|晚上)?|今[早晚]上?|早[上饭餐]|午[饭餐]|中午|晚[上饭餐])?(?:想|可以|要|该)?吃(?:点|个)?(?:什么|啥)[好呢呀啊吗?!.。\s]*$/iu;
    const casual = /^(?:(?:(?:我)?(?:最近|现在|今天)?(?:有点|有些|好)?(?:没精神|累(?:了|坏了|死了)?|无聊|不开心|心情不好|烦心?|心烦),?\s*)?陪我(?:随便)?聊(?:一?会儿?|聊天?|天)|聊聊天|我(?:今天|现在|最近)?(?:有点|有些|感觉)?(?:累了?|心情不太好|心情不好|不开心|很开心|好无聊))[呀啊呢吧吗!?。.\s]*$/u;
    const arithmetic = /^(?:(?:算算|算|计算|求)(?:一下|下)?[:]?)?[+−(-]*\d+(?:\.\d+)?\)*(?:(?:[+*/×÷−-]|加上?|减去?|乘以?|除以?)[+−(-]*\d+(?:\.\d+)?\)*){1,12}(?:=|等于|是)?(?:多少|几)?[?!.。]*$/u;
    const calculation = short.replace(/\s+/gu, "").replace(/^这道算术题:?/u,"").replace(/^(?:把|将)(.+?)(?:的)?(?:结果)?告诉我[?。!]*$/u, "$1");
    const unitQuestion = /^(?:小时|分钟|秒|千米|公里|米|厘米|毫米|公斤|千克|克)(?:和|与|跟|转)(?:小时|分钟|秒|千米|公里|米|厘米|毫米|公斤|千克|克)(?:之间)?(?:怎么|如何)(?:互相?)?换算[呢吗。!?]*$/u;
    if (conversion.test(calculation) || clockQuestion.test(calculation) || unitQuestion.test(calculation))
      return "按给出的时间或单位直接换算。";
    if (/^(?:你(?:能|会|可以)(?:帮我)?做(?:什么|啥)|我(?:能|可以)?(?:怎么|如何)(?:用|使用)你|(?:你好|嗨),?在不在)[呢呀啊。!?\s]*$/u.test(short))
      return "先介绍一下可以帮你做的事。";
    if (/^(?:这句(?:话)?(?:怎么|如何)说更(?:礼貌|委婉|得体|自然):.{1,100}|[^，,。!?]{1,24},(?:帮我|请)?写一条提醒.{1,30}的(?:消息|通知|短信))$/u.test(short))
      return "先按你的要求整理文字。";
    if (greeting.test(short) || meal.test(short) || casual.test(short) || arithmetic.test(calculation)) {
      return "日常小问题，建议先由一个模型回答。";
    }
    return "";
  }
  // Evaluate review signals before brevity, greeting and writing cues.
  // For example, “用一句话解释我该不该辞职” is still a decision.
  // A second instruction can require evidence even when the first one
  // is a quick rewrite. Match actual verification requests, not "别太官方".
  const sourceCheck = new RegExp([
    String.raw`查(?:一?下|看|找|阅|证)?[^,。!?;]{0,10}(?:出处|来源|官方|原始|原文|真假|真伪|真实性)`,
    String.raw`(?:附上?|注明|列出|给出|标明|提供|追溯)(?:可靠的?|真实的?|原始的?)?(?:出处|来源)`,
    String.raw`(?:消息|传闻|说法|结论|新闻|数据|报道|通知|政策)(?:到底|究竟)?(?:是真的|属实|可靠|可信)`,
    String.raw`是真是假|(?:这|那)(?:到底)?是真的吗|\b(?:fact[- ]?check|check (?:the )?(?:source|claim|facts?)|cite (?:your )?sources?)\b`,
  ].join("|"), "iu");
  const needsDiscussion = [
    sourceCheck,
    /比较|对比|选[择哪谁]|怎么选|哪[个家种份]更|取舍|优劣|利弊|优缺点|权衡|评估|评价|决策|审查|审阅|讨论|一起|各自|分别|你们|全体|分析|判断|风险|@/u,
    /(?:应该|适不适合|(?:更|最|是否)适合|适合(?:我|自己|我们|哪|谁)|建议我|值得(?:买|去|做|选|接)|值不值|要不要|该不该|是否|能否(?!帮|讲|解释|写|翻译|介绍|改写|给|用)|是不是该|怎样选|该选|更划算)|还是.{0,30}(?:好|合适|适合|便宜|划算|理由)|可行[性吗]/u,
    /核实|核对|核验|核查|检查|查证|检验|验证|因果|推断|推理|证据|依据|能(?:不能)?(?:说明什么|证明|推出)|代表(?:性|全国|总体|所有)|抽样|样本偏差|可信[吗度]|可靠[吗性]/u,
    /搜[索一下]|联网|最新|实时|近期|最近(?:一|这|几|[0-9]|的|有)|现行|当前(?:政策|行情|价格|利率)|今日|这周|本周|最近.{0,8}(?:变化|政策|情况)|报价|价格|费用|预算|调查|合同/u,
    /投资|药|诊断|治疗|病情|就医|过敏|失眠|急诊|医院|保险|贷款|房贷|借款|法律|违约|税务|财务|现金流|公司.{0,10}(?:撑|资金|收入|破产|亏损)|辞职|离职|跳槽|裁员|辞退|录用|签约|仲裁|安全性/u,
    /材料|附件|报告|引用|纠正|更正(?!式)|我说错|条件变|目标变|先.{0,5}(?:算算|计算|查一下)|\boffers?\b/iu,
    /\b(?:compar(?:e|ing|ison)|search|verify|review|debate|latest|recent|today|current|risks?|whether|should|report|evidence|recommend(?:ation)?s?|medical|legal|investment|financial|loans?|borrow|mortgage|contract|safe|safety|diagnos\w*)\b/iu,
  ];
  const lookForBlindSpots = [
    /盲[区点]|(?:共同|隐藏|隐含|遗漏|忽略|忽视|漏掉|未经验证|理所当然|相反|共同接受|都接受).{0,5}(?:假设|前提)|默认了?哪些前提|(?:都|共同)默认了?/u,
    /(?:大家|所有人|我们|你们|所有成员).{0,16}(?:都|一起|同时)(?:(?:想|看|理解|判断)?错|漏掉|看漏|忽略)|都(?:没|没有|未)(?:考虑|想到|注意到|纳入).{0,5}(?:变量|条件|问题|因素|前提)/u,
    /深度(?:审查|核验|分析)|逻辑漏洞|证据.{0,8}推翻|反事实|\b(?:blind spots?|shared assumptions?|assumptions?.{0,35}(?:in common|taking for granted))\b/iu,
  ];

  // Small self-contained plans do not need evidence collection. Keep price,
  // location, professional advice and any request to compare sources on the
  // full path, even if the sentence starts with an everyday activity.
  const outsideFacts = /查一?下|开放|开[门放]|闭馆|营业|附近|哪家|在哪|怎么去|空位|预约|票房|上映|地址|天气预报|政策|规定|新规|要求|官方|出处|来源|学分|认定|大纲|签证|学校.{0,5}通知|权威|真实|数据|研究|调查|查阅|排行|健康|疾病|睡眠|面试|工作|签[字约署]|借钱|负债|买|卖|通勤(?!时)|报名|录取|选课|申请|考研|考证|升学|留学|选专业|协议|打工|创业|开一?[家店]|安全|多[方人家]|团队|全队|圆桌|模型/u;
  // One bounded request and a complete list. Don't promote a question
  // about a decision, partial data or unrelated quantities to arithmetic.
  const partsAsk = /^(?:请|帮我|请帮我)?(?:算算|算一下|计算|看看|看下|看一下|算|画一?[个张]?|做一?[个张]?|给我一?[个张]?)?(?:本月|这个月|我的|这几项|这些|各项|各类)?(?:生活开支|开支|花销|支出|用时|时间|任务|人数)?的?(?:占比|所占比例|各占多少|各占百分之多少|构成|饼图|饼状图|扇形图|环形图|圆环图)$/u;
  function partsReason(task) {
    if (!/占比|所占比例|各占|构成|饼图|饼状图|扇形图|环形图|圆环图/u.test(task) ||
        /小计|合计|总|一共|平均|便宜|最高|最低|另有|其中|估|大约|约|至少|至多|接近|不足|多选|交叉|同时|并行|重叠|重复|方案|套餐|单价|售价|折扣|月费|得分|成绩|分数|利率|增长|增幅|相差|单位|待定|示例|未确认|可能|之前|旧值|其余/u.test(task)) return "";
    const list = task.split(/[,;、。!?\n]/u).map(s=>s.trim()).filter(Boolean);
    if (list.length<3 || list.length>7) return "";
    if (partsAsk.test(list[0])) list.shift();
    else if (partsAsk.test(list.at(-1))) list.pop();
    else return "";
    const rows = [];
    let unit;
    for (const field of list) {
      const match = field.match(/^([\u3400-\u9fffA-Za-z]{1,16})\s*[:=]?\s*((?:0|[1-9]\d{0,11})(?:\.\d{1,5})?)\s*(元|人|份|个|件|次|本|小时|分钟|页|张|克|千克)$/u);
      if (!match || unit && match[3]!==unit || /率$|^周[一二三四五六日天]$/u.test(match[1]) ||
          rows.some(r=>r.label.toLowerCase()===match[1].toLowerCase())) return "";
      unit=match[3];
      rows.push({label:match[1],value:match[2]});
    }
    if (rows.filter(r=>Number(r.value)>0).length<2) return "";
    const parts = window.RoundtableCharts?.breakdown?.(rows,unit);
    if (!parts) return "按所列项目合计计算占比。";
    const total = parts.total.replace(/\d+/u, digits=>digits.replace(/\B(?=(?:\d{3})+(?!\d))/g,","));
    return "按所列 " + rows.length + " 项合计 " + total + " " + unit + " 计算占比。";
  }
  function everydayIntent(task, followup) {
    if (outsideFacts.test(task)) return "";
    if (!needsDiscussion.some(pattern => pattern.test(task))) {
      const parts = partsReason(task);
      if (parts) return parts;
      const study = /学习|读书|做题|作业|复习|背书|背单词|口语|听力|语法|阅读|写作|练习|练琴|练字|家务/u.test(task);
      const schedule = /(?:学习|读书|复习|阅读|练习)(?:时间|日程|计划)|时间表|日程|怎么(?:安排|排)|排[个一下出成好]|分[配给成]|安排.{0,12}时间/u;
      const durations = (task.match(/小时|分钟/gu) || []).length;
      if (!/还是|怎么选|优先级|建议我/u.test(task) &&
          ((study && (schedule.test(task) || durations >= 2)) || (schedule.test(task) && durations >= 2)))
        return "按已有任务和时长排出日程，先用一个模型。";
      if (followup && /^(?:按.{0,8}(?:日程|安排|时间表),?|其他不变,?)?\s*(?:把|将)?(?:相邻|每|两|各)?[两2]?段之?间的?(?:休息)?(?:改[为成]|换成|设为)?(?:休息)?\s*[一二三四五六七八九十\d]{1,3}\s*分钟(?:,?(?:其[他余]|别的)安排?不变)?[。!?\s]*$|^(?:其[他余]不变,\s*)?(?:改成|改为|改到)(?:上午|早上|中午|下午|晚上)?[一二两三四五六七八九十\d:点半分]{1,7}开始[。!?\s]*$/u.test(task))
        return "沿用日程，只调整这次改动的时间。";
    }
    const activity = /看书|读书|自习|图书馆|咖啡[店馆]|看(?:[部场]|一[部场])?.{0,6}电影|公园|散步|走走|做饭|吃[面饭饺粉火]|周末活动|小说/u;
    if (!activity.test(task) || !/还是|怎么选|选哪|推荐/u.test(task)) return "";
    if (task.includes("还是") && !task.split("还是").every(option => activity.test(option))) return "";
    const remaining = task.replace(/预算\s*(?:只有|不超过|最多|在)?\s*(?:\d{1,2}|100)\s*元(?:以内)?/gu,"")
      .replace(/(?:你)?建议我|怎么选|选哪[个种]|哪个更|还是|适合(?=在家|去)|(?:这|本)(?=周末)/gu,"");
    if (needsDiscussion.some(pattern => pattern.test(remaining))) return "";
    return "日常偏好问题，先给一个符合条件的建议。";
  }

  // The previous responder is eligible only for edits and continuations.
  // Never infer a member from a provider name or from the order of a group.
  function continuingMember(text, members, previous, scheduleLookup = false) {
    if (previous?.status !== "completed" || previous.decision?.response_kind !== "direct_member") return null;
    const roster = previous.decision.selected_members;
    if (roster?.length !== 1 || !roster[0]?.id) return null;
    const task = instruction(text);
    if (switchMember(task) || (!scheduleLookup && !askingAboutSelf(task) && !presentationEdit(task) && !explainItem.test(task) && !explainTableRow.test(task) && !shortRevision(task) && !revision.some(pattern => pattern.test(task)) &&
        !/^(?:(?:请你?|帮我|能不能|麻烦|再|把|将|只|按|沿用|用|给我)\s*){0,4}(?:上[一面次文]|刚[刚才]|前面|这[个句段条]|第[一二三四五六七八九十\d]|继续|接着|[长短]|具体|展开|简[短洁]|压缩|换[个成种一]|举|改[成为到得]|保留|写得|说得|[更再]|还是太|每段|相邻|其[他余]不变)|^(?:continue|shorter|make it|rewrite it|expand on)\b/iu.test(task))) return null;
    return members.find(person => person.ready !== false && person.id === roster[0].id &&
      person.provider === roster[0].provider && person.model === roster[0].model) || null;
  }

  // Consider only the visible previous round in this chat. No probing,
  // background retries, cross-chat profiling or inferred brand rankings.
  function alternateMember(text, members, previous, priorProvider = "") {
    const decision = previous?.decision;
    const old = decision?.selected_members?.[0];
    if (!old?.id || !old.model || !old.provider || decision.selected_members.length !== 1 ||
        decision.direct_provider !== old.provider || (decision.direct_member_id && decision.direct_member_id !== old.id)) return null;
    const interrupted = previous.status === "failed" && decision.direct_interrupted === true;
    const requested = previous.status === "completed" && decision.response_kind === "direct_member" &&
      switchMember(instruction(text));
    if (!interrupted && !requested) return null;
    const options = members.filter(person => person.ready && person.id !== old.id &&
      (person.provider !== old.provider || person.model !== old.model));
    // A second explicit switch can try a third selected provider before
    // returning to the original one. A failed connection never cycles.
    const member = (requested && priorProvider && options.find(person =>
      person.provider !== old.provider && person.provider !== priorProvider)) ||
      options.find(person => person.provider !== old.provider) || (requested && options[0]);
    return member ? {member, interrupted} : null;
  }

  function discussionReason(task, materials) {
    if (materials) return "各自判断，再对照材料核对原文。";
    if (/更正(?!式)|纠正|条件变|目标变|我说错|改主意|重新评估/u.test(task))
      return "按你更正的新信息重新核对。";
    if (/最新|实时|现行|最近|本周|这周|今日|政策变化|\b(?:latest|recent|current|today)\b/iu.test(task))
      return "核对信息的日期和适用范围。";
    if (sourceCheck.test(task) || /证据|判断依据|核实|核对|核验|核查|查证|检验|因果|推断|样本|是否成立|\b(?:verify|evidence)\b/iu.test(task))
      return "交叉核对事实和推论的依据。";
    if (/比较|对比|选[择哪谁]|取舍|权衡|哪个|优劣|利弊|怎么选|该不该|要不要|还是|辞职|跳槽|\b(?:compare|should|whether)\b/iu.test(task))
      return "分别比较方案，再核对关键条件。";
    if (/风险|合同|投资|治疗|用药|药物|仲裁|贷款|违约|\b(?:medical|legal|financial|risks?)\b/iu.test(task))
      return "评估风险，核对条件和缺少的证据。";
    return "先独立判断，再交叉核对依据。";
  }

  function discussionChoice(text, preference = "auto", {materials = false, followup = false, directFollowup = false, scheduleLookup = false} = {}) {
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
    if (!materials && goal.length <= 2400 && task.length <= 160) {
      if (answerQuote(text) && /^(?:请你?|帮我|能不能|可以|再|详细|具体){0,3}(?:(?:解释|讲讲|说说|展开|说明)(?:一下|讲讲)?(?:引用的?)?(?:这[句段条个](?:话|内容|回答|意思)?)?|这[句段条个](?:话|内容|回答)?(?:怎么理解|什么意思|是什么意思|为什么|怎么算的|怎么算出来的)|为什么|怎么理解|什么意思|举(?:一?个)?例子|举例说明|换个说法)[呢吗吧。!?]*$/u.test(task))
        return {mode:"quick", reason:"先由一个模型解释你引用的内容。"};
      if (askingAboutSelf(task))
        return {mode:"quick", reason:"先由一个模型按本轮可用信息回答。"};
      if (followup && directFollowup && scheduleLookup)
        return {mode:"quick", reason:"按上一张时间表核算。"};
      if (followup && directFollowup && presentationEdit(task))
        return {mode:"quick", reason:"沿用上一条回答，只调整呈现方式。"};
      if (followup && directFollowup && explainItem.test(task))
        return {mode:"quick", reason:"继续解释刚才讨论的选项。"};
      if (followup && directFollowup && explainTableRow.test(task))
        return {mode:"quick", reason:task.includes("表") ? "按表头下的数据行继续说明。" : "接着上一条回答，说明你问的那一行。"};
      if (followup && directFollowup) {
        const revisionReason = shortRevision(task);
        if (revisionReason) return {mode:"quick", reason:revisionReason};
      }
      const reason = (!needsDiscussion.some(pattern => pattern.test(task)) && quickIntent(task, followup))
        || everydayIntent(task, followup);
      if (reason) return {mode:"quick", reason};
    }
    return {mode:"roundtable", reason:discussionReason(task, materials)};
  }
  function isSwitch(text) {
    const task = instruction(text);
    return switchMember(mentionedProvider(task) ? task.match(addressee)[3].trim().replace(/^[,:]\s*/u, "") : task);
  }
  // Offer a new draft only for a visible user question and its completed
  // direct reply. Never reuse a report, review target or an assistant answer.
  function switchQuestion(messages, runs, recipient = "") {
    const turns = messages.filter(row => !row.superseded_by).slice(-6);
    const replies = new Set(runs.filter(run => run.status === "completed" && run.decision?.response_kind === "direct_member")
      .map(run => run.decision.result_message_id));
    while (turns.length >= 2) {
      const answer = turns.pop(), question = turns.pop();
      if (answer.role !== "assistant" || !answer.id || !replies.has(answer.id) || answer.review_target ||
          question.role !== "user" || question.review_target || !question.content) return "";
      const text = question.content.trim();
      if (!text || /^引用第 \d+ 份圆桌报告[：:]/u.test(text)) return "";
      const quote = answerQuote(text);
      if (isSwitch(text)) {
        if (quote) return "";
        continue;
      }
      // Preserve exactly what the user typed, including full-width characters
      // in the body. Only remove a verified, explicit leading @address.
      const body = quote?.question ?? text;
      const original = body.replace(/^＠/u, "@");
      const address = original.match(addressee);
      const directed = address && mentionedProvider(original);
      if (directed && !address[1]) return "";
      const request = directed ? addressedBody(original) : body;
      // Keep the new @address outside the quote. Only support the exact
      // visible representation created by the composer.
      const prefix = quote ? quoteBlock(quote.excerpt) : "";
      if (!request.trim() || prefix + body !== text) return "";
      return prefix + (recipient ? "@" + recipient + " " : "") + request;
    }
    return "";
  }
  window.RoundtableDelivery = {requestedMode, mentionsOfficeFormat, discussionChoice, scopeLimits, continuingMember, alternateMember, isSwitch, switchQuestion, answerQuote, quoteBlock, quotePreview, addressedBody};
})();
