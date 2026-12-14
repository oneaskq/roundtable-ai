import hashlib
import io
import zlib
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image, ImageDraw, ImageFont

from .source_parsers import SourceParseError, parse_uploaded_source
from .visual_sources import DocumentError, _read


def text_pdf(text, image=None, rotation=0):
    """Build a real PDF with selectable lines and an optional image above them."""
    content = b'BT /F1 12 Tf 16 TL 30 60 Td ' + b' T* '.join(
        b'(' + line.encode('ascii') + b') Tj' for line in text.splitlines()) + b' ET'
    resources = b'/Font << /F1 5 0 R >>'
    if image is not None:
        resources += b' /XObject << /Im1 6 0 R >>'
        content += b' q 500 0 0 80 30 100 cm /Im1 Do Q'
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 200] /Contents 4 0 R '
        + f'/Rotate {rotation} /Resources << '.encode() + resources + b' >> >>',
        f'<< /Length {len(content)} >>\nstream\n'.encode() + content + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    if image is not None:
        bitmap = zlib.compress(image.convert('RGB').tobytes())
        objects.append((f'<< /Type /XObject /Subtype /Image /Width {image.width} /Height {image.height} '
                        f'/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length {len(bitmap)} >>\n'
                        'stream\n').encode() + bitmap + b'\nendstream')
    output = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f'{number} 0 obj\n'.encode() + obj + b'\nendobj\n')
    xref = len(output)
    output.extend(f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode())
    for offset in offsets:
        output.extend(f'{offset:010} 00000 n \n'.encode())
    output.extend(f'trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode())
    return bytes(output)


class VisualSourceTests(SimpleTestCase):
    def budget_image(self):
        image = Image.new('RGB', (500, 80), color='white')
        ImageDraw.Draw(image).text((12, 8), 'Budget 6800', font=ImageFont.load_default(size=48), fill='black')
        return image

    def test_mixed_pdf_masks_native_body_and_page_number_before_ocr(self):
        native = 'Native quote reference A018\nPage 1'
        for rotation in (0, 90):
            # Compare the actual OCR input with the same rendered page without its text layer.
            with self.subTest(rotation=rotation), patch('workspace.visual_sources._recognize') as ocr:
                snapshots = []
                def recognize(image, **kwargs):
                    self.assertLess(image.getextrema()[0][0], 100, 'The raster quote must still reach OCR')
                    snapshots.append(hashlib.sha256(image.tobytes()).digest())
                    return 'Budget 6800'
                ocr.side_effect = recognize
                raster = self.budget_image()
                native_result = _read(text_pdf(native, rotation=rotation), '.pdf', 12000)
                scan = _read(text_pdf('', raster, rotation), '.pdf', 12000)
                result = _read(text_pdf(native, raster, rotation), '.pdf', 12000)
                self.assertEqual(scan['text'], 'Budget 6800')
                self.assertEqual(result['text'], native_result['text'] + '\nBudget 6800')
                self.assertEqual(result['metadata']['ocr_pages'], [1])
                self.assertEqual(result['metadata']['incomplete_ocr_pages'], [])
                self.assertEqual(snapshots[0], snapshots[1], 'Native glyphs should not reach OCR')

    @patch('workspace.visual_sources._recognize')
    def test_mixed_pdf_keeps_native_text_when_image_has_no_readable_text(self, ocr):
        raw = text_pdf('Native budget 5000', Image.new('RGB', (20, 20), color='blue'))
        for failure in ('', DocumentError('本机文字识别暂不可用')):
            with self.subTest(failure=failure):
                ocr.side_effect = failure if isinstance(failure, Exception) else None
                ocr.return_value = ''
                result = _read(raw, '.pdf', 12000)
                self.assertEqual(result['text'], 'Native budget 5000')
                self.assertFalse(result['metadata']['ocr'])
                self.assertEqual(result['metadata']['incomplete_ocr_pages'], [1])
                self.assertIn('第 1 页的图片未能识别出文字', result['metadata']['scope'])

    @patch('workspace.visual_sources._recognize', return_value='Budget 6800')
    def test_mixed_pdf_counts_native_and_ocr_together_against_the_limit(self, _ocr):
        with self.assertRaises(DocumentError):
            _read(text_pdf('Page 1', self.budget_image()), '.pdf', 12)

    def test_pdf_text_layer_is_preserved_without_ocr(self):
        result = parse_uploaded_source(SimpleUploadedFile('offer.pdf', text_pdf('Internship A - 6 months')))
        self.assertEqual(result['content'], 'Internship A - 6 months')
        self.assertEqual(result['media_type'], 'application/pdf')
        self.assertFalse(result['metadata']['ocr'])
        self.assertFalse(result['metadata']['original_stored'])

    def test_image_extension_must_match_the_actual_format(self):
        data = io.BytesIO()
        Image.new('RGB', (10, 10), color='white').save(data, format='PNG')
        with self.assertRaises(SourceParseError):
            parse_uploaded_source(SimpleUploadedFile('offer.jpg', data.getvalue()))


class WindowsLayoutTests(SimpleTestCase):
    def test_windows_time_labels_rejoin_only_when_the_boxes_agree(self):
        from .visual_sources import _windows_layout
        clock = dict(text='14 ： 40 一 1 5 ： 40', words=[['14', 74, 354, 49, 36], ['40',301,354,52,37]])
        label = dict(text='复 习 语 法', words=[['复',397,353,43,45], ['法',530,354,43,44]])
        for lines in ([clock,label],[label,clock]):
            self.assertEqual(_windows_layout(lines), '14:40–15:40 复习语法')
        for other in (dict(label, words=[['语法',397,430,43,45]]),
                      dict(label, words=[['语法',800,354,52,38]]),
                      dict(label, text='另 一 列 ： 2 0'),
                      dict(label, words=[['语法',140,354,52,38]])):
            self.assertEqual(_windows_layout([clock,other]), clock['text']+'\n'+other['text'])
        self.assertEqual(_windows_layout([]), '')

    def test_no_blanket_join_of_numbers_or_correction_of_misrecognized_characters(self):
        from .visual_sources import _windows_layout
        line = dict(text='亻 壬 务 总 时 长 1 20 分 钟', words=[['1',318,639,13,36], ['20',343,639,50,37]])
        self.assertEqual(_windows_layout([line]), '亻 壬 务 总 时 长 120 分 钟')
        separate = dict(line, words=[['1',318,639,13,36], ['20',550,639,50,37]])
        self.assertEqual(_windows_layout([separate]), separate['text'])
        for text in ('编号 1 20', '金额 1 20 元', '总 时 长 1 20 份'):
            self.assertEqual(_windows_layout([dict(line,text=text)]), text)


class WindowsTimetableTests(SimpleTestCase):
    @staticmethod
    def row(text, x, y):
        return {'text': text, 'words': [[text, x, y, 125, 30]]}

    def test_mixed_clock_column_keeps_spaces_and_footer_after_tasks(self):
        from .visual_sources import _windows_layout
        left = [self.row('09 ： 00 一 09 ： 45',20,70), self.row('09 ： 45 一 1 0 ： 1 5',20,150)]
        right = [self.row('Examine Data',190,69),self.row('核 对 PDF',192,151)]
        footer = self.row('会议室 506',20,230)
        self.assertEqual(_windows_layout(left + [footer] + right),
                         '09:00–09:45 Examine Data\n09:45–10:15 核对 PDF\n会议室 506')
        for rows in (left + right[:1], left + right + [self.row('第二组',380,70)],
                     left + right[::-1][:1], left + [self.row('QA',192,84),right[1]]):
            self.assertEqual(_windows_layout(rows),'\n'.join(line['text'] for line in rows))
        # A single unrelated label several lines away is not enough evidence.
        lines = [left[0],footer,right[0]]
        self.assertEqual(_windows_layout(lines),'\n'.join(line['text'] for line in lines))

    def test_clock_punctuation_is_limited_to_complete_forward_time_ranges(self):
        from .visual_sources import _windows_layout
        def value(raw):
            return _windows_layout([self.row(raw,20,70)])
        self.assertEqual(value('1 4 ： 2 0 一 1 4 ： 3 0 休 息'),'14:20–14:30 休息')
        self.assertEqual(value('09 ： 00 一 09 ： 45 Project A'),'09:00–09:45 Project A')
        for raw in ('2026 一 04 一 1 2', '金额 1 20 元', '1 4 ： 20 一 1 4 ： 1 0 练 琴',
                    '1 4 ： 20 一 1 4 ： 89 吃 饭', '1 4 ： 20 一 1 4 ： 25 150 元',
                    '第 一 组 课 程', '14:20 一 13:10 复习', '14:20 一 14:20 复习'):
            self.assertEqual(value(raw),raw)


class ColumnRecognitionTests(SimpleTestCase):
    @staticmethod
    def as_tsv(rows):
        result = ['level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext']
        for index, (text,x,y) in enumerate(rows,1):
            group = f'1\t1\t1\t{index}'
            result.append(f'4\t{group}\t0\t{x}\t{y}\t130\t28\t-1\t')
            for i, word in enumerate(text.split(), 1):
                result.append(f'5\t{group}\t{i}\t{x}\t{y}\t30\t28\t85\t{word}')
        return '\n'.join(result).encode()

    def layout(self, text, rows):
        import subprocess
        import time
        from .visual_sources import _tesseract_layout
        result = subprocess.CompletedProcess([],0,stdout=self.as_tsv(rows))
        with patch('workspace.visual_sources.subprocess.run',return_value=result) as invoke:
            value = _tesseract_layout(text,['ocr','stdin','stdout','-l','chi_sim+eng'],b'image',time.monotonic()+10)
        self.assertEqual(invoke.call_count,1)
        self.assertEqual(invoke.call_args.args[0][-1],'tsv')
        self.assertLessEqual(invoke.call_args.kwargs['timeout'],4)
        return value

    def test_tesseract_pairs_detected_columns_without_replacing_any_words(self):
        for a,b,c,d in [('13:30 - 14:00','14:00 - 14:45','备 课','学 习'),
                        ('入 门','标 准','99 元/月','159 元/月')]:
            rows = [('列表',12,0),(a,12,50),(b,13,100),(c,161,49),(d,163,101),('备注',12,150)]
            text = f'列表\n\n{a}\n{b}\n\n{c}\n\n{d}\n\n备注'
            expected = f'列表\n\n{a}  {c}\n{b}  {d}\n\n备注'
            self.assertEqual(self.layout(text,rows),expected)
            # Reading the right column first also requires physical agreement.
            reversed_cols = rows[:1] + rows[3:5] + rows[1:3] + rows[-1:]
            self.assertEqual(self.layout(f'列表\n\n{c}\n{d}\n{a}\n{b}\n\n备注',reversed_cols), expected)

    def test_ambiguous_geometry_disagreement_or_a_third_column_keeps_original(self):
        text = '基础\n标准\n99 元\n159 元'
        rows = [('基础',10,25),('标准',10,70),('99 元',162,25),('159 元',162,70)]
        for bad in ([*rows[:3],('199 元',162,70)], [*rows[:3],('159 元',162,90)],
                    [*rows[:3],('159 元',620,70)], [*rows[:3],('159 元',35,70)], rows[:-1]):
            self.assertEqual(self.layout(text,bad),text)
        text += '\n待定'
        self.assertEqual(self.layout(text,rows+[('待定',340,25)]),text)

    def test_location_pass_is_optional_and_shares_the_existing_deadline(self):
        import subprocess
        import time
        from .visual_sources import _tesseract_layout
        text = '基础\n标准\n99 元\n159 元'
        with patch('workspace.visual_sources.subprocess.run') as invoke:
            for body in ('资料正文','已对齐 50 元\n示例 60 元', '金额\n100 元','数'*12001):
                self.assertEqual(_tesseract_layout(body,['ocr'],b'',time.monotonic()+10),body)
            self.assertEqual(_tesseract_layout(text,['ocr'],b'',time.monotonic()+.1),text)
            invoke.assert_not_called()
            invoke.side_effect = [subprocess.TimeoutExpired('ocr',1),OSError('missing'),
                                  subprocess.CompletedProcess([],1),subprocess.CompletedProcess([],0,stdout=b'5\tbroken')]
            for _ in range(4):
                self.assertEqual(_tesseract_layout(text,['ocr'],b'',time.monotonic()+10),text)
            self.assertEqual(invoke.call_count,4)
