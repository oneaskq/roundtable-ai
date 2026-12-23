"""File offers must keep the intent of each action in a list of documents."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from . import delivery_formats as formats


class DeliveryFormats(SimpleTestCase):
    def test_scope_across_files_and_actions(self):
        cases = [
            ('制作三页的课程介绍PPT和Excel及PDF', ['PPT', 'XLSX', 'PDF'], 3),
            ('帮我检查这份PPT再将批注导出Word和PDF', ['DOCX', 'PDF'], None),
            ('把表格写入现有的Excel和Word再导出PDF', ['PDF'], None),
            ('不要生成Word和PDF再制作6页的课程PPT', ['PPT'], 6),
            ('不要' + ' ' * 90 + '专门导出PDF与PPT，另做一份Word', ['DOCX'], None),
            ('给我介绍Word和Excel再导出PDF', ['PDF'], None),
            ('我需要对比Word和PDF', [], None),
            ('请解释怎么做Word和Excel再导出PDF', [], None),
            ('制作 PPT，总共 5 页。另附 Excel 作为参考', ['PPT'], 5),
            ('制作 PPT，共 4 页。再做两页的幻灯片', ['PPT', 'PPTX'], None),
            ('生成汇报PPT，另附Excel，算了，文字就好', [], None),
            ('老师要求做一份 5 页的 PPT，帮我制作一下', ['PPT'], 5),
            ('帮我把这份 PDF 文件改好后发给我', ['PDF'], None),
            ('请导出 Word，不要再制作任何文件', [], None),
            ('制作一份课程总结PPT和PDF', ['PPT'], None),
            ('Convert an attached PDF to Word and Excel', ['DOCX', 'XLSX'], None),
            ('Save the attached Word as a PDF and a PPTX', ['PDF', 'PPTX'], None),
            ('Export the summary of the workbook as a PDF and DOCX', ['PDF', 'DOCX'], None),
            ('Create a 100-word summary then export the slides as a PDF', ['PDF'], None),
        ]
        for text, requested, pages in cases:
            with self.subTest(text=text):
                result = formats.delivery_format_offer(text)
                self.assertEqual(result['requested_formats'], requested)
                self.assertEqual(result.get('required_slides'), pages)
                if requested:
                    self.assertTrue(result['native_goal'].startswith(text + '\n'))
                    self.assertTrue(result['replacement_goal'].startswith(text + '\n'))

    def test_document_lists_share_context_without_rescanning_the_whole_clause(self):
        # Count characters offered to matchers instead of timing the CI host.
        text = '、'.join(f'制作第{i}课的讲义 PDF 和练习 Excel' for i in range(80))
        text += '，再制作一份四页的课程介绍PPT。'
        for name in ('_ACTION', '_ABOUT', '_NEGATIVE', '_INPUT', '_REVIEW_SLIDES'):
            with self.subTest(matcher=name), patch.object(formats, name, wraps=getattr(formats, name)) as matcher:
                offer = formats.delivery_format_offer(text)
                self.assertEqual(offer['native_formats'], ['PDF', 'XLSX', 'PPTX'])
                self.assertEqual(offer['required_slides'], 4)
                examined = sum(len(call.args[0]) for call in matcher.mock_calls)
                self.assertLessEqual(examined, 4 * len(text))


class DeliveryPreview(TestCase):
    def test_long_request_keeps_the_final_instruction_and_original_limits(self):
        def preview(content):
            return self.client.post('/api/delivery-format', {'content': content}, content_type='application/json')

        ending = '。最后请制作四页的课程介绍PPT，附一份Excel。'
        notes = '课程笔记。' * 6000
        text = notes[:30000 - len(ending)] + ending
        self.assertEqual(preview(text).status_code, 401)
        self.client.force_login(get_user_model().objects.create_user(email='preview@example.test'))
        result = preview(text)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['native_formats'], ['PPTX', 'XLSX'])
        self.assertEqual(result.json()['required_slides'], 4)
        self.assertEqual(preview(text + '。').status_code, 400)
