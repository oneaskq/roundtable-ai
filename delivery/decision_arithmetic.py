"""Use the same bounded arithmetic for structured evidence and exact totals in prose."""

import ast
import re
from decimal import Decimal, DivisionByZero, InvalidOperation, localcontext

from .decision_questions import unquoted_request
from .provider import ProviderError


def calculate(expression):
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
            value = visit(tree.body)
        return format(value.normalize(), 'f')
    except (ValueError, SyntaxError, TypeError, InvalidOperation, DivisionByZero, ZeroDivisionError, OverflowError):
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
_QUOTES = re.compile(r'‘[^’\n]*’|`[^`\n]*`')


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


def _elapsed_warning(clause):
    """A stated span between two clock readings, never a reconstructed schedule."""
    def minutes(clock):
        hour, minute = re.split('[:：]', clock)
        return int(hour) * 60 + int(minute)

    if _OTHER_CLOCK.search(clause):
        return ''
    for start, end, bound, number in _ELAPSED.findall(clause):
        elapsed = minutes(end) - minutes(start)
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
