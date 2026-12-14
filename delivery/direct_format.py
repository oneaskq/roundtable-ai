"""Check only explicit, locally measurable output restrictions. No retry or truncation."""
import re
import unicodedata

from .decision_questions import unquoted_request
from .json_parsing import DuplicateField, loads_strict
from .text_guidance import explicit_hanzi_list_bounds


_JSON_ONLY = re.compile(
    r'(?:^|[\s,，：:。!！;；])(?:请|麻烦)?(?:仅|只)(?:需|要|能|允许|可以)?(?:输出|返回|给我?|提供|用)?\s*'
    r'(?:(?:合法|有效|标准|严格|可解析)的?|纯)?\s*json(?![a-z0-9_])(?:对象|数组|格式)?(?=$|[，,。.!！?？;；\s:：])|'
    r'\b(?:return|output|respond with|give me)\s+(?:only\s+(?:valid\s+)?json|(?:valid\s+)?json\s+only)\b', re.I)
_NON_UNIQUE = re.compile(r'(?:不必|无须|不用|不要|别|取消|不再|可以不|不要求|不用再|不限制|不必再).{0,5}'
                         r'(?:只|仅|字数|条数|限制|输出|返回|超过|多于)|'
                         r'\b(?:not|never)\s+(?:only|return|output|respond)\b', re.I)
_COUNT = re.compile(
    r'(?:写|列出?|提供|给我?|给出|生成|想|提|拟|返回|总结|分为?|整理成|压缩成|输出|要|需要)\s*'
    r'(?P<n>[1-9]\d?|[一二两三四五六七八九十])\s*(?:条|项|点)(?!\s*(?:原文|材料|数据|信息中的|当中|中选|里选))')
_NUMBERS = {n:i for i, n in enumerate('零一二三四五六七八九十')} | {'两':2}
_LIMIT = re.compile(r'(?:不超过|别超过|不多于|至多|最多|上限(?:为|是)?)\s*(\d{1,4})\s*(?:个)?(汉?字)(?!符)|'
                    r'(?<![\d.~至到\-])(\d{1,4})\s*(?:个)?(汉?字)(?:以[内下]|之内|为限|封顶)')
_PARTIAL = re.compile(r'(?:每|各)\s*(?:一)?(?:条|点|项|段|个|篇|句|行|份)(?!单独一行)|标题|副标题|正文中|第一[段句条]|'
                      r'摘要.{0,6}(?:以内|不超过)|(?:举例|比如|例如|原文|示例|参考|文档|材料)[:：]')
_LIST_LINE = re.compile(r'^(?:(?P<num>[1-9]\d?)[、.．)）](?!\d)|[-*+•]\s+)\s*\S')
_FENCE = re.compile(r'^\x60{3}(?:json)?[ \t]*\r?\n(?P<value>[\s\S]+?)\r?\n\x60{3}\s*$', re.I)
_NESTED = re.compile(r'^\{\s*"reply"\s*:\s*(?P<value>[\[{][\s\S]*[\]}])\s*\}$')


def output_rules(request):
    outer = unquoted_request(request)
    if not outer or _NON_UNIQUE.search(outer):
        return {}
    if (_JSON_ONLY.search(outer)
            and not re.search(r'json\s*(?:文件|附件|file\b)|解释(?:格式|原因)|再(?:解释|说明)|也可以|或者|并(?:说明|解释)|(?:原文|示例|内容)[:：].{0,40}(?:只|仅)', outer, re.I)):
        return {'json_only': True}
    if _PARTIAL.search(outer) or len(outer) > 2000:
        return {}
    if bounds := explicit_hanzi_list_bounds(outer):
        return {'items':bounds[0], 'hanzi':list(bounds[1:])}
    result = {}
    counts = list(_COUNT.finditer(outer))
    if len(counts) == 1 and not re.search(r'(?:至少|至多|最多|最少|任选|大约|左右|任意|前|后)\s*(?:写|列|给)?\s*[0-9一二两三四五六七八九十]', outer):
        raw = counts[0]['n']
        n = int(raw) if raw.isdigit() else _NUMBERS[raw]
        if 2 <= n <= 20:
            result['items'] = n
    limits = list(_LIMIT.finditer(outer))
    if len(limits) == 1:
        cap = int(limits[0][1] or limits[0][3])
        if 0 < cap < 5000:
            result['max_hanzi'] = cap
    return result


def _valid_json(raw):
    # Keep the original number strings. Never round values by reserializing a
    # decoded object. Reject non-standard constants and repeated object keys.
    try:
        loads_strict(raw)
    except DuplicateField:
        return '有重复的字段名，无法确定该保留哪个值。'
    except (ValueError, TypeError, RecursionError, OverflowError):
        return '无法直接解析为 JSON，请检查格式。'
    return ''


def literal_json_reply(value, envelope):
    """Unwrap only a single valid JSON value. Never repair facts or guess keys."""
    answer = value.get('reply')
    if isinstance(answer, str):
        match = _FENCE.fullmatch(answer.strip())
    elif set(value) == {'reply'} and isinstance(answer, (dict, list)):
        # Called after strict parsing of the outer response, never on prose.
        match = _NESTED.fullmatch(envelope.strip())
    else:
        return False
    if not match or _valid_json(match['value']):
        return False
    value['reply'] = match['value'].strip()
    return True


def _list_count(text):
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2 or len(lines) > 50:
        return None
    entries = [_LIST_LINE.match(line) for line in lines]
    if not all(entries):
        return None
    seq = [match['num'] for match in entries]
    return len(lines) if (not any(seq) or seq == [str(i+1) for i in range(len(lines))]) else None


def inspect_output(text, rules):
    """Report verifiable deviations only, without publishing a generic pass badge."""
    if not rules:
        return {}
    if rules.get('json_only'):
        note = _valid_json(text)
        return ({'issues':[note], 'request':'只返回有效 JSON，字段名不要重复，不加代码围栏和说明。'}
                if note else {'type':'json'})
    issues, hints = [], []
    if wanted := rules.get('items'):
        if (actual := _list_count(text)) is not None and actual != wanted:
            issues.append(f'要求 {wanted} 条，回复中有 {actual} 个列表项。')
            hints.append(f'列出 {wanted} 条，每条单独一行')
    if 'hanzi' in rules or 'max_hanzi' in rules:
        count = sum(unicodedata.name(c, '').startswith(('CJK UNIFIED IDEOGRAPH-', 'CJK COMPATIBILITY IDEOGRAPH-'))
                    for c in text)
        if 'hanzi' in rules:
            low, high = rules['hanzi']
            if not low <= count <= high:
                issues.append(f'要求共 {low} 至 {high} 个汉字，回复含 {count} 个汉字。')
                hints.append(f'总计 {low} 至 {high} 个汉字')
        elif count > rules['max_hanzi']:
            # Even without punctuation, Latin text or digits the limit is exceeded.
            cap = rules['max_hanzi']
            issues.append(f'要求不超过 {cap} 字，仅汉字已有 {count} 个。')
            hints.append(f'全文不超过 {cap} 字')
    return {'issues':issues, 'request':'，'.join(hints) + '。'} if issues else {}
