"""Narrow consistency checks scoped to the untrusted answer, never to the user's facts."""
from decimal import Decimal
import re

from .decision_arithmetic import calculate
from .provider import ProviderError


# Exactly one unit, currency, stated rate, duration/quantity and total. Do
# not turn a promotion, different units or a price range into an error.
_PRICE = r'(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,2})?'
_RATE = re.compile(
    r'每(?:个)?(?P<unit>小时|月|天|周|年|晚|件|次|张|人)[ \t]*(?:的)?(?:单价|费用|价格|收费|票价)?'
    r'(?:是|为|只需|只要|按)?[ \t]*(?P<rate>' + _PRICE + r')[ \t]*元[ \t]*[，,；;][ \t]*'
    r'(?:连续|一共|共|合计|购买|使用|订购|买|用|租)?[ \t]*(?P<count>[1-9][0-9]{0,3})[ \t]*(?:个)?(?P=unit)'
    r'[ \t]*(?:的)?(?:总价|总费用|总计|合计|一共|共计|共|只要|只需|需要|总共|总额|费用|一共需要)'
    r'(?:是|为|只要|只需|需要|花费|花)?[ \t]*(?P<total>' + _PRICE + r')[ \t]*元(?=[ \t，,。.!！；;\n]|$)')
_IGNORE = re.compile(
    r'赠|折|优惠|减免|满减|免单|免费|促销|团购|套餐|补贴|返[现还]|封顶|首[年月单]|阶梯|包[年月]|'
    r'另[收加付]|税|尾款|首付|订金|定金|抵扣|预付|折算|分期|代金|券|累计|不满|不足|起步价|超出|'
    r'算错|误写|写错|错误|有误|不对|不成立|并非|不是|反例|不应|不等于|限时|约为|大约|左右|起价|至少|至多|最高|最多|最低|以上|以下')
_QUOTED = re.compile(r'\x60{3}[\s\S]*?(?:\x60{3}|\Z)|\x60[^\x60\n]*\x60|“[^“”]*”|「[^「」]*」|『[^『』]*』|'
                     r'"[^"\n]*"|‘[^‘’]*’|^[ \t]*>.*$', re.M)
_REVISED = re.compile(r'更正|纠正|修正|勘误|说错|应为|正确(?:答案|价格|总价)|实际(?:为|只需|总价)')
MAX_CHECKS = 2


def _number(amount):
    return format(amount, 'f').rstrip('0').rstrip('.') if amount.as_tuple().exponent < 0 else str(amount)


def review_calculations(text):
    """Bounded, repeatable arithmetic, independent of any provider metadata."""
    if not isinstance(text, str) or not 4 <= len(text) <= 24000 or '每' not in text:
        return []
    clean = _QUOTED.sub(lambda m:' ' * len(m[0]),text)
    if _REVISED.search(clean):
        return []
    result = []
    seen = set()
    for match in _RATE.finditer(clean):
        start, end = match.span()
        if text[start:end] != clean[start:end] or end - start > 240:
            continue
        around = clean[max(0,start-120):end+120]
        if _IGNORE.search(around) or re.match(r'\s*(?:吗|么|[?？]|起|以上|以下)',clean[end:]):
            continue
        if start and clean[start-1] in '不非没未约0123456789':
            continue
        rate, quantity, total = match['rate'], match['count'], match['total']
        if Decimal(rate) <= 0:
            continue
        try:
            computed = Decimal(calculate(rate + '*' + quantity, exact=True))
        except ProviderError:
            continue
        delta = abs(computed - Decimal(total))
        identity = match['unit'], Decimal(rate), quantity, Decimal(total)
        if not delta or identity in seen:
            continue
        seen.add(identity)
        result.append({'start':start,'end':end,'unit':match['unit'],'rate':rate,'count':quantity,
                       'reported':total,'calculated':_number(computed),'difference':_number(delta)})
        if len(result) == MAX_CHECKS:
            break
    return result


def review_calculation_line(row):
    """Same arithmetic and explicit scope in the UI, copy and exported report."""
    return (f'按原文每{row["unit"]}{row["rate"]}元、单价不变计算，'
            f'{row["rate"]} × {row["count"]} = {row["calculated"]} 元。'
            f'原文写的是 {row["reported"]} 元，相差 {row["difference"]} 元。'
            '请核对是否另有优惠或计价条件。')
