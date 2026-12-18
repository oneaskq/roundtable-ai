"""Real in-memory files. No saved credentials, real model calls or external URLs."""
from io import BytesIO
from random import Random
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from .models import Conversation, SourceMaterial
from .officecli import local_executable
from .presentation_sources import extract_presentation
from .source_parsers import SourceParseError
from .spreadsheet_sources import extract_spreadsheet
from .table_checks import check_shares


def _raw(document):
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def real_survey():
    deck = Presentation()
    for i, text in enumerate(('调查结果', '支持率：60 ÷ 80 = 80%', '支持率：60 ÷ 80 = 80%')):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        if i == 2:
            slide._element.set('show', '0')
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text = text
        slide.notes_slide.notes_text_frame.text = '原有备注'
    return _raw(deck)


def real_book(*, formula=False):
    book = Workbook()
    ws = book.active
    ws.title = '调查表'
    ws.append(['人数', '备注', '编号', '比例'])
    ws.append([60, '待确认', '001', 0.75])
    ws['D2'].number_format = '0.0%'
    if formula:
        ws['E2'] = '=A2/80'
    ws['A3'] = '不公开的行'
    ws.row_dimensions[3].hidden = True
    ws['F2'] = '不公开的列'
    ws.column_dimensions['F'].hidden = True
    private = book.create_sheet('内部用途')
    private['B1'] = '不公开的工作表'
    private.sheet_state = 'veryHidden'
    return _raw(book)


class WorkbookInputTests(SimpleTestCase):
    def test_total_mismatch_reports_real_address_without_guessing_a_replacement(self):
        book = Workbook()
        for row in [('选项', '人数（人）'), ('支持', 60), ('其他', 30), ('合计', 80)]:
            book.active.append([None, *row])
        _, meta = extract_spreadsheet(_raw(book))
        self.assertIn('C4。分项相加为 90，合计写为 80', meta['scope'])
        self.assertEqual(meta['share_suggestions'], [])
        book.active.title = '多选'
        self.assertNotIn('分项相加', extract_spreadsheet(_raw(book))[1]['scope'])

    def test_mismatched_shares_point_to_original_cell_and_stay_out_of_source_text(self):
        book = Workbook()
        sheet = book.active
        rows = [('回答', '人数', '占比'), ('甲', 60, .8), ('乙', 20, .25), ('合计', 80, 1)]
        for i, row in enumerate(rows, 4):
            for j, value in enumerate(row, 2):
                sheet.cell(i, j, value)
            sheet.cell(i, 4).number_format = '0%'
        content, meta = extract_spreadsheet(_raw(book))
        self.assertIn('D5 0.8（显示为 80%）', content)
        self.assertNotIn('复算', content)
        self.assertIn('D5。按表内合计复算，60 ÷ 80 为 75%', meta['scope'])
        self.assertEqual(meta['share_suggestions'],
                         [{'sheet': sheet.title, 'cell': 'D5', 'before': '80%', 'after': '75%'}])
        sheet.row_dimensions[5].hidden = True
        content, meta = extract_spreadsheet(_raw(book))
        self.assertNotIn('复算', meta['scope'])
        self.assertEqual(meta['share_suggestions'], [])
        self.assertNotIn('60', content)
        sheet.row_dimensions[5].hidden = False
        sheet['D5'] = '=60/80'
        self.assertNotIn('复算', extract_spreadsheet(_raw(book))[1]['scope'])

    def test_powerpoint_table_has_page_row_and_column_but_no_guessed_replacement(self):
        deck = Presentation()
        for page in range(2):
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            if page:
                slide._element.set('show', '0')
            table = slide.shapes.add_table(4, 3, Inches(1), Inches(1), Inches(6), Inches(3)).table
            for i, row in enumerate((('回答', '人数', '占比'), ('甲', '60', '80%'),
                                     ('乙', '20', '25%'), ('合计', '80', '100%'))):
                for j, value in enumerate(row):
                    table.cell(i, j).text = value
        content, meta = extract_presentation(_raw(deck))
        hints = [h for h in meta['presentation_checks'] if h['kind'] == 'table_share']
        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0]['slide'], 1)
        self.assertIn('第 2 行第 3 列', hints[0]['message'])
        self.assertIn('75%', hints[0]['message'])
        self.assertNotIn('suggestion', hints[0])
        self.assertNotIn('75%', content)

    def test_declared_precision_rounding_and_ambiguous_denominators(self):
        table = [['选项', '票数', '占比'], ['甲', '1', '33.3%'], ['乙', '1', '33.3%'],
                 ['丙', '1', '33.4%'], ['合计', '3', '100%']]
        self.assertFalse(check_shares(table).issue)
        table[3][2] = '40.0%'
        self.assertEqual(check_shares(table).row, 4)
        for context in ('多选', '加权', '错误反例', '尾差调整'):
            self.assertIsNone(check_shares(table, context=context))
        for other in (table[:-1], table[1:], table + [table[-1]], [table[0], *table[2:]],
                      [*table[:-1], ['合计', '4', '100%']], [*table[:-1], ['合计', '3', '99%']]):
            self.assertIsNone(check_shares(other))

    def test_hidden_cells_and_sheets_are_excluded_and_formulas_are_not_executed(self):
        raw = real_book(formula=True)
        with patch('socket.create_connection', side_effect=AssertionError('no network')):
            content, meta = extract_spreadsheet(raw)
        self.assertNotIn('不公开', content + str(meta))
        self.assertNotIn('内部用途', content + str(meta))
        self.assertEqual(meta['hidden_sheet_count'], 1)
        self.assertEqual(meta['sheets'], ['调查表'])
        self.assertEqual(meta['formula_count'], 1)
        self.assertIn('C2 001', content)
        self.assertIn('E2 =A2/80', content)
        self.assertIn('D2 0.75', content)

    def test_invalid_workbooks_are_rejected_before_openpyxl(self):
        raw = real_book()
        for extra in ('xl/vbaProject.bin', 'xl/embeddings/test.dat', '../abc', 'xl/externalLinks/externalLink1.xml'):
            output = BytesIO(raw)
            with ZipFile(output, 'a') as z:
                z.writestr(extra, 'test')
            with patch('workspace.spreadsheet_sources.load_workbook') as loader, self.assertRaises(SourceParseError):
                extract_spreadsheet(output.getvalue())
            loader.assert_not_called()
        book = Workbook()
        book.active['Z1700'] = 4
        with self.assertRaises(SourceParseError):
            extract_spreadsheet(_raw(book))
        for data in (real_survey(), b'not a zip', b'PK\x03\x04'):
            with self.assertRaises(SourceParseError):
                extract_spreadsheet(data)

    @override_settings(DEBUG=True, ENVIRONMENT='production')
    def test_production_never_uses_the_development_cli(self):
        request = RequestFactory().post('/', HTTP_HOST='localhost')
        self.assertIsNone(local_executable(request))


class OfficeCopyTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='copy@example.test')
        self.client.force_login(self.user)
        self.conversation = Conversation.objects.create(owner=self.user)
        self.base = f'/api/conversations/{self.conversation.id}/sources'

    def upload(self, raw, extension):
        response = self.client.post(self.base, {'file': SimpleUploadedFile('样例.'+extension, raw)})
        self.assertEqual(response.status_code, 201, response.content[:300])
        self.item = response.json()['source']
        self.original = raw
        self.rev = response.json()['revision']
        self.url = f"/api/sources/{self.item['id']}/revised-copy"

    def change(self, **fields):
        data = fields.pop('raw', self.original)
        return self.client.post(self.url, {'file': SimpleUploadedFile(self.item['name'], data),
                                           'confirm':'yes', **fields})

    def ready(self, response):
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response['content-type'], self.item['media_type'])
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.client.get(self.base).json()['revision'], self.rev)
        self.assertEqual(SourceMaterial.objects.count(), 1)
        return response.content

    def test_large_embedded_image_survives_upload_edit_and_recheck_in_memory(self):
        image = BytesIO()
        Image.frombytes('RGB', (1024, 1024), Random(41).randbytes(3 * 1024**2)).save(image, 'PNG')
        deck = Presentation(BytesIO(real_survey()))
        deck.slides[0].shapes.add_picture(image, Inches(3), Inches(3), width=Inches(2))
        raw = _raw(deck)
        self.assertGreater(len(raw), 3 * 1024**2)
        with patch('tempfile.NamedTemporaryFile', side_effect=AssertionError('must not spill original to disk')):
            self.upload(raw, 'PPTX')
            response = self.change(slide='2', before='80%', after='75%')
            result = self.ready(response)
            updated = Presentation(BytesIO(result))
            self.assertEqual(updated.slides[0].shapes[-1].image.blob, image.getvalue())
            self.assertIn('75%', updated.slides[1].shapes[0].text)
            use = self.client.post(self.base, {'file': SimpleUploadedFile('更新.pptx', result),
                'use_instead_of': self.item['id'], 'revision': self.rev, 'copy_proof': response['X-Roundtable-Copy']})
            self.assertEqual(use.status_code, 201, use.content[:160])
            self.assertIn('75%', SourceMaterial.objects.get(included=True).content)

    def test_same_original_ownership_and_confirmation_are_required(self):
        self.upload(real_survey(), 'pptx')
        request = {'slide':'2', 'before':'80%', 'after':'75%'}
        self.assertEqual(self.change(**request, confirm='no').status_code, 400)
        self.assertEqual(self.change(**request, raw=real_book()).status_code, 400)
        self.assertEqual(self.change(slide='3', before='80%', after='75%').status_code, 400)
        self.assertEqual(self.change(slide='12', before='80%', after='75%').status_code, 400)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.force_login(get_user_model().objects.create_user(email='other@example.test'))
        self.assertEqual(self.change(**request).status_code, 404)

    def test_switch_requires_current_list_and_exact_copy_and_preserves_original(self):
        self.upload(real_survey(), 'pptx')
        response = self.change(slide='2', before='80%', after='75%')
        revised = self.ready(response)
        def use(version=self.rev, raw=revised, proof=response['X-Roundtable-Copy']):
            return self.client.post(self.base, {'file': SimpleUploadedFile('课堂.pptx', raw),
                'use_instead_of': self.item['id'], 'revision': version, 'copy_proof': proof})
        for failed in (use(version='stale'), use(raw=self.original), use(proof='wrong')):
            self.assertEqual(failed.status_code, 409)
        self.assertTrue(SourceMaterial.objects.get().included)
        result = use()
        self.assertEqual(result.status_code, 201, result.content[:150])
        self.assertEqual(use().status_code, 409)
        self.assertEqual(SourceMaterial.objects.count(), 2)
        old = SourceMaterial.objects.get(pk=self.item['id'])
        self.assertFalse(old.included)
        self.assertIn('= 80%', old.content)
        current = SourceMaterial.objects.get(included=True)
        self.assertIn('= 75%', current.content)
        self.assertEqual(current.name, '样例 · 修改版 2.pptx')
        self.assertEqual(current.metadata['revised_from'], self.item['id'])
        self.assertNotEqual(result.json()['revision'], self.rev)

    def test_copy_failure_is_atomic_even_after_selection_change(self):
        self.upload(real_survey(), 'pptx')
        response = self.change(slide='2', before='80%', after='75%')
        with patch('workspace.source_views.MAX_TOTAL_SOURCE_CHARS', 1):
            result = self.client.post(self.base, {'file': SimpleUploadedFile('课件.pptx', response.content),
                'use_instead_of': self.item['id'], 'revision': self.rev, 'copy_proof': response['X-Roundtable-Copy']})
        self.assertEqual(result.status_code, 409)
        self.assertTrue(SourceMaterial.objects.get().included)

    def test_ppt_replaces_one_expression_and_preserves_hidden_text_and_speaker_notes(self):
        self.upload(real_survey(), 'pptx')
        hint = self.item['metadata']['presentation_checks'][0]
        self.assertEqual(hint['suggestion'], {'before':'60 ÷ 80 = 80%', 'after':'60 ÷ 80 = 75%'})
        with patch('delivery.provider.generate_reply', side_effect=AssertionError('no model')):
            raw = self.ready(self.change(slide='2', **hint['suggestion']))
        deck = Presentation(BytesIO(raw))
        self.assertEqual(deck.slides[1].shapes[0].text,'支持率：60 ÷ 80 = 75%')
        self.assertEqual(deck.slides[2].shapes[0].text,'支持率：60 ÷ 80 = 80%')
        self.assertEqual(deck.slides[1].notes_slide.notes_text_frame.text,'原有备注')
        self.assertNotIn('percentage', str(extract_presentation(raw)[1]))

    def test_only_the_exact_suggested_change_is_eligible_for_officecli_and_results_are_reread(self):
        self.upload(real_survey(), 'pptx')
        with (patch('workspace.officecli.local_executable', return_value='fake'),
              patch('workspace.officecli.edit_slide', return_value=self.original) as tool):
            self.ready(self.change(slide='2', before='80%', after='72%'))
            tool.assert_not_called()
            hint = self.item['metadata']['presentation_checks'][0]
            self.assertEqual(self.change(slide='2', **hint['suggestion']).status_code, 400)
            self.assertEqual(tool.call_count, 1)

    def test_word_keeps_styles_and_rejects_ambiguous_text(self):
        doc = Document()
        doc.add_paragraph('共 80 人，支持 60 人')
        p = doc.add_paragraph()
        p.add_run('应为 8').bold = True
        p.add_run('0% 的同学').italic = True
        self.upload(_raw(doc), 'docx')
        self.assertEqual(self.change(before='人',after='位').status_code,400)
        revised = Document(BytesIO(self.ready(self.change(before='80%',after='75%'))))
        self.assertEqual(revised.paragraphs[1].text, '应为 75% 的同学')
        self.assertTrue(revised.paragraphs[1].runs[0].bold)
        self.assertTrue(revised.paragraphs[1].runs[1].italic)

    def test_xlsx_preserves_non_target_cells_and_does_not_create_formula(self):
        self.upload(real_book(), 'xlsx')
        for sheet, cell in (('调查表','F2'), ('调查表','A3'), ('内部用途','B1'), ('调查表','A12')):
            self.assertEqual(self.change(sheet=sheet,cell=cell,after='新值').status_code,400)
        changed = self.ready(self.change(sheet='调查表',cell='A2',after='62'))
        self.assertEqual(load_workbook(BytesIO(changed)).active['A2'].value,62)
        string = self.ready(self.change(sheet='调查表',cell='B2',after='=1+1'))
        book = load_workbook(BytesIO(string))
        self.assertEqual(book.active['B2'].value,'=1+1')
        self.assertEqual(book.active['B2'].data_type,'s')
        self.assertEqual(book.active['C2'].value,'001')
        self.assertEqual(book['内部用途']['B1'].value,'不公开的工作表')
        percent = self.ready(self.change(sheet='调查表',cell='D2',after='78%'))
        self.assertEqual(load_workbook(BytesIO(percent)).active['D2'].value,0.78)
        self.assertEqual(self.change(sheet='调查表',cell='D2',after='78').status_code,400)

    def test_xlsx_never_rewrites_a_formula_book_as_plain_values(self):
        self.upload(real_book(formula=True), 'xlsx')
        self.assertEqual(self.change(sheet='调查表',cell='E2',after='71').status_code,400)
        self.assertEqual(self.change(sheet='调查表',cell='A2',after='62').status_code,400)

    def test_pdf_copy_follows_the_requested_order(self):
        import pypdfium2 as pdfium
        from delivery.office.exports import render
        data = render('PDF', '# 第一部分\n\n声音\n\n---\n\n# 第二部分\n\n花园\n\n---\n\n# 第三部分\n\n海岸')[0]
        self.upload(data, 'pdf')
        for invalid in ('', '0', '2,2', '3-2', '1,4', '12-99'):
            self.assertEqual(self.change(pages=invalid).status_code,400)
        output = self.ready(self.change(pages='3，1'))
        with pdfium.PdfDocument(output) as doc:
            self.assertEqual(len(doc),2)
            self.assertIn('海岸',doc[0].get_textpage().get_text_bounded())
            self.assertIn('声音',doc[1].get_textpage().get_text_bounded())
