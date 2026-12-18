"""In-memory OOXML fixtures. No external service, filesystem or database."""
import hashlib
import io
import stat
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from pptx import Presentation
from pptx.util import Inches, Pt

from .presentation_sources import extract_presentation
from .source_parsers import SourceParseError, parse_uploaded_source
from .sources import MAX_SOURCE_BYTES, MAX_SOURCE_CHARS


P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
MIME = 'application/vnd.openxmlformats-officedocument.presentationml.'
TYPES = '[Content_Types].xml'
MAIN = 'ppt/presentation.xml'
LINKS = 'ppt/_rels/presentation.xml.rels'
FIRST = 'ppt/slides/slide1.xml'


def _zip(parts, compression=ZIP_DEFLATED):
    output = io.BytesIO()
    with ZipFile(output, 'w', compression) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return output.getvalue()


def _parts(*slides):
    parts = {'_rels/.rels': (f'<Relationships xmlns="{REL}"><Relationship Id="rId1" '
                             f'Type="{R}/officeDocument" Target="{MAIN}"/></Relationships>')}
    types = [f'<Override PartName="/{MAIN}" ContentType="{MIME}presentation.main+xml"/>']
    ids, links = [], []
    for i, text in enumerate(slides, 1):
        path = f'slides/slide{i}.xml'
        types.append(f'<Override PartName="/ppt/{path}" ContentType="{MIME}slide+xml"/>')
        ids.append(f'<p:sldId id="{255 + i}" r:id="rId{i}"/>')
        links.append(f'<Relationship Id="rId{i}" Type="{R}/slide" Target="{path}"/>')
        parts['ppt/' + path] = (
            f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>'
            '<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
            f'<p:txBody><a:p><a:r><a:t>{escape(text)}</a:t></a:r></a:p></p:txBody></p:sp>'
            '</p:spTree></p:cSld></p:sld>')
    parts[MAIN] = (f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>'
                   + ''.join(ids) + '</p:sldIdLst></p:presentation>')
    parts[LINKS] = f'<Relationships xmlns="{REL}">' + ''.join(links) + '</Relationships>'
    parts[TYPES] = f'<Types xmlns="{CT}">' + ''.join(types) + '</Types>'
    return parts


def presentation_fixture(*slides):
    return _zip(_parts(*slides))


def layout_fixture():
    deck = Presentation()
    for i in (1, 2):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        if i == 2:
            slide._element.set('show', '0')
        for x in (1, 2, 9):
            shape = slide.shapes.add_textbox(Inches(x), Inches(1), Inches(4), Inches(1))
            shape.name = '不要交给模型的对象名称'
            run = shape.text_frame.paragraphs[0].add_run()
            run.text = '页内文字' if i == 1 else '隐藏页内容'
            run.font.size = Pt(11)
        slide.notes_slide.notes_text_frame.text = '原有备注'
    output = io.BytesIO()
    deck.save(output)
    return output.getvalue()


class PresentationSourceTests(SimpleTestCase):
    def test_upload_is_local_text_and_metadata_only(self):
        raw = presentation_fixture('圆桌演示', '使用方法')
        source = parse_uploaded_source(SimpleUploadedFile('示例.PPTX', raw))
        self.assertEqual(source['media_type'], MIME + 'presentation')
        self.assertEqual(source['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(source['content'], '【第 1 页】\n圆桌演示\n\n【第 2 页】\n使用方法')
        self.assertFalse(source['metadata']['original_stored'])
        self.assertEqual(source['metadata']['extraction'], 'local')
        self.assertEqual(source['metadata']['format'], 'pptx')

    def test_order_is_presentation_order_with_absolute_and_relative_targets(self):
        parts = _parts('第二页', '首 & 页')
        parts[MAIN] = parts[MAIN].replace('rId1', 'tmp').replace('rId2', 'rId1').replace('tmp', 'rId2')
        parts[LINKS] = parts[LINKS].replace('Target="slides/slide2', 'Target="/ppt/slides/slide2')
        parts['ppt/notesSlides/notesSlide1.xml'] = '<notes>仅演讲者可见</notes>'
        parts['ppt/slides/_rels/slide1.xml.rels'] = (
            f'<Relationships xmlns="{REL}"><Relationship Id="link" Type="{R}/hyperlink" '
            'Target="https://example.test/private" TargetMode="External"/></Relationships>')
        with patch('socket.create_connection', side_effect=AssertionError('no network')):
            text, meta = extract_presentation(_zip(parts))
        self.assertEqual(text, '【第 1 页】\n首 & 页\n\n【第 2 页】\n第二页')
        self.assertEqual(meta['slide_count'], 2)
        self.assertIn('未渲染', meta['scope'])
        self.assertEqual(meta['presentation_checks'], [])

    def test_grouped_text_fields_line_breaks_and_table_rows(self):
        parts = _parts('本季销售')
        body = ('<p:grpSp><p:sp><p:txBody><a:p><a:r><a:t>销售</a:t></a:r><a:r><a:t>额</a:t></a:r>'
                '<a:br/><a:fld><a:t>2026</a:t></a:fld></a:p></p:txBody></p:sp></p:grpSp>'
                '<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr>'
                '<a:tc><a:txBody><a:p><a:r><a:t>华东</a:t></a:r></a:p></a:txBody></a:tc>'
                '<a:tc><a:txBody><a:p><a:r><a:t>12</a:t></a:r></a:p></a:txBody></a:tc>'
                '</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
        parts[FIRST] = parts[FIRST].replace('</p:spTree>', body + '</p:spTree>')
        text, _ = extract_presentation(_zip(parts))
        self.assertEqual(text, '【第 1 页】\n本季销售\n销售额\n2026\n华东\t12')

    def test_checks_are_bounded_rule_output_separate_from_source_text(self):
        original = '私密素材' * 46
        parts = _parts(original, '', '隐藏的个人信息')
        parts[FIRST] = parts[FIRST].replace('<a:r>', '<a:r><a:rPr sz="1050"/>')
        third = 'ppt/slides/slide3.xml'
        parts[third] = parts[third].replace('<p:sld ', '<p:sld show="0" ')
        text, meta = extract_presentation(_zip(parts))
        self.assertEqual(text, f'【第 1 页】\n{original}\n\n【第 2 页】\n\n【第 3 页】')
        self.assertNotIn('个人信息', str(meta))
        self.assertNotIn('私密', str(meta))
        self.assertEqual(meta['presentation_check_count'], 3)
        self.assertEqual([(c['slide'], c['kind']) for c in meta['presentation_checks']],
                         [(1, 'dense_text'), (2, 'no_text'), (3, 'hidden')])
        _, meta = extract_presentation(presentation_fixture('第一页', *([''] * 59)))
        self.assertEqual(meta['slide_count'], 60)
        self.assertEqual(meta['presentation_check_count'], 59)
        self.assertEqual(len(meta['presentation_checks']), 20)

    def test_preview_prioritizes_late_arithmetic_and_writers_get_all_results(self):
        raw = presentation_fixture('开场', *([''] * 21), '60 ÷ 80 = 80%')
        preview = extract_presentation(raw)[1]
        self.assertEqual(len(preview['presentation_checks']), 20)
        self.assertEqual(preview['presentation_checks'][-1]['slide'], 23)
        complete = extract_presentation(raw, all_checks=True)[1]
        self.assertEqual(len(complete['presentation_checks']), 22)
        self.assertEqual(complete['presentation_check_count'], 22)

    def test_upstream_reviewer_on_real_pptx_without_notes_hidden_details_or_object_names(self):
        raw = layout_fixture()
        with patch('socket.create_connection', side_effect=AssertionError('no network')):
            text, meta = extract_presentation(raw)
        self.assertEqual(meta['layout_review'], 'SlideAudit')
        findings = [c for c in meta['presentation_checks'] if c.get('engine') == 'SlideAudit']
        self.assertEqual({c['kind'] for c in findings}, {'small_text', 'outside', 'overlap'})
        self.assertEqual({c['slide'] for c in findings}, {1})
        for private in ('原有备注', '隐藏页内容', '对象名称'):
            self.assertNotIn(private, text + str(meta))

    def test_layout_engine_failure_is_disclosed_and_does_not_discard_text(self):
        with patch('workspace.vendor.slideaudit.reviewer.review_pptx', side_effect=ValueError('private')):
            text, meta = extract_presentation(layout_fixture())
        self.assertIn('页内文字', text)
        self.assertIn('未完成 SlideAudit', meta['scope'])
        self.assertNotIn('private', str(meta))
        self.assertEqual(meta['layout_review'], 'skipped')

    def test_dense_shape_tree_skips_quadratic_layout_work(self):
        parts = _parts('正文')
        parts[FIRST] = parts[FIRST].replace('</p:spTree>', '<p:sp/>' * 102 + '</p:spTree>')
        with patch('workspace.vendor.slideaudit.reviewer.review_pptx') as review:
            self.assertEqual(extract_presentation(_zip(parts))[1]['layout_review'], 'skipped')
        review.assert_not_called()

    def test_percentages_use_explicit_operands_and_reported_precision(self):
        text, meta = extract_presentation(presentation_fixture(
            '支持率：60 ÷ 80 = 80%。', '1/3=33.3%', '1／8＝13％', '3/4=75.00%',
            '有效问卷 80 份，支持 60 人，占比 80%', '2 + 6 / 10 = 260%', '0/0=0%',
            '反例：60/80=80%', '1,060/2000=53%', '去年的支持率 60%，现在 80%',
            '12 / 20 = 80.5%'))
        self.assertIn('60 ÷ 80 = 80%', text)
        self.assertEqual([h['slide'] for h in meta['presentation_checks']], [1, 11])
        self.assertIn('75%', meta['presentation_checks'][0]['message'])
        self.assertIn('60.0%', meta['presentation_checks'][1]['message'])

    def test_page_marker_inside_two_runs_is_escaped_after_join(self):
        parts = _parts('【第 8 页】')
        parts[FIRST] = parts[FIRST].replace('8 页', '8</a:t></a:r><a:r><a:t> 页')
        text, meta = extract_presentation(_zip(parts))
        self.assertEqual(text, '【第 1 页】\n〖第 8 页〗')
        self.assertIn('〖〗', meta['scope'])

    def test_two_equations_and_one_unambiguous_sentence_on_one_page(self):
        text, meta = extract_presentation(presentation_fixture(
            '支持：60 ÷ 80 = 80%\n其他：20 ÷ 80 = 35%\n80 人中有 60 人支持，占 80%。'))
        hints = [h for h in meta['presentation_checks'] if h['kind'] == 'percentage']
        self.assertEqual(len(hints), 3)
        self.assertIn('25%', hints[1]['message'])
        self.assertIn('占 75%', hints[2]['suggestion']['after'])

    @staticmethod
    def chart_example(body=''):
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        deck = Presentation()
        for hidden in [False, True]:
            page = deck.slides.add_slide(deck.slide_layouts[6])
            if hidden:
                page._element.set('show', '0')
            chart = CategoryChartData()
            chart.categories = ['支持', '其他'] if not hidden else ['隐藏甲', '隐藏乙']
            chart.add_series('问卷人数', (60, 20))
            page.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1), Inches(6), Inches(4), chart)
            if body:
                page.shapes.add_textbox(Inches(1), Inches(5), Inches(7), Inches(1)).text = body
        out = io.BytesIO()
        deck.save(out)
        return out.getvalue()

    def test_real_chart_cache_without_hidden_slide_or_embedded_workbook_contents(self):
        raw = self.chart_example()
        with patch('workspace.presentation_sources._audit', side_effect=AssertionError('no third party editor')):
            record = parse_uploaded_source(SimpleUploadedFile('问卷.pptx', raw))
        self.assertIn('支持 = 60，其他 = 20', record['content'])
        self.assertNotIn('隐藏甲', str(record))
        self.assertEqual(record['metadata']['cached_charts'], 1)
        self.assertTrue(record['metadata']['read_only'])
        self.assertIn('未核对底表', record['metadata']['scope'])
        self.assertEqual(record['metadata']['layout_review'], 'skipped')

    def test_chart_and_body_counts_need_the_same_sample_and_category(self):
        for text, expected in (('80人中有48人支持。', 1), ('80人中有60人支持。', 0),
                               ('100人中有48人支持。', 0), ('80人中有48人满意。', 0)):
            record = parse_uploaded_source(SimpleUploadedFile('问卷.pptx', self.chart_example(text)))
            hints = [h for h in record['metadata']['presentation_checks'] if h['kind'] == 'chart_count']
            self.assertEqual(len(hints), expected)
            if expected:
                self.assertEqual(hints[0]['slide'], 1)
                self.assertIn('48/80', hints[0]['message'])
                self.assertIn('60 人', hints[0]['message'])

    def test_embedded_book_must_be_internal_inert_and_owned_by_a_chart(self):
        with ZipFile(io.BytesIO(self.chart_example())) as deck:
            parts = {name: deck.read(name) for name in deck.namelist()}
        path = next(name for name in parts if name.startswith('ppt/embeddings/'))
        rel = 'ppt/charts/_rels/chart1.xml.rels'
        with ZipFile(io.BytesIO(parts[path])) as book:
            sheet = {name: book.read(name) for name in book.namelist()}
        for override in ({'ppt/embeddings/unlinked.xlsx': parts[path]},
                         {path: _zip({**sheet,'xl/vbaProject.bin':b'not supported'})},
                         {path: _zip({**sheet,'xl/externalLinks/externalLink1.xml':b'<x/>'})},
                         {path: _zip({**sheet,'xl/worksheets/sheet1.xml':b'<worksheet><f>1+1</f></worksheet>'})},
                         {rel:parts[rel].replace(b'Target=', b'TargetMode="External" Target=')}):
            with self.assertRaises(SourceParseError):
                extract_presentation(_zip({**parts, **override}))

    def test_text_limit_includes_delimiters_and_rejects_rather_than_truncates(self):
        content = 'x' * (MAX_SOURCE_CHARS - len('【第 1 页】\n'))
        text, _ = extract_presentation(_zip(_parts(content), ZIP_STORED))
        self.assertEqual(len(text), MAX_SOURCE_CHARS)
        with self.assertRaisesRegex(SourceParseError, '12000'):
            extract_presentation(_zip(_parts(content + 'y'), ZIP_STORED))
        for data in (b'not a zip', b'x' * (MAX_SOURCE_BYTES + 1), presentation_fixture(),
                     presentation_fixture(' ', ''), presentation_fixture(*(['页'] * 61))):
            with self.subTest(size=len(data)), self.assertRaises(SourceParseError):
                extract_presentation(data)

    def test_damaged_or_spoofed_package_and_ambiguous_order_are_rejected(self):
        parts = _parts('一', '二')
        for key in (TYPES, MAIN, LINKS, FIRST, '_rels/.rels'):
            with self.subTest(missing=key), self.assertRaises(SourceParseError):
                extract_presentation(_zip({name: part for name, part in parts.items() if name != key}))
        for key, before, after in (
            (TYPES, 'presentation.main+xml', 'presentation.macroEnabled.main+xml'),
            (TYPES, 'slide+xml', 'not-a-slide'), (MAIN, 'rId1', 'missing'),
            (MAIN, 'id="257"', 'id="256"'),
            (FIRST, P, 'http://example.test'), (LINKS, 'rId2', 'rId1'),
            (LINKS, 'slide2.xml', 'slide1.xml'), (LINKS, 'slides/', '../slides/'),
            (LINKS, 'Target=', 'TargetMode="External" Target='),
            ('_rels/.rels', MAIN, 'word/document.xml'),
        ):
            with self.subTest(key=key, after=after), self.assertRaises(SourceParseError):
                extract_presentation(_zip({**parts, key: parts[key].replace(before, after)}))

    def test_rejects_unsafe_entries_xml_and_compression(self):
        dtd = '<!DOCTYPE x [<!ENTITY e SYSTEM "file:///secret">]><x>&e;</x>'
        link = ZipInfo('ppt/link.xml')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name, content in (
            (link, 'external.xml'),
            ('../test.xml', '<x/>'), ('/absolute.xml', '<x/>'), ('ppt/SLIDES/slide1.xml', '<x/>'),
            ('ppt/vbaProject.bin', b'macro'), ('ppt/embeddings/file.xlsx', b'object'),
            ('ppt/activeX/item.xml', '<x/>'), ('ppt/unread.xml', dtd.encode('utf-16')),
            ('ppt/unread.xml', dtd), ('ppt/unread.xml', '<unclosed>'),
            ('ppt/deep.xml', '<x>' * 100 + '</x>' * 100), ('ppt/oversize.xml', '0' * 800000),
        ):
            with self.subTest(name=name), self.assertRaises(SourceParseError):
                extract_presentation(_zip({**_parts('测试'), name: content}))

    def test_aggregate_expansion_and_excessive_member_count_are_bounded(self):
        parts = _parts('测试')
        files = {f'media/img{i}.png': b'x' for i in range(513)}
        with self.assertRaisesRegex(SourceParseError, '内部文件过多'):
            extract_presentation(_zip({**parts, **files}))
        # Moderate per-file compression and size, together exceeding 8 MiB.
        block = b''.join(hashlib.sha256(str(i).encode()).digest() for i in range(1000))
        files = {f'media/part{i}.png': block * 40 for i in range(7)}
        with self.assertRaisesRegex(SourceParseError, '解压大小'):
            extract_presentation(_zip({**parts, **files}))
