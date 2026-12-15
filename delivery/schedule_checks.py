"""Arithmetic for explicitly timed tasks in one request. Never infer a deadline or rest policy."""
from decimal import Decimal
import re

from .decision_arithmetic import display_percentage, percentage_tenths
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
# A decimal duration such as "1.5小时" must never lose its leading digit.
_LIST_MARKER = re.compile(
    r'(?m)^[ \t]*(?:[-*•][ \t]+|[（(][1-9][0-9]?[)）]|[1-9][0-9]?(?:[)）、]|[.．](?![0-9])))[ \t]*')
_LEADING_START = re.compile(
    rf'^(?:今天从?|从|现在是?)?[ \t]*(?P<when>(?:上午|早上|下午|晚上|中午)?'
    rf'(?:[01]?[0-9]|2[0-3]|{_SMALL})(?:[:：][0-5][0-9]|点(?:半|[0-5]?[0-9]分?)?))'
    r'(?:钟)?[ \t]*(?:开始(?!时间)|(?=先))[:：]?[ \t]*')
_PARTIAL = re.compile(r'(?:只|仅|先)(?:要|需|帮我|给我)?(?:安排|排|列出|列|展示|给出|做)|可选|选做|二选|选其|择一|'
                      r'暂时不|暂不|不安排|不排|不算|不包括|先不|除外|不含|备选|任选|挑|暂缓|跳过|部分|选两项')
_START = re.compile(r'(?:^|[，,。:：；;！!\s])(?:现在是?|从|今天从|开始时间是?|起始时间是?)'
                    rf'(?P<period>上午|早上|下午|晚上|中午)?(?P<hour>[01]?[0-9]|2[0-3]|{_SMALL})'
                    r'(?:[:：](?P<minute>[0-5][0-9])|点(?P<offset>半|[0-5]?[0-9]分?)?)'
                    r'(?:钟|开始|起)?(?=$|[，,。；;！!\s])')
_CHANGE = r'(?:改成|改为|改到|换成|调整为|调到|设为|缩短到|延长到)'
_REPLACE_BREAK = re.compile(
    rf'(?:不用|不要)每次休息(?P<old>{_SMALL})分钟[,，](?:改成|改为)?(?P<pause>{_SMALL})分钟(?:就好|就行)[。.!！]?')
_SHIFT = re.compile(
    r'(?:(?:其[他余]|别的)(?:安排)?不变[,，])?(?:请|帮我)?(?:把|将)?'
    r'(?:(?:开始|起始)时间(?P<move>往前挪|往后挪|提前|推迟|推后)|'
    r'(?P<task>[\u3400-\u9fffA-Za-z]{2,16}?)(?P<adjust>多加|增加|多用|减少|少用|少花|多|少))'
    r'(?P<duration>[\d一二两三四五六七八九十半个小时分钟.]{2,12})'
    r'(?:[,，](?:其[他余]|别的)(?:安排)?(?:不变|照旧))?[吧。.!！]?')
_ADJUSTMENT = re.compile(
    rf'(?:按(?:上面|刚才|之前|原来)的?(?:日程|安排|时间表)[,，]?)?(?:(?:其[他余]|别的)(?:安排)?不变[,，])?'
    rf'(?:请|帮我|能不能|能|可以|那就)?(?:只)?(?:把|将)?(?:'
    rf'(?P<between>(?:相邻两段|每两段|每段|两段)(?:任务|学习)?之?间的?|每次)?(?:休息(?:时间)?(?:{_CHANGE}|只要)|{_CHANGE}休息)'
    rf'(?P<pause>{_SMALL})分钟|'
    rf'(?P<no_pause>(?:中间)?(?:去掉休息|取消休息|我?不(?:用|要|打算)休息|休息去掉|休息取消))|'
    rf'(?P<start_label>开始时间)?(?:{_CHANGE}|从)(?P<start>(?:上午|早上|下午|晚上|中午)?(?:[0-9]{{1,2}}|{_SMALL})'
    rf'(?:[:：][0-9]{{2}}|点(?:半|[0-9]{{1,2}}分?)?))(?(start_label)(?:开始)?|开始)|'
    rf'(?P<task>[\u3400-\u9fffA-Za-z]{{2,16}}?)(?:的?时间)?{_CHANGE}(?P<duration>[\d一二两三四五六七八九十半个小时分钟.]{{2,12}}))'
    rf'(?:[,，](?:其[他余]|别的)(?:安排)?(?:保持不变|不变|照旧|都不动))?[吧吗]?[。.!！?？]?')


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


def _with_breaks(plan, start):
    """Lower bound only. Further splits would add more breaks."""
    plan.pop('earliest_end_with_breaks', None)
    pause = plan.get('break_minutes_between_slots')
    if pause and start is not None:
        gaps = sum(item.get('segments', 1) for item in plan['tasks']) - 1
        finish = start + plan['task_minutes'] + gaps * pause
        if finish <= 1440:
            plan['earliest_end_with_breaks'] = _clock(finish)
    return plan


def schedule_check(request):
    """All durations must resolve to distinct, exact tasks in the current turn."""
    if not isinstance(request, str) or len(request) > 2400 or request.count('小时') + request.count('分钟') < 2:
        return
    from .member_address import addressed_body
    text = addressed_body(unquoted_request(request)).strip()
    if _AMBIGUOUS.search(text) or text_transformation(request):
        return
    text = _LIST_MARKER.sub('', text)
    # Match explicit starts with or without a space, a line break, or a
    # following first task. An isolated bare time remains ambiguous.
    text = _LEADING_START.sub(r'从\g<when>开始，', text, count=1)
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
    return _with_breaks(check, start)


def revised_schedule(conversation):
    """Carry exact user-authored times through up to three adjacent edits.

    Never reconstruct a constraint from a previous model answer. A different
    intervening task, an implicit referent or a conditional edit breaks the chain.
    """
    from .member_address import addressed_body

    changes = []
    for turn in reversed(conversation):
        if turn.get('role') != 'user':
            continue
        text = turn.get('content')
        if not isinstance(text, str) or len(text) > (2400 if changes else 120):
            return
        text = addressed_body(text).strip()
        compact = re.sub(r'\s+', '', text)
        compact = re.sub(r'^我改主意了[,，]', '', compact)
        compact = re.sub(r'[,，](?:几点(?:能)?结束|给我?个新版)[吧吗？?。!！]?$', '', compact)
        if re.fullmatch(r'[0-9]{1,2}[:：][0-9]{2}开始[吧。.!！]?', compact):
            compact = '从' + compact
        if change := _ADJUSTMENT.fullmatch(compact) or _REPLACE_BREAK.fullmatch(compact) or _SHIFT.fullmatch(compact):
            if len(changes) >= 3:
                return
            changes.append(change)
            continue
        if not changes or not (plan := schedule_check(text)):
            return
        break
    else:
        return

    start = None
    if 'start' in plan:
        hours, minutes = map(int, plan['start'].split(':'))
        start = 60 * hours + minutes
    for change in reversed(changes):
        if change.re is _SHIFT:
            duration = _TIME.fullmatch(change['duration'])
            amount = _duration(duration) if duration else None
            if not amount or not 0 < amount <= 720:
                return
            if change['move']:
                if start is None:
                    return
                start += -amount if change['move'] in ('提前', '往前挪') else amount
                if not 0 <= start < 1440:
                    return
            else:
                matches = [item for item in plan['tasks'] if item['label'] == change['task']]
                if len(matches) != 1:
                    return
                task = matches[0]
                task['minutes'] += -amount if change['adjust'] in ('减少', '少用', '少花', '少') else amount
                if not task.get('segments', 1) <= task['minutes'] <= 720:
                    return
        elif change['pause']:
            # "休息改成五分钟" alone could refer to the total rest time.
            if change.re is _REPLACE_BREAK:
                old = _integer(change['old'])
                if old != plan.get('break_minutes_between_slots', old):
                    return
            elif not change['between'] and 'break_minutes_between_slots' not in plan:
                return
            pause = _integer(change['pause'])
            if not 0 < pause <= 60:
                return
            plan['break_minutes_between_slots'] = pause
        elif change['no_pause']:
            plan['break_minutes_between_slots'] = 0
        elif change['start']:
            start = _start('从' + change['start'] + '开始')
            if start is None:
                return
        else:
            task = next((item for item in plan['tasks'] if item['label'] == change['task']), None)
            duration = _TIME.fullmatch(change['duration'])
            if not task or not duration:
                return
            amount = _duration(duration)
            if not task.get('segments', 1) <= amount <= 720:
                return
            task['minutes'] = amount
    total = sum(item['minutes'] for item in plan['tasks'])
    gaps = sum(item.get('segments', 1) for item in plan['tasks']) - 1
    if (start or 0) + total + gaps * plan.get('break_minutes_between_slots', 0) > 1440:
        return
    plan['task_minutes'] = total
    if start is not None:
        plan.update(start=_clock(start), earliest_end_without_breaks=_clock(start + total))
    return _with_breaks(plan, start)


def check_slots(request, rows, *, plan=None):
    """Check exact labels. Never assign a new task name to a missing slot."""
    plan = plan or schedule_check(request)
    if not plan:
        return ''
    observed = {}
    for row in rows:
        if not row['rest']:
            label = row['label']
            observed[label] = observed.get(label, 0) + row['end'] - row['start']
    expected = {item['label'] for item in plan['tasks']}
    if observed and set(observed) < expected and not _PARTIAL.search(request):
        # Only the displayed schedule is checked. The task may be combined
        # with another item or discussed elsewhere in the text.
        missing = [f'“{t["label"]}”（{t["minutes"]} 分钟）' for t in plan['tasks'] if t['label'] not in observed]
        note = '、'.join(missing[:2]) + (f'等 {len(missing)} 项' if len(missing) > 2 else '')
        return f'时间表中没有单列{note}。请核对是否已合并或遗漏。'
    if set(observed) != expected:
        return ''
    for item in plan['tasks']:
        name, minutes = item['label'], item['minutes']
        if observed[name] != minutes:
            return f'你给“{name}”留了 {minutes} 分钟，各时段合计是 {observed[name]} 分钟。请核对这项安排。'
        if segments := item.get('segments'):
            count = sum(row['label'] == name and not row['rest'] for row in rows)
            if count != segments:
                return f'你要求把“{name}”分成 {segments} 段，回答里安排了 {count} 段。请核对分段安排。'
    if (pause := plan.get('break_minutes_between_slots')) is not None:
        active = [row for row in rows if not row['rest']]
        for previous, following in zip(active, active[1:]):
            minutes = following['start'] - previous['end']
            if minutes != pause:
                point = _clock(previous['end'])
                if pause == 0:
                    return f'你要求中间不休息，{point} 结束的任务后仍有 {minutes} 分钟间隔。请核对时间。'
                return f'你要求相邻两段之间休息 {pause} 分钟，{point} 结束的任务后安排了 {minutes} 分钟。请核对休息时间。'
    if plan.get('start') and _clock(rows[0]['start']) < plan['start']:
        return f'第一段从 {_clock(rows[0]["start"])} 开始，早于你给出的 {plan["start"]}。请核对开始时间。'
    return ''


_LOOKUP_PREFIX = re.compile(
    r'^(?:请问|那(?:么)?|所以)?[,，]?(?:按(?:照)?(?:上面|刚才|这份|上一?[张版份])的?(?:安排|时间表|日程)[,，]?)?我?')
_LENGTH = r'(?:多久|多长时间|多少(?:分钟|时间|小时))'
_REST_CHOICE = r'(算上|计入|加上|含|包括|不计入|不算|不含|去掉|扣除)休息(?:时间)?'
_CHANGE_BASIS = re.compile(_REST_CHOICE)
_SHARE_QUERY = re.compile(
    rf'(?:{_REST_CHOICE}[,，]?)?([\u3400-\u9fffA-Za-z]{{2,16}}?)(?:用时|时间)?占了?'
    r'(总?学习时间|任务时间|总时间|总时长|全程(?:时间)?)?的?(?:百分之多少|多少|多大比例|比(?:有|是)?多少)')
_LOOKUPS = {
    'end': re.compile(r'(?:几点(?:能|可以)?(?:结束|完成|做完)|(?:什么时候|到几点)(?:能|可以)?结束|(?:能|要)?(?:学|做)到几点)'),
    'breaks': re.compile(r'(?:一共|总共|合计)?(?:要|能|可以)?休息(?:时间)?(?:一共|总共|合计)?(?:是|有)?'
                         rf'(?:几次|多少次|{_LENGTH})'),
    'task_minutes': re.compile(r'(?:(?:不算|不含|除去|去掉|扣除)休息(?:时间)?[,，]?|(?:学习|任务)时间)'
                               rf'(?:一共|总共|合计)?(?:是|有|要)?{_LENGTH}'),
    'elapsed_minutes': re.compile(rf'(?:算上休息[,，]?|包括休息[,，]?)?(?:一共|总共|加起来|全程)(?:是|有|要)?{_LENGTH}'),
    'named_task': re.compile(rf'([\u3400-\u9fffA-Za-z]{{2,16}}?)(?:一共|总共|合计)(?:是|有|要)?{_LENGTH}'),
    'share': _SHARE_QUERY,
}


def _share_lookup(match, plan, result, change):
    """Never silently choose between elapsed time and active time."""
    choice, label, scope = match.groups()
    basis = ''
    if choice:
        basis = 'tasks' if choice.startswith(('不', '去', '扣')) else 'elapsed'
    if scope:
        explicit = 'tasks' if '学习' in scope or '任务' in scope else 'elapsed'
        if basis and basis != explicit:
            return
        basis = explicit
    if change:
        basis = 'tasks' if change[1].startswith(('不', '去', '扣')) else 'elapsed'
    if label == '休息':
        if basis == 'tasks' or not result['break_minutes']:
            return
        minutes, basis = result['break_minutes'], 'elapsed'
    else:
        minutes = next((t['minutes'] for t in plan['tasks'] if t['label'] == label), None)
        if not minutes:
            return
    item = {'label': label, 'minutes': minutes}
    if basis != 'elapsed':
        item['tasks'] = display_percentage(minutes, result['task_minutes'])
    if basis != 'tasks' and (basis or result['break_minutes']):
        item['elapsed'] = display_percentage(minutes, result['elapsed_minutes'])
    return item


def schedule_recap(conversation):
    """Recompute a lookup from one authorized, internally consistent timetable.

    The previous answer only supplies its proposed slots. It never replaces
    a user constraint or serves as evidence that the work actually happened.
    """
    from .answer_charts import answer_view
    from .member_address import addressed_body

    if len(conversation) < 3:
        return
    def lookup_text(body):
        return _LOOKUP_PREFIX.sub('', re.sub(r'\s+', '', addressed_body(body))).rstrip('呢呀啊。！!？?')

    last = conversation[-1].get('content')
    if not isinstance(last, str) or len(last) > 100:
        return
    text = lookup_text(last)
    change = _CHANGE_BASIS.fullmatch(text)
    turns = conversation[-5:] if change else conversation[-3:]
    roles = ['user', 'assistant'] * (2 if change else 1) + ['user']
    if ([row.get('role') for row in turns] != roles or any(
            'quoted_answer' in row or not isinstance(row.get('content'), str) for row in turns)):
        return
    original, reply, question = (row['content'] for row in turns[:3])
    if len(question) > 100 or len(reply) > 5000:
        return
    if change:
        # Allow a single adjacent change of denominator. The intermediate
        # answer may identify the context but never supplies a number.
        prior = turns[3]['content']
        if (len(prior) > 240 or not re.search(r'[%％]|百分之', prior)
                or re.search(r'\d[:：]\d|[|`>]', prior) or not (match := _SHARE_QUERY.fullmatch(lookup_text(question)))):
            return
        field = 'share'
        conversation = conversation[:-2]
    else:
        for field, pattern in _LOOKUPS.items():
            if match := pattern.fullmatch(text):
                break
        else:
            return
    plan = schedule_check(original) or revised_schedule(conversation[:-2])
    if not plan or _PARTIAL.search(original):
        return
    chart = answer_view(reply, original, schedule=plan).get('answer_chart')
    if not chart or chart['kind'] != 'timeline':
        return
    rows = chart['rows']
    if (rows[0]['rest'] or rows[-1]['rest'] or any(a['rest'] and b['rest'] for a, b in zip(rows, rows[1:]))
            or {r['label'] for r in rows if not r['rest']} != {t['label'] for t in plan['tasks']}):
        return
    breaks = [r for r in rows if r['rest']]
    rest = sum(r['end'] - r['start'] for r in breaks)
    result = {'requested': field, 'start': _clock(rows[0]['start']), 'end': _clock(rows[-1]['end']),
              'task_minutes': plan['task_minutes'], 'break_count': len(breaks), 'break_minutes': rest,
              'elapsed_minutes': rows[-1]['end'] - rows[0]['start']}
    if field == 'named_task':
        task = next((t for t in plan['tasks'] if t['label'] == match[1]), None)
        if not task:
            return
        result['named_task'] = {'label': task['label'], 'minutes': task['minutes']}
    if field == 'share':
        if not (share := _share_lookup(match, plan, result, change)):
            return
        result['share'] = share
    return result


def checked_recap_reply(text, recap):
    """Flag only one exact, unqualified answer in the requested dimension."""
    if not isinstance(text, str) or len(text) > 80:
        return text
    compact = re.sub(r'[ \t]', '', text).rstrip('。！!.')
    compact = re.sub(r'^按(?:照)?(?:上面|刚才|上一?[张版份])的?(?:安排|时间表|日程)[,，]', '', compact)
    field = recap['requested']
    if field == 'share':
        item = recap['share']
        if 'tasks' in item and 'elapsed' in item:
            return text
        active = 'tasks' in item
        total = recap['task_minutes' if active else 'elapsed_minutes']
        name, minutes = item['label'], item['minutes']
        match = re.fullmatch(rf'(?:{re.escape(name)})?(?:占比?[为是]?)?([0-9]{{1,3}})(?:\.([0-9]))?[%％]', compact)
        if not match:
            return text
        if match[2] is None:
            if int(match[1]) == (200 * minutes + total) // (2 * total):
                return text
        elif int(match[1] + match[2]) == percentage_tenths(minutes, total):
            return text
        unit = '任务时间' if active else '全程'
        expected = f'{name} {minutes} 分钟，占{unit} {total} 分钟的 {display_percentage(minutes, total)}'
        reported = match[1] + ('.' + match[2] if match[2] is not None else '') + '%'
    elif field == 'end':
        match = re.fullmatch(r'(?:结束时间[是为]?|到)?([0-9]{1,2})[:：]([0-5][0-9])(?:结束|完成|做完)?', compact)
        if not match:
            return text
        value = int(match[1]) * 60 + int(match[2])
        if value > 1440 or _clock(value) == recap['end']:
            return text
        expected, reported = f"最后一段在 {recap['end']} 结束", _clock(value)
    else:
        headers = {'breaks': '休息', 'elapsed_minutes': '全程', 'task_minutes': '任务'}
        name = headers.get(field) or recap['named_task']['label']
        # A rest *count* and a rest *duration* have different units. Never
        # interpret an individual break, a range, or an estimate as a total.
        subject = re.escape(name)
        match = re.fullmatch(rf'(?:{subject}(?:时间)?)?(?:共|一共|总共|合计|为|是)?([0-9]{{1,4}})(分钟|次)', compact)
        if not match or (match[2] == '次' and field != 'breaks'):
            return text
        if field == 'breaks':
            if match[2] == '分钟' and not re.search(r'共|合计', compact):
                return text
            target = recap['break_count' if match[2] == '次' else 'break_minutes']
        elif field == 'named_task':
            target = recap['named_task']['minutes']
        else:
            target = recap[field]
        if int(match[1]) == target:
            return text
        expected, reported = f'{name}共 {target} {match[2]}', f'{match[1]} {match[2]}'
    return f'按上一张时间表，{expected}。模型给出的 {reported} 与表中记录不符。'
