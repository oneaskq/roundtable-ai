"""Optional answer views derived entirely from the final, public wording.

The model selects a view, never its values or markup. Old records without a
selection can use the same parsers if the structure is unambiguous. A view is
disposable: nothing here changes a stored answer, a quote or a future prompt.
"""
from datetime import date
from decimal import Decimal
import re

from .decision_questions import requests_short_answer, unquoted_request, written_message_request
from .direct_answers import text_transformation
from .direct_format import output_rules

KINDS = ('timeline', 'bars', 'trend', 'share', 'comparison', 'none')
_SHARE = re.compile(r'占比|所占比例|各占(?:多少|百分之多少)|构成|组成|份额|饼图|饼状图|扇形图|环形图|圆环图|'
                    r'(?:时间|开支|支出|开销|花费|经费|预算)(?:都?花在哪|去向|分布|分配|结构)|'
                    r'\b(?:pie|donut|doughnut) chart\b|\b(?:breakdown|composition|proportions?)\b', re.I)
_NOT_PARTS = re.compile(r'多选|重复计|重叠|可兼选|交叉统计|同时进行|并行|不互斥|非互斥|不能相加|'
                        r'待定|未知|不详|未计入|未列入|尚未统计|漏算|还没算|未提供|有遗漏|缺了|缺少|'
                        r'报价|比价|方案|套餐|单价|售价|折扣|月费|得分|分数|成绩|评分|满意度|增长|增幅|'
                        r'收益率|转化率|达标率|通过率|正确率|利率|完成率|准确率|命中率|占用率|覆盖率|出勤率|'
                        r'单选题|同比|环比|较上|份额变化|各自的?比例|'
                        r'\b(?:overlap|growth|score|prices?|rates?|plans?|options?|multiple.choice)\b', re.I)
_PART_UNIT = re.compile(r'%|元|万元|亿元|美元|欧元|港元|人|人次|份|次|个|件|台|单|万人|户|家|张|'
                        r'小时|分钟|秒|天|公里|千米|米|千克|公斤|克|千瓦时|页|字|本|GB|MB|TB|ms|km|kg|kWh|L|ml')
_PARTS_ASK = re.compile(
    r'(?:请|帮我|请帮我)?(?:算算|算一下|计算|看看|看下|看一下|算|画一?[个张]?|做一?[个张]?|给我一?[个张]?)?'
    r'(?:(?:本月|这个月|我的|这几项|这些|各项|各类)?(?:生活开支|开支|花销|支出|用时|时间|任务|人数)?的?)?'
    r'(?:占比|所占比例|各占多少|各占百分之多少|构成|饼图|饼状图|扇形图|环形图|圆环图)')
_COMPARE = re.compile(r'比较|对比|对照|选哪|如何选|怎么选|哪(?:个|家|种|项|一[个家项种])|权衡|取舍|二选一|选[择不]?[甲乙丙AB]|'
                      r'\b(?:vs\.?|versus|compare|comparison|which|choos(?:e|ing)|trade[- ]?offs?)\b', re.I)
_COMPARE_TABLE = re.compile(r'对照表|对比表|比较表|(?:用|做|给|列|生成).{0,5}表格.{0,5}(?:比较|对比|对照)|comparison table', re.I)
_TABLE_OUTPUT = re.compile(
    r'(?:用|以|列成|写成|做成|整理成|改成|生成|换成|转成|排成|只要|只给我?|给我|输出)'
    r'\s*(?:一?[张个份])?\s*(?:markdown\s*)?(?:表格|对照表|比较表|对比表)(?![里中内上下]|的?(?:数据|内容|数字|第))'
    r'|(?:^|[，,。])\s*(?:请)?表格(?:展示|列出|呈现|就好|就行)'
    r'|\b(?:in|as|into|give me|make|create|show me)\s+(?:a\s+)?(?:markdown\s+|comparison\s+)?table\b', re.I)
_OTHER_OUTPUT = re.compile(
    r'(?:不用|不需|不要|不必|不想|无需|别|去掉|避免|取消|禁止).{0,12}(?:表格|对照表|比较表|对比表)'
    r'|表格(?:就)?(?:不要|不用)|(?:纯|只要|只用|只给|只输出)(?:文本|文字)|图表|(?:柱状|条形|折线|趋势|饼)图|可视化'
    r'|(?:如何|怎么|为什么|为啥|教我)(?:使|要使?)?用表格|(?:教我|解释|讨论).{0,8}(?:生成|输出)表格'
    r'|\b(?:no|without|avoid|not|don.t|instead of)\b.{0,16}\btables?\b|\b(?:csv|json|charts?|graphs?|html|excel)\b', re.I)
_PLAIN = re.compile(
    r'(?:只|仅)(?:想|需要|用|要|给我?|显示|保留|返回|输出|写|提供|看|以){0,3}(?:纯)?(?:文字|文本|正文|表格|原文|代码|结果|列表)'
    r'|(?:^|[，,。；;])\s*(?:请你?|麻烦你?|能不能|可以|帮我|再|这次|直接){0,3}(?:把|将)?'
    r'(?:(?:刚才|上面|前面|上一条|这些|它们?)(?:的)?(?:回答|回复|内容|数据)?)?'
    r'(?:还是|就用|改用|改成|换成|用|做成|整理成|列成|转成|给我)(?:一?[张个])?'
    r'(?:文字|文本|表格?)(?:说|回答|说明|展示|显示|列出|呈现)?(?:一下)?(?:就好|就行|我?看看|试试)?[吧吗呢。！？!?\s]*$'
    r'|^(?:纯?(?:文字|文本)|表格|原文)(?:就好|就行)(?:[，,。！!?\s]|$)'
    r'|^(?:图表?|表格)(?:就)?(?:不用|不要)了[，,]\s*(?:只看|看)?(?:原文|文字|文本)'
    r'|^(?:(?:can|could) you |please )?(?:give me|put (?:this|it|that) in|make (?:this|it|that)) a table(?:,? please)?[.!?\s]*$'
    r'|纯文本|纯文字|(?:不(?:要|用|必|需要|许)|别|无需|禁止|去掉|取消|避免|不要再)[^。；，,\n]{0,9}(?:图|可视化|表格)'
    r'|(?:plain\s*text|text\s*only|no (?:graphs?|charts?|visuals?)|without (?:any )?(?:charts?|graphs?)|'
    r'(?:only|just) (?:the )?(?:text|code|table|answer)|(?:do not|don.t) (?:draw|plot|visuali[sz]e))\b', re.I)
_BLOCK = re.compile(r'[\x60<>\x00-\x08\u202a-\u202e\u2066-\u2069]|\[[^\]\n]*\]\(|^\s*[{\[]', re.M)
_UNCERTAIN = re.compile(r'待核实|可能有误|无法确认|未核实|算式有误|不确定|仅作示例|数据缺失|仅为假设|估算|假设|预测|左右|大约|约为')
_BULLET = re.compile(r'^(?:[-+•*](?:\s+|$)|[0-9]{1,2}(?:[.](?![0-9])|[、)])\s*)')
_RANGE = re.compile(r'(?<![0-9])([0-9]{1,2}[:：][0-9]{2})[ \t]*(?:[-–—~～至到−]|→)[ \t]*'
                    r'([0-9]{1,2}[:：][0-9]{2})(?![0-9])')
_REST = re.compile(r'^(?:小?休息|小休|休整|短休|放松|间歇|课间休息|休息一下|休息喝水|休息放松|break|rest)$', re.I)
_DURATION = re.compile(r'[\(（]\s*([0-9]{1,3})\s*(?:分(?:钟)?|min)\s*[\)）]$', re.I)
_OTHER_DAY = re.compile(r'翌日|次日|跨天|跨夜|第二天|二选一|任选其一')
_SEPARATOR = re.compile(r'[，,；;、。！!？?\n]')
_NUMERIC = re.compile(
    r'(?P<label>[\w\u4e00-\u9fff][\w\u4e00-\u9fff .·()（）+/-]{0,23}?)'
    r'(?:[ \t]*[:：=][ \t]*|[ \t]+)'
    r'(?P<value>(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,5})?)[ \t]*'
    r'(?P<unit>[%％]|元|万元|亿元|美元|欧元|港元|元/月|元/年|元/人|人|人次|份|次|个|件|台|单|万|万人|户|家|张|'
    r'小时|分钟|秒|天|周|个月|公里|千米|米|千克|公斤|克|度|千瓦时|分|分贝|页|字|本|GB|MB|TB|ms|km|kg|kWh|kW|L|ml)')
_EXCLUDE_LABEL = re.compile(r'约|估|待定|下限|上限|至少|至多|超过|接近|大概|不足|合计|总计|平均|差额|差价|相差|便宜|贵了|'
                            r'优惠|一共|最高|最低|可能|示例|例如|旧值|错误|未确认|不是|^\d+$')
_DATE = re.compile(r'(?:(\d{4})[年./-])?([0-9]{1,2})[月./-]([0-9]{1,2})[日号]?')
_MONTH = re.compile(r'(?:(\d{4})[年./-])?([0-9]{1,2})月?')
_WEEK = re.compile(r'(?:星期|周)([一二三四五六日天])')
_YEAR = re.compile(r'([0-9]{4})年')
_TOTAL = re.compile(
    r'(?:(?P<work>(?:学习|任务)(?:总时长|总时间|用时|时长|合计|共计|共))|(?P<rest>(?:休息(?:总时长|总时间|时长|合计|共计|共)|共休息))'
    r'|(?P<whole>(?:全程|合计用时|总用时|总耗时|总跨度|共耗时|连同休息共|含休息共|加上[0-9一二三四五六七八九十次分钟 ]{1,15}休息共)))'
    r'(?:仍是|为|是|等于|合计|共计|共)?\s*[:：]?\s*(?P<number>[0-9]{1,4}(?:\.[0-9]{1,2})?)\s*'
    r'(?P<unit>小时|分钟)(?:\s*(?P<extra>[0-9]{1,2})\s*分钟?)?(?=[\s，,。；;！!]|$)')
_END = re.compile(r'(?:最后|最终|预计|最晚)?\s*([0-9]{1,2}[:：][0-9]{2})\s*(?:结束|完成全部任务)(?=[，,。；;！!\s]|$)')
_ORDINAL = re.compile(r'第([0-9]{1,3})(天|周|月|季度|年)')


def selection(value):
    """An invalid optional field must neither publish data nor spoil a valid reply."""
    return value if isinstance(value, str) and value in KINDS else 'none'


def _minutes(clock):
    hour, minute = map(int, clock.replace('：', ':').split(':'))
    if minute >= 60 or hour > 24 or (hour == 24 and minute):
        return -1
    return hour * 60 + minute


def _clean(value):
    return _BULLET.sub('', value.strip()).replace('**', '').strip()


def _timeline(text, slots):
    # Accept a single same-day schedule. No silent omission of unlabelled
    # intervals, overlapping alternatives, gaps or midnight rollovers.
    if not 3 <= len(slots) <= 24 or _OTHER_DAY.search(text):
        return
    start = slots[0].start()
    prefix = text[:start]
    bullet = re.search(r'(?:^|\n)[ \t]*(?:[-+*•]\s+|[0-9]{1,2}[.、)]\s*)?(?:\*\*)?$', prefix)
    if bullet:
        start = bullet.start() + int(prefix[bullet.start():].startswith('\n'))
    elif prefix.rstrip() and prefix.rstrip()[-1] not in '：:，,。；;！!？?':
        return
    rows, last, conflict = [], None, None
    for i, match in enumerate(slots):
        begin, finish = map(_minutes, match.groups())
        if begin < 0 or finish <= begin or last is not None and begin > last:
            return
        if last is not None and begin < last:
            # Only call out a forward-moving, partial overlap. Alternative
            # schedules and nested time ranges stay in their original form.
            if rows[-1]['start'] >= begin or finish <= last:
                return
            conflict = conflict or ('overlap', f'{slots[i - 1][0]} 与 {match[0]} 重叠了 {last - begin} 分钟。请核对这两段的起止时间。')
        last = finish
        stop = _SEPARATOR.search(text, match.end())
        end = stop.start() if stop else len(text)
        if i + 1 < len(slots):
            following = slots[i + 1].start()
            if end >= following or _clean(text[end + 1:following]).strip('，;；,。'):
                return
        label = _clean(text[match.end():end]).lstrip('：:—- ').strip()
        if duration := _DURATION.search(label):
            if int(duration[1]) != finish - begin:
                conflict = conflict or ('duration', f'{match[0]} 是 {finish - begin} 分钟，标注为 {duration[1]} 分钟。请核对这段的时长。')
            label = label[:duration.start()].strip()
        if (not 1 <= len(label) <= 36 or re.search(r'[：:|]|\[\w+\]|[0-9]\s*(?:分|时|秒|h|min)|或改为|也可以', label)
                or not re.search(r'[^\W\d_]', label)):
            return
        rows.append({'label': label, 'start': begin, 'end': finish, 'rest': bool(_REST.fullmatch(label))})
    if len({row['label'] for row in rows}) < 2 or not any(not row['rest'] for row in rows):
        return
    if end < len(text) and text[end] in '。；;':
        end += 1
    return {'kind': 'timeline', 'excerpt': text[start:end], 'rows': rows,
            **({'conflict': conflict} if conflict else {})}


def _schedule_warning(text, chart):
    """Report a precisely checkable disagreement, leaving the advice intact."""
    rows = chart['rows']
    total = rows[-1]['end'] - rows[0]['start']
    rest = sum(row['end'] - row['start'] for row in rows if row['rest'])
    # Compare the separate recap, not a time in a task name or a user's quote.
    _, _, tail = text.partition(chart['excerpt'])
    if not tail or re.search(r'备选|如果|改成|若改|原定|原计划|最迟|不晚于|之前|之后|[“”「」]', tail):
        return ''
    for claim in _TOTAL.finditer(tail):
        if re.search(r'至少|最多|不超过|不含|仅限|不包括|预计|大约|约|不足|超过|单项', tail[max(0, claim.start() - 6):claim.start()]):
            continue
        number = Decimal(claim['number'])
        if claim['unit'] == '小时':
            number = number * 60 + int(claim['extra'] or 0)
        if claim['work']:
            minutes, name = total - rest, '任务合计'
        elif claim['rest']:
            minutes, name = rest, '休息合计'
        else:
            minutes, name = total, '全程'
        if minutes != number:
            return f'按各段起止时间相加，{name} {minutes} 分钟，与“{claim[0].strip()}”不一致。请核对后再采用。'
    match = _END.search(tail)
    if match and not re.search(r'最晚|提前|延后|原本|原来|必须|可以|应当|应在|原先', tail[:match.end()]):
        end = rows[-1]['end']
        if 0 <= _minutes(match[1]) != end:
            return f'最后一个时段在 {end // 60:02d}:{end % 60:02d} 结束，与文中“{match[1]}”不一致。请核对结束时间。'
    return ''


def _period(label):
    """Return a scale and ordinal. Do not interpolate missing periods."""
    if match := _DATE.fullmatch(label):
        try:
            return ('date' if match[1] else 'day', date(int(match[1] or 2000), int(match[2]), int(match[3])).toordinal())
        except ValueError:
            return None
    if (match := _MONTH.fullmatch(label)) and 1 <= int(match[2]) <= 12:
        return ('year-month' if match[1] else 'month', 12 * int(match[1] or 0) + int(match[2]))
    if match := _WEEK.fullmatch(label):
        return ('weekday', '一二三四五六日'.index(match[1].replace('天', '日')))
    if match := _YEAR.fullmatch(label):
        return ('year', int(match[1]))
    if match := _ORDINAL.fullmatch(label):
        return (match[2], int(match[1]))
    return None


def _consecutive(rows):
    periods = [_period(row['label']) for row in rows]
    return (len(rows) >= 3 and all(periods) and
            all(left[0] == right[0] and right[1] == left[1] + 1 for left, right in zip(periods, periods[1:])))


def _parts_source(request):
    """Allow tightly spaced category lists such as '餐饮800元，交通200元'."""
    if '|' in request:
        return _table(request, 'bars', request)
    if not request or len(request) > 5000:
        return
    from .member_address import addressed_body
    body = addressed_body(request)
    # Add an explicit separator only between a Chinese label and its value.
    normalized = re.sub(r'(?<=[\u3400-\u9fff])(?=[0-9])', '：', body)
    return _series(normalized, 'bars', normalized) or _series(body, 'bars', body)


def verified_parts(request):
    """Only a stand-alone question and its complete, single-unit list can be added."""
    if not request or len(request) > 200 or not _SHARE.search(request) or _BLOCK.search(request):
        return
    from .decision_arithmetic import display_percentage
    from .member_address import addressed_body
    body = addressed_body(request)
    if _NOT_PARTS.search(body) or _UNCERTAIN.search(body) or _plain_request(request):
        return
    parts = [s.strip() for s in _SEPARATOR.split(body) if s.strip()]
    if not 3 <= len(parts) <= 7:
        return
    if _PARTS_ASK.fullmatch(parts[0]):
        parts.pop(0)
    elif _PARTS_ASK.fullmatch(parts[-1]):
        parts.pop()
    else:
        return
    if any(not re.fullmatch(r'[\u3400-\u9fffA-Za-z]{1,16}\s*[:：=]?\s*[0-9]+(?:\.[0-9]+)?\s*'
                            r'(?:元|人|份|个|件|次|本|小时|分钟|页|张|克|千克)', s) for s in parts):
        return
    source = _parts_source('，'.join(parts))
    if not source or len(source['rows']) != len(parts) or not _share_view(source, body, '').get('answer_chart'):
        return
    total = sum(Decimal(r['value']) for r in source['rows'])
    items = [{**row, 'percent': display_percentage(Decimal(row['value']), total)} for row in source['rows']]
    return {'unit': source['unit'], 'total': format(total, 'f'), 'items': items}


def _share_view(chart, request, text):
    """Use only a single, explicitly additive breakdown. Never pool rates or alternatives."""
    if not chart:
        return {}
    rows, unit = chart['rows'], chart['unit']
    context = request + '\n' + text
    if (not 2 <= len(rows) <= 6 or not _PART_UNIT.fullmatch(unit) or re.search(r'\n[ \t]*\n', chart['excerpt'])
            or not _SHARE.search(context) or _NOT_PARTS.search(context)
            or any(_period(row['label']) or re.search(r'小计|总额|总数|整体|其中|所有|总量|全体|^总|率$', row['label'])
                   for row in rows)):
        return {}
    amounts = {r['label']: Decimal(r['value']) for r in rows}
    total = sum(amounts.values())
    if sum(v > 0 for v in amounts.values()) < 2:
        return {}
    if unit == '%' and total != 100:
        # These could be rounded or incomplete shares. Never silently scale them.
        return {}
    # Compare a complete set of labeled user values before adding them.
    if re.search(r'[0-9]', request) and not _BLOCK.search(request):
        source = _parts_source(request)
        if source:
            given = {r['label']: Decimal(r['value']) for r in source['rows']}
            if (source['unit'] != unit or given.keys() != amounts.keys()
                    or re.search(r'\n[ \t]*\n', source['excerpt'])):
                return {}
            for name in given:
                if given[name] != amounts[name]:
                    return {'number_warning': f'“{name}”在你的消息中是 {given[name]} {unit}，回答中是 {amounts[name]} {unit}。'
                                              '请先核对原始数据，再比较占比。'}
        elif len(re.findall(r'[0-9]+(?:\.[0-9]+)?', request)) >= 2:
            # Multiple quantities in a request that we cannot reconcile with
            # these rows may be an incomplete list, a change, or mixed units.
            return {}
    # Don't add one set of components when a separate total explicitly disagrees.
    total_pattern = (r'(?:^|[，,。\n;；])\s*(?:(?:以上|这|全部|所有)?[一二三四五六1-6]?项)?'
                     r'(?:合计|合起来|总计|共计|总共|总支出|总金额|总时长)(?:为|是|用时|花费)?[：:]?\s*'
                     r'((?:[0-9]{1,14}|[0-9]{1,3}(?:,[0-9]{3}){1,4})(?:\.[0-9]{1,5})?)\s*'
                     + re.escape(unit) + r'(?=[，,。；;！!？?\s]|$)')
    for claim in re.finditer(total_pattern, context):
        if Decimal(claim[1].replace(',', '')) != total:
            return {}
    return {'answer_chart': chart}


def _share_paragraph(text, request):
    """A separate commentary can include totals, e.g. '这四项合起来是 3,600 元。'"""
    paragraphs = re.split(r'\n[ \t]*\n+', text)
    if not 2 <= len(paragraphs) <= 5:
        return
    found = None
    for paragraph in paragraphs:
        if matched := _series(paragraph, 'share', request):
            if found:
                return
            found = matched
        elif (re.search(r'[:：=]\s*\S|另有|未计入|未列入|缺少|待定|其余|其他项目|未知|不详', paragraph)
              or any(_NUMERIC.fullmatch(_clean(row)) for row in paragraph.splitlines())):
            return
    return found


def _series(text, kind, request):
    rows, unit, start = [], '', None
    # Only convert one contiguous list. Each row must carry the unit and
    # refer to one precise, non-negative value, in the order actually given.
    previous = 0
    for boundary in [m.start() for m in _SEPARATOR.finditer(text)] + [len(text)]:
        left = previous
        previous = boundary + 1
        part = text[left:boundary]
        value = _clean(part)
        if not value:
            continue
        match = _NUMERIC.fullmatch(value)
        if not match and not rows:
            heading = re.match(r'^\s*[^:：]{1,32}[:：]\s*', part)
            if heading:
                match = _NUMERIC.fullmatch(_clean(part[heading.end():]))
                if match:
                    left += heading.end()
        if not match:
            # Reject a partially comparable group, including an unreadable
            # first or last sibling. Standalone titles may end in a colon.
            if (re.search(r'[:：=]\s*\S', value) or _NUMERIC.search(value)
                    or re.match(r'^[\w./-]{1,24}\s+[约≈~±+\-]?[0-9]', value)):
                return
            continue
        if start is None:
            start = left + (len(text[left:boundary]) - len(text[left:boundary].lstrip()))
        elif text[end:left].strip('。；;，,、 \t\n'):
            return
        label = match['label'].strip()
        if _EXCLUDE_LABEL.search(label) or len(rows) >= 12:
            return
        current = match['unit'].replace('％', '%')
        if unit and current != unit:
            return
        unit = current
        rows.append({'label': label, 'value': match['value']})
        end = boundary
    if (len(rows) < 2 or len({row['label'].casefold() for row in rows}) != len(rows)
            or max(Decimal(row['value']) for row in rows) <= 0):
        return
    consecutive = _consecutive(rows)
    if kind == 'trend' and not consecutive:
        return
    if not kind:
        if consecutive:
            kind = 'trend'
        elif _SHARE.search(request):
            kind = 'share'
        elif len(rows) >= 3 or re.search(r'比较|对比|图表|条形图|柱状图|可视化|chart|compare', request, re.I):
            kind = 'bars'
        else:
            return
    if end < len(text) and text[end] in '。；;':
        end += 1
    return {'kind': kind, 'excerpt': text[start:end], 'unit': unit, 'rows': rows}


_SCHEDULE_FIELDS = {
    'range': re.compile(r'时间|起止时间|时段|时间段|时间安排'),
    'start': re.compile(r'开始(?:时间|时刻)?|起始时间'),
    'end': re.compile(r'结束(?:时间|时刻)?|截止时间'),
    'task': re.compile(r'事项|任务|安排|活动|学习内容|学习任务|学习安排|任务内容|具体任务|内容|项目'),
    'duration': re.compile(r'(?:时长|用时|持续时间)(?:\s*[（(]分钟?[）)])?'),
}


def _duration_cell(text, header):
    """Require explicit units in either the cell or the column. Never round."""
    minutes = re.fullmatch(r'([0-9]{1,3})\s*(分(?:钟)?|min)?', text, re.I)
    fixed_minutes = '分' in header
    if minutes and (fixed_minutes or minutes[2]):
        return int(minutes[1])
    if fixed_minutes:
        return
    if hours := re.fullmatch(r'([0-9]{1,2}(?:\.[0-9]{1,2})?)\s*小时', text):
        value = Decimal(hours[1]) * 60
        if value == int(value) and value < 1000:
            return int(value)


def _schedule_table(headers, items):
    """Use all cells or keep the table. Reuse the same interval checks as prose."""
    columns = {key:i for i, name in enumerate(headers) for key, pattern in _SCHEDULE_FIELDS.items()
               if pattern.fullmatch(name)}
    if len(columns) != len(headers) or columns.keys() - {'duration'} not in (
            {'range', 'task'}, {'start', 'end', 'task'}):
        return
    lines, labels = [], []
    for row in items:
        times = (row[columns['range']] if 'range' in columns
                 else row[columns['start']] + '–' + row[columns['end']])
        label = row[columns['task']]
        if not _RANGE.fullmatch(times) or _SEPARATOR.search(label):
            return
        labels.append(_DURATION.sub('', label).strip())
        if 'duration' in columns:
            index = columns['duration']
            minutes = _duration_cell(row[index], headers[index])
            if minutes is None or _DURATION.search(label):
                return
            label += f'（{minutes}分钟）'
        lines.append(times + ' ' + label)
    text = '\n'.join(lines)
    chart = _timeline(text, list(_RANGE.finditer(text)))
    if chart and [row['label'] for row in chart['rows']] == labels:
        return chart


def _table(text, kind, request):
    """Read one complete Markdown table with unambiguous columns."""
    lines = text.splitlines()
    selected = [i for i, line in enumerate(lines) if '|' in line]
    if (not 4 <= len(selected) <= 26 or selected[-1] - selected[0] + 1 != len(selected)
            or '\\' in text or '\t' in text):
        return
    table = []
    for i in selected:
        clean = lines[i].strip().removeprefix('|').removesuffix('|')
        cells = [value.replace('**', '').strip() for value in clean.split('|')]
        if not 2 <= len(cells) <= 4 or (table and len(cells) != len(table[0])) or not all(cells):
            return
        table.append(cells)
    headers, separators, *items = table
    if not all(re.fullmatch(r':?-{3,}:?', cell) for cell in separators):
        return
    if not all(re.fullmatch(r'[\w \-/%％()（）·]{1,22}', name) for name in table[0]):
        return
    if len(headers) > 2 or any(_RANGE.fullmatch(cell) for cell in items[0]):
        if kind not in ('', 'timeline') or _OTHER_DAY.search(text):
            return
        chart = _schedule_table(headers, items)
    elif kind != 'timeline':
        metric = headers[1]
        header = re.fullmatch(r'(?P<title>[^（(]+)[（(](?P<unit>[^)）]+)[)）]', metric)
        title, unit = (header['title'].strip(), header['unit']) if header else (metric, '')
        if (_EXCLUDE_LABEL.search(title) or _UNCERTAIN.search(title)
                or not re.fullmatch(r'[\w -]{1,15}', title) or not re.search(r'[^\W\d_]', title)):
            return
        values = []
        for name, amount in items:
            if not re.fullmatch(r'[\w .·()（）+/-]{1,24}', name):
                return
            if unit and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', amount):
                amount += unit
            if not _NUMERIC.fullmatch(name + '：' + amount):
                return
            values.append(name + '：' + amount)
        chart = _series('\n'.join(values), kind, request)
        if chart and unit and unit.replace('％', '%') != chart['unit']:
            return
        if chart:
            chart['title'] = title
    else:
        return
    if chart:
        chart['excerpt'] = '\n'.join(lines[selected[0]:selected[-1] + 1])
    return chart


_DERIVED = re.compile(
    r'折(?!线)|涨价|调价|调整|上调|下调|上浮|下浮|换算|转换|折算|计算|翻倍|'
    r'(?:减少|增加|减去|加上|提升|降低|乘以?)(?:了|至|到|为|到原来)?[一二三四五六七八九十百千万半两0-9]|加价|扣|加减|优惠|取整|四舍五入|'
    r'均值|平均|估计|估价|税|校正|订正|更正|纠正|修正|改成|改为|纠错|原来|旧值|假如|如果|另算|[+×÷%％0-9]|'
    r'\b(?:discount|adjust|calculate|change|convert|increase|deduct|round|tax|forecast|projected|correct)\w*\b', re.I)


def _number_warning(chart, request, origin='你的消息'):
    """Compare only like-for-like, explicitly supplied data.

    Identical labels with the same unit can still refer to another metric.
    Keep a mismatch advisory, never silently replace what the writer said.
    """
    if (not request or len(request) > 5000 or _BLOCK.search(request) or _UNCERTAIN.search(request)
            or not re.search(r'[0-9]', request)):
        return ''
    source = _table(request, 'bars', request) if '|' in request else _series(request, 'bars', request)
    if not source or source['unit'] != chart['unit']:
        return ''
    context = request.replace(source['excerpt'], '', 1)
    context = re.sub(r'(?<![0-9.])[0-9]{1,2}(?:项|份|个|组|款|张|种)(?![0-9])', '', context)
    if _DERIVED.search(context) or (source.get('title') and chart.get('title')
                                    and source['title'] != chart['title']):
        return ''
    expected = {row['label']: row['value'] for row in source['rows']}
    if set(expected) != {row['label'] for row in chart['rows']}:
        return ''
    for row in chart['rows']:
        name, value, unit = row['label'], row['value'], chart['unit']
        if Decimal(expected[name]) != Decimal(value):
            return (f'“{name}”在{origin}中是 {expected[name]} {unit}，回答中是 {value} {unit}。'
                    '请核对原始数据后再使用。')
    return ''


_REDRAW = re.compile(
    r'(?:原?数据(?:别改|不变)[，,]\s*)?(?:请你?|麻烦你?|能不能|可以|帮我|再|这次|直接){0,3}(?:把|将)?'
    r'(?:(?:刚才|刚刚|上面|前面|上一条|这些|这个|它们?)(?:的)?(?:回答|回复|内容|数据|结果|表格)?(?:我想|能)?)?'
    r'(?:可视化|(?:横向|纵向)?(?:柱状图|条形图|折线图|趋势图|饼图|饼状图|环形图|扇形图)|'
    r'(?:整理成|改成|换成|变成|做成|转成|用|改用|给我|我想看|只要|只用|画成?)'
    r'(?:一?[张个])?(?:横向|纵向)?(?:图表?|柱状图|条形图|折线图|趋势图|饼图|饼状图|环形图|扇形图)(?:展示|显示|表示|呈现)?)'
    r'(?:一下)?(?:就行|就好|我?看看|试试)?'
    r'|(?:请你?|麻烦你?|能不能|可以|帮我|再|这次|直接){0,3}(?:用|改用)(?:柱状图|条形图|折线图|趋势图)'
    r'(?:展示|对比|比较)(?:一下)?(?:这几|上述|上面几)(?:个?月|年|天|周|季度)的(?:人数|数量|次数|数据|销量)'
    r'|(?:(?:can|could) you |please )?(?:put|turn|make|format) (?:this|that|it|the above) '
    r'(?:(?:in|into|as) )?a chart(?:,? please)?', re.I)


def redraw_reference(conversation):
    """Use only the immediately preceding, already authorized question and answer."""
    from .member_address import addressed_body
    if [turn.get('role') for turn in conversation[-3:]] != ['user', 'assistant', 'user']:
        return
    previous, reply, latest = (turn['content'].strip() for turn in conversation[-3:])
    if len(latest) > 80 or not _REDRAW.fullmatch(addressed_body(latest).rstrip('吧吗呢。！？!?. ')):
        return
    # A user's numbers take priority. Never look further back to fill in
    # a missing value, or classify a model's numbers as user-provided.
    if re.search('[0-9]', previous):
        return addressed_body(previous), '你上一条消息'
    if (not re.search('[0-9]', reply) or '【' in reply or reply.startswith('## 当前建议与条件')):
        return
    body = re.sub(r'^(?:DeepSeek|Kimi|千问|Qwen)(?: · [^：:\n]{1,60})?[：:]\s*', '', reply, flags=re.I)
    return body, '上一条回答'


def redraw_warning(chart, reference):
    if reference and chart and chart.get('kind') in ('bars', 'trend', 'share'):
        if chart.get('kind') == 'share':
            original, origin = reference
            source = _parts_source(original)
            if source and source['unit'] == chart['unit']:
                before = {r['label']: Decimal(r['value']) for r in source['rows']}
                after = {r['label']: Decimal(r['value']) for r in chart['rows']}
                if before.keys() != after.keys():
                    return f'回答列出的项目与{origin}不同，请核对项目后再比较占比。'
                if before != after:
                    return f'回答列出的数值与{origin}不同，请核对原始数据后再比较占比。'
            elif source:
                return f'回答使用的单位与{origin}不同，请先核对单位。'
        return _number_warning(chart, *reference)
    return ''


_PROSE = re.compile(r'(?:写|拟|起草|创作)(?:一|个)?(?:篇|个|首|封|则|段)?[^，。！？；：\n]{0,18}'
                    r'(?:感谢信|推荐信|求职信|邀请信|道歉信|申请信|诗歌?|童话|故事|小说|演讲稿|发言稿|剧本)(?:[，。！？；：\s]|$)|'
                    r'\b(?:write|draft|compose)\b.{0,40}\b(?:letter|poem|story|e-?mail|speech|novel)\b', re.I)


def _plain_request(request):
    wording = unquoted_request(request)
    return (_PLAIN.search(wording) or requests_short_answer(wording) or text_transformation(wording)
            or written_message_request(wording) or _PROSE.search(wording) or output_rules(wording))


_SOCIAL = re.compile(r'(?:@[\w.-]+\s+)?(?:你好[呀啊吗]?|您好|大家好|早上?好|晚上好|在吗|谢谢[你啦]?|多谢|收到|好的|再见|'
                     r'hi|hello|hey|ok(?:ay)?|thanks?|thank you|bye)[！!？?。，,.\s]*', re.I)


def allow_view_instruction(request):
    """Leave open-ended choices to the model, skip explicit format contracts and greetings."""
    return bool(request and not _SOCIAL.fullmatch(request.strip()) and not _plain_request(request))


def table_output_requested(request):
    """An explicit table as the deliverable, not data from an existing table."""
    wording = unquoted_request(request)
    return bool(_TABLE_OUTPUT.search(wording) and not _OTHER_OUTPUT.search(wording)
                and not (requests_short_answer(wording) or text_transformation(wording)
                         or written_message_request(wording) or _PROSE.search(wording) or output_rules(wording)))


def _comparison(options, request, kind):
    """Expose the existing options section, never rank or score the options."""
    if kind not in ('', 'comparison') or not isinstance(options, list) or not 2 <= len(options) <= 4:
        return {}
    if not kind and not _COMPARE.search(request):
        return {}
    names, tradeoffs = set(), set()
    for row in options:
        if not isinstance(row, dict):
            return {}
        for field, limit in (('name', 50), ('tradeoffs', 200), ('conditions', 120)):
            value = row.get(field, '')
            if (not isinstance(value, str) or len(value) > limit or value != value.strip()
                    or _BLOCK.search(value) or re.search(r'[\r\n\t|]|\*\*|~~', value)
                    or (not value and field != 'conditions')):
                return {}
        names.add(''.join(row['name'].casefold().split()))
        tradeoffs.add(''.join(row['tradeoffs'].casefold().split()))
    if len(names) != len(options) or len(tradeoffs) != len(options):
        return {}
    return {'option_comparison': {'expanded': bool(kind or _COMPARE_TABLE.search(request))}}


def answer_view(text, request, choice=None, *, latest=None, options=None, schedule=None):
    """Project public metadata. Omission supports old answers, an explicit opt-out wins."""
    if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 5000 or not isinstance(request, str)
            or _BLOCK.search(text)):
        return {}
    kind = selection(choice) if choice is not None else ''
    # A transcript can contain many ordinary messages. Avoid revisiting
    # long source requests on every read when no projection is possible.
    if kind == 'none':
        return {}
    numeric = kind != 'comparison' and len(text) >= 8 and re.search(r'[0-9]', text) and not _UNCERTAIN.search(text)
    if not numeric and not options:
        return {}
    if _plain_request(request) or (latest and latest != request and _plain_request(latest)):
        return {}
    if not options and table_output_requested(latest or request):
        return {}
    comparison = {}
    if options:
        wording = unquoted_request(request) + '\n' + unquoted_request(latest or '')
        comparison = _comparison(options, wording, kind)
    if not numeric:
        return comparison
    text = text.replace('\r\n', '\n').replace('\r', '\n').strip()
    slots = list(_RANGE.finditer(text))
    if '|' in text:
        chart = _table(text, kind, request)
    elif slots or kind == 'timeline':
        chart = _timeline(text, slots) if kind in ('', 'timeline') else None
    else:
        chart = _series(text, kind, request)
        if not chart and (kind == 'share' or not kind and _SHARE.search(request)):
            chart = _share_paragraph(text, request)
    if chart and chart['kind'] == 'share':
        return _share_view(chart, unquoted_request(latest or request), text)
    if chart and chart['kind'] == 'timeline':
        from .schedule_checks import check_slots
        if conflict := chart.get('conflict'):
            reason, message = conflict
            if reason == 'overlap':
                context = request + '\n' + (latest or '') + '\n' + text
                if (not kind and not re.search(r'安排|计划|排班|时间表|日程|排程|schedule', context, re.I)
                        or re.search(r'同时|同步|并行|重叠|可选|备选|方案[一二甲乙AB12]|分组|不同日期|周[一二三四五六日天]|'
                                     r'星期|明天|隔天|另一天|parallel|overlap|alternative', context, re.I)):
                    return {}
            return {'schedule_warning': message}
        warning = _schedule_warning(text, chart) or check_slots(latest or request, chart['rows'], plan=schedule)
        if warning:
            return {'schedule_warning': warning}
    elif chart and (warning := _number_warning(chart, unquoted_request(latest or request))):
        return {'number_warning': warning}
    return {'answer_chart': chart} if chart else comparison
