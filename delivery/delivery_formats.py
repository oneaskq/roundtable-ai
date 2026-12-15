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
_ACTION = re.compile(r'生成|制作|创建|导出|输出|交付|转为|转换为|转成|改为|改成|保存为|写成|整理成|'
                     r'做(?:成)?|写一|给我|发我|需要|想要|'
                     r'\b(?:create|make|build|generate|export|deliver|provide|convert|turn|save|write|give me|send me)\b', re.I)
_AFTER_TARGET = re.compile(r'^\s*(?:文件|文档|表格|格式|附件|形式)?\s*(?:导出(?!为|成)|交付|输出|提供|发给我|给我下载)')
_INPUT = re.compile(r'分析|核对|读取|查看|阅读|总结|提取|解析|支持|导入|上传|解读|根据|基于|参考|检查|'
                    r'\b(?:from|input|uploaded|attached|based on|about|read|parse|import|'
                    r'(?:summary|highlights|contents|analysis) of)\b', re.I)
_ABOUT = re.compile(r'如何|怎么|为什么|怎样|\b(?:how (?:to|do|can)|why)\b', re.I)
_NEGATIVE = re.compile(r'(?:不要|不用|无需|无须|不必|不需要|别|不|do not|don[’\']t)\s*(?:再|额外|专门)?\s*$', re.I)
_SUBJECT = re.compile(r'^\s*(?:(?:文件|文档|表格|格式|附件)?\s*的\s*(?:摘要|内容|分析|教程|用法|说明|脚本|代码)|'
                      r'(?:文件|文档)?[里中内](?:的|面)|解析器|转换器|生成器|阅读器|公式|函数|'
                      r'(?:converter|generator|reader|parser|count|cloud|formula|function)\b)', re.I)
_INPUT_CONVERSION = re.compile(r'^\s*(?:(?:file|document|workbook|slides?)\s+)?(?:to|into|as)\s+|'
                              r'^\s*(?:文件|材料|文档|表格)?\s*(?:转(?:换)?[成为]|导出[成为]|生成|制作)', re.I)
_CLAUSE = re.compile(r'[^，,。！？!?；;\n]+')
_QUOTE = re.compile(r'^[ \t]*`{3}[^\n]*\n[\s\S]*?(?:^[ \t]*`{3}[^\n]*|\Z)|^[ \t]*>[^\n]*', re.M)
_SHORT_REQUEST = re.compile(r'\s*(?:请|再|给我|帮我){0,2}来一?[个份]\s*')
_TEXT_ONLY = re.compile(r'(?:只要|只需|只用|直接用|仅需|改用|改成)(?:在对话中|在这里)?(?:文字|文本|口头)(?!文件|附件|文档)|'
                        r'(?:纯?(?:文字|文本)|原文)就(?:好|行)|'
                        r'(?:不需要|不必|不用|不要|无需|无须|别|不)\s*(?:再|专门|额外)?\s*'
                        r'(?:生成|制作|创建|下载|输出|导出|提供|交付|打包|做成?|弄成?)?\s*(?:任何|可下载的?|新的?|单独的?)?\s*'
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
    requested = {}
    for clause in _CLAUSE.finditer(visible):
        part = clause[0]
        if _TEXT_ONLY.search(part):
            requested.clear()
            continue
        actions = list(_ACTION.finditer(part))
        for target in _TARGET.finditer(part):
            before, after = part[:target.start()], part[target.end():]
            action = next((item for item in reversed(actions) if item.end() <= target.start()), None)
            if (_SUBJECT.search(after) or _ABOUT.search(before) or _INPUT_CONVERSION.search(after)
                    or target[0].lower() == 'word' and re.search(r'\d[ -]$', before)):
                continue
            if action:
                object_text = part[action.end():target.start()]
                if action[0] in ('给我', '需要', '想要') and re.match(r'\s*(?:简单|详细)?(?:解释|说明|介绍|对比|比较)', object_text):
                    continue
                if action[0].lower() in ('convert', 'turn', 'save', 'export'):
                    object_text = re.split(r'\b(?:to|as|into)\s+', object_text, flags=re.I)[-1]
                if _NEGATIVE.search(part[:action.start()]) or _INPUT.search(object_text):
                    continue
            else:
                short = _SHORT_REQUEST.fullmatch(before) and re.fullmatch(r'\s*(?:文件|附件|文档)?[吧呀呗]?\s*', after)
                if not short and (not _AFTER_TARGET.search(after) or _INPUT.search(before) or _NEGATIVE.search(before)):
                    continue
            requested[target.lastgroup] = _ALTERNATIVES[target.lastgroup]
    if not requested:
        return {'requested_formats': []}
    changes = '，'.join(f'{name} 改用 {alternative}' for name, alternative in requested.items())
    goal = f'{content}\n\n本轮交付格式已调整为：{changes}。其余内容要求沿用原需求。'
    return {'requested_formats': list(requested), 'replacement_formats': list(dict.fromkeys(requested.values())),
            'format_description': changes, 'replacement_goal': goal}
