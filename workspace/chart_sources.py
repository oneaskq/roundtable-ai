"""PowerPoint chart caches only. No formulas, notes, unlinked sheets or remote resolution."""
import re
from typing import NamedTuple

from .source_parsers import SourceParseError

_C = '{http://schemas.openxmlformats.org/drawingml/2006/chart}'
_RID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
_CHART = re.compile(r'ppt/charts/chart[0-9]+\.xml')
_LINK = re.compile(r'(?:\.\./charts/|/ppt/charts/)(chart[0-9]+\.xml)')
_PACKAGE = re.compile(r'(?:\.\./embeddings/|/ppt/embeddings/)([^/]{1,128}\.xlsx)')
_BAD_LINK = '图表引用不是可安全读取的内置数据。请断开外部链接，或将图表改为图片并另附数据表。'
_CACHE = ('strCache', 'strLit', 'numCache', 'numLit')


class Series(NamedTuple):
    text: str
    counts: dict


def chart_part(name):
    return bool(_CHART.fullmatch(name) or re.fullmatch(
        r'ppt/(?:slides/_rels/[^/]+|charts/_rels/chart[0-9]+)\.xml\.rels', name))


def _points(root):
    if root is None:
        return {}
    values = {}
    for cache in root.iter():
        if cache.tag not in {_C + name for name in _CACHE}:
            continue
        for point in cache.findall(_C + 'pt'):
            key, raw = point.get('idx', ''), point.findtext(_C + 'v', '')
            if len(key) > 2 or not key.isascii() or not key.isdigit() or int(key) >= 60 or key in values or len(raw) > 120:
                return {}
            values[key] = ' '.join(raw.split())
    return values


def _series(root):
    # Only plain categorical series with one-to-one pairs. Do not invent
    # categories, percentages, units or numbers for unsupported chart shapes.
    for group in root.findall(f'{_C}chart/{_C}plotArea/*'):
        if group.tag not in {_C + k + 'Chart' for k in ('bar', 'line', 'pie', 'area', 'doughnut', 'radar')}:
            continue
        for series in group.findall(_C + 'ser')[:6]:
            categories = _points(series.find(_C + 'cat'))
            values = _points(series.find(_C + 'val'))
            if (not values or values.keys() != categories.keys() or not all(categories.values())
                    or any(not re.fullmatch(r'-?[0-9]{1,15}(?:\.[0-9]{1,12})?', v) for v in values.values())):
                continue
            title = _points(series.find(_C + 'tx')).get('0', '')
            line = '，'.join(f'{categories[i]} = {values[i]}' for i in sorted(values, key=int))
            counts = {}
            if (title in ('人数', '问卷人数', '受访人数', '学生人数') and len(values) == 2
                    and len(set(categories.values())) == len(values)
                    and all(v.isdigit() and len(v) <= 9 for v in values.values())):
                counts = {categories[i]: int(v) for i, v in values.items()}
            yield Series((title + '　' if title else '') + line, counts)


def chart_conflict(text, chart):
    """Never derive a denominator from an incomplete or unlabelled chart."""
    from .survey_figures import prose_figures
    if len(chart) != 1 or not chart[0].counts:
        return
    counts = chart[0].counts
    if '其他' not in counts and set(counts) != {'支持', '反对'}:
        return
    figures = {(key, part, total) for key, part, total, _, _ in prose_figures(text, '')
               if key in counts and total == sum(counts.values())}
    if len(figures) == 1:
        key, part, total = figures.pop()
        if part != counts[key]:
            return (f'「{key}」正文为 {part}/{total} 人，图表缓存为 {counts[key]} 人。'
                    '请核对原始表格和统计口径，缓存可能未更新。')


def chart_cache(parts, books, targets):
    """Associate a cache with its owning slide. Callers suppress hidden slides."""
    linked, result, resolved_charts = set(), {}, {}
    for path, slide in parts.items():
        if not re.fullmatch(r'ppt/slides/[^/]+\.xml', path):
            continue
        refs = slide.findall(f'.//{_C}chart')
        if not refs:
            continue
        if len(refs) > 12:
            raise SourceParseError('单页图表过多，请拆分后再上传。')
        links = parts.get('ppt/slides/_rels/' + path.rsplit('/', 1)[1] + '.rels')
        resolved = targets(links, 'chart') if links is not None else {}
        caches = []
        for ref in refs:
            name = _LINK.fullmatch(resolved.get(ref.get(_RID), ''))
            if not name:
                raise SourceParseError(_BAD_LINK)
            chart = parts.get('ppt/charts/' + name[1])
            if chart is None or chart.tag != _C + 'chartSpace':
                raise SourceParseError(_BAD_LINK)
            data = chart.find(_C + 'externalData')
            if data is not None:
                rels = parts.get('ppt/charts/_rels/' + name[1] + '.rels')
                packages = targets(rels, 'package') if rels is not None else {}
                link = _PACKAGE.fullmatch(packages.get(data.get(_RID), ''))
                if not link or 'ppt/embeddings/' + link[1] not in books:
                    raise SourceParseError(_BAD_LINK)
                linked.add('ppt/embeddings/' + link[1])
            if slide.get('show') not in ('0', 'false', 'off'):
                if name[1] not in resolved_charts:
                    resolved_charts[name[1]] = tuple(_series(chart))
                caches.append(resolved_charts[name[1]])
        if caches:
            result[slide] = caches
    if linked != books:
        raise SourceParseError(_BAD_LINK)
    return result
