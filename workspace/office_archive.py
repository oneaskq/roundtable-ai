"""Bounded, read-only preflight shared by the Office adapters."""
import io
import re
import stat
import zipfile
from xml.etree import ElementTree as ET

from .source_parsers import SourceParseError
from .sources import MAX_OFFICE_BYTES, MAX_SOURCE_BYTES, OFFICE_MEDIA


_MAX_EXPANDED = 8 * 1024 * 1024
_EMBEDDED_BOOK = re.compile(r'ppt/embeddings/[^/]{1,128}\.xlsx')
_BOOK_MEMBER = re.compile(
    r'\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core|custom)\.xml|'
    r'xl/(?:_rels/workbook\.xml\.rels|workbook\.xml|styles\.xml|sharedStrings\.xml|'
    r'theme/theme[0-9]+\.xml|worksheets/sheet[0-9]+\.xml)')
_UNSAFE_BOOK = '图表附带的工作簿包含不支持的内容。请在 PowerPoint 中将图表另存为图片后再试。'


class _BoundedTree(ET.TreeBuilder):
    """Bound memory even when a small member contains a large number of tags."""
    def __init__(self):
        super().__init__()
        self.depth = self.count = 0

    def doctype(self, name, pubid, system):
        raise SourceParseError('不支持包含 DTD 或实体声明的 Office 文件。')

    def start(self, tag, attrs):
        self.count += 1
        self.depth += 1
        if self.depth > 96 or self.count > 50000:
            raise SourceParseError('Office 文件内部结构过大，请拆分后上传。')
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def office_parts(raw, keep, *, chart_books=None, _nested=False, _budget=None):
    """Never unpack to disk. Validate all XML, retain only the parts we read."""
    parts = {}
    names = set()
    if _budget is None:
        _budget = [_MAX_EXPANDED, 512, MAX_OFFICE_BYTES]
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        _budget[1] -= len(archive.infolist())
        if _budget[1] < 0:
            raise SourceParseError('Office 文件内部文件过多，请拆分后上传。')
        for item in archive.infolist():
            name = item.filename
            folded = name.casefold()
            if (name != item.orig_filename or '\\' in name or ':' in name
                    or any(part in ('', '.', '..') for part in name.removesuffix('/').split('/'))
                    or folded in names or stat.S_ISLNK(item.external_attr >> 16)):
                raise SourceParseError('Office 文件包含不支持的内部路径。')
            names.add(folded)
            if _nested and not _BOOK_MEMBER.fullmatch(name):
                raise SourceParseError(_UNSAFE_BOOK)
            if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise SourceParseError('不支持加密或特殊压缩的 Office 文件。')
            book = chart_books is not None and not _nested and _EMBEDDED_BOOK.fullmatch(name)
            if ('vbaproject' in folded or folded.startswith(('ppt/activex/', 'xl/activex/', 'xl/embeddings/', 'xl/externallinks/', 'word/activex/', 'word/embeddings/'))
                    or (folded.startswith('ppt/embeddings/') and not book)
                    or folded.endswith(('.exe', '.dll', '.vbs', '.js'))
                    or (folded.endswith('.bin') and not re.fullmatch(
                        r'(ppt|xl|word)/printersettings/printersettings[0-9]+\.bin', folded))):
                raise SourceParseError('不支持含宏、活动内容、外部工作簿或嵌入文件的材料。')
            media = not _nested and folded.startswith(OFFICE_MEDIA) and folded.endswith(
                ('.png', '.jpg', '.jpeg', '.gif', '.webp'))
            pool = 2 if media else 0
            limit = min(MAX_OFFICE_BYTES if media else MAX_SOURCE_BYTES, _budget[pool], max(item.compress_size, 1) * 200)
            if item.file_size > limit:
                raise SourceParseError('Office 文件解压大小或压缩比例超过限制。')
            with archive.open(item) as member:
                data = member.read(limit + 1)
            if len(data) > limit or len(data) != item.file_size:
                raise SourceParseError('Office 文件包结构无效。')
            _budget[pool] -= len(data)
            if book:
                if len(chart_books) >= 12 or not data.startswith(b'PK\x03\x04'):
                    raise SourceParseError(_UNSAFE_BOOK)
                # Validate only. Never take content from this workbook or hand
                # it to the document editor, a formula evaluator or a model.
                office_parts(data, lambda _: False, _nested=True, _budget=_budget)
                chart_books.add(name)
                continue
            if not folded.endswith(('.xml', '.rels')):
                continue
            root = ET.fromstring(data, parser=ET.XMLParser(target=_BoundedTree()))
            if _nested:
                if folded.endswith('.rels') and any(
                        child.get('TargetMode', 'Internal') != 'Internal'
                        or any(x in child.get('Target', '') for x in ('..', '\\', ':', '//'))
                        or child.get('Type', '').rsplit('/', 1)[-1] not in
                        ('officeDocument', 'core-properties', 'extended-properties', 'custom-properties',
                         'worksheet', 'sharedStrings', 'styles', 'theme') for child in root):
                    raise SourceParseError(_UNSAFE_BOOK)
                if any(node.tag.rsplit('}', 1)[-1] in ('f', 'externalReferences', 'oleObjects', 'hyperlinks')
                       for node in root.iter()):
                    raise SourceParseError(_UNSAFE_BOOK)
                if name == 'xl/workbook.xml' and root.tag != '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}workbook':
                    raise SourceParseError(_UNSAFE_BOOK)
            if name == '[Content_Types].xml' or folded.endswith('.rels'):
                for child in root:
                    kind = (child.get('ContentType', '') + child.get('Type', '')).lower()
                    if any(token in kind for token in ('macro', 'vba', 'activex', 'oleobject')):
                        raise SourceParseError('不支持含宏、活动内容、外部工作簿或嵌入文件的材料。')
            if keep(name):
                parts[name] = root
    if _nested and not {'[content_types].xml', '_rels/.rels', 'xl/workbook.xml', 'xl/worksheets/sheet1.xml'} <= names:
        raise SourceParseError(_UNSAFE_BOOK)
    return parts
