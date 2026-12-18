"""Independent inspection of the bytes delivered to the browser."""
from dataclasses import replace
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
import pypdfium2 as pdfium

from workspace.models import ArtifactOutput
from .office.content import blocks
from .office.exports import FormatError, MIME, native_check, render

TABLE = '| 学号 | 比例 |\n| --- | ---: |\n| 0007 | 75% |\n| 0008 | 25% |'
REPORT = '# 调查反馈\n\n## 问卷结果\n\n' + TABLE


class NativeWriterTests(SimpleTestCase):
    def test_no_fetch_embedded_relationship_or_markup_execution(self):
        with patch('socket.create_connection', side_effect=AssertionError('no network')):
            for fmt in ('DOCX', 'PPTX', 'PDF'):
                with self.subTest(fmt=fmt):
                    with self.assertRaises(FormatError):
                        render(fmt, '![image](https://example.org/picture)')
                    raw, _ = render(fmt, '# 调查反馈\n\n[资料](https://example.org/1)\n\n<script>1 < 3</script>')
                    if fmt != 'PDF':
                        with ZipFile(BytesIO(raw)) as archive:
                            for entry in archive.namelist():
                                if entry.endswith('.rels'):
                                    self.assertNotIn(b'example.org', archive.read(entry))

    def test_word_keeps_titles_lists_and_tables_editable(self):
        raw, _ = render('DOCX', REPORT + '\n\n1. 先试行\n2. 再评估\n')
        doc = Document(BytesIO(raw))
        self.assertEqual(doc.paragraphs[0].style.name, 'Heading 1')
        self.assertEqual(doc.tables[0].cell(2, 1).text, '25%')
        self.assertEqual(doc.paragraphs[-1].text, '2. 再评估')

    def test_no_silent_truncation_or_padding_of_rows(self):
        for suffix in ('\n| 0009 | 13% | 漏掉 |', '\n| 0010 |', '\n后续说明'):
            with self.subTest(suffix=suffix), self.assertRaises(FormatError):
                blocks(TABLE + suffix)
        self.assertEqual(blocks(TABLE + '\n| 00\\|9 | 50% |')[0].rows[-1][0], '00|9')
        for content in ('', '\0', 'text\u0001', '样' * 30001, '\ud800'):
            with self.assertRaises(FormatError):
                blocks(content)

    def test_excel_preserves_leading_zeroes_precision_and_literal_formula_text(self):
        raw, _ = render('XLSX', '编号,占比,备注,人数,网址\n000010,75%,=1+1,60,https://example.org\n'
                        '12345678901234567890,25.00%,+18,20,"参考,待定"\n')
        book = load_workbook(BytesIO(raw), data_only=False)
        self.addCleanup(book.close)
        ws = book.active
        self.assertEqual(ws['A2'].value, '000010')
        self.assertEqual(ws['A3'].value, '12345678901234567890')
        self.assertEqual(ws['B2'].value, .75)
        self.assertEqual(ws['B2'].number_format, '0%')
        self.assertEqual(ws['B3'].number_format, '0.00%')
        self.assertEqual(ws['C2'].data_type, 's')
        self.assertEqual(ws['C2'].value, '=1+1')
        self.assertEqual(ws['C3'].value, '+18')
        self.assertEqual(ws['D2'].value, 60)
        self.assertIsNone(ws['E2'].hyperlink)
        self.assertEqual(ws['E3'].value, '参考,待定')
        self.assertEqual(ws.freeze_panes, 'A2')

    def test_pdf_pages_embed_chinese_fonts_and_require_glyphs(self):
        raw, _ = render('PDF', REPORT + '\n\n---\n\n# 局限\n\n仅代表受访者。')
        self.assertIn(b'/FontFile2', raw)
        with pdfium.PdfDocument(raw) as doc:
            self.assertEqual(len(doc), 2)
            self.assertIn('受访者', doc[1].get_textpage().get_text_bounded())
        with self.assertRaises(FormatError):
            render('PDF', '无法显示\U0010ffff')

    def test_pdf_keeps_chinese_comma_with_previous_text(self):
        content = ('80 份有效问卷中，60 位受访者支持延长图书馆的开放时间，占 75%。'
                   '其余 20 人的具体选项未知，统一归为“其他回答”。')
        raw, _ = render('PDF', content)
        with pdfium.PdfDocument(raw) as doc:
            lines = doc[0].get_textpage().get_text_bounded(bottom=48).splitlines()
        self.assertGreater(len(lines), 1)
        self.assertFalse(any(line.lstrip().startswith('，') for line in lines))
        self.assertEqual(''.join(lines), content)

    def test_slide_objects_and_actual_percentage_check(self):
        raw, detail = render('PPTX', REPORT + '\n\n## 复核\n\n60 ÷ 80 = 75%')
        self.assertIn('SlideAudit', detail)
        deck = Presentation(BytesIO(raw))
        self.assertEqual(len(deck.slides), 3)
        table = next(shape.table for shape in deck.slides[1].shapes if shape.has_table)
        self.assertEqual(table.cell(1, 0).text, '0007')
        with self.assertRaisesRegex(FormatError, '第 2 页'):
            render('PPTX', '# 问卷\n\n## 复核\n\n60 ÷ 80 = 80%')
        with self.assertRaises(FormatError):
            render('PPTX', '\n\n'.join('## 第 {} 页'.format(n) for n in range(61)))

    def test_model_table_must_agree_with_its_explicit_total_for_all_native_exports(self):
        table = ('|回答|人数|占比|\n|---|---:|---:|\n|支持|60|80%|\n'
                 '|其他|20|25%|\n|合计|80|100%|')
        csv = '回答,人数,占比\n支持,60,80%\n其他,20,25%\n合计,80,100%'
        files = [{'path': '调查.md', 'content': '# 调查\n\n## 问卷结果\n\n' + table},
                 {'path': '结果.csv', 'content': csv}]
        def check():
            report = {'passed': True, 'scope': '', 'checks': []}
            outputs = native_check({'files': files}, report, list(MIME))
            return outputs, report
        outputs, report = check()
        self.assertEqual(outputs, ())
        self.assertFalse(report['passed'])
        self.assertNotIn('exports', report)
        self.assertEqual(len(report['checks']), 4)
        for result in report['checks']:
            self.assertIn('第 2 行第 3 列', result['detail'])
            self.assertIn('60 ÷ 80 为 75%', result['detail'])
        for file in files:
            file['content'] = file['content'].replace('80%', '75%')
        outputs, report = check()
        self.assertTrue(report['passed'], report)
        self.assertEqual(len(outputs), 4)
        for result in report['checks']:
            self.assertIn('复算 2 项占比', result['detail'])

    def test_page_count_changes_invalidate_previously_verified_output(self):
        bundle = {'files': [{'path': '问卷.pptx.md', 'content': '# 调查\n\n## 样本\n\n80 人'}]}
        report = {'passed': True, 'checks': [], 'scope': ''}
        result = native_check(bundle, report, ['PPTX'], required_slides=2)
        self.assertTrue(report['passed'])
        changed = {'passed': True, 'checks': [], 'scope': ''}
        native_check(bundle, changed, ['PPTX'], rendered=result, required_slides=3)
        self.assertFalse(changed['passed'])
        self.assertNotIn('exports', changed)

    def test_do_not_accept_missing_replaced_or_replayed_worker_output(self):
        def report():
            return {'passed': True, 'checks': [], 'scope': ''}
        bundle = {'files': [{'path': '调查.docx.md', 'content': REPORT}]}
        valid = report()
        result, = native_check(bundle, valid, ['DOCX'])
        self.assertTrue(valid['passed'])
        for copies in ([], [replace(result, data=b'edited')], [replace(result, detail='trust me')]):
            check = report()
            native_check(bundle, check, ['DOCX'], rendered=copies)
            self.assertFalse(check['passed'])
            self.assertNotIn('exports', check)
        bundle['files'][0]['content'] += ' another'
        tampered = report()
        native_check(bundle, tampered, ['DOCX'], rendered=[result])
        self.assertFalse(tampered['passed'])


class DirectExportTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='direct-office@example.test')

    def post(self, fmt='DOCX', text=REPORT, **extra):
        return self.client.post('/api/office/export', {'format': fmt, 'content': text, **extra},
                                content_type='application/json')

    def test_requires_login_and_a_single_explicit_format(self):
        self.assertEqual(self.post().status_code, 401)
        self.client.force_login(self.user)
        for fmt in ('XLS', 'docx', '../', [], None):
            self.assertEqual(self.post(fmt).status_code, 400)
        for value in (None, 5, '', [], 'a'*30001):
            self.assertEqual(self.post(text=value).status_code, 400)
        self.assertEqual(self.post(filename='other.docx').status_code, 400)
        self.assertEqual(self.client.get('/api/office/export').status_code, 405)

    @patch('delivery.provider.generate_reply', side_effect=AssertionError('no AI'))
    def test_reflow_preserves_literal_pdf_and_word_punctuation(self, model):
        self.client.force_login(self.user)
        text = '# 第一次调查\n\n9. 支持 **延时** 开放\n问卷 [序号] 和 学号\n\n---\n\n10. 复查'
        docx = self.post('DOCX', text, plain=True)
        self.assertEqual(docx.status_code, 200)
        doc = Document(BytesIO(docx.content))
        self.assertEqual('\n\n'.join(p.text for p in doc.paragraphs), text)
        pdf = self.post('PDF', text, plain=True)
        self.assertEqual(pdf.status_code, 200)
        with pdfium.PdfDocument(pdf.content) as document:
            self.assertEqual(len(document), 1)
            data = document[0].get_textpage().get_text_bounded(bottom=48)
        self.assertEqual(''.join(data.split()), ''.join(text.split()))
        for other in ('PPTX', 'XLSX'):
            self.assertEqual(self.post(other, 'a,b\n1,2', plain=True).status_code, 400)
        self.assertEqual(self.post('PDF', 'Hi', plain='yes').status_code, 400)
        model.assert_not_called()

    @patch('delivery.provider.generate_reply', side_effect=AssertionError('no AI'))
    def test_one_off_export_does_not_create_artifacts(self, model):
        self.client.force_login(self.user)
        for fmt in MIME:
            reply = self.post(fmt, TABLE if fmt == 'XLSX' else REPORT)
            self.assertEqual(reply.status_code, 200, reply.content[:200])
            self.assertEqual(reply['content-type'], MIME[fmt])
            self.assertIn('attachment', reply['content-disposition'])
            self.assertIn('no-store', reply['Cache-Control'])
        self.assertFalse(ArtifactOutput.objects.exists())
        model.assert_not_called()

    def test_excel_export_accepts_one_table_only_and_preserves_tab_separated_columns(self):
        self.client.force_login(self.user)
        for text in ('两句普通文字\n再来一句', TABLE + '\n\n第二个表\n\n' + TABLE, '开头说明\n\n' + TABLE,
                     TABLE + '\n| 007 | 100% | 遗漏 |'):
            with self.subTest(text=text):
                self.assertEqual(self.post('XLSX', text).status_code, 400)
        raw = self.post('XLSX', '姓名\t人数\n测试,一\t77').content
        book = load_workbook(BytesIO(raw))
        self.addCleanup(book.close)
        self.assertEqual(book.active['A2'].value, '测试,一')
        self.assertEqual(book.active['B2'].value, 77)
