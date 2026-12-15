"""Exact checks for a small grammar of complete school exercises. No code evaluation."""
import math
import operator
import re
from fractions import Fraction

from .member_address import addressed_body


_SYMBOLS = str.maketrans('０１２３４５６７８９＋－−＊×＝／ｘ', '0123456789+--**=/x')
_TEX_FRACTION = re.compile(r'(?<![0-9}])\\[dt]?frac\{(-?[0-9]{1,6})\}\{([1-9][0-9]{0,5})\}(?![0-9])')
_WRAPPERS = (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]'))
_ASK = re.compile(r'^(?:请(?:你|问)?|麻烦)?(?:帮我)?(?:算算|计算|算|求解|解)(?:一下|下)?'
                  r'(?:这道)?(?:分数(?:算式)?|一元[一二]次方程|方程)?[：:]?')
_END = re.compile(r'(?:[,，]?(?:并)?(?:写出步骤|给出步骤|说明步骤|写出解题过程|验算|用分数表示|求x))?[。?？!！]?$')
_PAIR = re.compile(r'(-?[0-9]{1,6})/([1-9][0-9]{0,5})([-+*÷])([0-9]{1,6})/([1-9][0-9]{0,5})(?:=|等于多少|是多少)?')
_OP = {'+': operator.add, '-': operator.sub, '*': operator.mul, '÷': operator.truediv}
_TERM = re.compile(r'([+-]?)(?:([0-9]{1,6}\*?)?x(\^2|²)?|([0-9]{1,6}))')
_TOPIC = re.compile(r'求根公式|一元[一二]次方程|解方程|配方法|判别式|勾股定理|分式|通分|约分|求导|导数|定积分|二次函数|'
                    r'等差数列|等比数列|三角函数|\\(?:d?frac|sqrt|int|sum)\b')
_MORE = {
    'fraction': re.compile(r'(?:这一步)?(?:为什么要?(?:通分|约分)|怎么(?:通分|约分)(?:的)?|'
                           r'(?:公分母|最小公倍数)(?:是)?怎么(?:算|找|得)到?的)'),
    'linear': re.compile(r'(?:这一步)?为什么(?:要?移项|两边都(?:加|减|乘|除)(?:以)?这个数|移项要变号)'),
    'quadratic': re.compile(r'(?:判别式(?:是)?怎么(?:算|得)到?的|为什么有两个根|为什么只有一个根)'),
}
_SUBSTITUTE = re.compile(r'(?:把|将)?(?:这|那)?(?:两|2|一)?个?(?:解|根|答案|结果)?代(?:回去|入(?:原式|原方程)?)'
                         r'(?:验算|算|看)(?:一下|下|看)?')


def is_math_request(text):
    return len(text) <= 800 and bool(_TOPIC.search(text))


def _clean(text):
    text = text.translate(_SYMBOLS)
    if re.search(r'[0-9][ \t]+[0-9]|\n|\r', text):
        return ''
    return re.sub(r'[ \t]+', '', text)


def _formula(text):
    for start, end in _WRAPPERS:
        if text.startswith(start) and text.endswith(end):
            text = text[len(start):-len(end)]
            break
    text = _TEX_FRACTION.sub(r'\1/\2', text)
    return text.replace(r'\times', '*').replace(r'\div', '÷').replace('x^{2}', 'x^2')


def _coefficients(side):
    """Collect coefficients of x², x and the constant term on one side."""
    if not side:
        return
    values = [0, 0, 0]
    cursor = 0
    while cursor < len(side):
        term = _TERM.match(side, cursor)
        if not term or (cursor and not term[1]):
            return
        index = 2 if term[4] else 0 if term[3] else 1
        amount = int(term[4] or (term[2] or '1').rstrip('*'))
        values[index] += -amount if term[1] == '-' else amount
        cursor = term.end()
    return values


def study_check(question):
    """Answer metadata only. No fragment matching, rounding, units or inferred domains."""
    if not isinstance(question, str) or not 1 <= len(question) <= 160:
        return
    text = _clean(question)
    request = _ASK.sub('', text, count=1)
    expr = _formula(_END.sub('', request, count=1))
    if pair := _PAIR.fullmatch(expr):
        a, b, op, c, d = pair.groups()
        # A bare dash between two slash-separated numbers may be a date range.
        if op == '-' and request == text and 'frac' not in text and not expr.endswith(('=', '多少')):
            return
        left, right = Fraction(int(a), int(b)), Fraction(int(c), int(d))
        if op == '÷' and not right:
            return
        result = _OP[op](left, right)
        check = {'kind': 'fraction', 'expression': f'{a}/{b}{op}{c}/{d}', 'result': str(result)}
        if op in ('+', '-'):
            check['common_denominator'] = math.lcm(int(b), int(d))
        return check

    if 'x' not in expr or expr.count('=') != 1 or len(expr) > 72:
        return
    if request == text and '求x' not in text and re.fullmatch(r'x=-?[0-9]+|-?[0-9]+=x', expr):
        return
    left, right = map(_coefficients, expr.split('='))
    if not left or not right:
        return
    a, b, c = (lhs - rhs for lhs, rhs in zip(left, right))
    if not a:
        if b:
            return {'kind': 'linear', 'expression': expr, 'result': str(Fraction(-c, b))}
        return
    delta = b*b - 4*a*c
    check = {'kind': 'quadratic', 'expression': expr, 'discriminant': delta}
    if delta < 0:
        check['real_roots'] = []
    elif (root := math.isqrt(delta)) ** 2 == delta:
        roots = {Fraction(-b-root, 2*a), Fraction(-b+root, 2*a)}
        check['real_roots'] = [str(x) for x in sorted(roots)]
    return check


def previous_check(history):
    """Explain one step of the immediately preceding exercise, never solve a new one from it."""
    if len(history) < 3:
        return
    last = history[-3:]
    if [row.get('role') for row in last] != ['user', 'assistant', 'user'] or any('quoted_answer' in row for row in last):
        return
    body = addressed_body(last[-1]['content']).strip()
    if not 0 < len(body) <= 56:
        return
    body = re.sub(r'^(?:请你?|能不能|帮我|可以|告诉我|再){0,3}', '', _clean(body)).rstrip('吗呢吧呀。?？!！')
    if not (check := study_check(addressed_body(last[0]['content']).strip())):
        return
    if _MORE[check['kind']].fullmatch(body) or (check['kind'] != 'fraction' and _SUBSTITUTE.fullmatch(body)):
        return check


def _display(number):
    if number.denominator == 1:
        return str(number)
    sign = '-' if number < 0 else ''
    return rf'{sign}\frac{{{abs(number.numerator)}}}{{{number.denominator}}}'


def checked_study_reply(text, check):
    """Correct only a single, explicit value with an exact expected result."""
    if not isinstance(text, str) or len(text) > 140 or not check or check['kind'] not in ('fraction', 'linear'):
        return text
    answer = re.sub(r'^(?:答案|结果|解)(?:是|为|[:：])?', '', _clean(text).rstrip('。!！'))
    literal = _formula(answer)
    if check['kind'] == 'linear':
        if not literal.startswith('x='):
            return text
        literal = literal[2:]
    elif literal.startswith(check['expression'] + '='):
        literal = literal.partition('=')[2]
    if not re.fullmatch(r'-?[0-9]{1,12}(?:/[1-9][0-9]{0,11}|\.[0-9]{1,9})?', literal):
        return text
    value, target = Fraction(literal), Fraction(check['result'])
    # A short decimal might be a rounded result. Do not infer the desired precision.
    if value == target or ('.' in literal and 10**len(literal.partition('.')[2]) % target.denominator):
        return text
    expected = f'x={_display(target)}' if check['kind'] == 'linear' else _display(target)
    return rf'按题目复算，结果是 \({expected}\)。模型给出的 \({_display(value)}\) 与结果不符。'
