"""Publish a member's explicit final choice, and group only matching brief answers."""
import re
from decimal import Decimal


_TARGET = r'(?:[A-Za-z0-9\u4e00-\u9fff·]{1,16})'
_QUANTITY = r'\d+(?:张|份|件|本|个|台|盒|包|套|人|组|页|次|晚|天|小时|公斤|千克|升|米)'
_CHOICE = re.compile(r'^(?:(?:推荐|建议|应该|应|优先)(?:选择|选)|选择|选)(?P<target>' + _TARGET + r')(?=[：:，,。.!！\s]|$)')
_CORRECTION = re.compile(r'(?<=[。！？!?\n])\s*(?:等等|等一下|不对|说错了|更正(?:一下)?|我改口|重新算了一下)[，,:：。]\s*')
_CONDITIONAL = re.compile(r'如果|假如|若|前提|除非|取决于|另(?:外|一种)|分别|可能|不一定|否则|反例|例如|假设|相比之下'
                          r'|要是|如需|如有|只要|只有|仅当|取决|视情况|各自')
_UNSETTLED = '这条回复给出了相反的选择，成员的最终建议待确认。'
_BAD_DIFFERENCE = '这条回复的报价与差额不一致，成员的最终建议待确认。'


def final_quick_text(text):
    if not isinstance(text, str):
        return text
    comparison = _PRICE_CHOICE.fullmatch(re.sub(r'[ \t]+', '', text.strip()))
    if comparison and not _consistent_prices(comparison):
        return _BAD_DIFFERENCE
    if not (first := _CHOICE.match(text.strip())):
        return text
    # A correction inside a quote, a worked example or two conditional choices
    # does not supersede the surrounding recommendation.
    if _CONDITIONAL.search(text) or re.search(r'["“「『\x60>？?]', text):
        return text
    markers = list(_CORRECTION.finditer(text))
    if len(markers) != 1:
        sentences = [part.strip() for part in re.split(r'[。！!]', text) if part.strip()]
        choices = [_PRICE_CHOICE.fullmatch(part) for part in sentences]
        if len(choices) > 1 and all(choices):
            targets = {choice['target'] for choice in choices}
            quantities = {choice['qty1'] or choice['qty2'] for choice in choices}
            if len(targets) > 1 and len(quantities) == 1:
                return _UNSETTLED
        return text
    after = text[markers[0].end():].strip()
    clauses = re.split(r'——|所以[，,]?|因此[，,]?|[，,。]', after)
    for index, clause in enumerate(clauses):
        # Keep the following reason verbatim. Never infer the choice from a
        # standalone price or arithmetic expression.
        candidate = re.sub(r'^(?:' + _QUANTITY + r'(?:时)?|本次|最终|还是)\s*', '', clause.strip())
        final = _CHOICE.match(candidate)
        if not final:
            continue
        if final['target'] == first['target']:
            return text
        if any(re.search(r'^(?:本次|最终|还是|改为|改)?(?:建议|推荐|应该|应)?选', part.strip())
               for part in clauses[index + 1:]):
            return _UNSETTLED
        start = text.find(clause.strip(), markers[0].end())
        return text[start:].strip()
    return text


_ONE_SENTENCE = re.compile(r'(?:^|[。！？!?，,；;\s])(?:请|麻烦)?(?:只(?:要|用|需|说|给)?|用)?一句(?:话)?'
                            r'(?:就好|即可|就行|回答|告诉我|说清楚?|概括|总结|答复|[。！？!?，,：:\s]*$)')
_SEPARATE = re.compile(r'(?:不要|不用|别|不必|无需|不想|不希望)[^。！？!?，,\n]{0,8}一句|分别|各自|逐一|逐个|每位|每人|各位都')
_AMOUNT = r'\d+(?:\.\d+)?'
_PRICE_CHOICE = re.compile(
    r'(?:(?P<qty1>' + _QUANTITY + r')(?:时)?[，,]?)?(?:建议|推荐|应该|应)?(?:选择|选)(?P<target>' + _TARGET + r')[：:，,]'
    r'(?:(?P<qty2>' + _QUANTITY + r')?(?:共|总价|合计)?(?P<price>' + _AMOUNT + r')元[，,])?'
    r'(?:比(?P<other>[A-Za-z\u4e00-\u9fff·]{1,16}?)(?:的)?(?:(?P<other_price>' + _AMOUNT + r')元)?)?'
    r'(?:可|能)?(?:省下?|便宜|少花|节省)(?P<saving>' + _AMOUNT + r')元[。.!！]?'
)


def _consistent_prices(comparison):
    return (not comparison['other_price'] or not comparison['price'] or
            Decimal(comparison['other_price']) - Decimal(comparison['price']) == Decimal(comparison['saving']))


def concise_group_reply(goal, answers):
    """An exact match, or the same explicitly stated price comparison with compatible details."""
    request = re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"|\x60[^\x60]*\x60', '', goal)
    if (not _ONE_SENTENCE.search(request) or _SEPARATE.search(request) or len(answers) < 2 or
            any(not isinstance(text, str) or not text.strip() or text in (_UNSETTLED, _BAD_DIFFERENCE) for text in answers)):
        return ''
    normalized = [re.sub(r'[ \t]+', '', text.strip()) for text in answers]
    if any(re.search(r'[。！？!?]\s*\S|\n', text) for text in normalized):
        return ''
    parsed = [_PRICE_CHOICE.fullmatch(text) for text in normalized]
    if any(item and not _consistent_prices(item) for item in parsed):
        return ''
    if len({text.rstrip('。.!！') for text in normalized}) == 1:
        return answers[0]
    if any(item is None for item in parsed):
        return ''
    fields = [item.groupdict() for item in parsed]
    for row in fields:
        quantities = {q for q in (row.pop('qty1'), row.pop('qty2')) if q}
        if len(quantities) > 1 or row['target'] == row['other']:
            return ''
        row['quantity'] = next(iter(quantities), None)
    for key in fields[0]:
        if len({row[key] for row in fields if row[key] is not None}) > 1:
            return ''
    return min(answers, key=len)


def quick_transcript(text, concise=None):
    if concise:
        return concise
    blocks = re.split(r'(\n\n)', text)
    for index in range(0, len(blocks), 2):
        name, separator, answer = blocks[index].partition('：')
        if separator and name and len(name) <= 80 and '\n' not in name:
            blocks[index] = name + separator + final_quick_text(answer)
    return ''.join(blocks)
