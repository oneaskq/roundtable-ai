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
