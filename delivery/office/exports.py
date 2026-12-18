"""Bind verified downloads to a revision of its source, never to model-supplied bytes."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import PurePosixPath
import re
import unicodedata

from django.utils.crypto import constant_time_compare, salted_hmac

from workspace.table_checks import check_shares, count_table, has_measures
from .content import FormatError, blocks, reflow_text


MIME = {
    'DOCX': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'PPTX': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'XLSX': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'PDF': 'application/pdf',
}
MAX_BYTES = 2 * 1024 * 1024
_GUIDE = {
    'DOCX': 'Word 稿件用「主题.docx.md」，用 Markdown 标题、正文、列表和表格组织可编辑内容。',
    'PDF': 'PDF 稿件用「主题.pdf.md」，以 Markdown 撰写正文和表格。不要使用 HTML 或表情符号。',
    'PPTX': '演示稿用「主题.pptx.md」，首行 # 封面标题，可附一行副标题。每张新页用 ## 短标题，'
            '每页一个中心结论、2 至 4 条具体短句或一张小表。不要把页码写入正文，不要用横线分隔每个要点。'
            '要求的页数包含封面，避免长段落。最多 60 页、总共约 10000 字。',
    'XLSX': '工作簿用「主题.xlsx.csv」，首行列名，逗号分列，保持每行列数相同。'
            '正确引用含逗号或换行的字段，金额和比例给出明确数值。单张数据表，不支持生成可执行公式。',
}


def native_instructions(formats):
    selected = [f for f in formats if f in MIME]
    if not selected:
        return ''
    return ('\n本轮内置文件导出已确认。系统从你们核对的文本稿制作 ' + '、'.join(selected) +
            '，无需在 required_tools 中列出这些内置导出。每个格式提供一份完整的稿件，'
            '实际路径用恰当的主题替换「主题」。不要输出二进制、base64、转换脚本、外部图片或安装说明。'
            '模型检查数据、论据、引用和所有明确要求，系统负责排版和回读。'
            '只有 system_checks 能证明实际导出和检查情况。不要声称人工验收或看见放映画面。\n'
            + '\n'.join(_GUIDE[f] for f in selected) + '\n')


def selected_formats(state):
    offer = state.get('delivery_format') or {}
    return offer.get('native_formats' if offer.get('native_selected') else 'replacement_formats', ())


def selected_slides(state):
    offer = state.get('delivery_format') or {}
    return offer.get('required_slides') if offer.get('native_selected') else None


class TableMismatch(FormatError):
    def __init__(self, message, number, measure):
        super().__init__(message)
        self.number = number
        self.measure = measure


def _table_review(tables, text):
    count = summed = skipped = 0
    for number, rows in enumerate(tables, 1):
        table = count_table(rows, context=text)
        if table:
            total = sum(table.values)
            if total != table.total:
                raise TableMismatch(f'第 {number} 张表第 {len(rows)} 行第 {table.column+1} 列。'
                                    f'分项相加为 {total}，合计写为 {table.total}。请按原始记录核对分项和合计，'
                                    '若为多选或加权统计，请明确标明口径。', number, 'total')
            summed += 1
        check = check_shares(rows, context=text)
        if not check:
            if not table and has_measures(rows) or table and table.share is not None:
                skipped += 1
            continue
        if check.issue:
            raise TableMismatch(f'第 {number} 张表第 {check.row} 行第 {check.column} 列。{check.issue}', number, 'share')
        count += check.count
    return ((f'已核对 {summed} 张表的分项与合计。' if summed else '') +
            (f'已按表内合计复算 {count} 项占比。' if count else '') +
            (f'{skipped} 张表的列、合计或统计口径不明确，未复算全部数据。' if skipped else ''))


def render(fmt, text, *, review_tables=False, plain=False, required_slides=None, figures=None):
    """No file-system paths, external fetches, user-provided code or formulas."""
    try:
        if fmt not in MIME or plain and fmt not in ('DOCX', 'PDF'):
            raise FormatError('不支持此文件格式。')
        if fmt == 'XLSX':
            from .spreadsheet import grid, workbook
            rows = grid(text)
            tables = [rows]
        else:
            document = reflow_text(text) if plain else blocks(text)
            tables = [block.rows for block in document if block.kind == 'table']
        # Preserve user-authored examples in direct conversions. AI-produced
        # tables with a clear discrepancy must go back to the author.
        checked = _table_review(tables, text) if review_tables else ''
        if review_tables and fmt in ('DOCX', 'PDF'):
            from workspace.survey_figures import percentage_hints
            for index, block in enumerate(document, 1):
                if block.kind in ('body', 'heading', 'item'):
                    error = next(percentage_hints(block.text), None)
                    if error:
                        raise FormatError(f'源稿第 {index} 段。' + error[0])
        if fmt == 'DOCX':
            from .word import word
            data, detail = word(document)
        elif fmt == 'PPTX':
            from .slides import slides
            data, detail = slides(document, required_slides=required_slides, figures=figures)
        elif fmt == 'PDF':
            from .pdf import pdf
            data, detail = pdf(document)
        else:
            data, detail = workbook(rows)
        detail += checked
        if figures is not None:
            from .comparison import document_figures
            figures.extend(document_figures(fmt, text, tables, document if fmt != 'XLSX' else ()))
    except FormatError:
        raise
    except Exception:
        # Renderer errors may include document content or local paths.
        raise FormatError(f'{fmt} 导出失败，请检查正文和表格，拆分较长内容后重试。') from None
    if not data or len(data) > MAX_BYTES:
        raise FormatError(f'生成的 {fmt} 为空或超过 2 MiB，请拆分后再试。')
    return data, detail


def _source(files, fmt):
    ext = '.csv' if fmt == 'XLSX' else '.md'
    suffix = '.' + fmt.lower() + ext
    chosen = [f for f in files if f['path'].lower().endswith(suffix)]
    if not chosen:
        # One unqualified draft may supply Word and PDF. Never guess between
        # multiple matching files or use a different format's dedicated source.
        chosen = [f for f in files if f['path'].lower().endswith(ext)
                  and not re.search(r'\.(?:pptx|docx|pdf|xlsx)\.(?:md|csv)$', f['path'], re.I)
                  and PurePosixPath(f['path']).name.lower() not in ('readme.md', '说明.md')]
    if len(chosen) != 1 or not chosen[0]['content'].strip():
        raise FormatError(f'请提供唯一一份非空的 {suffix} 稿件。')
    src = chosen[0]
    base = PurePosixPath(src['path']).name
    stem = base[:-len(suffix)] if base.lower().endswith(suffix) else base[:-len(ext)]
    name = (stem[:80].rstrip('. ') or '圆桌成果') + '.' + fmt.lower()
    # Avoid a second, conflicting path in the downloadable source archive.
    key = unicodedata.normalize('NFKC', name).casefold()
    if any(unicodedata.normalize('NFKC', f['path']).casefold().startswith(key + '/') for f in files):
        raise FormatError('导出名与目录名冲突，请更换稿件名称。')
    return src, name


@dataclass(frozen=True)
class Output:
    fmt: str
    name: str
    data: bytes
    detail: str
    receipt: str
    figures: tuple = ()


def _receipt(src, fmt, name, data, detail, slides, figures):
    # The worker renders outside the transaction. Verify the *same* bytes
    # against their source at commit without holding the DB lock to re-render.
    payload = [src, fmt, name, sha256(data).hexdigest(), detail, slides, figures]
    return salted_hmac('roundtable.document-writer.v1', json.dumps(payload, sort_keys=True, ensure_ascii=False),
                       algorithm='sha256').hexdigest()


def native_check(bundle, report, required_formats, *, rendered=None, required_slides=None, request_text=''):
    """Collect real checks for review, or verify the worker's output at commit."""
    native = [f for f in required_formats if f in MIME]
    if not native:
        return ()
    outputs, meta = [], []
    for fmt in native:
        check = {'path': '', 'check': f'{fmt} 生成与回读', 'status': 'failed'}
        try:
            src, name = _source(bundle['files'], fmt)
            check['path'] = name
            pages = required_slides if fmt == 'PPTX' else None
            if rendered is None:
                figures = []
                data, detail = render(fmt, src['content'], review_tables=True, required_slides=pages, figures=figures)
                out = Output(fmt, name, data, detail, _receipt(src, fmt, name, data, detail, pages, figures),
                             tuple(figures))
            else:
                out = next((o for o in rendered if isinstance(o, Output) and o.fmt == fmt), None)
                if (not out or out.name != name or not constant_time_compare(
                        out.receipt, _receipt(src, fmt, name, out.data, out.detail, pages, out.figures))):
                    raise FormatError('缺少与这份稿件一致的文件回读记录，请重新制作。')
            outputs.append(out)
            meta.append({'format': fmt, 'name': name, 'size': len(out.data), 'source': src['path'],
                         'detail': out.detail,
                         'source_sha256': sha256(src['content'].encode()).hexdigest(),
                         'sha256': sha256(out.data).hexdigest()})
            check.update(status='passed', detail=out.detail)
        except FormatError as error:
            check['detail'] = str(error)
            if isinstance(error, TableMismatch):
                check['table_retry'] = {'format': fmt, 'number': error.number, 'measure': error.measure}
            report['passed'] = False
        report['checks'].append(check)
    report['scope'] += ' 原生文件已按列出的项目检查。回读核对文字或单元格，不代表内容正确或实际放映效果通过。'
    if required_slides and 'PPTX' in native:
        report['required_slides'] = required_slides
    if len(outputs) == len(native):
        from .comparison import compare_figures
        comparisons = compare_figures(outputs, request_text)
        if not comparisons and len(native) > 1:
            comparisons = [{'status': 'not_run', 'detail': '未识别到可直接对照的同口径调查指标，请核对不同文件中的数据。'}]
        report['comparisons'] = comparisons
        for row in comparisons:
            if row['status'] == 'failed':
                report['passed'] = False
                report['checks'].append({'path': '', 'check': '数据一致性', **row})
        if report['passed']:
            report['exports'] = meta
    return tuple(outputs)


def exported_files(artifact):
    if artifact.review_status != 'ready' or artifact.kind != 'bundle':
        return []
    entries = artifact.validation.get('exports', []) if isinstance(artifact.validation, dict) else []
    return [{'format': e['format'], 'name': e['name'], 'size': e['size'], 'detail': e.get('detail', ''),
             'url': f"/api/artifacts/{artifact.id}/exports/{e['format'].lower()}"}
            for e in entries if isinstance(e, dict) and e.get('format') in MIME
            and isinstance(e.get('name'), str) and isinstance(e.get('size'), int)]


def download_data(artifact, fmt):
    if fmt not in MIME or artifact.review_status != 'ready' or artifact.kind != 'bundle':
        raise FormatError('没有可用的文件。')
    entries = artifact.validation.get('exports', []) if isinstance(artifact.validation, dict) else []
    spec = next((e for e in entries if isinstance(e, dict) and e.get('format') == fmt), None)
    if not spec:
        raise FormatError('未找到这份导出文件。')
    from ..artifact_bundles import artifact_bundle
    src, name = _source(artifact_bundle(artifact)['files'], fmt)
    output = artifact.outputs.filter(format=fmt).first()
    if (not output or spec.get('name') != name or spec.get('source') != src['path']
            or spec.get('source_sha256') != sha256(src['content'].encode()).hexdigest()):
        raise FormatError('文件信息与已确认版本不一致。')
    data = bytes(output.data)
    if not (0 < len(data) <= MAX_BYTES and len(data) == spec.get('size')
            and sha256(data).hexdigest() == spec.get('sha256')):
        raise FormatError('文件校验未通过，请重新制作。')
    return name, data
