"""Produce inert, typed Excel worksheets and verify them with another library."""
import csv
from datetime import datetime
from decimal import Decimal
from io import BytesIO, StringIO
from math import isclose, ceil
import re

from openpyxl import load_workbook
from xlsxwriter import Workbook

from .content import FormatError, blocks, clean, width


_NUMBER = re.compile(r'-?(?:0|[1-9]\d*)(?:\.\d+)?%?', re.ASCII)
_ID = re.compile(r'编号|学号|序号|考号|身份证|电话|手机|邮编|邮政编码|卡号|账号|代码|编码|(?:\bid\b|phone|code|zip)', re.I)


def typed_cell(value, header=''):
    # Preserve identifiers and decimal strings Excel would silently round.
    # In particular, never treat text starting with '=' as a formula.
    if not _ID.search(header) and len(value) <= 17 and _NUMBER.fullmatch(value):
        n = Decimal(value.removesuffix('%'))
        if len(n.as_tuple().digits) <= 15:
            if value.endswith('%'):
                return float(n / 100), 'percent'
            return float(n), 'number'
    return value, 'text'


def grid(content, delimiter=','):
    try:
        rows = [row for row in csv.reader(StringIO(clean(content).lstrip('\ufeff'), newline=''),
                                          delimiter=delimiter, strict=True) if row]
    except csv.Error:
        raise FormatError('表格含有未正确引用的逗号或换行，请修复 CSV。') from None
    if not rows or any(len(row) != len(rows[0]) for row in rows):
        raise FormatError('表格为空或行列数不一致。')
    if len(rows) > 1500 or len(rows[0]) > 64 or len(rows) * len(rows[0]) > 12000:
        raise FormatError('单表最多 1,500 行、64 列及 12,000 个单元格，请拆分。')
    if not any(v.strip() for v in rows[0]):
        raise FormatError('表格第一行需要列名。')
    return rows


def pasted_table(content):
    """One explicitly supplied table. Never drop surrounding prose or another table."""
    content = clean(content).strip('\n')
    if re.search(r'(?m)^[ \t]*\|?[-: ]+\|[-: |]+\s*$', content):
        parts = blocks(content)
        if len(parts) != 1 or parts[0].kind != 'table':
            raise FormatError('请只保留一个 Markdown 表格，删除表格前后的说明和其他表格。')
        rows = parts[0].rows
    else:
        header = content.split('\n', 1)[0]
        rows = grid(content, '\t' if '\t' in header else ',')
        if len(rows[0]) < 2:
            raise FormatError('请粘贴一个 Markdown 表格，或用英文逗号或制表符分隔各列。')
    out = StringIO(newline='')
    csv.writer(out, lineterminator='\n').writerows(rows)
    return out.getvalue()


def workbook(rows):
    ncols = len(rows[0])
    output = BytesIO()
    wb = Workbook(output, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
    wb.set_properties({'created': datetime(2000, 1, 1)})
    sheet = wb.add_worksheet('数据')
    sheet.hide_gridlines(2)
    sheet.freeze_panes(1, 0)
    sheet.set_paper(9)  # A4
    sheet.center_horizontally()
    sheet.fit_to_pages(1, 0)
    sheet.repeat_rows(0)
    sheet.set_tab_color('#116E68')
    if len(rows) > 1:
        sheet.autofilter(0, 0, len(rows)-1, ncols-1)
    base = {'font_name': 'Microsoft YaHei', 'font_size': 11, 'valign': 'vcenter', 'text_wrap': True,
            'indent': 1, 'align': 'left'}
    head = wb.add_format({**base, 'bg_color': '#155D59', 'font_color': '#FFFFFF', 'bold': True})
    formats = {}
    for parity, bg in enumerate(('#F0F6F5', '#FFFFFF')):
        for name, number in (('number', 'General'), ('text', '@')):
            formats[parity, name] = wb.add_format({**base, 'font_color': '#142F37', 'bg_color': bg,
                                                   'align': 'left' if name == 'text' else 'right',
                                                   'num_format': number})
    widths = []
    for col, values in enumerate(zip(*rows)):
        best = max(max(map(width, v.split('\n'))) + (9 if i == 0 else 6) for i, v in enumerate(values))
        widths.append(max(16 if ncols <= 5 else 13, min(56, best)))
        sheet.set_column(col, col, widths[-1])
    if sum(widths) > 80:
        sheet.set_landscape()
    expected = []
    for i, row in enumerate(rows):
        vals = []
        lines = 1
        for j, value in enumerate(row):
            lines = max(lines, sum(max(1, ceil(width(s) / (widths[j] - (8 if i == 0 else 5))))
                                   for s in value.split('\n')))
            cell, kind = typed_cell(value, rows[0][j]) if i else (value, 'text')
            if kind == 'percent':
                precision = len(value[:-1].partition('.')[2])
                kind = '0' + ('.' + '0' * precision if precision else '') + '%'
                if (i % 2, kind) not in formats:
                    formats[i % 2, kind] = wb.add_format({**base, 'font_color': '#075F5A', 'align': 'right',
                        'bg_color': '#FFFFFF' if i % 2 else '#F0F6F5', 'num_format': kind})
            fmt = formats[i % 2, kind] if i else head
            if cell == '':
                status = sheet.write_blank(i, j, None, fmt)
            elif kind == 'text':
                status = sheet.write_string(i, j, cell, fmt)
            else:
                status = sheet.write_number(i, j, cell, fmt)
            if status != 0:
                raise FormatError(f'Excel 第 {i+1} 行第 {j+1} 列写入失败。')
            vals.append(cell)
        if lines > 19:
            raise FormatError(f'第 {i+1} 行文字过长，可能被 Excel 截断，请拆行。')
        sheet.set_row(i, (14 if not i else 8) + 19 * lines)
        expected.append(vals)
    wb.close()
    raw = output.getvalue()
    read = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        for cells, row in zip(read.active.iter_rows(), expected, strict=True):
            for cell, value in zip(cells, row, strict=True):
                matched = (isinstance(cell.value, (float, int)) and isclose(cell.value, value, rel_tol=1e-14)
                           if isinstance(value, float) else cell.value == value or value == '' and cell.value is None)
                if cell.data_type == 'f' or not matched:
                    raise FormatError('Excel 回读值与源表不一致，请检查单元格内容。')
    finally:
        read.close()
    return raw, f'用 openpyxl 核对了 {len(rows)} 行、{ncols} 列。公式样式的输入保留为文字，未执行公式。'
