"""Extract PDF and screenshot text locally in a time-limited child process."""
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time


_slots = threading.BoundedSemaphore(2)
_DOCUMENT_TIMEOUT = 45


def extract_document(raw, extension):
    from .source_parsers import SourceParseError
    from .sources import MAX_SOURCE_CHARS
    if not _slots.acquire(timeout=1):
        raise SourceParseError('其他材料正在读取，请稍后重试。')
    try:
        proc = subprocess.run(
            [sys.executable, '-I', '-X', 'utf8', str(Path(__file__).resolve()), extension, str(MAX_SOURCE_CHARS)],
            input=raw, capture_output=True, timeout=_DOCUMENT_TIMEOUT, check=False,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if proc.returncode:
            raise SourceParseError('未能读取这份材料，请换一份文件或粘贴文字。')
        payload = json.loads(proc.stdout)
        if 'error' in payload:
            raise SourceParseError(payload['error'])
        return payload['text'], payload['metadata']
    except subprocess.TimeoutExpired:
        raise SourceParseError('材料读取超时，请分成较短的文件或粘贴文字。') from None
    finally:
        _slots.release()


class DocumentError(Exception):
    pass


def _recognize(image, *, deadline=None):
    # Both supported OCR adapters read only local image bytes from stdin.
    if os.name == 'nt':
        engine = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        # Use a fixed, source-controlled command. User bytes go only to stdin.
        script = Path(__file__).with_name('windows_ocr.ps1').read_text(encoding='utf-8')
        command = [str(engine), '-NoProfile', '-NonInteractive', '-Command', script]
    else:
        engine = shutil.which('tesseract')
        if not engine:
            raise DocumentError('本机没有可用的文字识别，请粘贴图片中的文字。')
        langs = subprocess.run([engine, '--list-langs'], capture_output=True, timeout=4).stdout.split()
        selected = [lang for lang in ('chi_sim', 'eng') if lang.encode() in langs]
        if not selected:
            raise DocumentError('本机缺少中文或英文识别语言包，请粘贴文字。')
        command = [engine, 'stdin', 'stdout', '-l', '+'.join(selected)]
    png = io.BytesIO()
    image.convert('RGB').save(png, format='PNG')
    timeout = 15 if deadline is None else min(15, deadline - time.monotonic())
    if timeout <= 0:
        raise DocumentError('材料文字识别超时，请拆分文件或粘贴文字。')
    end = time.monotonic() + timeout
    output = subprocess.run(command, input=png.getvalue(), capture_output=True, timeout=timeout,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if output.returncode:
        raise DocumentError('本机文字识别暂不可用，请粘贴文字或上传带正文的 PDF。')
    text = output.stdout.decode('utf-8-sig').replace('\r\n', '\n').strip()
    if os.name == 'nt':
        try:
            text = _windows_layout(json.loads(text))
        except (ValueError, TypeError, KeyError, IndexError):
            raise DocumentError('识别结果不完整，请重新选择清晰的图片或粘贴文字。') from None
    else:
        text = _tesseract_layout(text, command, png.getvalue(), end)
    # Recognizers can separate Chinese characters as if they were words.
    cjk = r'\u3400-\u9fff，。；：、！？（）'
    return re.sub(rf'(?<=[{cjk}]) +(?=[{cjk}])', '', text)


_CLOCK_TOKEN = r'(?:[01]?\d|2[0-3])[:：][0-5]\d'
_CLOCK_PAIR = re.compile(rf'({_CLOCK_TOKEN})[-—–_一至~～]({_CLOCK_TOKEN})')
_INLINE_CLOCK = re.compile(r'^([0-9][0-9 :：_一至~～–—-]{7,34}[0-9]) *([\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z0-9 ·-]{0,39})$')
_MINUTES_TOTAL = re.compile(r'(?P<key>时\s*长|合\s*计|共)\s+(?P<a>[0-9])\s+(?P<b>[0-9]{1,2})\s+(?=分\s*钟)')


_ONLY_PRICE = re.compile(r'[0-9]{1,9}(?:\.[0-9]{1,2})?元(?:/[\u3400-\u9fff]{1,4})?')
_COLUMN_NAME = re.compile(r'[\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z0-9·-]{0,20}')


def _split_columns(values):
    # A price or clock column must be a complete run next to an equal
    # number of short labels. Never try to reconstruct a whole spreadsheet.
    from itertools import groupby
    for pattern in (_CLOCK_PAIR, _ONLY_PRICE):
        for matched, group in groupby(range(len(values)), lambda i: bool(pattern.fullmatch(values[i]))):
            rows = list(group)
            if not matched or not 2 <= len(rows) <= 24:
                continue
            for offset in (-len(rows), len(rows)):
                names = [i + offset for i in rows]
                if (names[0] >= 0 and names[-1] < len(values)
                        and all(_COLUMN_NAME.fullmatch(values[i]) for i in names)):
                    yield (rows, names) if pattern is _CLOCK_PAIR else (names, rows)


def _line_boxes(tsv, values):
    # Use the second pass for positions only. Its transcription must agree
    # with every nonblank line from the first pass, in the original order.
    boxes, words = [], []
    for row in tsv.splitlines():
        cols = row.split('\t', 11)
        if cols[0] == '4':
            x, y, w, h = map(int, cols[6:10])
            if min(x, y) < 0 or min(w, h) <= 0:
                return
            boxes.append((x, y, x + w, y + h))
            words.append([])
        elif cols[0] == '5':
            words[-1].append(cols[11])
    if values == [''.join(''.join(line).split()) for line in words]:
        return boxes


def _aligned_columns(boxes, left, right):
    paired = set(left + right)
    bottom = -1
    for i, j in zip(left, right):
        x, y, end, base = boxes[i]
        x2, y2, _, base2 = boxes[j]
        height = min(base - y, base2 - y2)
        if (min(y, y2) < bottom or min(base, base2) - max(y, y2) < height * .75
                or max(base - y, base2 - y2) > 2 * height or not 0 <= x2 - end <= 8 * height
                or max(abs(x - boxes[left[0]][0]), abs(x2 - boxes[right[0]][0])) > height):
            return False
        if any(k not in paired and top < max(base, base2) and lower > min(y, y2)
               for k, (_, top, _, lower) in enumerate(boxes)):
            return False
        bottom = max(base, base2)
    return True


def _tesseract_layout(text, command, png, deadline):
    # Most pictures have no split columns. A local, optional TSV read shares
    # the existing deadline and may not make an otherwise usable upload fail.
    if len(text) > 12000:
        return text
    lines = text.split('\n')
    indices = [i for i, line in enumerate(lines) if line.strip()]
    values = [''.join(lines[i].split()) for i in indices]
    candidates = list(_split_columns(values))
    remaining = deadline - time.monotonic()
    if not candidates or len(candidates) > 4 or remaining < 1:
        return text
    try:
        result = subprocess.run([*command, 'tsv'], input=png, capture_output=True, timeout=min(4, remaining))
        if result.returncode or len(result.stdout) > 2_000_000:
            return text
        boxes = _line_boxes(result.stdout.decode('utf-8-sig'), values)
    except (subprocess.TimeoutExpired, OSError, ValueError, IndexError):
        return text
    if not boxes:
        return text
    accepted = [(a, b) for a, b in candidates if _aligned_columns(boxes, a, b)]
    if len(accepted) != 1:
        return text
    left, right = accepted[0]
    rows = [lines[indices[i]].strip() + '  ' + lines[indices[j]].strip() for i, j in zip(left, right)]
    start, stop = indices[min(left + right)], indices[max(left + right)]
    return '\n'.join(lines[:start] + rows + lines[stop + 1:])


def _line_bounds(words):
    return (min(w[1] for w in words), min(w[2] for w in words),
            max(w[1] + w[3] for w in words), max(w[2] + w[4] for w in words))


def _slot_text(match, label):
    start, end = (clock.replace('：', ':') for clock in match.groups())
    if start.zfill(5) >= end.zfill(5):
        return
    # Keep word boundaries for English and mixed labels.
    label = re.sub(r'(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])', '', label)
    return f'{start}–{end} {label}'


def _clock_columns(lines):
    # Some Windows language packs read all clocks first, then all labels,
    # sometimes with the page footer in between. Verify every pair before
    # joining the table. Never reorder unrelated headings or infer a label.
    if len(lines) > 100 or not all(row['words'] for row in lines):
        return {}
    clocks = [i for i, row in enumerate(lines) if _CLOCK_PAIR.fullmatch(row['text'].replace(' ', ''))]
    if not 1 <= len(clocks) <= 24:
        return {}
    boxes = [_line_bounds(row['words']) for row in lines]
    matched = {}
    for i in clocks:
        _, top, right, bottom = boxes[i]
        nearby = [j for j, (left, high, _, low) in enumerate(boxes)
                  if left >= right and high < bottom and low > top]
        if len(nearby) != 1:
            return {}
        j = nearby[0]
        if j in matched or (len(clocks) == 1 and abs(i - j) != 1):
            return {}
        label = lines[j]['text'].strip()
        left, high, _, low = boxes[j]
        if (not _COLUMN_NAME.fullmatch(label.replace(' ', '')) or low <= high or bottom <= top
                or left - right > 3 * min(low - high, bottom - top)):
            return {}
        match = _CLOCK_PAIR.fullmatch(lines[i]['text'].replace(' ', ''))
        slot = _slot_text(match, label)
        if not slot:
            return {}
        matched[j] = i, slot
    if not _aligned_columns(boxes, clocks, list(matched)):
        return {}
    return matched


def _inline_slot(line):
    # Only normalize OCR punctuation and spacing in a complete clock range.
    # Do not turn an isolated 一 into a dash in a sentence, date or amount.
    row = _INLINE_CLOCK.fullmatch(line)
    if row and (match := _CLOCK_PAIR.fullmatch(row[1].replace(' ', ''))):
        return _slot_text(match, row[2]) or line
    return line


def _close_digits(line):
    """Only repair a very narrow spacing split in an explicitly labelled duration."""
    text = line['text']
    match = _MINUTES_TOTAL.search(text)
    if not match:
        return text
    words = line['words']
    hits = [(a, b) for a, b in zip(words, words[1:]) if a[0] == match['a'] and b[0] == match['b']]
    if len(hits) != 1:
        return text
    a, b = hits[0]
    height = min(a[4], b[4])
    if (height <= 0 or abs(a[2] - b[2]) > .2 * height or not 0 <= b[1] - a[1] - a[3] <= .4 * height):
        return text
    return text[:match.end('a')] + text[match.start('b'):]


def _windows_layout(lines):
    groups = _clock_columns(lines)
    slots = dict(groups.values())
    return '\n'.join(slots.get(i) or _inline_slot(_close_digits(row))
                     for i, row in enumerate(lines) if i not in groups).strip()


def _recognize_page(page, text_page, has_native_text, deadline):
    from PIL import ImageDraw
    width, height = page.get_size()
    if not all(math.isfinite(n) and n > 0 for n in (width, height)):
        raise DocumentError('PDF 页面大小无效，请重新导出。')
    if time.monotonic() >= deadline:
        raise DocumentError('材料文字识别超时，请拆分文件或粘贴文字。')
    bitmap = page.render(scale=min(2.4, 2400 / max(width, height)))
    try:
        with bitmap.to_pil().convert('RGB') as image:
            if has_native_text:
                # Mask the actual native-text positions, including a scan's selectable overlay.
                # Equal prices at different positions remain distinct. The converter handles rotated pages.
                convert = bitmap.get_posconv(page).to_bitmap
                draw = ImageDraw.Draw(image)
                # A line box can span a number printed as an image between two native table cells.
                # Mask only ink-bearing characters, never the intervening whitespace.
                import pypdfium2.raw as pdfium_raw
                for index in range(text_page.count_chars()):
                    if chr(pdfium_raw.FPDFText_GetUnicode(text_page, index)).isspace():
                        continue
                    left, bottom, right, top = text_page.get_charbox(index)
                    if left >= right or bottom >= top:
                        continue
                    x1, y1 = convert(left, bottom)
                    x2, y2 = convert(right, top)
                    # Cover rounding and antialiasing at the edges of the reported glyph bounds.
                    draw.rectangle((min(x1, x2) - 2, min(y1, y2) - 2,
                                    max(x1, x2) + 2, max(y1, y2) + 2), fill='white')
            return _recognize(image, deadline=deadline)
    finally:
        bitmap.close()


def _read(raw, extension, limit):
    from PIL import Image, ImageOps
    if extension != '.pdf':
        with Image.open(io.BytesIO(raw), formats=['PNG' if extension == '.png' else 'JPEG']) as image:
            if image.width * image.height > 24_000_000 or max(image.size) > 10000:
                raise DocumentError('图片尺寸过大，请裁剪需要讨论的部分再上传。')
            text = _recognize(ImageOps.exif_transpose(image))
        metadata = {'ocr': True, 'scope': '本机识别的图片文字，请核对金额、姓名等关键内容。'}
    else:
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(raw) as document:
            count = len(document)
            if not 1 <= count <= 40:
                raise DocumentError('每份 PDF 最多 40 页，请选取需要讨论的页面。')
            pages, ocr_pages, incomplete_pages, chars = [], [], [], 0
            first_error = ''
            # Leave time within the child-process limit to finish reading native text on later pages.
            ocr_deadline = time.monotonic() + _DOCUMENT_TIMEOUT - 5
            for index in range(count):
                page = document[index]
                try:
                    text_page = page.get_textpage()
                    try:
                        if text_page.count_chars() > limit + 1:
                            raise DocumentError('PDF 正文超过 12000 字符，请拆分后上传。')
                        part = text_page.get_text_bounded().strip()
                        object_types = [pdfium.raw.FPDF_PAGEOBJ_IMAGE] if part else None
                        if next(page.get_objects(filter=object_types), None) is not None:
                            try:
                                extra = _recognize_page(page, text_page, bool(part), ocr_deadline)
                                if not extra:
                                    raise DocumentError(f'第 {index + 1} 页未识别到图片文字，请检查原件或粘贴正文。')
                            except (DocumentError, subprocess.TimeoutExpired, OSError, pdfium.PdfiumError) as exc:
                                incomplete_pages.append(index + 1)
                                if not first_error:
                                    first_error = (str(exc) if isinstance(exc, DocumentError) else
                                                   f'第 {index + 1} 页无法完成文字识别，请检查原件或粘贴正文。')
                            else:
                                part = part + '\n' + extra if part else extra
                                ocr_pages.append(index + 1)
                    finally:
                        text_page.close()
                    if part:
                        chars += len(part) + (2 if pages else 0)
                        if chars > limit:
                            raise DocumentError('PDF 正文超过 12000 字符，请拆分后上传。')
                        pages.append(part)
                finally:
                    page.close()
        if not pages and first_error:
            raise DocumentError(first_error)
        text = '\n\n'.join(pages)
        scope = ('图片文字使用本机识别，请核对金额等关键内容。' if ocr_pages
                 else '提取 PDF 正文文字，图表与版面请以原件为准。')
        if incomplete_pages:
            numbers = '、'.join(map(str, incomplete_pages))
            scope += f'第 {numbers} 页的图片未能识别出文字，已保留可读取的正文，请对照原件或补充文字。'
        metadata = {'page_count': count, 'ocr': bool(ocr_pages), 'ocr_pages': ocr_pages,
                    'incomplete_ocr_pages': incomplete_pages, 'scope': scope}
    if not text:
        raise DocumentError('没有识别到文字，请上传清晰的材料或直接粘贴文字。')
    if len(text) > limit:
        raise DocumentError('提取文字超过 12000 字符，请拆分后上传。')
    return {'text': text, 'metadata': metadata}


def copy_pdf_pages(raw, order):
    """Operate on untrusted PDFs only in the same bounded child used for intake."""
    from .source_parsers import SourceParseError
    if not _slots.acquire(timeout=1):
        raise SourceParseError('其他文档正在处理，请稍后重试。')
    try:
        proc = subprocess.run([sys.executable, '-I', '-X', 'utf8', str(Path(__file__).resolve()),
                               'copy-pages', json.dumps(order)], input=raw, capture_output=True,
                              timeout=_DOCUMENT_TIMEOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if proc.returncode or not proc.stdout.startswith(b'%PDF-'):
            raise SourceParseError('选页副本回读失败，原件不变。')
        return proc.stdout
    except subprocess.TimeoutExpired:
        raise SourceParseError('PDF 处理超时，请选择更少页面。') from None
    finally:
        _slots.release()


def _copy_pages(raw, order):
    import pypdfium2 as pdfium

    def signature(document, index):
        page = document[index]
        try:
            text = page.get_textpage()
            try:
                return (page.get_size(), page.get_rotation(), text.get_text_bounded())
            finally:
                text.close()
        finally:
            page.close()

    buf = io.BytesIO()
    with pdfium.PdfDocument(raw) as src, pdfium.PdfDocument.new() as dest:
        expected = [signature(src, i) for i in order]
        dest.import_pages(src, pages=order)
        dest.save(buf)
    data = buf.getvalue()
    if len(data) > 2 * 1024 * 1024:
        raise DocumentError('文件过大。')
    with pdfium.PdfDocument(data) as result:
        if len(result) != len(order) or any(signature(result, i) != row for i, row in enumerate(expected)):
            raise DocumentError('PDF 页面回读不一致。')
    return data


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'copy-pages':
            sys.stdout.buffer.write(_copy_pages(sys.stdin.buffer.read(), json.loads(sys.argv[2])))
            sys.exit(0)
        result = _read(sys.stdin.buffer.read(), sys.argv[1], int(sys.argv[2]))
    except DocumentError as exc:
        result = {'error': str(exc)}
    except subprocess.TimeoutExpired:
        result = {'error': '文字识别超时，请裁剪图片或直接粘贴文字。'}
    except Exception:
        result = {'error': '无法读取文件，请检查文件格式、是否加密，或直接粘贴文字。'}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))
