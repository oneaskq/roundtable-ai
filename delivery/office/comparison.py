"""Compare narrowly scoped, labelled measures on the verified export inputs."""
from collections import defaultdict
from decimal import Decimal
import re

from openpyxl.utils import get_column_letter

from workspace.survey_figures import LABELS, SAMPLE_ONLY, UNSAFE, percent, prose_figures, school_claim
from workspace.table_checks import count_table, check_shares


def _paragraph(text, location):
    claim = school_claim(text)
    if claim:
        yield '全校', None, None, claim, location
    yield from prose_figures(text, location)


def document_figures(fmt, text, tables, document=()):
    if UNSAFE.search(text):
        return
    if fmt not in ('XLSX', 'PPTX'):
        for index, block in enumerate(document, 1):
            if block.kind in ('body', 'item', 'heading'):
                yield from _paragraph(block.text, f'{fmt} 稿件第 {index} 段')
    for index, rows in enumerate(tables, 1):
        table = count_table(rows, context=text)
        if not table or not table.total or sum(table.values) != table.total:
            continue
        shares = check_shares(rows, context=text)
        for pos, count in enumerate(table.values, 2):
            label = rows[pos-1][0].strip()
            if label not in LABELS:
                continue
            rate = rows[pos-1][table.share].strip().rstrip('%％').strip() if shares and not shares.issue else None
            column = (table.share if rate else table.column) + 1
            if fmt == 'XLSX':
                address = get_column_letter(table.column+1) + str(pos)
                if rate:
                    address += '、' + get_column_letter(column) + str(pos)
            else:
                address = f'第 {index} 张表第 {pos} 行第 {column} 列'
            yield label, count, table.total, rate, f'{fmt} {address}'


def presentation_figures(readback):
    if UNSAFE.search(readback):
        return
    for num, content in re.findall(r'(?ms)^【第 (\d+) 页】\n(.*?)(?=^【第 \d+ 页】|\Z)', readback):
        yield from _paragraph(content, f'PPTX 第 {num} 页')


def _different(left, right):
    _, n, total, rate, _ = left
    _, other, denominator, share, _ = right
    if n is not None and other is not None:
        if (n, total) != (other, denominator):
            return True
        # Independent table checks allow a final rounding adjustment.
        return False
    if n is not None and share:
        return percent(n, total, share) != Decimal(share)
    if other is not None and rate:
        return percent(other, denominator, rate) != Decimal(rate)
    if rate and share:
        # Allow different display precision without treating 33.3 and 33.33 as a conflict.
        a, b = Decimal(rate), Decimal(share)
        return abs(a-b) > abs(Decimal(1).scaleb(a.as_tuple().exponent) -
                              Decimal(1).scaleb(b.as_tuple().exponent)) / 2
    return False


def _describe(item):
    _, n, total, rate, place = item
    values = ([f'{n}/{total}'] if n is not None else []) + ([f'{rate}%'] if rate else [])
    return f'{place} 为 ' + '、'.join(values)


def compare_figures(outputs, request_text):
    """Report only cross-source comparisons. Ambiguous repeated metrics are never merged."""
    if UNSAFE.search(request_text):
        return []
    grouped = defaultdict(lambda: defaultdict(list))
    for item in prose_figures(request_text, '原要求'):
        grouped[item[0]]['goal'].append(item)
    for out in outputs:
        for item in out.figures:
            grouped[item[0]][out.fmt].append(item)
    results = []
    claims = grouped.pop('全校', {})
    if claims and SAMPLE_ONLY.search(request_text):
        places = '、'.join(_describe(items[0]) for items in claims.values())
        results.append({'status': 'failed', 'detail': f'{places}，结论写成了全校比例。'
                        '原要求只允许描述受访样本，请写清调查范围，不要推断全校。'})
    for label, files in grouped.items():
        if len(files) < 2:
            continue
        if any(any(_different(items[0], row) for row in items[1:]) for items in files.values()):
            results.append({'status': 'not_run', 'detail': f'「{label}」有多个数值，未自动合并不同口径，请核对分组。'})
            continue
        points = [next((x for x in items if x[1] is not None), items[0]) for items in files.values()]
        conflict = any(_different(a, b) for i, a in enumerate(points) for b in points[i+1:])
        detail = f'「{label}」' + ('数据冲突。' if conflict else '已核对。') + '，'.join(map(_describe, points)) + '。'
        if conflict:
            detail += '请按原始资料核实分子、分母和统计口径，勿直接删掉数据或猜测数值。'
        results.append({'status': 'failed' if conflict else 'passed', 'detail': detail,
                        'measure': label, 'sources': list(files)})
    return results


def check_repair(original, report, bundle):
    """A missing comparison cannot resolve an earlier contradiction."""
    if not original or not report.get('passed'):
        return

    def fail(detail):
        report['checks'].append({'path': '', 'status': 'failed', 'check': '修订稿数据复核', 'detail': detail})
        report['passed'] = False
        report.pop('exports', None)

    # The new draft has already passed format and arithmetic checks. Ensure
    # the previously failing field was actually present and recalculated.
    for check in original.get('checks', ()):
        retry = check.get('table_retry')
        if not retry:
            continue
        from .exports import _source
        from .content import blocks
        from .spreadsheet import grid
        fmt, number = retry['format'], retry['number']
        source, _ = _source(bundle['files'], fmt)
        text = source['content']
        tables = [grid(text)] if fmt == 'XLSX' else [b.rows for b in blocks(text) if b.kind == 'table']
        verify = check_shares if retry['measure'] == 'share' else count_table
        if number > len(tables) or not verify(tables[number - 1], context=text):
            field = '占比' if retry['measure'] == 'share' else '合计'
            fail(f'{fmt} 修订稿第 {number} 张表无法再次复算{field}。请保留对应的表头、分项和合计，核实统计口径。')
    for item in original.get('comparisons', ()):
        label = item.get('measure')
        if item.get('status') != 'failed' or not label:
            continue
        if any(row.get('measure') == label and row.get('status') == 'passed'
               and set(item['sources']) <= set(row['sources']) for row in report.get('comparisons', ())):
            continue
        sources = '、'.join('原要求' if s == 'goal' else s for s in item['sources'])
        detail = f'修订稿中无法再次对照{sources}的「{label}」数据。请保留可核对的指标、人数和统计口径。'
        fail(detail)
