"""Recalculate only clearly labelled, complete count/share tables."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re


_COUNT = {'人数', '人次', '票数', '数量', '份数', '样本数', '问卷数'}
_SHARE = {'占比', '比例', '百分比', '人数占比', '票数占比', '数量占比'}
_TOTAL = {'合计', '总计'}
_UNITS = re.compile(r'\s*[（(]\s*(人次|人|票|份|个|项|次|%|％)\s*[）)]$')
_SKIP = re.compile(r'多选|加权|权重|调整|尾差|修约|反例|错误|误写|有误|纠错|改错|weighted|multiple choice', re.I)


@dataclass(frozen=True)
class ShareCheck:
    count: int
    # Positions include the header and start at one. No user-authored names,
    # row labels or other cells belong in a system-generated check message.
    row: int = 0
    column: int = 0
    issue: str = ''
    before: str = ''
    after: str = ''


@dataclass(frozen=True)
class CountTable:
    column: int
    share: int | None
    values: tuple
    total: int


def _header(value):
    clean = value.strip()
    unit = _UNITS.search(clean)
    if unit:
        name = clean[:unit.start()].strip()
        if name in (_SHARE if unit[1] in '%％' else _COUNT):
            return name
    return clean


def has_measures(rows):
    return bool(rows and any(_header(cell) in _COUNT | _SHARE for cell in rows[0]))


def count_table(rows, *, context=''):
    """Read a single labelled count column independently of the percentage calculation."""
    if len(rows) < 4 or len(rows[0]) < 2 or _SKIP.search(context):
        return None
    headers = [_header(s) for s in rows[0]]
    counts = [i for i, name in enumerate(headers) if name in _COUNT]
    shares = [i for i, name in enumerate(headers) if name in _SHARE]
    if len(counts) != 1 or not counts[0]:
        return None
    if any(len(row) != len(headers) or any(_SKIP.search(s) for s in row) for row in rows):
        return None
    names = [row[0].strip() for row in rows[1:]]
    if (names[-1] not in _TOTAL or not all(names) or len(names) != len(set(names))
            or any(re.search('小计|总计|合计', name) for name in names[:-1])):
        return None
    raw = [row[counts[0]].strip() for row in rows[1:]]
    if any(not re.fullmatch(r'0|[1-9][0-9]{0,8}', v) for v in raw):
        return None
    return CountTable(counts[0], shares[0] if len(shares) == 1 and shares[0] else None,
                      tuple(map(int, raw[:-1])), int(raw[-1]))


def check_shares(rows, *, context=''):
    """Return None if we cannot establish a single unambiguous denominator."""
    table = count_table(rows, context=context)
    if not table or table.share is None or not table.total or sum(table.values) != table.total:
        return None
    values, total, rates = table.values, table.total, []
    for row in rows[1:]:
        rate = re.fullmatch(r'([0-9]{1,3}(?:\.[0-9]{1,4})?) *[%％]', row[table.share].strip())
        if not rate:
            return None
        rates.append(Decimal(rate[1]))
    if rates.pop() != 100:
        return None
    expected = [(Decimal(n) * 100 / total).quantize(rate, rounding=ROUND_HALF_UP)
                for n, rate in zip(values, rates)]
    # Some reports allocate the last rounding unit to one row to make 100%.
    # Accept this only when it accounts for the entire rounding discrepancy.
    if (sum(rates) == 100 and sum(abs(a - b) for a, b in zip(expected, rates)) == abs(sum(expected) - 100)
            and all(a == b or n > 0 and abs(a - b) <= Decimal(1).scaleb(b.as_tuple().exponent)
                    for a, b, n in zip(expected, rates, values))):
        return ShareCheck(len(values))
    for index, (actual, correct) in enumerate(zip(rates, expected)):
        if actual != correct:
            part = values[index]
            return ShareCheck(len(values), index + 2, table.share + 1,
                              f'按表内合计复算，{part} ÷ {total} 为 {correct}%，表中写的是 {actual}%。'
                              '请核对分项、合计和占比。', f'{actual}%', f'{correct}%')
    return ShareCheck(len(values))
