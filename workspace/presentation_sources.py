"""Local, read-only extraction of the text layer of a PowerPoint presentation."""
import hashlib
import io
import re
import zipfile
import zlib
from xml.etree import ElementTree as ET

from .office_archive import office_parts
from .source_parsers import SourceParseError, _bounded_text
from .sources import MAX_OFFICE_BYTES, MAX_SOURCE_CHARS
from .survey_figures import percentage_hints, school_claim
from .table_checks import check_shares, count_table
from .chart_sources import chart_cache, chart_conflict, chart_part


_P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
_A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PKG = '{http://schemas.openxmlformats.org/package/2006/relationships}'
_CT = '{http://schemas.openxmlformats.org/package/2006/content-types}'
_MIME = 'application/vnd.openxmlformats-officedocument.presentationml.'
_SLIDE = re.compile(r'ppt/slides/[^/]+\.xml')
_PAGE_LABEL = re.compile(r'【(\s*第\s*\d+\s*页\s*)】')
_MAX_SLIDES = 60
_MAX_CHECKS = 20
_UNSUPPORTED = 'PPTX 文件结构或幻灯片引用无效，请用 PowerPoint 重新导出。'
_SCOPE = ('按页提取文字和表格，跳过隐藏页正文，不含备注、图片与图表内容。未渲染版面。')

# Only translate known results. Reports can include user-controlled shape
# names, slide text, and notes from pages excluded from model input.
_FINDINGS = {
    'Text boxes overlap': ('overlap', '文本框可能重叠，请在原稿中检查有无文字被遮挡。'),
    'Content extends outside slide': ('outside', '文字或图片对象超出页面边界，请检查放映时是否被裁切。'),
    'Low contrast (explicit colors)': ('contrast', '部分文字与背景的对比度可能偏低，请对照原稿检查。'),
    'Repeated text under 18 pt': ('compact', '多处文字小于 18 磅，请确认投影时是否清晰。'),
    'Many typefaces on one slide': ('fonts', '本页使用多种字体，请确认是否需要统一。'),
    'Too many lines of text': ('lines', '本页文字行数较多，建议适当拆分。'),
    'Too much slide text': ('dense_text', '本页词数较多，建议精简正文。'),
    'Very dense slide': ('dense_text', '本页词数较多，建议拆分内容。'),
}


def _audit(raw, slides):
    # Upstream compares pairs of shapes and checks backgrounds. Bound work
    # before handing over the validated archive. Never pass the file name.
    sizes = [len(slide.find(f'{_P}cSld/{_P}spTree')) for slide in slides]
    if max(sizes) > 100 or sum(n * n for n in sizes) > 25000:
        return None
    try:
        from .vendor.slideaudit import reviewer
        result = reviewer.review_pptx(raw)
    except Exception:
        # Some valid text layers have incomplete layouts. Keep the readable
        # text, but explicitly disclose that the layout check did not run.
        return None
    if result.slide_count != len(slides):
        return None
    return result


def _layout_hints(report, slide):
    emitted = set()
    for finding in report.findings:
        # SlideAudit sees a table as one shape. Its cells may have different
        # fills, so a page-level color warning is ambiguous in this case.
        if finding.category == 'Contrast' and slide.find(f'.//{_A}tbl') is not None:
            continue
        if finding.headline == 'Text under 14 pt':
            size = report.metrics['min_explicit_font_pt']
            yield 'small_text', f'部分文字明确设为 {size:g} 磅，投影时可能偏小。', finding
        elif finding.headline in _FINDINGS:
            kind, message = _FINDINGS[finding.headline]
            if kind not in emitted:
                yield kind, message, finding
                emitted.add(kind)


def _read_parts(raw, *, chart_books=None):
    return office_parts(raw, lambda name:
        name in ('[Content_Types].xml', '_rels/.rels', 'ppt/presentation.xml', 'ppt/_rels/presentation.xml.rels')
        or _SLIDE.fullmatch(name) or chart_part(name), chart_books=chart_books)


def _targets(root, kind):
    """Only resolve the two internal relationship types needed for slide order."""
    if root.tag != _PKG + 'Relationships':
        raise SourceParseError(_UNSUPPORTED)
    seen = set()
    targets = {}
    for rel in root:
        key = rel.get('Id')
        if rel.tag != _PKG + 'Relationship' or not key or key in seen:
            raise SourceParseError(_UNSUPPORTED)
        seen.add(key)
        if rel.get('Type') == _REL + '/' + kind:
            if rel.get('TargetMode', 'Internal') != 'Internal':
                raise SourceParseError(_UNSUPPORTED)
            targets[key] = rel.get('Target', '')
    return targets


def _ordered_slides(parts):
    types = parts['[Content_Types].xml']
    doc = parts['ppt/presentation.xml']
    main = _targets(parts['_rels/.rels'], 'officeDocument')
    if (types.tag != _CT + 'Types' or doc.tag != _P + 'presentation' or len(main) != 1
            or next(iter(main.values())) not in ('ppt/presentation.xml', '/ppt/presentation.xml')):
        raise SourceParseError(_UNSUPPORTED)
    overrides = {}
    for entry in types.findall(_CT + 'Override'):
        name = entry.get('PartName')
        if not name or name in overrides:
            raise SourceParseError(_UNSUPPORTED)
        overrides[name] = entry.get('ContentType')
    if overrides.get('/ppt/presentation.xml') != _MIME + 'presentation.main+xml':
        raise SourceParseError(_UNSUPPORTED)

    targets = _targets(parts['ppt/_rels/presentation.xml.rels'], 'slide')
    lists = doc.findall(_P + 'sldIdLst')
    if len(lists) != 1:
        raise SourceParseError(_UNSUPPORTED)
    ids = lists[0].findall(_P + 'sldId')
    if not ids or len(ids) > _MAX_SLIDES:
        raise SourceParseError(f'请上传包含 1 至 {_MAX_SLIDES} 页幻灯片的 PPTX。')
    if len({ref.get('id') for ref in ids if ref.get('id')}) != len(ids):
        raise SourceParseError(_UNSUPPORTED)
    seen = set()
    for ref in ids:
        target = targets[ref.attrib['{' + _REL + '}id']]
        path = target[1:] if target.startswith('/') else 'ppt/' + target
        if (not _SLIDE.fullmatch(path) or path in seen
                or overrides.get('/' + path) != _MIME + 'slide+xml'
                or parts[path].tag != _P + 'sld'):
            raise SourceParseError(_UNSUPPORTED)
        seen.add(path)
        yield parts[path]


def _body_text(body):
    paragraphs = []
    for para in body.findall(_A + 'p'):
        runs = []
        for run in para:
            if run.tag == _A + 'br':
                runs.append('\n')
            elif run.tag in (_A + 'r', _A + 'fld'):
                runs.append(run.findtext(_A + 't', ''))
        paragraphs.append(''.join(runs))
    return '\n'.join(paragraphs)


def _blocks(tree, *, tables=None):
    for shape in tree:
        if shape.tag == _P + 'grpSp':
            yield from _blocks(shape, tables=tables)
        elif shape.tag in (_P + 'sp', _P + 'cxnSp'):
            for body in shape.findall(_P + 'txBody'):
                yield _body_text(body)
        elif shape.tag == _P + 'graphicFrame':
            for table in shape.findall(f'{_A}graphic/{_A}graphicData/{_A}tbl'):
                rows = []
                for row in table.findall(_A + 'tr'):
                    cells = (tc.find(_A + 'txBody') for tc in row.findall(_A + 'tc'))
                    values = [_body_text(body) if body is not None else '' for body in cells]
                    if tables is not None:
                        rows.append(values)
                    yield '\t'.join(values)
                if tables is not None:
                    tables.append(rows)


def _extract(parts, raw, *, all_checks, chart_books=()):
    pages, checks = [], []
    length = 0
    has_text = False
    scope = _SCOPE
    slides = list(_ordered_slides(parts))
    charts = chart_cache(parts, chart_books or set(), _targets)
    cached = 0
    visible = set()
    for number, slide in enumerate(slides, start=1):
        tree = slide.find(f'{_P}cSld/{_P}spTree')
        if tree is None:
            raise SourceParseError(_UNSUPPORTED)
        hidden = slide.get('show') in ('0', 'false', 'off')
        tables = []
        text = '' if hidden else '\n'.join(block for block in _blocks(tree, tables=tables) if block.strip())
        body = text
        for index, chart in enumerate(charts.get(slide, ()), 1):
            if chart:
                cached += 1
                mismatch = chart_conflict(body, chart)
                if mismatch:
                    checks.append({'slide': number, 'kind': 'chart_count', 'message': f'图表 {index} ' + mismatch})
                text = (text + f'\n【图表 {index} 缓存，未核对工作簿】\n' + '\n'.join(s.text for s in chart)).strip()
            checks.append({'slide': number, 'kind': 'chart', 'message': (
                f'图表 {index} 已提取可读的缓存值，未检查底表、单位或实际显示，请对照原图。' if chart else
                f'图表 {index} 无法提取可核对的缓存值，请另附原始表格。')})
        # Escape after joining adjacent runs so a label split by formatting
        # cannot impersonate the page delimiters introduced by the extractor.
        text, changed = _PAGE_LABEL.subn(r'〖\1〗', text)
        if changed:
            scope = _SCOPE + '原文中与页码同形的标记已改用〖〗显示。'
        page = f'【第 {number} 页】' + ('\n' + text if text else '')
        length += len(page) + (2 if pages else 0)
        if length > MAX_SOURCE_CHARS:
            raise SourceParseError('PPTX 正文加页码超过12000字符，请拆分后上传。')
        pages.append(page)

        def add(kind, message):
            checks.append({'slide': number, 'kind': kind, 'message': message})

        if hidden:
            add('hidden', '隐藏页，仅保留页码，正文不会发给模型。')
            continue
        visible.add(number)
        if not text:
            add('no_text', '未提取到正文，请查看原页是否包含图片或图表。')
            continue
        has_text = True
        if school_claim(body):
            add('sample_scope', '这页给出了全校比例。请核实样本能否代表全校，若仅有问卷数据，请限定为受访者。')
        for mismatch in percentage_hints(body):
            add('percentage', mismatch[0])
            if text.count(mismatch[1]['before']) == 1:
                checks[-1]['suggestion'] = mismatch[1]
        for index, rows in enumerate(tables, 1):
            tally = count_table(rows, context=text)
            if tally and sum(tally.values) != tally.total:
                add('table_total', f'第 {index} 张表分项相加为 {sum(tally.values)}，合计写为 {tally.total}。请核对统计范围。')
            result = check_shares(rows, context=text)
            if result and result.issue:
                add('table_share', f'第 {index} 张表第 {result.row} 行第 {result.column} 列。{result.issue}')
        # SlideAudit counts space-delimited words. Chinese often has no spaces.
        count = len(re.findall(r'[\u3400-\u9fff]', text))
        if count >= 180:
            add('dense_text', f'本页有 {count} 个汉字，建议核对阅读密度。')
    if not has_text:
        raise SourceParseError('没有提取到幻灯片正文，图片型文稿可改传截图或 PDF。')
    if charts or chart_books:
        scope = scope.replace('与图表内容', '') + f'提取 {cached} 张图表的可读缓存，未核对底表、单位或实际图形。'
    if chart_books:
        scope += '含嵌入工作簿，仅供只读复核。'
    reports = None if chart_books else _audit(raw, slides)
    if reports is None:
        scope += '未完成 SlideAudit 版式检查，请对照原稿核查。'
    else:
        scope += 'SlideAudit 已检查版式，提示供复核。'
        existing = {(c['slide'], c['kind']) for c in checks}
        for report, slide in zip(reports.slides, slides):
            if report.number in visible:
                checks.extend({'slide': report.number, 'kind': kind, 'message': message, 'engine': 'SlideAudit'}
                              for kind, message, _ in _layout_hints(report, slide) if (report.number, kind) not in existing)
        checks.sort(key=lambda item: item['slide'])
    count = len(checks)
    if not all_checks and count > _MAX_CHECKS:
        # Give arithmetic discrepancies priority over advisory layout notes
        # in a bounded preview. Writers must check the full slide deck.
        checks.sort(key=lambda c: c['kind'] not in ('percentage', 'table_share', 'table_total', 'chart_count'))
        checks = sorted(checks[:_MAX_CHECKS], key=lambda c: c['slide'])
    return _bounded_text('\n\n'.join(pages)), {
        'slide_count': len(pages), 'scope': scope,
        **({'read_only': True} if chart_books else {}),
        **({'cached_charts': cached} if charts else {}),
        'layout_review': 'SlideAudit' if reports is not None else 'skipped',
        'presentation_checks': checks, 'presentation_check_count': count,
    }


def extract_presentation(raw: bytes, *, all_checks=False) -> tuple[str, dict]:
    if len(raw) > MAX_OFFICE_BYTES or not raw.startswith(b'PK\x03\x04'):
        raise SourceParseError('请上传不超过 8 MiB 的 PPTX 文件。')
    try:
        books = set()
        return _extract(_read_parts(raw, chart_books=books), raw, all_checks=all_checks, chart_books=books)
    except (zipfile.BadZipFile, ET.ParseError, RuntimeError, ValueError, OSError, EOFError,
            LookupError, zlib.error, OverflowError):
        raise SourceParseError(_UNSUPPORTED) from None


def copy_with_layout_notes(raw, source):
    """Reopen the exact, previously validated document. Never persist either copy."""
    if len(raw) > MAX_OFFICE_BYTES or hashlib.sha256(raw).hexdigest() != source.sha256:
        raise SourceParseError('文件与上传时不同，请重新选择同一份原稿。')
    approved = {(c['slide'], c['kind']): c['message']
                for c in source.metadata.get('presentation_checks', []) if c.get('engine') == 'SlideAudit'}
    if not approved:
        raise SourceParseError('这份材料暂无可写入的版式提示。')
    try:
        from pptx import Presentation
        from .vendor.slideaudit import reviewer

        slides = list(_ordered_slides(_read_parts(raw)))
        audit = _audit(raw, slides)
        if audit is None:
            raise SourceParseError('未完成版式检查，无法生成备注副本。')
        written = {}
        for page, slide in zip(audit.slides, slides):
            selected = []
            if slide.get('show') not in ('0', 'false', 'off'):
                for kind, message, finding in _layout_hints(page, slide):
                    key = (page.number, kind)
                    if approved.get(key) == message:
                        finding.headline = message
                        selected.append(finding)
                        written[key] = message
            page.findings = selected
        if written != approved:
            raise SourceParseError('版式提示已变化，请重新上传后确认。')
        result = reviewer.add_review_notes(raw, audit)
        # A custom notes master may have no writable notes placeholder.
        # The upstream writer skips these silently, so verify the saved copy.
        pages = Presentation(io.BytesIO(result)).slides
        for (number, _), message in written.items():
            notes = pages[number - 1].notes_slide.notes_text_frame
            if notes is None or message not in notes.text:
                raise SourceParseError('此演示稿的演讲者备注无法写入，请保留原稿。')
        if extract_presentation(result)[0] != source.content:
            raise SourceParseError('副本正文与原稿不一致，已停止下载。')
        return result
    except SourceParseError:
        raise
    except Exception:
        raise SourceParseError('无法为此演示稿添加备注，请保留原稿。') from None
