"""Use the same bounded arithmetic for structured evidence and exact totals in prose."""

import ast
import re
from decimal import Decimal, DivisionByZero, Inexact, InvalidOperation, localcontext

from .decision_questions import unquoted_request
from .provider import ProviderError


def percentage_tenths(value, total):
    """Round half up for non-negative integers or fixed decimals with a positive sum."""
    return int((value * 2000 + total) // (total * 2))


def display_percentage(value, total):
    n = percentage_tenths(value, total)
    if n == 0 and value:
        return '<0.1%'
    if n == 1000 and value < total:
        return '>99.9%'
    return f'{n // 10}.{n % 10}%' if n % 10 else f'{n // 10}%'


def calculate(expression, *, exact=False):
    """Evaluate bounded arithmetic only; never execute code or access a host."""
    try:
        if not isinstance(expression, str) or not 0 < len(expression) <= 120:
            raise ValueError
        if not re.fullmatch(r'[0-9eE+*/(). \t-]+', expression):
            raise ValueError
        tree = ast.parse(expression, mode='eval')
        nodes = list(ast.walk(tree))
        if len(nodes) > 45:
            raise ValueError

        def visit(node, depth=0):
            if depth > 10:
                raise ValueError
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                raw = ast.get_source_segment(expression, node)
                if not raw or len(raw) > 30:
                    raise ValueError
                value = Decimal(raw)
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                value = visit(node.operand, depth + 1)
                if isinstance(node.op, ast.USub):
                    value = -value
            elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                left, right = visit(node.left, depth + 1), visit(node.right, depth + 1)
                if isinstance(node.op, ast.Add):
                    value = left + right
                elif isinstance(node.op, ast.Sub):
                    value = left - right
                elif isinstance(node.op, ast.Mult):
                    value = left * right
                else:
                    value = left / right
            else:
                raise ValueError
            if not value.is_finite() or value.adjusted() < -120 or abs(value) > Decimal('1e18'):
                raise ValueError
            return value

        with localcontext() as ctx:
            ctx.prec = 28
            if exact:
                ctx.traps[Inexact] = True
            value = visit(tree.body)
        return format(value.normalize(), 'f')
    except (ValueError, SyntaxError, TypeError, Inexact, InvalidOperation, DivisionByZero, ZeroDivisionError, OverflowError):
        raise ProviderError('计算式不受支持或无法计算；该项未核验。') from None


# Keep the prose check narrower than the calculator. Do not interpret rates,
# conversions, rounding, dates, incomplete expressions or quoted examples.
_SYMBOLS = str.maketrans('＋－−×＊＝', '+--**=')
_TOTAL = re.compile(
    r'(?<![0-9])([0-9]{1,10}(?:[ \t]{0,6}[-+*][ \t]{0,6}[0-9]{1,10}){1,8})'
    r'[ \t]*=[ \t]*(-?[0-9]{1,16})[ \t]*(元|人|份|件|张|位|个)(?![a-zA-Z0-9%％/])')
_CONTEXT = re.compile(r'原式|误写|算错|错误|有误|写错|并非|不是|不应|不等于|不成立|不能用|假如算成|举例|约为|近似|四舍五入|[?？]')
_CLOCK = r'((?:[01]?[0-9]|2[0-3])[:：][0-5][0-9])'
_ELAPSED = re.compile(
    r'从[ \t]*' + _CLOCK + r'[ \t]*(?:占到|到|至)[ \t]*(?:最早[ \t]*)?' + _CLOCK
    + r'[ \t]*[，,]?[ \t]*(?:全程|总时长|历时|耗时|用时)?(?:为|共计|共|合计)?'
    r'(至少|最少|至多|最多)?[ \t]*([0-9]{1,4})[ \t]*分钟(?=[ \t]*(?:$|[，,]))')
_OTHER_CLOCK = re.compile(r'跨(?:日|天|夜)|次日|翌日|第二天|隔天|明天|时区|当地|夏令|时差|扣除|不计|不含|不算|分摊|休息|约|大概|左右')
_ARRIVAL = re.compile(r'最早(?:也|要|只能|在)?' + _CLOCK + r'(?:才|才能)?(?:到|抵达|开始)')
_WAIT = re.compile(_CLOCK + r'(?:后|完成|结束|就绪|为止)?[，,]?(?:还|仍|仍然)?(?:要|须|得|需要|必须)?等(?:待)?(?:到)?'
                   r'[^，,。；;！？?0-9]{0,10}' + _CLOCK + r'(?!\d)')
_QUOTES = re.compile(r'‘[^’\n]*’|`[^`\n]*`')


# Only a complete, explicit arithmetic question. Never compute a fragment
# extracted from a quote, a correction, a price comparison or a document.
_DIRECT_SYMBOLS = {**_SYMBOLS, **str.maketrans('÷（）．／０１２３４５６７８９', '/()./0123456789')}
_WORD_OPERATOR = re.compile('加上?|减去?|乘以?|除以')


def _literal_expression(text):
    # Restrict substitutions to explicit arithmetic. NFKC would turn 2² into
    # 22. The bare Chinese 除 can reverse the operands, so require 除以.
    return _WORD_OPERATOR.sub(lambda match: {'加': '+', '减': '-', '乘': '*', '除': '/'}[match[0][0]],
                              text.strip().translate(_DIRECT_SYMBOLS))


_SUM_REQUEST = re.compile(
    r'(?:(?:请(?:问)?|麻烦)?(?:帮我)?(?P<ask>计算|算算|算|求)(?:一下|下)?[：:]?|请问[：:]?)?'
    r'(?P<expr>[-+0-9().*/ \t]+?)(?P<end>(?:等于|是|=)[ \t]*(?:多少|几)|=)?[ \t]*[?？。!！]?')
_SUM_REPLY = re.compile(
    r'(?:(?:计算)?(?:答案|结果)(?:是|为|[:：])?|等于|是|为|=)?\s*(?:(?P<expr>[-+0-9().*/ \t]+?)=\s*)?'
    r'(?P<number>[+-]?[0-9]{1,30}(?:\.[0-9]{1,30})?)[。.!！]?')

_UNITS = {
    '小时': ('time', 3600), '分钟': ('time', 60), '秒': ('time', 1), '秒钟': ('time', 1),
    '公里': ('length', 1000000), '千米': ('length', 1000000), '米': ('length', 1000),
    '厘米': ('length', 10), '毫米': ('length', 1),
    '千克': ('mass', 1000), '公斤': ('mass', 1000), '克': ('mass', 1),
}
_UNIT_NAME = '|'.join(map(re.escape, _UNITS))
_CONVERT_REQUEST = re.compile(
    r'(?:(?:请问|请|麻烦)?(?:帮我)?(?:换算|计算|算)(?:一下)?[：:]?|请问)?\s*'
    rf'(?P<number>[0-9]{{1,9}}(?:\.[0-9]{{1,6}})?)\s*(?P<source>{_UNIT_NAME})\s*'
    rf'(?:等于|是|有|合|换算成)?\s*(?:多少|几)\s*(?P<target>{_UNIT_NAME})[?？。!！]?')


def _exact_conversion(text):
    """Only single, compatible metric quantities with a terminating decimal."""
    if not (match := _CONVERT_REQUEST.fullmatch(text)):
        return None
    source, target = match['source'], match['target']
    kind, factor = _UNITS[source]
    other, divisor = _UNITS[target]
    if kind != other or source == target:
        return None
    # The input bounds and unit table keep the integer part below 16 digits.
    with localcontext() as context:
        context.prec = 32
        context.traps[Inexact] = True
        try:
            result = format(Decimal(match['number']) * factor / divisor, 'f')
        except Inexact:
            return None
    if '.' in result:
        result = result.rstrip('0').rstrip('.')
    return {'expression': match['number'] + source, 'result': result, 'unit': target}


def simple_calculation(request):
    """Give the direct writer an exact check, with no extra provider call."""
    if not isinstance(request, str) or len(request) > 150:
        return None
    raw = _literal_expression(request)
    match = _SUM_REQUEST.fullmatch(raw)
    if not match:
        return _exact_conversion(raw)
    expression = match['expr'].strip()
    if not re.search(r'[0-9)]\s*[-+*/]', expression):
        return None
    compact = re.sub(r'\s+', '', expression)
    if re.fullmatch(r'\d{1,4}([-/.])\d{1,2}\1\d{1,4}', compact):
        return None
    if not (match['ask'] or match['end'] or '÷' in request or _WORD_OPERATOR.search(request)) and re.fullmatch(
            r'\d+[-/]\d+|\d+/\d+-\d+/\d+', compact):
        return None  # date, range or fraction
    try:
        result = calculate(expression, exact=True)
    except ProviderError:
        return None
    if len(result) > 32:
        return None
    return {'expression': compact, 'result': '0' if Decimal(result).is_zero() else result}


def checked_numeric_reply(text, check):
    """Only flag a literal numeric answer to the same expression, never infer a rounded result."""
    if not check or not isinstance(text, str) or len(text) > 200:
        return text
    raw = _literal_expression(text)
    unit = check.get('unit')
    if unit:
        # Do not compare numbers written in other units, mixed quantities,
        # rounded statements or explanations with several candidate values.
        raw = raw.rstrip('。.!！').strip()
        if not raw.endswith(unit):
            return text
        raw = raw.removesuffix(unit).strip()
        if '=' in raw:
            source, _, raw = raw.partition('=')
            if re.sub(r'\s+', '', source) != check['expression'] or '=' in raw:
                return text
            raw = raw.strip()
    match = _SUM_REPLY.fullmatch(raw)
    if not match or (match['expr'] and re.sub(r'\s+', '', match['expr']) != check['expression']):
        return text
    if Decimal(match['number']) == Decimal(check['result']):
        return text
    expression = check['expression'].replace('*', '×').replace('/', '÷')
    if unit:
        return f"系统换算得到 {expression} = {check['result']}{unit}。模型给出的 {match['number']}{unit} 与结果不符。"
    return f"系统复算得到 {expression} = {check['result']}。模型给出的 {match['number']} 与结果不符。"


def checked_expressions(raw):
    """Check one complete series before recording any part of it as evidence."""
    if not isinstance(raw, str) or not 0 < len(raw) <= 120:
        return []
    parts = raw.translate(_SYMBOLS).replace('÷', '/').replace('；', ';').split(';')
    if len(parts) > 4:
        return []
    verified = []
    for part in parts:
        expression, equal, reported = part.partition('=')
        expression = expression.strip()
        if (equal or len(parts) > 1) and not re.search(r'[0-9)]\s*[+*/-]', expression):
            return []
        try:
            result = calculate(expression)
        except ProviderError:
            return []
        if equal:
            number = reported.strip()
            if not re.fullmatch(r'[+-]?[0-9]{1,20}(?:\.[0-9]{1,28})?', number) or Decimal(number) != Decimal(result):
                return []
        verified.append(expression)
    return verified


def _minutes(clock):
    hour, minute = re.split('[:：]', clock)
    return int(hour) * 60 + int(minute)


def recorded_wait(advice, statements):
    """Intersect an explicitly stated wait with a single current lower bound."""
    latest = next((s for s in reversed(statements) if s.strip()), '')
    limits = []
    for clause in re.split('[。；;！!\n]|(?<=[？?])', re.sub(r'[ \t]', '', latest)):
        if (_OTHER_CLOCK.search(clause) or _CONTEXT.search(clause)
                or re.search('如果|假如|假设|撤回|作废|原来|不再|之前|并不|听说|可能|也许|能否', clause)):
            continue
        limits.extend(_ARRIVAL.findall(clause))
    if len(limits) != 1:
        return ''
    plain = re.sub(r'[ \t]', '', unquoted_request(advice))
    waits = [(start, end) for clause in re.split('[。；;！!\n]', plain)
             if not _OTHER_CLOCK.search(clause) and not _CONTEXT.search(clause)
             for start, end in _WAIT.findall(clause)]
    if len(waits) != 1:
        return ''
    ready, arrival = waits[0]
    gap = _minutes(arrival) - _minutes(ready)
    if gap <= 0 or _minutes(arrival) != _minutes(limits[0]):
        return ''
    return (f'按这份排程，{ready} 到 {arrival} 已经要等 {gap} 分钟。'
            f'只要 {arrival} 这个最早开始时间不变，再压缩前面的准备只会增加等待，不能让结束时间提前。')


def _elapsed_warning(clause):
    """A stated span between two clock readings, never a reconstructed schedule."""
    if _OTHER_CLOCK.search(clause):
        return ''
    for start, end, bound, number in _ELAPSED.findall(clause):
        elapsed = _minutes(end) - _minutes(start)
        reported = int(number)
        if elapsed <= 0 or elapsed == reported:
            continue
        if bound in ('至少', '最少') and elapsed > reported or bound in ('至多', '最多') and elapsed < reported:
            continue
        return f'按同一天的时刻计算，从 {start} 到 {end} 相隔 {elapsed} 分钟，请核对文中的“{bound}{number}分钟”。'
    return ''


def arithmetic_warning(text):
    """Identify an exact mismatch, without assuming the expression is applicable."""
    if not isinstance(text, str) or ('=' not in text and '＝' not in text and '分钟' not in text):
        return ''
    plain = _QUOTES.sub(' ', unquoted_request(text)).translate(_SYMBOLS)
    for clause in re.split(r'[。;；!\n！]', plain):
        if _CONTEXT.search(clause):
            continue
        if '分钟' in clause and (warning := _elapsed_warning(clause)):
            return warning
        for match in _TOTAL.finditer(clause):
            expression, reported, unit = match.groups()
            prefix = clause[:match.start()].rstrip()
            if re.search(r'[\da-zA-Z_.+*/%％÷^(-]$|\d,$', prefix):
                continue
            expr = re.sub(r'\s+', '', expression)
            if re.fullmatch(r'\d{4}-\d{1,2}-\d{1,2}', expr):
                continue
            try:
                result = calculate(expr)
            except ProviderError:
                continue
            if int(reported) != int(result):
                display = expr.replace('*', '×')
                return f'按原式计算，{display} 得到 {result}{unit}，与所写的 {reported}{unit} 不符。'
    return ''


# This check only adds a warning to the original Low reply, and never edits
# quoted material, creates evidence, or infers prices from a natural sentence.
_CAUTION = re.compile(
    r'原文|原回答|原题|引用|对方(?:说|写)|假设|有误|不对|不正确|算成|改为|修正|应改|误算|误答|反例|预测|预计|估计值|'
    r'大约|大概|估计|估算|近似|左右|四舍五入|取整|忽略小数|精确到|[≈≠≡<>≤≥%％~～]|'
    r'\b(?:approximately|roughly|rounded|rounding|assuming|incorrect|wrong|mistake|example|claimed|quote)\b', re.I)
_LEFT_MATH = re.compile(r'[-+/*().0-9 \t]{3,120}$')
_RIGHT_MATH = re.compile(
    r'[ \t]*(?P<amount>[-+]?[0-9]{1,18}(?:\.[0-9]{1,18})?)[ \t]*'
    r'(?P<unit>元|人|份|件|张|位|个|天|分钟|小时|次|本|米|千克|公斤|升)?[ \t]*(?=$|[，,、：:。!！]|\.(?!\d))')
_DATE_ONLY = re.compile(r'(?:19|20)[0-9]{2}[-/][0-9]{1,2}(?:[-/][0-9]{1,2})?')


def prose_calculation_warning(text):
    if not isinstance(text, str) or len(text) > 5000 or not any(c in text for c in ('=', '＝', '分钟')):
        return ''
    plain = _QUOTES.sub(' ', unquoted_request(text)).translate(_DIRECT_SYMBOLS)
    for sentence in re.split(r'[。;；!\n！]', plain):
        if _CONTEXT.search(sentence) or _CAUTION.search(sentence):
            continue
        if '分钟' in sentence and (warning := _elapsed_warning(sentence)):
            return warning
        for equal in re.finditer('=', sentence):
            start = max(0, equal.start() - 121)
            before = sentence[start:equal.start()]
            found = _LEFT_MATH.search(before)
            reported = _RIGHT_MATH.match(sentence, equal.end())
            if not found or not reported:
                continue
            prefix = sentence[max(0, start + found.start() - 20):start + found.start()].rstrip()
            if (re.search(r'[\da-zA-Z_.＋+*/%％÷^(=$¥￥€£×²³-]$|\d[,，]$', prefix, re.I)
                    or re.match(r'[,，]\d{3}', sentence[reported.end():])):
                continue
            expr = found[0].strip()
            compact = re.sub(r'[ \t]+', '', expr)
            if (not re.search(r'[\d)][+*/-]', compact) or _DATE_ONLY.fullmatch(compact)
                    or (re.fullmatch(r'\d{1,2}[-/]\d{1,2}', compact) and not reported['unit'])):
                continue
            try:
                result = calculate(expr, exact=True)
            except ProviderError:
                continue
            if Decimal(result) != Decimal(reported['amount']):
                unit = reported['unit'] or ''
                display = compact.replace('*', '×').replace('/', '÷')
                return f"按回复中的算式复算，{display} = {result}{unit}，与所写的 {reported['amount']}{unit} 不符。"
    return ''
