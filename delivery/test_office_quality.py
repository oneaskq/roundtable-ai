"""Full-size exports with deliberately wrong drafts and correct controls."""
from django.test import SimpleTestCase

from .delivery_formats import delivery_format_offer
from .office.exports import MIME, FormatError, native_check, render


class ClassroomChecks(SimpleTestCase):
    def test_public_classroom_downloads_match_the_visible_revision(self):
        from pathlib import Path
        from django.conf import settings
        from openpyxl import load_workbook
        from workspace.presentation_sources import extract_presentation
        root = Path(settings.BASE_DIR) / 'static' / 'examples'
        body, meta = extract_presentation((root / 'library.pptx').read_bytes(), all_checks=True)
        self.assertEqual(meta['slide_count'], 4)
        self.assertFalse(meta['presentation_checks'])
        self.assertIn('80 人中有 60 人支持，占 75%。', body.split('【第 2 页】')[1].split('【第 3 页】')[0])
        self.assertIn('不能推断全校', body.split('【第 3 页】')[1].split('【第 4 页】')[0])
        book = load_workbook(root / 'library.xlsx')
        self.assertEqual(list(book.active.values)[1:], [('支持', 60, .75), ('其他', 20, .25), ('合计', 80, 1)])
        book.close()

    def test_student_requests(self):
        for text, pages in (
            ('帮我做一份4页的图书馆调查PPT', 4), ('制作一份 PPT，要求 6 页', 6),
            ('写个ppt，一共5页', 5), ('把上一份报告做成6张幻灯片', 6),
            ('帮我做一个PPT，4页', 4), ('给我一份营销方案PPT，整个文档一共6页', 6),
            ('老师要求6页PPT，主题是垃圾分类，帮我做一下', 6), ('帮我把这份PPT改好后发给我', None),
            ('生成4页左右的调研PPT', None), ('制作3到5页的调查PPT', None),
            ('给我做一份4页的Word和PPT', None), ('做个PPT，第4页要放图', None),
            ('制作 PPT，要求 6 页左右', None), ('做一份4页的图书馆PPT，不含封面', None),
        ):
            with self.subTest(text):
                offer = delivery_format_offer(text)
                self.assertIn('PPTX', offer.get('native_formats', []))
                self.assertEqual(offer.get('required_slides'), pages)
        for text in ('帮我把这份PDF转Word', 'PDF 转 Word', '请把PDF转成 Word', 'PDF转Word，不要改内容'):
            self.assertEqual(delivery_format_offer(text).get('native_formats'), ['DOCX'], text)
        for text in ('PDF转Word教程', '怎么把 PDF 转 Word', '不要把PDF转Word', '翻译：把PDF转Word',
                     '帮我写个PPT讲稿', '请检查这份PPT，不要生成文件'):
            self.assertFalse(delivery_format_offer(text)['requested_formats'], text)

    @staticmethod
    def table(rows, fmt):
        if fmt == 'XLSX':
            return rows
        lines = rows.splitlines()
        return '# 调查\n\n## 问卷\n\n' + '\n'.join(
            '|' + row.replace(',', '|') + '|' for row in (lines[0], '---,---,---', *lines[1:]))

    def test_sum_and_units_across_formats(self):
        rows = '选项,人数（人）,占比（%）\n支持,60,75%\n其他,20,25%\n合计,80,100%'
        for fmt in MIME:
            with self.subTest(fmt):
                for bad, diagnostic in ((rows.replace('20,', '30,'), '90'), (rows.replace('75%', '80%'), '75%')):
                    with self.assertRaisesRegex(FormatError, diagnostic):
                        render(fmt, self.table(bad, fmt), review_tables=True)
                self.assertIn('复算 2 项占比', render(fmt, self.table(rows, fmt), review_tables=True)[1])
        # Explicitly preserve direct conversions and keep multi-select survey questions out of single-choice checks.
        render('XLSX', rows.replace('20,', '30,'))
        detail = render('XLSX', rows.replace('20,', '30,').replace('选项', '多选项'), review_tables=True)[1]
        self.assertIn('未复算', detail)

    @staticmethod
    def survey(slides, sheet, **options):
        files = [{'path': '调查.pptx.md', 'content': '# 调查\n\n## 结果\n\n' + slides},
                 {'path': '问卷.xlsx.csv', 'content': '回答,人数,占比\n' + sheet + '\n合计,80,100%'}]
        report = {'passed': True, 'scope': '', 'checks': []}
        native_check({'files': files}, report, ['PPTX', 'XLSX'], **options)
        return report

    def test_conflicting_but_internally_correct_numbers(self):
        correct = '支持,60,75%\n其他,20,25%'
        wrong = '支持,48,60%\n其他,32,40%'
        result = self.survey('支持率：60 ÷ 80 = 75%', wrong)
        self.assertFalse(result['passed'])
        self.assertNotIn('exports', result)
        message = result['checks'][-1]['detail']
        for marker in ('PPTX', 'XLSX', '75%', '60%', '第 2 页', 'C2'):
            self.assertIn(marker, message)
        goal = '图书馆调查共80人，其中60人支持，两个文件必须一致。'
        for text in ('支持率为75%', '80 人中有 60 人支持，占 75%。', '支持率：60 ÷ 80 = 75%'):
            with self.subTest(text):
                self.assertTrue(self.survey(text, correct, request_text=goal)['passed'])
                self.assertFalse(self.survey(text, wrong, request_text=goal)['passed'])
        changed = self.survey('支持率：48 ÷ 80 = 60%', wrong, request_text=goal)
        self.assertFalse(changed['passed'])
        self.assertIn('原要求', changed['checks'][-1]['detail'])
        for different in ('满意率为75%', '去年支持率为75%，今年支持率为60%', '甲班支持率为75%，乙班支持率为60%',
                          '反例：支持率为75%'):
            self.assertTrue(self.survey(different, wrong)['passed'], different)

    def test_scope_is_enforced_only_if_the_request_rules_out_generalization(self):
        data = '支持,60,75%\n其他,20,25%'
        broad = '全校 75% 的同学支持延长图书馆开放时间。'
        goal = '仅代表受访同学，不能推断全校。'
        conflict = self.survey(broad, data, request_text=goal)
        self.assertFalse(conflict['passed'])
        self.assertIn('PPTX 第 2 页', str(conflict['checks']))
        self.assertIn('受访样本', str(conflict['checks']))
        self.assertTrue(self.survey(broad, data)['passed'])
        for text in ('在受访者中，75% 的同学支持。', '不能说“全校 75% 的同学支持”。',
                     '全校 75% 的同学支持吗？', '反例：全校 75% 的同学支持。'):
            self.assertTrue(self.survey(text, data, request_text=goal)['passed'], text)

    def test_prose_in_word_and_pdf_and_count_order(self):
        for fmt in ('DOCX', 'PDF'):
            for text in ('80 份有效问卷中，60 人支持，占 80%。', '80 人，支持60人，占比80%。',
                         '60 ÷ 80 = 80%', '本次问卷，80 人中有 60 人支持，占 80%。'):
                with self.subTest(fmt=fmt, text=text), self.assertRaisesRegex(FormatError, '75%'):
                    render(fmt, text, review_tables=True)
                render(fmt, text.replace('80%', '75%'), review_tables=True)
            for text in ('反例：60 ÷ 80 = 80%', '80人中60人支持，反对率为25%。', '1,080人中60人支持，占5.56%。'):
                render(fmt, text, review_tables=True)
