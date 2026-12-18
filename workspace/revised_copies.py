"""Owner-authorized single edits. Return a new file and leave the source alone."""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import re

from .office_archive import office_parts
from .source_parsers import SourceParseError, _docx
from .sources import MAX_OFFICE_BYTES


_MISMATCH = '修改后回读内容与预期不一致，已停止下载。请保留原稿。'
_NO_MATCH = '找不到唯一的原文。请从预览中复制更完整的文字，不能跨段或跨单元格。'


def _change(data):
    old, new = data.get('before'), data.get('after')
    if (not old or not old.strip() or not new or not new.strip() or old == new
            or max(len(old), len(new)) > 400 or re.search(r'[\x00-\x1f\x7f]', old + new)):
        raise SourceParseError('请填写不同的单行原文和新内容，每项最多 400 字。')
    return old, new


def _one(text, old, new):
    pos = text.find(old)
    if pos < 0 or text.rfind(old) != pos:
        raise SourceParseError(_NO_MATCH)
    return text[:pos] + new + text[pos + len(old):]


def _replace_runs(runs, old, new, *, word=False):
    """Preserve styles on both sides, inheriting the first matched run's style."""
    text = ''.join(run.text for run in runs)
    start = text.find(old)
    if start < 0:
        return False
    end, cursor = start + len(old), 0
    for run in runs:
        value = run.text
        stop = cursor + len(value)
        if stop > start and cursor < end:
            if word and any(node.tag.split('}')[-1] not in ('t', 'rPr') for node in run._r):
                raise SourceParseError('该处文字含有特殊对象，请改选普通文字。')
            run.text = (value[:max(0, start-cursor)] + (new if cursor <= start else '')
                        + value[max(0, end-cursor):])
        cursor = stop
    return True


def _word(raw, source, data):
    from docx import Document
    from docx.text.paragraph import Paragraph
    old, new = _change(data)
    expected = _one(source.content, old, new)
    parts = office_parts(raw, lambda name: name in ('word/settings.xml', 'word/document.xml'))
    ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    if ('word/settings.xml' in parts and parts['word/settings.xml'].find(ns+'documentProtection') is not None
            or any(parts['word/document.xml'].find('.//'+ns+tag) is not None for tag in ('ins','del','moveFrom','moveTo'))):
        raise SourceParseError('这份 Word 文档有保护或修订记录，请先在原应用里处理。')
    doc = Document(BytesIO(raw))
    for node in doc.element.body.xpath('.//w:p'):
        paragraph = Paragraph(node, doc)
        if old in paragraph.text and _replace_runs(paragraph.runs, old, new, word=True):
            break
    else:
        raise SourceParseError(_NO_MATCH)
    output = BytesIO()
    doc.save(output)
    result = output.getvalue()
    if _docx(result)[0] != expected:
        raise SourceParseError(_MISMATCH)
    return result, 'python-docx'


def _text_frames(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _text_frames(shape.shapes)
        elif shape.has_text_frame:
            yield shape, shape.text_frame
        elif shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    yield shape, cell.text_frame


def _slide_texts(raw):
    from .presentation_sources import _blocks, _P, _ordered_slides, _read_parts
    values = []
    for slide in _ordered_slides(_read_parts(raw)):
        values.append('\n'.join(s for s in _blocks(slide.find(f'{_P}cSld/{_P}spTree')) if s.strip()))
    return values


def _ppt(raw, source, data, executable):
    from pptx import Presentation
    from .officecli import edit_slide
    old, new = _change(data)
    if not re.fullmatch('[1-9][0-9]?', data.get('slide', '')):
        raise SourceParseError('请选择要修改的页码。')
    number = int(data['slide'])
    deck = Presentation(BytesIO(raw))
    if number > len(deck.slides):
        raise SourceParseError('演示稿中没有该页。')
    slide = deck.slides[number - 1]
    if slide._element.get('show') in ('0', 'false', 'off'):
        raise SourceParseError('请只选择可见页面。')
    expected = _slide_texts(raw)
    expected[number - 1] = _one(expected[number - 1], old, new)
    # Only precomputed numeric corrections with literal operands can reach the
    # optional command-line backend. Other changes remain in process.
    approved = any(c.get('slide') == number and c.get('kind') == 'percentage'
                   and c.get('suggestion') == {'before': old, 'after': new}
                   for c in source.metadata.get('presentation_checks', ()))
    tool, result = 'python-pptx', None
    for shape, frame in _text_frames(slide.shapes):
        for paragraph in frame.paragraphs:
            if old not in paragraph.text:
                continue
            if (executable and approved and shape.has_text_frame
                    and any(s.shape_id == shape.shape_id for s in slide.shapes)
                    and re.fullmatch(r'[0-9 /÷／=＝.%％]+', old + new)):
                result = edit_slide(executable, raw, number, shape.shape_id, old, new)
                tool = 'OfficeCLI'
            elif _replace_runs(paragraph.runs, old, new):
                out = BytesIO()
                deck.save(out)
                result = out.getvalue()
            break
        if result:
            break
    if not result:
        raise SourceParseError(_NO_MATCH)
    if _slide_texts(result) != expected:
        raise SourceParseError(_MISMATCH)
    # Do not drop or change notes, including notes on unselected/hidden pages.
    copy = Presentation(BytesIO(result))
    for original, revised in zip(deck.slides, copy.slides, strict=True):
        if original.has_notes_slide != revised.has_notes_slide:
            raise SourceParseError(_MISMATCH)
        if original.has_notes_slide:
            left = original.notes_slide.notes_text_frame
            right = revised.notes_slide.notes_text_frame
            if getattr(left, 'text', '') != getattr(right, 'text', ''):
                raise SourceParseError(_MISMATCH)
    return result, tool


def _new_value(cell, text):
    if cell.data_type == 'b':
        if text.upper() not in ('TRUE', 'FALSE'):
            raise SourceParseError('布尔值请填写 TRUE 或 FALSE。')
        return text.upper() == 'TRUE'
    if cell.data_type == 'n':
        numeric = text.strip()
        if '%' in cell.number_format and not numeric.endswith('%'):
            raise SourceParseError('百分比单元格请写明百分号，例如 75%。')
        if '%' not in cell.number_format and numeric.endswith('%'):
            raise SourceParseError('这是普通数值单元格，请输入数字。')
        try:
            if not re.fullmatch(r'-?[0-9]{1,15}(?:\.[0-9]{1,15})?%?', numeric):
                raise InvalidOperation
            n = Decimal(numeric.removesuffix('%'))
            if len(n.as_tuple().digits) > 15:
                raise InvalidOperation
            return float(n / 100 if numeric.endswith('%') else n)
        except InvalidOperation:
            raise SourceParseError('数值单元格请输入最多 15 位有效数字。') from None
    if cell.data_type != 's' or not isinstance(cell.value, str):
        raise SourceParseError('请选择普通文字或数值单元格。')
    return text


def _sheet_values(book):
    return [(sheet.title, sheet.sheet_state,
             {pos: (cell.value if cell.data_type == 'n' else str(cell.value), cell.data_type, cell.number_format)
              for pos, cell in sheet._cells.items() if cell.value not in (None, '')})
            for sheet in book.worksheets]


def _excel(raw, source, data):
    from .spreadsheet_sources import checked_book, _hidden_columns
    title, ref = data.get('sheet', ''), data.get('cell', '').strip().upper()
    if (title not in source.metadata.get('sheets', []) or not re.fullmatch(r'[A-Z]{1,2}[1-9][0-9]{0,3}', ref)):
        raise SourceParseError('请选择可见工作表并填写单元格地址，例如 B2。')
    book = checked_book(raw, editing=True)
    try:
        sheet = book[title]
        cell = sheet[ref]
        if (sheet.sheet_state != 'visible' or cell.value is None or cell.column in _hidden_columns(sheet)
                or sheet.row_dimensions[cell.row].hidden or sheet.protection.sheet or book.security and book.security.lockStructure):
            raise SourceParseError('只能修改已有内容、可见且未受保护的单元格。')
        if cell.data_type == 'f':
            raise SourceParseError('请保留原公式，选择需要更正的输入值。')
        if any(c.data_type == 'f' for s in book.worksheets for c in s._cells.values()):
            raise SourceParseError('此工作簿含公式，另存可能清除计算缓存。暂时只能核对内容。')
        value = data.get('after', '')
        if not value.strip() or len(value) > 400 or re.search(r'[\x00-\x1f\x7f]', value):
            raise SourceParseError('请填写不超过 400 字的单行新内容。')
        text = cell.data_type == 's'
        old = cell.value
        cell.value = _new_value(cell, value)
        if cell.value == old:
            raise SourceParseError('单元格内容没有变化。')
        if text:
            cell.data_type = 's'  # Always literal, even when a string begins with '='.
        expected = _sheet_values(book)
        out = BytesIO()
        book.save(out)
    finally:
        book.close()
    result = out.getvalue()
    revised = checked_book(result)
    try:
        if _sheet_values(revised) != expected:
            raise SourceParseError(_MISMATCH)
    finally:
        revised.close()
    return result, 'openpyxl'


def _pdf(raw, source, data):
    from .visual_sources import copy_pdf_pages
    pages = data.get('pages', '').translate(str.maketrans('，、', ',,')).strip()
    if not pages or len(pages) > 200:
        raise SourceParseError('请填写要保留的页码，例如 1,3-5,2。')
    count = source.metadata.get('page_count', 0)
    order = []
    for item in pages.split(','):
        m = re.fullmatch(r'\s*([0-9]{1,2})(?:\s*[-–]\s*([0-9]{1,2}))?\s*', item)
        if not m or not 1 <= int(m[1]) <= int(m[2] or m[1]) <= count:
            raise SourceParseError('页码或范围无效，请使用文稿内的页码。')
        order.extend(range(int(m[1]) - 1, int(m[2] or m[1])))
    if len(order) != len(set(order)):
        raise SourceParseError('页码有重复，请核对顺序。')
    return copy_pdf_pages(raw, order), 'PDFium'


def revise(raw, source, data, *, officecli=None):
    if source.metadata.get('read_only'):
        raise SourceParseError('这份材料仅供只读复核，请先在原软件中修改或移除嵌入对象。')
    if len(raw) > MAX_OFFICE_BYTES or sha256(raw).hexdigest() != source.sha256:
        raise SourceParseError('文件与上传时不同，请重新选择同一份原件。')
    if data.get('confirm') != 'yes':
        raise SourceParseError('请先核对改动并确认生成副本。')
    fmt = source.metadata.get('format')
    try:
        if fmt == 'pptx':
            result, tool = _ppt(raw, source, data, officecli)
        elif fmt == 'docx':
            result, tool = _word(raw, source, data)
        elif fmt == 'xlsx':
            result, tool = _excel(raw, source, data)
        elif fmt == 'pdf':
            result, tool = _pdf(raw, source, data)
        else:
            raise SourceParseError('该格式暂不支持修改副本。')
        if not result or len(result) > MAX_OFFICE_BYTES:
            raise SourceParseError('副本无效或超过 8 MiB，请拆分后再试。')
        return result, tool
    except SourceParseError:
        raise
    except Exception:
        raise SourceParseError('此文件无法完成安全修改，请检查原稿及修改范围。') from None
