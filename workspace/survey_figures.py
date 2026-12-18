"""Conservative quantities for single-survey classroom tasks. Never infer a denominator from nearby numbers."""
from decimal import Decimal, ROUND_HALF_UP
from itertools import chain
import re

LABELS = ('支持', '反对', '赞成', '同意', '满意', '不满意', '不同意', '通过', '完成', '参与', '出席', '合格')
_LABEL = '(?:' + '|'.join(sorted(LABELS, key=len, reverse=True)) + ')'
# No free-form substrings from the document enter the check receipt.
NUMBER = r'[0-9]{1,9}'
VALUE = r'[0-9]{1,3}(?:\.[0-9]{1,4})?'
UNSAFE = re.compile(
    r'反例|错误示例|误写|有误|错误率|不对|纠错示例|改错题|多选|加权|权重|相比|预计|预测|目标值|'
    r'上升|下降|去年|今年|上年|本年|往年|同比|环比|去年同期|上学期|本学期|上周|本周|上次|本次与|'
    r'甲班|乙班|[一二三四五六七八九十0-9AB]班|(?:组|校区)[一二AB]|[甲乙AB]组|[0-9]{4}\s*年|'
    r'不同(?:年份|班级|学校|组别)|分组|两次调查|对照组|实验组|不同口径|模拟值|示例数据|假设|假如|如果|假定')
# A sentence with an explicit whole, member count and category. Units must agree.
_WHOLE = (r'(?<![0-9.])(?<![0-9][,，])(?P<total>[1-9][0-9]{0,8})\s*'
          r'(?:人|份(?:有效)?问卷)\s*(?:中\s*[,，]?|[，,。；;])\s*(?:其中\s*)?(?:有|共有)?\s*')
_SHARE = (rf'(?:\s*[,，]?\s*(?:占比?|比例|(?P=label)率)\s*[为是达:：]?\s*'
          rf'(?P<rate>{VALUE})\s*[%％](?!\s*的))?')
PEOPLE = re.compile(_WHOLE + rf'(?P<part>{NUMBER})\s*人\s*(?:明确|表示|选择)?(?P<label>{_LABEL})' + _SHARE)
CATEGORY_FIRST = re.compile(_WHOLE + rf'(?P<label>{_LABEL})(?:者|的)?\s*[:：]?\s*(?P<part>{NUMBER})\s*人' + _SHARE)
RATE = re.compile(
    rf'(?:^|[，,：:；;。！？\s•])(?P<label>{_LABEL})\s*(?:率|比例|占比)\s*(?:为|是|达(?:到)?|[:：])?\s*'
    rf'(?:(?P<part>{NUMBER})\s*[/÷／]\s*(?P<total>[1-9][0-9]{{0,8}})\s*[=＝]\s*)?'
    rf'(?P<rate>{VALUE})\s*[%％](?=$|[。！？：: ，,；;、）)\n])')

_SCHOOL = re.compile(
    rf'(?:^|[。！；\n：]|结果(?:说明|表明|显示)[，,]?)\s*全校(?:学生|同学)?(?:中|有|的)?\s*'
    rf'(?P<rate>{VALUE})\s*[%％]\s*(?:的)?(?:学生|同学)?\s*(?:表示|明确)?{_LABEL}')
SAMPLE_ONLY = re.compile(
    r'(?:不(?:得|能|可|要)?|禁止|避免|切勿)(?:直接)?(?:推断|推及|代表|推广到|外推至?|泛化到)(?:到|为)?全校'
    r'|(?:只|仅)(?:代表|限于?|反映|说明|能说明|针对)(?:本次|这批|抽样|调查|问卷|此次)?(?:样本|受访|参与调查)')


def school_claim(text):
    """Only direct statements, never a quotation, question or negated example."""
    for row in re.split(r'[。；\n]', text):
        if re.search(r'反例|错误|假设|如果|举例|不能|不可|不得|未必|不应|不代表|[？?“”「」"]', row):
            continue
        match = _SCHOOL.search(row)
        if match:
            return match['rate']


def percent(part, total, precision):
    return (Decimal(part) * 100 / Decimal(total)).quantize(Decimal(precision), rounding=ROUND_HALF_UP)


def prose_figures(text, location):
    """Each observation is (category, numerator, denominator, displayed percent, safe location)."""
    if UNSAFE.search(text):
        return
    for regex in (PEOPLE, CATEGORY_FIRST, RATE):
        for match in regex.finditer(text):
            item = match.groupdict()
            part = int(item['part']) if item['part'] else None
            total = int(item['total']) if item['total'] else None
            if part is not None and part > total:
                continue
            yield item['label'], part, total, item.get('rate'), location


# Restrict recalculation to an explicit fraction on a single line. Matching
# nearby quantities without an operator can silently change the denominator.
_PERCENT = re.compile(
    r'(?<![\w.+/÷×%％\-])(?P<part>[0-9]{1,9}) *[/÷／] *(?P<total>[1-9][0-9]{0,8})'
    r' *[=＝] *(?P<rate>[0-9]{1,4}(?:\.[0-9]{1,3})?) *[%％](?= *[。！!；;，,、）)]| *$)')


def percentage_hints(text):
    for row in text.splitlines():
        if re.search(r'反例|错误|误写|有误|不对|纠错|改错|[?？]', row):
            continue
        for match in _PERCENT.finditer(row):
            part, total, rate = match.groups()
            # Ignore a trailing fraction in a longer expression or grouped number.
            prefix = row[:match.start()].rstrip()
            if prefix and (prefix[-1] in '+-×÷*/=＝.−' or re.search(r'[0-9][,，]?$', prefix)):
                continue
            expected = percent(part, total, rate)
            if expected != Decimal(rate):
                start, end = match.span('rate')
                yield (f'按原式复算，{part} ÷ {total} 为 {expected}%，与写出的 {rate}% 不符，请核对原始数字。',
                       {'before': match[0], 'after': row[match.start():start] + str(expected) + row[end:match.end()]})
        if UNSAFE.search(row):
            continue
        for match in chain(PEOPLE.finditer(row), CATEGORY_FIRST.finditer(row)):
            part, total, rate = match['part'], match['total'], match['rate']
            if not rate or int(part) > int(total):
                continue
            expected = percent(part, total, rate)
            if expected != Decimal(rate):
                start, end = match.span('rate')
                yield (f'按句中人数复算，{part} ÷ {total} 为 {expected}%，与写出的 {rate}% 不符，请核对原始数字。',
                       {'before': match[0], 'after': row[match.start():start] + str(expected) + row[end:match.end()]})
