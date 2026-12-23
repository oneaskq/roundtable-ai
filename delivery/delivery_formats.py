"""Recognize explicit Office/PDF output requests before reserving model calls."""
import re
import unicodedata


# Only the deliverable changes. An input named in the same request stays intact.
FORMATS = (
    ('PDF', 'HTML', r'pdf'),
    ('XLSX', 'CSV', r'xlsx|excel|电子表格|工作簿'),
    ('XLS', 'CSV', r'xls'),
    ('PPTX', 'Markdown', r'pptx|powerpoint|演示文稿|幻灯片'),
    ('PPT', 'Markdown', r'ppt'),
    ('DOCX', 'Markdown', r'docx|word'),
    ('DOC', 'Markdown', r'doc'),
)
_ALTERNATIVES = {name: alternative for name, alternative, _ in FORMATS}
_TARGET = re.compile(r'(?<![a-z0-9])(?:' + '|'.join(f'(?P<{name}>{pattern})'
                     for name, _, pattern in FORMATS) + r')(?![a-z0-9])', re.I)
_ACTION = re.compile(r'生成|制作|创建|导出|输出|交付|转为|转换为|转成|改为|改成|保存为|写成|写入|整理成|整理为|'
                     r'做(?:成)?|写一|写(?=个|份|套)|给我|发我|需要|想要|'
                     r'\b(?:create|make|build|generate|export|deliver|provide|convert|turn|save|write|give me|send me)\b', re.I)
_AFTER_TARGET = re.compile(r'\s*(?:(?:文件|文档|表格|格式|附件|形式)\s*)?(?:导出(?!为|成)|交付|输出|提供|发给我|给我下载)')
_INPUT = re.compile(r'分析|核对|读取|查看|阅读|总结|提取|解析|支持|导入|上传|解读|根据|基于|参考|检查|'
                    r'\b(?:from|input|uploaded|attached|based on|about|read|parse|import|'
                    r'(?:summary|highlights|contents|analysis) of)\b', re.I)
_ABOUT = re.compile(r'如何|怎么|为什么|怎样|\b(?:how (?:to|do|can)|why)\b', re.I)
_NEGATIVE = re.compile(r'(?:不要|不用|无需|无须|不必|不需要|别|不|do not|don[’\']t)\s*(?:(?:再|额外|专门)\s*)?$', re.I)
_SUBJECT = re.compile(r'\s*(?:(?:(?:文件|文档|表格|格式|附件)\s*)?的\s*(?:摘要|内容|分析|教程|用法|说明|脚本|代码)|'
                      r'(?:文件|文档)?[里中内](?:的|面)|解析器|转换器|生成器|阅读器|公式|函数|'
                      r'(?:converter|generator|reader|parser|count|cloud|formula|function)\b)', re.I)
_INPUT_CONVERSION = re.compile(r'\s*(?:(?:file|document|workbook|slides?)\s+)?(?:to|into|as)\s+|'
                              r'\s*(?:(?:文件|材料|文档|表格)\s*)?(?:转(?:换)?[成为]|导出[成为]|生成|制作)', re.I)
_DESTINATION = re.compile(r'\b(?:to|as|into)\s+', re.I)
_EXISTING = re.compile(r'原|已有|现有|指定|这[个份张]|之前|上次')
_EXPLAIN = re.compile(r'\s*(?:简单|详细)?(?:解释|说明|介绍|对比|比较)')
_DECK_TOPIC = re.compile(r'(?:分析|总结|检查)\s*$')
_APPROXIMATE = re.compile(r'\s*(?:左右|上下|以内|以上|以下)')
# A deck can be the subject of a request, e.g. "给我逐页点评这份 PPT".
# Match this occurrence only so a later export still requires confirmation.
_REVIEW_SLIDES = re.compile(
    r'(?:^|我|你|要|请|先|再|进行|逐页|按页|详细|仔细|认真|简单|直接|重新|帮忙)'
    r'(?:审查|审阅|审核|评审|复核|点评|检查|核对|核查|校对|评估|评价|解读|分析|改写|润色|重写|总结|提炼|看看?)'
    r'(?:一下|一遍)?(?:\s*(?:(?:这|那|此|该|整|每|各)(?:份|个|套|页)?|我?上传的?|所选的?|已有的?|当前的?)){0,3}\s*$'
    r'|\b(?:review|critique|check|feedback on)(?:\s+(?:of|the|this|my|these|attached|uploaded)){0,3}\s*$', re.I)
_SLIDE_COMMENTARY = re.compile(
    r'\s*(?:(?:文件|文档|附件)\s*)?(?:(?:的|里|中)\s*)?(?:(?:逐页|按页|每页|各页|第[一二三四五六七八九十\d]+页)的?)?'
    r'(?:进行|做(?:一次|一个|一下)?)?'
    r'(?:审查|审阅|审核|评审|复核|点评|检查|核对|核查|校对|评估|评价|解读|反馈|问题|'
    r'(?:分析|总结|内容)(?=\s*(?:$|报告|要点|意见|建议|反馈|结果|清单|和|并|然后|再))|'
    r'(?:修改|改进|优化|调整)?(?:意见|建议)|文案|文字|讲稿|演讲稿|提纲|大纲|摘要)')
_CLAUSE = re.compile(r'[^，,。！？!?；;\n]+')
_FORMAT_NAMES = '(?:' + '|'.join(pattern for _, _, pattern in FORMATS) + ')'
_LIST_COMMA = re.compile(rf'(?<![a-z0-9])({_FORMAT_NAMES})\s*,\s*(?=(?:(?:和|及|以及)\s*|and\s+)?'
                         rf'{_FORMAT_NAMES}(?![a-z0-9]))', re.I)
_QUOTE = re.compile(r'^[ \t]*`{3}[^\n]*\n[\s\S]*?(?:^[ \t]*`{3}[^\n]*|\Z)|^[ \t]*>[^\n]*', re.M)
_SHORT_REQUEST = re.compile(r'\s*(?:请|再|给我|帮我){0,2}来一?[个份]\s*')
_SHORT_END = re.compile(r'\s*+(?:文件|附件|文档)?[吧呀呗]?\s*')
_ADD_OUTPUT = re.compile(r'\s*(?:并且?|另外?|再|顺便|同时|也|请|帮我){0,3}附(?:上|带)?\s*+'
                         r'(?:一[份个张])?(?:配套的?)?\s*')
_REFERENCE = re.compile(r'供|用作|作为|给你|参考|原件|核对|阅读|读取|检查|分析')
_DIGITS = '零一二三四五六七八九'
_SLIDE_COUNTS = {str(n): n for n in range(1, 61)}
_SLIDE_COUNTS.update({_DIGITS[n]: n for n in range(1, 10)})
_SLIDE_COUNTS['两'] = 2
for _n in range(10, 61):
    _SLIDE_COUNTS[('' if _n < 20 else _DIGITS[_n // 10]) + '十' + (_DIGITS[_n % 10] if _n % 10 else '')] = _n
_PAGES = r'([0-9一二两三四五六七八九十]{1,3})\s*页'
_BEFORE_SLIDES = re.compile(
    r'\s*(?:[一1]?[份个套]\s*)?(?:(?:共|总共|正好|严格)\s*)?'
    + _PAGES.replace('页', '[页张]') +
    r'\s*(?:的\s*+(?!.*(?:左右|以上|以下|以内|上下|至|[0-9一二两三四五六七八九十]页|'
    + _FORMAT_NAMES + r'))[^，,。；;？！!?\n]{0,36}\s*)?', re.I)
_AFTER_SLIDES = re.compile(r'\s*(?:(?:文件|演示稿)\s*)?(?:[,，:]\s*)?(?:含封面[,，]?\s*)?'
                           r'(?:(?:整个文档|全文|全稿)\s*)?(?:(?:共|总共|一共|总计|总页数为?|分成|做成|正好|要求(?:为|共)?|需要)\s*)?' + _PAGES +
                           r'(?=\s*(?:$|[,，。；;！？!?、（(]|含封面|包括封面))')
_SHORT_CONVERSION = re.compile(
    rf'(?<![a-z0-9])({_FORMAT_NAMES})\s*转(?=\s*{_FORMAT_NAMES}(?![a-z0-9])'
    r'\s*(?:(?:文件|文档|格式)\s*)?(?:$|[,，。;；!！]))', re.I)
_ASSIGNMENT = re.compile(
    r'^\s*(?:老师|课程|作业)要求(?:做|制作|交)?\s*(?:一份\s*)?([0-9一二两三四五六七八九十]{1,3}\s*页'
    r'\s*(?:的\s*)?(?:PPTX?|幻灯片|演示文稿))\s*[,，。]\s*(?:主题(?:是|为)[^，,。!?！？\n]{1,40}[,，。]\s*)?'
    r'(?:请)?帮我(?:做|制作|生成)(?:一下|一份|出来)?[吧。!！]?\s*$', re.I)
_RETURN_COPY = re.compile(
    rf'^\s*(?:请|帮我|麻烦){{0,2}}(?:把|将)?(?:这|那|我上传的|选中的)(?:份|个|张)?\s*({_FORMAT_NAMES})\s*'
    r'(?:(?:文件|文档|表格)\s*)?(?:改好|修改好|修订好|改完|修改完)(?:后|之后)?(?:再)?(?:发给我|发我|给我下载)[吧。!！]?\s*$', re.I)
_EXCLUDES_COVER = re.compile(r'(?:不含|不包括|不计|不算|另加|除去|加上|不包含)\s*(?:封面|目录|封底|标题页)|'
                             r'(?:封面|目录|封底|标题页).{0,6}(?:另算|另计|不计|不算|除外)')
_TEXT_ONLY = re.compile(r'(?:只要|只需|只用|直接用|仅需|改用|改成)(?:在对话中|在这里)?(?:文字|文本|口头)(?!文件|附件|文档)|'
                        r'(?:纯?(?:文字|文本)|原文)就(?:好|行)|'
                        r'(?:不需要|不必|不用|不要|无需|无须|别|不)\s*(?:(?:再|专门|额外)\s*)?'
                        r'(?:(?:生成|制作|创建|下载|输出|导出|提供|交付|打包|做成?|弄成?)\s*)?'
                        r'(?:(?:任何|可下载的?|新的?|单独的?)\s*)?'
                        r'(?:文件|文档|附件|(?:下载|导出)\s*$)|\b(?:text only|no (?:files?|attachments?))\b', re.I)
_OPEN = re.compile(r'[“「『‘"]')
_CLOSE = dict(zip('“「『‘"', '”」』’"'))
_TRANSFORM = re.compile(r'翻译|翻[成为]|译[成为]|改写|重写|润色|精简|缩写|改得|压缩[成到为]|整理[成为]|只(?:给|要|保留)译文|只改(?:标点|错别字|语气)|说得|换(?:个|种)说法|(?:用|换成).{1,6}(?:文|语)怎么说|\b(?:translate|rewrite|rephrase|summari[sz]e)\b', re.I)
_TRANSLATION = re.compile(
    r'^(?:请|麻烦|请你|帮我|给我|直接|只需|只要|只){0,4}(?:翻译|翻成|译成|改写|重写|润色|精简|只(?:给|要|保留)译文|只改(?:标点|错别字|语气))(?:一下)?'
    r'(?:这句(?:话)?|这段(?:话|文字)?|以下(?:内容|文字)?|下文|成?(?:中|英|日|法|德|西班牙)(?:文|语))?\s*:\s*[^。!?\n]+[。!?]?$')
_TRANSLATE_INTO = re.compile(
    r'^(?:请|请你|麻烦|帮我|请帮我)?(?:把|将)?(?:下文|以下(?:内容|文字)?|这段(?:话|文字)?|这句(?:话)?)?'
    r'(?:翻译?|译)[成为](?:中|英|日|韩|法|德|西班牙|葡萄牙)(?:文|语)\s*:\s*[^。!?\n]+[。!?]?$')
_ENGLISH_TRANSLATION = re.compile(
    r'^(?:please\s+)?(?:translate|rewrite|rephrase|summari[sz]e)(?:\s+(?:this|the following)'
    r'(?:\s+(?:sentence|text|line|passage))?)?(?:\s+(?:(?:in|into|to)\s+[a-z]{3,16}|politely|clearly|briefly|formally))?'
    r'\s*:\s*[^。!?\n]+[。!?]?$', re.I)
_MIXED = re.compile(
    r'然后|并且|之后|同时|再请|并(?:请|帮|导出|生成|输出|制作|核对|确认|检查|检验|解释|分析|验证)|'
    r'\b(?:then|and also|and (?:verify|explain|check|review|export|make|create))\b', re.I)
_FILENAME = re.compile(r'(?:生成|创建|制作|导出|保存|输出|交付|命名|打包|写入|export|create|save)(?:为|成| as)?\s*$', re.I)
_EXTRA = re.compile(
    r'[,;。!?\n]\s*(?:(?:但(?:是)?(?:需要|要|请)?|再|并且?|还(?:要|请)|同时|然后|之后)(?:请|帮我|需要)?'
    r'(?:核[对验查实]|查证|验[算证]|审查|检查|分析|评估|比较|对比|联网|搜索|指出|找出|给出|导出|生成|制作|创建)|'
    r'(?:and(?: also)?|then)\s+(?:verify|explain|check|review|export|make|create)\b)', re.I)


def _mask_examples(text):
    """Match the browser's quote pairs, without rescanning an unmatched suffix."""
    missing = set()
    parts = []
    start = until = 0
    for mark in _OPEN.finditer(text):
        i, opening = mark.start(), mark[0]
        if i < until or opening in missing:
            continue
        end = text.find(_CLOSE[opening], i + 1)
        if end < 0:
            missing.add(opening)
            continue
        if opening == '"' and '\n' in text[i+1:end]:
            continue
        until = end + 1
        if _FILENAME.search(text[max(0, i - 20):i]):
            continue
        parts.extend((text[start:i], '…'))
        start = until
    return ''.join(parts) + text[start:] if parts else text


def _outer_request(text):
    if not _TRANSFORM.search(text):
        return text
    outer = _mask_examples(text)
    if outer != text and not _TRANSFORM.search(outer):
        return text
    patterns = (_TRANSLATION, _TRANSLATE_INTO, _ENGLISH_TRANSLATION)
    # The clause after a translation can add a real output requirement.
    # For “翻译：帮我导出为 DOCX，并导出 PDF” only the PDF is an output.
    before, colon, rest = outer.strip().partition(':')
    if colon and 0 < len(before) <= 50 and (extra := _EXTRA.search(rest)):
        if any(pattern.fullmatch(before + ':…') for pattern in patterns):
            return rest[extra.start()+1:].lstrip()
    if any(pattern.fullmatch(outer.strip()) for pattern in patterns) and not _MIXED.search(outer):
        return ''
    return outer


def _last_match(pattern, text):
    last = None
    for match in pattern.finditer(text):
        last = match
    return last


def _outputs(part, has_outputs):
    """Yield each output and the adjacent text that may specify its size."""
    verb = None
    blocked = input_seen = False
    left = 0
    for target in _TARGET.finditer(part):
        # A format name cannot be an action or an input cue. Keep the
        # neighboring names for word boundaries, but visit each gap once.
        end = target.end()
        span = part[left:end]
        left = target.start()
        width = len(target[0])
        before = span[:-width]
        if _ABOUT.search(span):
            return

        action = _last_match(_ACTION, span)
        obj = span
        if action:
            verb = action[0].lower()
            obj = span[action.end():]
            input_seen = False
            blocked = bool(_NEGATIVE.search(span, 0, action.start()))
            if verb in ('给我', '需要', '想要') and _EXPLAIN.match(obj):
                blocked = True
        if verb == '写入' and _EXISTING.search(obj):
            blocked = True
        if verb in ('convert', 'turn', 'save', 'export'):
            if destination := _last_match(_DESTINATION, obj):
                input_seen = False
                obj = obj[destination.end():]

        # Carry input cues even across skipped targets. Include the actual
        # next word in this check, then check the current object on its own.
        prior_input = input_seen
        input_seen = input_seen or bool(_INPUT.search(obj))
        slides = target.lastgroup in ('PPT', 'PPTX')
        if (blocked or _ABOUT.search(before) or _SUBJECT.match(part, end)
                or _INPUT_CONVERSION.match(part, end)
                or target[0].lower() == 'word' and re.search(r'\d[ -]$', before)):
            continue
        if slides and (_REVIEW_SLIDES.search(before) or _SLIDE_COMMENTARY.match(part, end)):
            continue

        if verb:
            topic = obj[:-width]
            # In "制作年度总结 PPT" the summary names only this deck's topic.
            if slides:
                topic = _DECK_TOPIC.sub('', topic)
            if prior_input or _INPUT.search(topic):
                continue
        else:
            short = _SHORT_REQUEST.fullmatch(before) and _SHORT_END.fullmatch(part, end)
            extra = has_outputs and _ADD_OUTPUT.fullmatch(before) and not _REFERENCE.search(part, end)
            if not short and not extra and (
                    not _AFTER_TARGET.match(part, end) or prior_input or _INPUT.search(before)
                    or _NEGATIVE.search(before)):
                continue
        has_outputs = True
        yield target, before[action.end():] if action else before


def delivery_format_offer(content):
    # Only inspect the request outside code and quoted examples.
    visible = _QUOTE.sub(lambda m: ' ' * len(m[0]), content)
    visible = ''.join(unicodedata.normalize('NFKC', ch) if '\uff01' <= ch <= '\uff5e' else ch for ch in visible)
    # Mirror the browser's distinction between translating a request and
    # making a file. Never alter the original text or the replacement goal.
    if '@' in visible:
        from .member_address import addressed_body
        visible = addressed_body(visible.strip())
    visible = _outer_request(visible)
    # Interpret only explicit return-file and assignment requests. Do not
    # rewrite the text the user sees, confirms or sends to the writer.
    visible = _ASSIGNMENT.sub(r'制作\1', visible)
    visible = _RETURN_COPY.sub(r'生成\1', visible)
    def convert(match):
        sentence = match[0]
        if re.search(r'不|无需|无须|别|怎么|如何|为什么|翻译', sentence):
            return sentence
        return _SHORT_CONVERSION.sub(r'\1转成', sentence)
    visible = _CLAUSE.sub(convert, visible)
    # NFKC maps both Chinese and Western commas to ",". Keep a list of
    # adjacent format names within the scope of its one delivery verb.
    visible = _LIST_COMMA.sub(r'\1、', visible)
    requested = {}
    slide_counts = set()
    for clause in _CLAUSE.finditer(visible):
        part = clause[0]
        if _TEXT_ONLY.search(part):
            requested.clear()
            slide_counts.clear()
            continue
        for target, adjacent in _outputs(part, bool(requested)):
            requested[target.lastgroup] = _ALTERNATIVES[target.lastgroup]
            # Bind only unambiguous counts beside a confirmed output. Input
            # page references, ranges and rough targets are not acceptance tests.
            if target.lastgroup in ('PPT', 'PPTX') and not _APPROXIMATE.match(part, target.end()):
                for match in (_BEFORE_SLIDES.fullmatch(adjacent),
                              _AFTER_SLIDES.match(visible, clause.start() + target.end())):
                    if match:
                        slide_counts.add(_SLIDE_COUNTS.get(match[1]))
    if not requested:
        return {'requested_formats': []}
    changes = '，'.join(f'{name} 改用 {alternative}' for name, alternative in requested.items())
    goal = f'{content}\n\n本轮交付格式已调整为：{changes}。其余内容要求沿用原需求。'
    # Retain the old offer for older clients and already confirmed requests.
    # Creating native files is a distinct, server-derived consent choice.
    native = list(dict.fromkeys({'XLS': 'XLSX', 'PPT': 'PPTX', 'DOC': 'DOCX'}.get(f, f) for f in requested))
    native_goal = (content + '\n\n本轮已确认生成新文件 ' + '、'.join(native)
                   + '。请编写并核对完整稿件，系统将排版、导出并回读检查。保留原始资料，不覆盖原件。')
    criteria = {}
    if len(slide_counts) == 1 and None not in slide_counts and not _EXCLUDES_COVER.search(visible):
        pages = slide_counts.pop()
        criteria['required_slides'] = pages
        native_goal += f'演示稿含封面共 {pages} 页，系统将核对最终页数。'
    return {'requested_formats': list(requested), 'replacement_formats': list(dict.fromkeys(requested.values())),
            'format_description': changes, 'replacement_goal': goal,
            'native_formats': native, 'native_goal': native_goal, **criteria}


def continuation_offer(content, artifact):
    """A follow-up edit can inherit native formats only from a confirmed revision."""
    from workspace.memory_rules import declines_history
    from .office.exports import exported_files
    if not artifact or declines_history(content) or _TEXT_ONLY.search(content):
        return None
    formats = [e['format'] for e in exported_files(artifact)]
    if not formats:
        return None
    goal = (content + f'\n\n沿用此前第 {artifact.revision} 版文件的格式，重新生成 ' + '、'.join(formats)
            + '。仅修改要求变动的部分，保留其余内容，交付完整稿件并另存为新版本。')
    result = {'requested_formats': formats, 'native_formats': formats,
              'previous_revision': artifact.revision}
    if 'PPTX' in formats:
        pages = artifact.validation.get('required_slides')
        revised = re.search(r'(?:改成|改为|调整为|精简到|扩充到|总共|共)\s*' + _PAGES +
                            r'(?=\s*(?:$|[,，。;；!！]))', content)
        if revised:
            pages = _SLIDE_COUNTS.get(revised[1])
        elif re.search(r'页数|[0-9一二两三四五六七八九十]\s*[页张]|(?:删|加|增|减|扩|缩).{0,6}页', content):
            pages = None
        if type(pages) is int and 1 <= pages <= 60 and not _EXCLUDES_COVER.search(content):
            result['required_slides'] = pages
            goal += f'演示稿含封面共 {pages} 页，系统将核对最终页数。'
    result['native_goal'] = goal
    return result
