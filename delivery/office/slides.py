"""Compose editable PowerPoint objects. Audit the saved file, not the outline."""
from dataclasses import dataclass
from io import BytesIO
from math import ceil
import re

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt

from workspace.presentation_sources import extract_presentation
from workspace.source_parsers import SourceParseError

from .content import FormatError, canonical, width


_DARK, _GREEN, _PALE, _GOLD = '113541', '075F5A', 'F5F8F5', 'F6B85D'
_W, _H, _AREA = 960, 540, 842


def _line_count(text, size, length):
    # Reserve margin for font substitution, line-breaking and wide Latin letters.
    limit = max(1, length / (size * .59))
    return sum(max(1, ceil(width(row) / limit)) for row in text.expandtabs(4).split('\n'))


def _balanced(text, size, area):
    """Prefer two natural phrases to a dangling few characters on line two."""
    if '\n' in text or _line_count(text, size, area) != 2:
        return text
    choices = []
    total = width(text)
    for cut, char in enumerate(text[:-1], 1):
        if char not in '，。！？：；、,;: ' or text[cut] in '，。！？：；、,;: ':
            continue
        a, b = text[:cut].rstrip(), text[cut:].lstrip()
        if not b or not a or max(_line_count(v, size, area) for v in (a, b)) > 1:
            continue
        if min(width(a), width(b)) >= total * .27:
            choices.append((abs(width(a) - width(b)) + (14 if char == ' ' else 0), a, b))
    if not choices:
        return text
    _, a, b = min(choices)
    return a + '\n' + b


def _frame(frame, text, size, color, bold=False, align=PP_ALIGN.LEFT):
    frame.clear()
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.margin_top = frame.margin_bottom = frame.margin_left = frame.margin_right = 0
    for i, line in enumerate(text.split('\n')):
        p = frame.add_paragraph() if i else frame.paragraphs[0]
        p.alignment = align
        p.line_spacing = Pt(size * 1.36)
        p.space_after = p.space_before = Pt(0)
        run = p.add_run()
        run.text = line
        run.font.name = 'Microsoft YaHei'
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = RGBColor.from_string(color)
        east = OxmlElement('a:ea')
        east.set('typeface', 'Microsoft YaHei')
        run._r.get_or_add_rPr().append(east)


def _text(slide, name, x, y, w, h, value, size, color, bold=False, align=PP_ALIGN.LEFT):
    shape = slide.shapes.add_textbox(Pt(x), Pt(y), Pt(w), Pt(h))
    shape.name = name
    _frame(shape.text_frame, value, size, color, bold, align)


def _bar(slide, x, y, w, h, color):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Pt(x), Pt(y), Pt(w), Pt(h))
    shape.line.fill.background()
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(color)
    shape.shadow.inherit = False


def _slide(deck, color):
    if len(deck.slides) >= 60:
        raise FormatError('PowerPoint 超过 60 页，请精简后拆分成两份。')
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(color)
    return slide


def _cover(deck, title, subtitle):
    slide = _slide(deck, _DARK)
    fs = next((n for n in (52, 46, 40, 36, 32) if _line_count(title, n, _AREA) == 1), None)
    if not fs:
        fs = next((n for n in (46, 40, 36, 32) if _line_count(title, n, _AREA) <= 2), None)
    if not fs:
        raise FormatError('封面标题过长，请缩短到两行以内。')
    # Center the title group as a whole rather than stretching each gap.
    title_h = _line_count(title, fs, _AREA) * fs * 1.36 + 12
    subtitle_h = 32 * _line_count(subtitle, 22, _AREA) + 12 if subtitle else 0
    top = (_H - title_h - subtitle_h - (23 if subtitle else 0)) / 2
    _bar(slide, 59, top - 39, 57, 6, _GOLD)
    _text(slide, '主标题', 59, top, _AREA, title_h, _balanced(title, fs, _AREA), fs, 'FFFFFF', True)
    if subtitle:
        _text(slide, '副标题', 59, top + title_h + 23, _AREA, subtitle_h,
              _balanced(subtitle, 22, _AREA), 22, 'CDE4DF')
    _bar(slide, 59, 475, _AREA, 1, '498083')


def _section_list(doc):
    title, items = '', []
    for b in doc:
        if b.kind == 'break' or (b.kind == 'heading' and b.level <= 2):
            if title or items:
                yield title, items
            title, items = b.text, []
        else:
            items.append(b)
    if title or items:
        yield title, items


@dataclass
class _Piece:
    height: float
    size: int
    text: str = ''
    rows: tuple = ()
    bold: bool = False
    widths: tuple = ()
    heights: tuple = ()


def _table_sizes(rows):
    if len(rows[0]) > 7 or len(rows) > 80:
        raise FormatError('幻灯片表格最多 7 列、80 行。请只放关键数据，明细改用 Excel。')
    weights = [min(26, max(7, max(width(cell) for cell in column))) for column in zip(*rows)]
    widths = [_AREA * w / sum(weights) for w in weights]
    short = len(widths) <= 4 and len(rows) <= 4 and all(
        _line_count(cell, 24, w - 30) == 1 for row in rows for cell, w in zip(row, widths))
    size = 24 if short else 19 if len(widths) <= 4 else 17
    heights = [max(_line_count(cell, size, w - 26) for cell, w in zip(row, widths)) * size * 1.36
               + (32 if short else 17)
               for row in rows]
    return widths, size, heights


def _pieces(items, space):
    for b in items:
        if b.kind == 'table':
            # Split large tables only between rows, repeating their real headers.
            widths, size, heights = _table_sizes(b.rows)
            start, current = 1, heights[0]
            if current > space:
                raise FormatError('表头过长，请缩短表头或减少列数。')
            for i, h in enumerate(heights[1:], 1):
                if h + heights[0] > space:
                    raise FormatError('表格内容过长，请缩短单元格文字或减少列数。')
                if current + h > space:
                    yield _Piece(current, size, rows=(b.rows[0], *b.rows[start:i]), widths=tuple(widths),
                                 heights=(heights[0], *heights[start:i]))
                    start, current = i, heights[0]
                current += h
            yield _Piece(current, size, rows=(b.rows[0], *b.rows[start:]), widths=tuple(widths),
                         heights=(heights[0], *heights[start:]))
        elif b.text:
            size = 24 if b.kind == 'heading' else 20 if b.kind == 'code' else 22
            highlight = False
            value = b.text
            if b.kind in ('body', 'item') and len(items) <= 4:
                if len(items) == 1 and _line_count(value, 34, _AREA) <= 3:
                    size, highlight = 34, True
                elif len(items) <= 3 and re.fullmatch(r'(?:• )?[\d ÷%/×=.\-+％]+', value) and width(value) <= 30:
                    size, highlight = 38, True
                elif _line_count(value, 25, _AREA) == 1:
                    size = 25
                value = _balanced(value, size, _AREA)
            height = _line_count(value, size, _AREA) * 1.36 * size + 9
            if height > space:
                raise FormatError('单个段落放不下一页，请拆成多个短段或要点。')
            yield _Piece(height, size, text=value, bold=highlight or b.kind == 'heading')


def _table(slide, y, piece):
    widths, size, heights = piece.widths, piece.size, piece.heights
    shape = slide.shapes.add_table(len(heights), len(widths), Pt(59), Pt(y), Pt(_AREA), Pt(piece.height))
    table = shape.table
    for column, w in zip(table.columns, widths):
        column.width = Pt(w)
    numeric = {j for j in range(len(widths)) if len(piece.rows) > 1 and all(
        re.fullmatch(r'[-+]?[0-9][0-9.,]*[%％]?', row[j]) for row in piece.rows[1:])}
    for i, row in enumerate(piece.rows):
        table.rows[i].height = Pt(heights[i])
        for j, value in enumerate(row):
            cell = table.cell(i, j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string(_GREEN if i == 0 else 'E3EFEC' if i % 2 else 'FFFFFF')
            cell.margin_left = cell.margin_right = Pt(12)
            cell.margin_top = cell.margin_bottom = Pt(4)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            rate = j in numeric and value.endswith(('%', '％'))
            _frame(cell.text_frame, value, size, _GREEN if rate else _DARK if i else 'FFFFFF', i == 0 or rate,
                   PP_ALIGN.RIGHT if j in numeric else PP_ALIGN.LEFT)


def _write_section(deck, title, items):
    n = _line_count(title, 33, _AREA)
    if n > 2:
        raise FormatError('单页标题请缩短到两行，长说明改放在正文。')
    start = (100 + n * 46) if title else 76
    space = 466 - start
    pages, used = [[]], 0
    for part in _pieces(items, space):
        if used + part.height > space:
            pages.append([])
            used = 0
        pages[-1].append(part)
        used += part.height + 12
    for page in pages:
        slide = _slide(deck, _PALE)
        _bar(slide, 59, 43, 44, 5, _GREEN)
        if title:
            _text(slide, '页标题', 59, 65, _AREA, n * 46 + 9, title, 33, _DARK, True)
        height = sum(p.height for p in page)
        gap = min(29, max(12, (space - height) / max(1, len(page) + 1)))
        y = start + (space - height - gap * max(0, len(page)-1)) * .39
        for i, piece in enumerate(page):
            if piece.rows:
                _table(slide, y, piece)
            else:
                _text(slide, f'正文 {i+1}', 59, y, _AREA, piece.height, piece.text, piece.size,
                      _GREEN if piece.bold else _DARK, piece.bold)
            y += piece.height + gap
        _bar(slide, 59, 492, 777, 1, 'BAD3CE')
        _text(slide, '页码', 847, 473, 54, 35, f'{len(deck.slides):02d}', 16, _GREEN, True, PP_ALIGN.RIGHT)


def slides(document, *, required_slides=None, figures=None):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Pt(_W), Pt(_H)
    deck.core_properties.author = ''
    deck.core_properties.last_modified_by = ''
    deck.core_properties.comments = ''
    for i, (title, items) in enumerate(_section_list(document)):
        if (i == 0 and title and len(items) <= 1 and
                (not items or items[0].kind == 'body' and _line_count(items[0].text, 22, _AREA) <= 3)):
            _cover(deck, title, items[0].text if items else '')
        else:
            _write_section(deck, title, items)
    output = BytesIO()
    deck.save(output)
    raw = output.getvalue()
    try:
        text, info = extract_presentation(raw, all_checks=True)
    except SourceParseError as error:
        raise FormatError('生成的演示稿无法回读。' + str(error)) from None
    if info['slide_count'] != len(deck.slides) or info['layout_review'] != 'SlideAudit':
        raise FormatError('未能完成 PowerPoint 页数与版式检查，请减少单页对象数量。')
    if required_slides is not None and info['slide_count'] != required_slides:
        raise FormatError(f"要求含封面共 {required_slides} 页，实际排版后为 {info['slide_count']} 页。"
                          "请调整标题和每页内容长度，保留要求的要点。")
    # Ignore only extractor-inserted page labels. Keep the original order.
    flat = canonical(re.sub(r'(?m)^【第 \d+ 页】$', '', text))
    start = 0
    for block in document:
        for part in block.parts():
            target = canonical(part)
            if not target:
                continue
            position = flat.find(target, start)
            if position < 0:
                raise FormatError('PowerPoint 回读时有文字缺失或顺序变化，请精简页面。')
            start = position + len(target)
    for hint in info['presentation_checks']:
        if hint['kind'] in ('percentage', 'small_text', 'outside', 'overlap'):
            raise FormatError(f"第 {hint['slide']} 页。{hint['message']}")
    if figures is not None:
        from .comparison import presentation_figures
        figures.extend(presentation_figures(text))
    hints = ' '.join(f"第 {c['slide']} 页，{c['message']}" for c in info['presentation_checks'][:2])
    detail = (f"回读 {len(deck.slides)} 页，核对文字和表格顺序。SlideAudit 与逐页规则共 "
              f"{info['presentation_check_count']} 条提示，未核对实际放映效果。")
    if required_slides:
        detail += f'符合含封面共 {required_slides} 页的要求。'
    return raw, detail + hints
