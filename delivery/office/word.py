"""Editable Word paragraphs and tables via python-docx, with a read-back check."""
from io import BytesIO

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from docx.table import Table

from .content import FormatError


def _font(style, size, color, bold=False):
    style.font.name = 'Calibri'
    style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = RGBColor.from_string(color)


def _shade(cell, color):
    prop = OxmlElement('w:shd')
    prop.set(qn('w:fill'), color)
    cell._tc.get_or_add_tcPr().append(prop)


def _table(doc, rows):
    table = doc.add_table(rows=0, cols=len(rows[0]))
    for i, data in enumerate(rows):
        row = table.add_row()
        if not i:
            row._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
        for cell, text in zip(row.cells, data):
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            _shade(cell, '175855' if i == 0 else 'EFF5F4' if i % 2 else 'FAFBFB')
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(5)
            p.paragraph_format.space_after = Pt(5)
            _font(p.add_run(text), 10, 'FFFFFF' if not i else '183134', not i)


def word(document):
    doc = Document()
    doc.core_properties.author = ''
    doc.core_properties.last_modified_by = ''
    doc.core_properties.comments = ''
    section = doc.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21)
    section.left_margin = section.right_margin = Cm(2.25)
    section.top_margin = section.bottom_margin = Cm(2.12)
    normal = doc.styles['Normal']
    _font(normal, 11, '243139')
    normal.paragraph_format.line_spacing = 1.42
    normal.paragraph_format.space_after = Pt(7)
    normal.paragraph_format.widow_control = True
    for level, size in enumerate((22, 16, 13, 12, 11, 11), 1):
        style = doc.styles[f'Heading {level}']
        _font(style, size, '143544' if level == 1 else '12645E', True)
        style.paragraph_format.space_before = Pt(13)
        style.paragraph_format.space_after = Pt(7)
        style.paragraph_format.keep_with_next = True
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'PAGE')
    footer._p.append(field)
    expected = []
    for block in document:
        if block.kind == 'break':
            if expected:
                doc.add_page_break()
        elif block.kind == 'table':
            _table(doc, block.rows)
            expected.extend(block.parts())
        else:
            p = doc.add_paragraph()
            if block.kind == 'heading':
                p.style = f'Heading {block.level}'
            if block.kind == 'item':
                p.paragraph_format.left_indent = Cm(0.55 * min(block.level, 6))
                p.paragraph_format.first_line_indent = Cm(-0.45)
            run = p.add_run(block.text)
            if block.kind == 'code':
                run.font.name, run.font.size = 'Consolas', Pt(10)
            expected.append(block.text)
    output = BytesIO()
    doc.save(output)
    raw = output.getvalue()
    reopened = Document(BytesIO(raw))
    actual = []
    for item in reopened.iter_inner_content():
        if isinstance(item, Table):
            actual.extend(c.text for row in item.rows for c in row.cells)
        elif item.text:
            actual.append(item.text)
    if actual != expected:
        raise FormatError('Word 文件回读后段落或表格文字有变化。')
    return raw, f'已用 Word 格式回读 {len(reopened.paragraphs)} 段、{len(reopened.tables)} 张表，文字与稿件一致。'
