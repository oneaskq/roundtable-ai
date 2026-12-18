"""Bounded, read-only preflight shared by the Office adapters."""
import io
import re
import stat
import zipfile
from xml.etree import ElementTree as ET

from .source_parsers import SourceParseError
from .sources import MAX_SOURCE_BYTES


_MAX_EXPANDED = 8 * 1024 * 1024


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


def office_parts(raw, keep):
    """Never unpack to disk. Validate all XML, retain only the parts we read."""
    parts = {}
    names = set()
    expanded = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if len(archive.infolist()) > 512:
            raise SourceParseError('Office 文件内部文件过多，请拆分后上传。')
        for item in archive.infolist():
            name = item.filename
            folded = name.casefold()
            if (name != item.orig_filename or '\\' in name or ':' in name
                    or any(part in ('', '.', '..') for part in name.removesuffix('/').split('/'))
                    or folded in names or stat.S_ISLNK(item.external_attr >> 16)):
                raise SourceParseError('Office 文件包含不支持的内部路径。')
            names.add(folded)
            if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise SourceParseError('不支持加密或特殊压缩的 Office 文件。')
            if ('vbaproject' in folded or folded.startswith(('ppt/activex/', 'ppt/embeddings/', 'xl/activex/', 'xl/embeddings/', 'xl/externallinks/', 'word/activex/', 'word/embeddings/'))
                    or folded.endswith(('.exe', '.dll', '.vbs', '.js'))
                    or (folded.endswith('.bin') and not re.fullmatch(
                        r'(ppt|xl|word)/printersettings/printersettings[0-9]+\.bin', folded))):
                raise SourceParseError('不支持含宏、活动内容、外部工作簿或嵌入文件的材料。')
            limit = min(MAX_SOURCE_BYTES, _MAX_EXPANDED - expanded, max(item.compress_size, 1) * 200)
            if item.file_size > limit:
                raise SourceParseError('Office 文件解压大小或压缩比例超过限制。')
            with archive.open(item) as member:
                data = member.read(limit + 1)
            if len(data) > limit or len(data) != item.file_size:
                raise SourceParseError('Office 文件包结构无效。')
            expanded += len(data)
            if not folded.endswith(('.xml', '.rels')):
                continue
            root = ET.fromstring(data, parser=ET.XMLParser(target=_BoundedTree()))
            if name == '[Content_Types].xml' or folded.endswith('.rels'):
                for child in root:
                    kind = (child.get('ContentType', '') + child.get('Type', '')).lower()
                    if any(token in kind for token in ('macro', 'vba', 'activex', 'oleobject')):
                        raise SourceParseError('不支持含宏、活动内容、外部工作簿或嵌入文件的材料。')
            if keep(name):
                parts[name] = root
    return parts
