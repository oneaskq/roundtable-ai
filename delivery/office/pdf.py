"""Local, paginated PDFs with embedded CJK glyphs, never an HTML/browser render."""
from io import BytesIO
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

import pypdfium2 as pdfium
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.textsplit import wordSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle

from .content import FormatError, canonical, width


# PDFium and the ReportLab font registry use process-global state.
_lock = Lock()
_FONT = 'RoundtableNotoSC'
_DARK = '#12333C'
_TEAL = '#0D615D'
_INK = '#223640'
_MARGIN = 55
# SimpleDocTemplate puts 6 pt of frame padding inside each page margin.
# Width must match the frame exactly, including for punctuation decisions.
_COLUMN = A4[0] - 2 * (_MARGIN + 6)


def _style(size=11, ink=_INK, indent=0, **more):
    return ParagraphStyle('doc', fontName=_FONT, fontSize=size, textColor=colors.HexColor(ink),
                          alignment=TA_LEFT, wordWrap='CJK', leading=size * 1.58, spaceAfter=7,
                          leftIndent=indent, allowWidows=0, **more)


def _p(text, style, *, running=False):
    if running:
        # ReportLab's default CJK rules omit several common Chinese fullwidth
        # stops. Find a slightly narrower measure when it avoids an orphan.
        size = style.fontSize
        for step in range(6):
            measure = _COLUMN - style.leftIndent - size * step * .5
            if all(not any(s.lstrip().startswith(tuple('，。！？；：、）》”％')) for _, s in
                           wordSplit(line, [measure], _FONT, size)[1:]) for line in text.splitlines() if line):
                style.rightIndent = size * step * .5
                break
    return Paragraph(escape(text.expandtabs(4)).replace('\n', '<br/>'), style)


def _table(rows):
    cols = len(rows[0])
    if cols > 9:
        raise FormatError('PDF 表格建议最多 9 列，请将宽表拆分或导出 Excel。')
    weights = [min(32, max(8, max(width(s) for s in column))) for column in zip(*rows)]
    widths = [_COLUMN * n / sum(weights) for n in weights]
    header, cell = _style(9.5, '#FFFFFF'), _style(9.5)
    header.spaceAfter = cell.spaceAfter = 0
    data = [[_p(text, cell if i else header) for text in row] for i, row in enumerate(rows)]
    return Table(data, colWidths=widths, repeatRows=1, splitByRow=1, hAlign='LEFT', spaceAfter=12,
                 style=TableStyle([
                     ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(_TEAL)),
                     ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#EFF5F4'), colors.white]),
                     ('LINEBELOW', (0, -1), (-1, -1), .6, colors.HexColor('#ACCDC8')),
                     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                     ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                 ]))


def _frame(canvas, doc):
    if doc.page > 60:
        raise FormatError('PDF 超过 60 页，请拆分后制作。')
    canvas.saveState()
    canvas.setFillColor(colors.HexColor(_TEAL))
    canvas.rect(55, A4[1] - 44, 29, 3, fill=1, stroke=0)
    canvas.setFont(_FONT, 9)
    canvas.drawRightString(A4[0] - 55, 32, str(doc.page))
    canvas.restoreState()


def _verify(raw, document):
    # Exclude our running footer, allow PDF line wrapping and repeated table
    # headers. Every nonblank paragraph and every cell must survive in order.
    with pdfium.PdfDocument(raw) as pdf:
        extracted = []
        for page in pdf:
            try:
                tp = page.get_textpage()
                try:
                    extracted.append(tp.get_text_bounded(bottom=48))
                finally:
                    tp.close()
            finally:
                page.close()
    flat = canonical(''.join(extracted))
    offset = 0
    for block in document:
        for part in block.parts():
            target = canonical(part)
            if not target:
                continue
            start = flat.find(target, offset)
            if start < 0:
                raise FormatError('PDF 回读时未能核对全部文字，请检查特殊符号或拆分过宽的表格。')
            offset = start + len(target)
    return len(extracted)


def pdf(document):
    with _lock:
        if _FONT not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(_FONT, str(Path(__file__).with_name('fonts') / 'NotoSansSC-Regular.ttf')))
        supported = pdfmetrics.getFont(_FONT).face.charToGlyph
        if any(not c.isspace() and ord(c) not in supported
               for block in document for part in block.parts() for c in part):
            raise FormatError('PDF 字体缺少部分字形，请用常用文字替换表情或生僻符号。')
        out = BytesIO()
        doc = SimpleDocTemplate(out, pagesize=A4, topMargin=_MARGIN, bottomMargin=_MARGIN,
                                leftMargin=_MARGIN, rightMargin=_MARGIN, invariant=True, pageCompression=1,
                                author='', title='', producer='ReportLab')
        flow = []
        for block in document:
            if block.kind == 'break':
                if flow and not isinstance(flow[-1], PageBreak):
                    flow.append(PageBreak())
            elif block.kind == 'table':
                flow.append(_table(block.rows))
            elif block.kind == 'heading':
                size = 22 if block.level == 1 else 15 if block.level == 2 else 12
                flow.append(_p(block.text, _style(size, _DARK if size == 22 else _TEAL,
                                                  spaceBefore=9, keepWithNext=True)))
            elif block.kind == 'item':
                flow.append(_p(block.text, _style(indent=12 * min(6, block.level), firstLineIndent=-10)))
            else:
                flow.append(_p(block.text, _style(10 if block.kind == 'code' else 11), running=block.kind == 'body'))
        doc.build(flow, onFirstPage=_frame, onLaterPages=_frame)
        raw = out.getvalue()
        count = _verify(raw, document)
    return raw, f'已用 PDFium 重新打开 {count} 页，逐段核对文字和表格内容。'
