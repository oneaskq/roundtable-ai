"""Bounded Excel intake with openpyxl. Never evaluate uploaded formulas."""
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from itertools import groupby
import re

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter, range_boundaries

from .office_archive import office_parts
from .source_parsers import SourceParseError, _bounded_text
from .sources import MAX_OFFICE_BYTES, MAX_SOURCE_CHARS
from .table_checks import check_shares, count_table


_SS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_MAIN = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'
_LIMIT = '请将工作簿拆分到 12 张工作表以内，每张表最多 1,500 行、64 列，总计最多 12,000 个单元格。'
_UNSUPPORTED = '无法安全读取此工作簿，请另存为标准 XLSX 文件。'


def _area(ref):
    x1, y1, x2, y2 = range_boundaries(ref)
    if not (1 <= x1 <= x2 <= 64 and 1 <= y1 <= y2 <= 1500):
        raise SourceParseError(_LIMIT)
    return (x2 - x1 + 1) * (y2 - y1 + 1)


def checked_book(raw, *, editing=False):
    if len(raw) > MAX_OFFICE_BYTES or not raw.startswith(b'PK\x03\x04'):
        raise SourceParseError('请选择不超过 8 MiB 的 XLSX 文件。')
    try:
        parts = office_parts(raw, lambda name: True)
        if not any(item.get('PartName') == '/xl/workbook.xml' and item.get('ContentType') == _MAIN
                   for item in parts['[Content_Types].xml']):
            raise SourceParseError(_UNSUPPORTED)
        if parts['xl/workbook.xml'].tag != _SS + 'workbook':
            raise SourceParseError(_UNSUPPORTED)
        count, n = 0, 0
        for name, root in parts.items():
            if editing and (name.startswith(('xl/drawings/', 'xl/charts/', 'xl/pivot', 'xl/slicers/',
                                             'xl/threadedComments/', '_xmlsignatures/'))
                            or root.find('.//' + _SS + 'extLst') is not None):
                raise SourceParseError('这份表包含复杂对象。为保留原有功能，暂时只支持读取。')
            if root.tag != _SS + 'worksheet':
                continue
            n += 1
            # openpyxl materializes merged ranges on load. Count those before
            # allocating anything, even if the declared dimensions are tiny.
            for kind in ('mergeCell', 'hyperlink'):
                for group in root.iter(_SS + kind):
                    count += _area(group.get('ref', ''))
            for row in root.iter(_SS + 'row'):
                if not 1 <= int(row.get('r', '0')) <= 1500:
                    raise SourceParseError(_LIMIT)
            for cell in root.iter(_SS + 'c'):
                ref = cell.get('r', '')
                if not re.fullmatch('[A-Z]{1,2}[1-9][0-9]{0,3}', ref):
                    raise SourceParseError(_LIMIT)
                count += _area(ref)
            if count > 12000 or n > 12:
                raise SourceParseError(_LIMIT)
        if not n or len(parts['xl/workbook.xml'].findall(f'{_SS}sheets/{_SS}sheet')) != n:
            raise SourceParseError(_UNSUPPORTED)
        book = load_workbook(BytesIO(raw), read_only=False, data_only=False, keep_links=False, rich_text=True)
        if len(book.worksheets) != n:
            raise SourceParseError(_UNSUPPORTED)
        return book
    except SourceParseError:
        raise
    except Exception:
        raise SourceParseError(_UNSUPPORTED) from None


def _hidden_columns(sheet):
    hidden = set()
    for col in sheet.column_dimensions.values():
        if col.hidden:
            hidden.update(range(max(1, col.min or 1), min(64, col.max or 64) + 1))
    return hidden


def _percent(cell):
    if type(cell.value) in (int, float) and re.fullmatch(r'0(?:\.0{1,8})?%', cell.number_format):
        digits = len(cell.number_format.partition('.')[2].rstrip('%'))
        n = Decimal(str(cell.value)) * 100
        if n.is_finite() and abs(n) < 10**16:
            shown = n.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
            return f'{shown}%'


def _cell_text(cell):
    v = cell.value
    if cell.data_type == 'f':
        return str(v) if isinstance(v, str) else '（数组公式，未计算）'
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if type(v) in (int, float) and '%' in cell.number_format:
        # Only show the calculated display for ordinary percent masks. Keep
        # the raw value for auditing and never interpret conditional masks.
        if shown := _percent(cell):
            return f'{v}（显示为 {shown}）'
        return f'{v}（百分比格式）'
    return str(v)


def _share_warning(visible, title, sheet_number):
    # Only one contiguous, fully visible table. Never infer a missing column
    # or denominator from hidden, unformatted or unevaluated values.
    if len(visible) < 4 or len(visible) != visible[-1][0] - visible[0][0] + 1:
        return None
    columns = sorted(visible[0][1])
    if any(row.keys() - visible[0][1].keys() for _, row in visible):
        return None
    rows = [[row.get(j, '') for j in columns] for _, row in visible]
    tally = count_table(rows, context=title)
    if tally and sum(tally.values) != tally.total:
        address = get_column_letter(columns[tally.column]) + str(visible[-1][0])
        return (f'第 {sheet_number} 张可见工作表的 {address}。分项相加为 {sum(tally.values)}，'
                f'合计写为 {tally.total}。请按原始资料核实分项与合计。', None)
    result = check_shares(rows, context=title)
    if result and result.issue:
        address = get_column_letter(columns[result.column - 1]) + str(visible[result.row - 1][0])
        return (f'第 {sheet_number} 张可见工作表的 {address}。{result.issue}',
                {'sheet': title, 'cell': address, 'before': result.before, 'after': result.after})
    return None


def extract_spreadsheet(raw):
    book = checked_book(raw)
    lines, titles, warnings = [], [], []
    hidden, formulas, count = 0, 0, 0
    try:
        for sheet in book.worksheets:
            if sheet.sheet_state != 'visible':
                hidden += 1
                continue
            columns = _hidden_columns(sheet)
            visible = []
            titles.append(sheet.title)
            lines.append('【工作表 ' + sheet.title.replace('【', '〖').replace('】', '〗') + '】')
            # Only visit instantiated cells, never the entire bounding box of
            # a sparse worksheet. Cell references are retained for verification.
            for i, row in groupby(sorted(sheet._cells.items()), key=lambda entry: entry[0][0]):
                if sheet.row_dimensions.get(i) and sheet.row_dimensions[i].hidden:
                    continue
                values, row_values = [], {}
                for (_, j), cell in row:
                    if j in columns or cell.value in (None, ''):
                        continue
                    text = _cell_text(cell).replace('\n', '↵').replace('\r', '').replace('\t', ' ')
                    value = get_column_letter(j) + str(i) + ' ' + text.replace('【', '〖').replace('】', '〗')
                    count += len(value) + 1
                    if count > MAX_SOURCE_CHARS:
                        raise SourceParseError('工作簿可见内容超过 12,000 字符，请拆分后再试。')
                    formulas += int(cell.data_type == 'f')
                    values.append(value)
                    row_values[j] = _percent(cell) or text
                if values:
                    lines.append('\t'.join(values))
                    visible.append((i, row_values))
            if warning := _share_warning(visible, sheet.title, len(titles)):
                warnings.append(warning)
        if not count:
            raise SourceParseError('没有读到可见的单元格，请检查工作表或改传 CSV。')
        return _bounded_text('\n'.join(lines)), {
            'sheets': titles, 'hidden_sheet_count': hidden, 'formula_count': formulas,
            'share_suggestions': [suggestion for _, suggestion in warnings[:3] if suggestion],
            'scope': f'读取 {len(titles)} 张可见工作表的单元格和地址，跳过隐藏表、隐藏行列及图表。'
                     f'检测到 {formulas} 个公式，仅展示公式文字，不执行或核实计算结果。'
                     + ''.join(message for message, _ in warnings[:3])}
    finally:
        book.close()
