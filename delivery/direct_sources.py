"""Bind optional one-member citations to the exact material snapshot sent in that call."""

import re

from .decision_questions import unquoted_request
from .source_quotes import locate_quote


SOURCE_NOTE = '部分引文未能在本轮所选资料中逐字匹配，请先核对原文。'
_REF = re.compile(r'S[1-9]\d?')
_CITED = re.compile(r'[\[【](S[0-9]{1,4})[\]】]', re.I)
# Only an adjacent, explicitly bounded quotation can replace a missing
# structured excerpt. Never match a paraphrase to the nearest similar source.
_INLINE = re.compile(
    r'(?:“(?P<cn>[^“”\n]{2,240})”|「(?P<jp>[^「」\n]{2,240})」|"(?P<en>[^"\n]{2,240})")'
    r'[ \t]*[。.]?[ \t]*(?:\[(?P<bracket>S[1-9]\d?)\]|【(?P<wide>S[1-9]\d?)】)', re.I)
_WANTS_QUOTE = re.compile(
    r'引用(?:所选|这份|该|资料|文件|材料|里|中|的|具体){0,6}(?:原文|原句|条款|资料|原话|出处)|'
    r'(?:附上?|给出|提供|列出|找出|摘录|标(?:明|注|出)|注明|请给|贴出|标好|补上|指出|带上|展示|写出)'
    r'(?:这份|相关|相应|对应|具体|原始|资料|文件|材料|引用|[一两三四五六七八九十\d]{1,2}[条段句处]|该|其|里|中|的){0,6}'
    r'(?:出处|来源|原文|原句|引文|原话|条款|引用|行号)|'
    r'(?:原文|条款|资料).{0,6}(?:怎么写|怎么说|哪一?[句行段条]|在哪)|'
    r'(?:出自|来自|依据)(?:于)?哪(?:一)?(?:条|段|句|行|份)|'
    r'\b(?:cite (?:the )?(?:source|text|passage)s?|(?:quote|show) (?:the )?(?:exact |original )?(?:words?|passage|text)|'
    r'include (?:a )?citations?)\b', re.I)
_NO_QUOTE = re.compile(r'(?:不要|不必|无需|不用|不用再|不需要|别|省略|无须|不)\s*(?:再|额外|单独)?\s*'
                       r'(?:给出|提供|标注|注明|标明|列出|贴出|附上?|写出)?(?:任何|具体)?(?:出处|来源|引用|原文|引文|原句)|'
                       r'\b(?:do not|don\x27t|no need to)\s+(?:cite|quote|include citations)\b', re.I)
_NO_PASSAGE = re.compile(
    r'^(?:抱歉[，,。 ]*)?(?:本轮|已选|所选|这份|现有|提供的|在|从|的|中|资料|材料|附件|文件|文档|原文|里|内|我|暂时|暂|并|\s){0,14}'
    r'(?:(?:未能|并未|未|没有|没)(?:明确|直接|能|能明确)?(?:查到|找到|提及|提到|说明|写明|标明|披露|给出|提供|列出|记载)|'
    r'(?:无法|不能|不足以)(?:从.{0,12})?(?:确认|判断|得出|核实)|找不到)[^。！？\n；;，,\d]{0,70}[。！？.!?]?$|'
    r'^(?:the )?(?:document|material|file|text) (?:does not|doesn\x27t) (?:mention|specify|state) [^.!?\n,\d]{1,100}[.]?$', re.I)
MISSING_QUOTE = '你要求标明出处，这段回复没有可定位的原文。请先核对本轮资料。'
MAX_QUOTES = 4
CONTEXT = 36


def _excerpt(source, quote):
    if not isinstance(quote, str) or not 2 <= len(quote.strip()) <= 240 or not re.search(r'\w', quote):
        return None
    text = source['content']
    quote = quote.strip()
    match = locate_quote(text, quote)
    if match is None:
        return None
    start, end, lost_qualifier = match
    slide = None
    if source.get('presentation') and text.count(quote) == 1:
        # Only the extractor can emit these markers. A match spanning slides
        # or repeated on several pages cannot be attributed to one slide.
        markers = list(re.finditer(r'^【第 ([1-9][0-9]?) 页】$', text, re.M))
        if len(markers) == source['presentation']['slide_count']:
            for index, marker in enumerate(markers):
                boundary = markers[index+1].start() if index+1 < len(markers) else len(text)
                if marker.end() < start and end <= boundary:
                    slide = int(marker[1])
                    break
    # Preserve neighboring words. Literal agreement alone does not prove a claim.
    return {
        'source': source['reference'], 'name': source['name'], 'excerpt': quote,
        'line': text.count('\n', 0, start) + 1,
        **({'slide': slide} if slide is not None else {}),
        'prefix': ('…' if start > CONTEXT else '') + text[max(0, start-CONTEXT):start],
        'suffix': text[end:end+CONTEXT] + ('…' if end + CONTEXT < len(text) else ''),
        **({'lost_qualifier': True} if lost_qualifier else {}),
        **({'extraction_note': source['extraction_note']} if source.get('extraction_note') else {}),
    }


def requests_passage(question):
    outer = _NO_QUOTE.sub(' ', unquoted_request(question))
    return bool(_WANTS_QUOTE.search(outer))


def direct_references(value, sources, *, needs_quote=False, literal=False):
    """Ignore all model-supplied names, locations, links and confidence claims."""
    materials = {s['reference']: s for s in sources if _REF.fullmatch(s['reference'])}
    rows = value.get('source_quotes', [])
    invalid = not isinstance(rows, list) or len(rows) > MAX_QUOTES
    matches = {}
    for row in rows[:MAX_QUOTES] if isinstance(rows, list) else []:
        key = row.get('source') if isinstance(row, dict) else None
        source = materials.get(key) if isinstance(key, str) else None
        if not source or not (item := _excerpt(source, row.get('quote'))):
            invalid = True
            continue
        matches[key, item['excerpt']] = item
    # A literal JSON object can itself contain strings like "[S1]". Such
    # strings are user data, not claims that this was a source reference.
    body = '' if literal else value['reply']
    for match in _INLINE.finditer(body):
        key = (match['bracket'] or match['wide']).upper()
        quote = match['cn'] or match['jp'] or match['en']
        if (key, quote.strip()) in matches:
            continue
        source = materials.get(key)
        if len(matches) >= MAX_QUOTES or not source or not (item := _excerpt(source, quote)):
            invalid = True
            break
        matches[key, item['excerpt']] = item
    cited = {ref.upper() for ref in _CITED.findall(body)}
    if cited - {key for key, _ in matches}:
        invalid = True
    result = {}
    if matches:
        result['quotes'] = list(matches.values())
    if invalid:
        result['warning'] = SOURCE_NOTE
    elif needs_quote and not matches and not _NO_PASSAGE.fullmatch(value['reply'].strip()):
        result['warning'] = MISSING_QUOTE
    elif any(item.get('lost_qualifier') for item in matches.values()):
        result['warning'] = '引文前有否定或限制词，单看高亮片段可能改变原意。请对照上下文。'
    return result
