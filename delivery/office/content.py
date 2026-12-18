"""A small, inert representation shared by the native document writers."""
from dataclasses import dataclass
import re
import unicodedata

from markdown_it import MarkdownIt
from markdown_it.rules_block.table import escapedSplit


class FormatError(ValueError):
    """A bounded explanation suitable for both the reviewer and the author."""


@dataclass(frozen=True)
class Block:
    kind: str
    text: str = ''
    level: int = 0
    rows: tuple = ()

    def parts(self):
        if self.kind == 'table':
            return [cell for row in self.rows for cell in row]
        return [self.text]


def clean(value):
    if not isinstance(value, str) or not value.strip():
        raise FormatError('文件正文为空，请填写实际内容。')
    if len(value) > 30000 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', value):
        raise FormatError('正文过长或包含不支持的控制字符，请拆分或清理后重试。')
    return value.replace('\r\n', '\n').replace('\r', '\n')


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in text)


def reflow_text(content):
    """Preserve literal punctuation from PDF/OCR and Word text layers."""
    paragraphs = re.split(r'\n{2,}', clean(content))
    if len(paragraphs) > 500 or content.count('\n') > 1500:
        raise FormatError('正文段落或换行过多，请分段导出。')
    return [Block('body', p) for p in paragraphs if p.strip()]


def _inline(token):
    out = []
    href = ''
    for child in token.children or ():
        if child.type == 'image':
            raise FormatError('请将图片引用改成文字说明。导出不会读取外部图片。')
        if child.type in ('softbreak', 'hardbreak'):
            out.append('\n')
        elif child.type == 'link_open':
            # Preserve sources as plain text. Never resolve or embed a URL.
            href = child.attrGet('href') or ''
            if not href.lower().startswith(('https://', 'http://', 'mailto:')):
                raise FormatError('链接请使用完整的公开网址或改为普通文字。')
        elif child.type == 'link_close':
            if not ''.join(out).endswith(href):
                out.append(' (' + href + ')')
            href = ''
        elif child.content:
            out.append(child.content)
    return ''.join(out).strip()


def blocks(content):
    # No HTML rendering, external resources, templates, scripts, or filters.
    parser = MarkdownIt('commonmark', {'html': False, 'maxNesting': 18}).enable('table')
    content = clean(content)
    lines = content.split('\n')
    # Bound table expansion before markdown-it can pad short rows.
    if any(line.count('|') > 14 and re.fullmatch(r'[:| \t-]+', line) for line in lines):
        raise FormatError('文档表格最多 12 列，更大的数据请改用 Excel。')
    tokens = parser.parse(content)
    result, lists = [], []
    table, heading, prefix = None, 0, ''
    cell_count = 0
    for token in tokens:
        kind = token.type
        if kind == 'table_open':
            table = []
        elif kind == 'tr_open':
            if table:
                # CommonMark tables truncate surplus fields, and pad short
                # rows. Neither is acceptable when exporting a user's data.
                fields = escapedSplit(lines[token.map[0]].strip())
                if fields and not fields[0]:
                    fields.pop(0)
                if fields and not fields[-1]:
                    fields.pop()
                if len(fields) != len(table[0]):
                    raise FormatError(f'第 {token.map[0]+1} 行与表头列数不同，请补全表格或在正文前留空行。')
            table.append([])
        elif kind == 'table_close':
            if not table or len(table) > 200 or len(table[0]) > 12:
                raise FormatError('文档内表格最多 200 行、12 列，更大的数据请改用 Excel。')
            result.append(Block('table', rows=tuple(tuple(row) for row in table)))
            table = None
        elif kind == 'heading_open':
            heading = int(token.tag[1:])
        elif kind == 'heading_close':
            heading = 0
        elif kind == 'ordered_list_open':
            lists.append(int(token.attrGet('start') or 1))
        elif kind == 'bullet_list_open':
            lists.append(None)
        elif kind in ('ordered_list_close', 'bullet_list_close'):
            lists.pop()
        elif kind == 'list_item_open':
            prefix = '• ' if lists[-1] is None else f'{lists[-1]}. '
            if lists[-1] is not None:
                lists[-1] += 1
        elif kind == 'list_item_close':
            prefix = ''
        elif kind == 'hr':
            result.append(Block('break'))
        elif kind in ('fence', 'code_block'):
            result.append(Block('code', token.content.rstrip('\n')))
        elif kind == 'inline':
            text = _inline(token)
            if table is not None:
                cell_count += 1
                if cell_count > 2400:
                    raise FormatError('文档内表格累计超过 2,400 个单元格，请拆分或使用 Excel。')
                table[-1].append(text)
            elif text:
                style = 'heading' if heading else 'item' if prefix else 'body'
                result.append(Block(style, prefix + text, heading or len(lists)))
                prefix = ''
        if len(result) > 500:
            raise FormatError('文稿超过 500 段，请拆分后制作。')
    plain = '\n'.join(part for block in result for part in block.parts())
    clean(plain)
    return result


def canonical(value):
    """For read-back checks only, ignore wrapping and spacing in rendered text."""
    return ''.join(value.split())
