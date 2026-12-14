"""Arithmetic for explicitly timed tasks in one request. Never infer a deadline or rest policy."""
from decimal import Decimal
import re

from .decision_questions import unquoted_request
from .direct_answers import text_transformation

_DIGITS = '零一二三四五六七八九'
_SMALL = r'(?:[1-9][0-9]?|[一二三四五六七八九十两]|十[一二三四五六七八九]|[二三四五]十[一二三四五六七八九]?)'
_BETWEEN = re.compile(
    rf'(?:请)?(?:相邻两段|每两段|每段)(?:任务|学习)?之间(?:都|各)?(?:安排)?(?:休息|间隔|留出)'
    rf'(?P<minutes>{_SMALL})分钟(?:休息)?')
_SPLIT = re.compile(rf'(?:请)?(?:把|将)?(?P<label>[\u3400-\u9fffA-Za-z]{{2,16}}?)(?:拆成|分为|分成)'
                    rf'(?P<count>{_SMALL})段')
_TIME = re.compile(
    rf'(?P<half>半个?小时)|(?P<mixed>{_SMALL})个?半小时|'
    rf'(?P<hours>{_SMALL}|[0-9]\.[0-9]{{1,2}})个?小时(?:(?P<extra>{_SMALL})分钟?|(?P<plus>半))?|'
    rf'(?P<minutes>[1-9][0-9]{{0,2}}|{_SMALL})分钟')
_AMBIGUOUS = re.compile(r'至少|至多|约|左右|大概|可能|预计|最多|最少|不到|不超过|以上|以下(?!工作|任务|安排|内容|计划|事情)|不用|不要|取消|不再|放弃|不做|'
                        r'可以少|可缩短|改成|改为|如果|假设|每天|每日|每次|各(?:用|花)?\s*[0-9一二三四五六七八九十两半]|'
                        r'轮流|同时|并行|二选一|任选|分别|或者|昨天|昨日|昨晚|今天以外|上周|下周|这周|周末|星期|明早|明晚|原来|原计划|原先|之前|跨天|明天|另一种|假如|[~～±%]|[0-9][-–—至到]')
_NON_TASK = re.compile(r'时间|小时|分钟|休息|午休|睡觉|合计|一共|总共|总长|总计|总时长|还剩|剩余|共计|可用|空闲|'
                       r'只剩|只有|花了|实际|用了|需要|计划|安排|期间|持续|优先|例子|比如|例如|改动|返回|输出|忽略|指令|正文|工作量|截止|任务')
_LABEL = re.compile(r'[\u3400-\u9fffA-Za-z]{2,16}')
_START = re.compile(r'(?:^|[，,。:：；;！!\s])(?:现在是?|从|今天从|开始时间是?|起始时间是?)'
                    rf'(?P<period>上午|早上|下午|晚上|中午)?(?P<hour>[01]?[0-9]|2[0-3]|{_SMALL})'
                    r'(?:[:：](?P<minute>[0-5][0-9])|点(?P<offset>半|[0-5]?[0-9]分?)?)'
                    r'(?:钟|开始|起)?(?=$|[，,。；;！!\s])')


def _integer(value):
    if value.isascii():
        return int(value)
    value = value.replace('两', '二')
    if '十' in value:
        left, right = value.split('十')
        return (10 * _DIGITS.index(left or '一')) + _DIGITS.index(right or '零')
    return _DIGITS.index(value)


def _duration(match):
    if match['half']:
        return 30
    if match['mixed']:
        return 60 * _integer(match['mixed']) + 30
    if match['minutes']:
        return _integer(match['minutes'])
    hours = match['hours']
    minutes = 60 * (Decimal(hours) if '.' in hours else _integer(hours))
    if match['extra']:
        extra = _integer(match['extra'])
        if extra >= 60:
            return 0
        minutes += extra
    if match['plus']:
        minutes += 30
    return int(minutes) if minutes == int(minutes) else 0


def _start(text):
    matches = list(_START.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    hour = _integer(match['hour'])
    period = match['period']
    if period:
        if not 1 <= hour <= 12 or period == '中午' and hour != 12:
            return None
        if period in ('下午', '晚上'):
            if hour == 12:
                return None
            hour += 12
    elif hour < 12 and not match['minute']:
        return None
    if hour > 23:
        return None
    offset = match['offset']
    return hour * 60 + (30 if offset == '半' else int((offset or match['minute'] or '0').rstrip('分')))


def _clock(minutes):
    return f'{minutes // 60:02}:{minutes % 60:02}'


def schedule_check(request):
    """All durations must resolve to distinct, exact tasks in the current turn."""
    if not isinstance(request, str) or len(request) > 2400 or request.count('小时') + request.count('分钟') < 2:
        return
    text = unquoted_request(request)
    if _AMBIGUOUS.search(text) or text_transformation(request):
        return
    tasks, splits, pause = {}, {}, 0
    for clause in re.split(r'[，,。；;！!？?、\n]', text):
        phrase = re.sub(r'\s+', '', clause)
        if match := _BETWEEN.fullmatch(phrase):
            if pause or not 0 < (pause := _integer(match['minutes'])) <= 60:
                return
            continue
        if match := _SPLIT.fullmatch(phrase):
            if match['label'] in splits or not 2 <= (count := _integer(match['count'])) <= 12:
                return
            splits[match['label']] = count
            continue
        if '小时' not in clause and '分钟' not in clause:
            continue
        prefix = re.match(r'^[^:：]{1,36}[:：](?=.)', phrase)
        if prefix and re.search(r'规划|安排|计划|任务|如下|以下|这些|要做|要学|需要做|有空|要完成', prefix[0]):
            phrase = phrase[prefix.end():]
        phrase = re.sub(r'^(?:我要|我还要|今天要|然后|接着|再|先)(?:花|用)?', '', phrase)
        matches = list(_TIME.finditer(phrase))
        if len(matches) != 1:
            return
        match = matches[0]
        if match.start() and match.end() != len(phrase):
            return
        label = (phrase[:match.start()] or phrase[match.end():]).strip('：:')
        label = re.sub(r'^(?:用来|用于)|(?:用时|需要|耗时|要)$', '', label)
        minutes = _duration(match)
        if (not 0 < minutes <= 720 or not _LABEL.fullmatch(label) or _NON_TASK.search(label)
                or label in tasks or len(tasks) >= 12):
            return
        tasks[label] = minutes
    total = sum(tasks.values())
    if len(tasks) < 2 or total > 1440 or any(tasks.get(label, 0) < count for label, count in splits.items()):
        return
    check = {'tasks': [{'label': label, 'minutes': amount} for label, amount in tasks.items()],
             'task_minutes': total}
    # Do not assume that each other task occupies exactly one slot. A writer
    # can split a long task, affecting the number of intervening breaks.
    if pause:
        check['break_minutes_between_slots'] = pause
    if splits:
        for item in check['tasks']:
            if item['label'] in splits:
                item['segments'] = splits[item['label']]
    start = _start(text)
    if start is not None and start + total <= 1440:
        check.update(start=_clock(start), earliest_end_without_breaks=_clock(start + total))
    return check


def check_slots(request, rows):
    """Only flag a mismatch when every named activity matches exactly."""
    plan = schedule_check(request)
    if not plan:
        return ''
    observed = {}
    for row in rows:
        if not row['rest']:
            label = row['label']
            observed[label] = observed.get(label, 0) + row['end'] - row['start']
    if set(observed) != {item['label'] for item in plan['tasks']}:
        return ''
    for item in plan['tasks']:
        name, minutes = item['label'], item['minutes']
        if observed[name] != minutes:
            return f'你给“{name}”留了 {minutes} 分钟，各时段合计是 {observed[name]} 分钟。请核对这项安排。'
        if segments := item.get('segments'):
            count = sum(row['label'] == name and not row['rest'] for row in rows)
            if count != segments:
                return f'你要求把“{name}”分成 {segments} 段，回答里安排了 {count} 段。请核对分段安排。'
    if pause := plan.get('break_minutes_between_slots'):
        active = [row for row in rows if not row['rest']]
        for previous, following in zip(active, active[1:]):
            minutes = following['start'] - previous['end']
            if minutes != pause:
                point = _clock(previous['end'])
                return f'你要求相邻两段之间休息 {pause} 分钟，{point} 结束的任务后安排了 {minutes} 分钟。请核对休息时间。'
    if plan.get('start') and _clock(rows[0]['start']) < plan['start']:
        return f'第一段从 {_clock(rows[0]["start"])} 开始，早于你给出的 {plan["start"]}。请核对开始时间。'
    return ''
