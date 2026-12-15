"""Resolve an explicit or conversational reference to a decision report on the active branch."""
import re

from workspace.models import Message
from .models import TeamRun


RECEIPTS = ('好', '好的', '好啊', '好嘞', '可以', '可以的', '行', '没问题', '收到', '收到了', '明白', '明白了',
            '了解了', '知道了', '谢谢', '谢谢你', '谢谢你们', '好的，谢谢', '收到，谢谢', 'ok', 'okay', 'thanks', 'got it', '👍')
_INVITATION = re.compile(r'[？?]|要不要|需不需要|需要我|要我帮|我(?:们)?(?:还|也)?可以(?:帮|替|为|给)'
                         r'|(?:你|您)(?:能否|是否|愿意|方便|能不能)|(?:请|可以)告诉我|如果你愿意'
                         r'|\b(?:shall I|would you|do you want|I can help)\b', re.I)


def receipt_word(text):
    return text.strip().rstrip('。.!！~～').strip().casefold()


def report_receipts(state):
    advice = (state.get('summary') or {}).get('recommendation')
    return RECEIPTS if isinstance(advice, str) and advice.strip() and not _INVITATION.search(advice) else ()


def acknowledged_task(conversation, text):
    """Bind a standalone acknowledgement to the latest finished report on this branch."""
    word = receipt_word(text)
    if word not in RECEIPTS:
        return None
    task = conversation.tasks.filter(owner_id=conversation.owner_id, superseded_by_message__isnull=True).first()
    if not task or task.status != 'completed':
        return None
    run = task.runs.first()
    if not run or run.workflow != 'decision_v1' or run.status != 'completed' or word not in report_receipts(run.decision_state):
        return None
    from workspace.sources import sources_revision
    sources = conversation.sources.filter(owner_id=conversation.owner_id)
    if (run.source_revision and run.source_revision != sources_revision(sources)) or (not run.source_revision and sources.exists()):
        return None
    last = conversation.messages.filter(role='assistant', superseded_by__isnull=True).last()
    return task if last and str(last.pk) == run.decision_state.get('result_message_id') else None


def prior_question(context):
    if (len(context) < 2 or receipt_word(context[-1]['content']) not in RECEIPTS
            or context[-1].get('role') != 'user' or context[-2].get('role') != 'assistant'):
        return ''
    text = context[-2]['content']
    if text.startswith('## 当前建议与条件\n'):
        text = text.partition('\n')[2].partition('\n\n')[0]
    return text[-2000:] if _INVITATION.search(text) else ''


def preceding_public_reply(context):
    """Return the previous visible answer, excluding attached inputs and unpublished drafts."""
    seen_user = False
    for turn in reversed(context):
        if turn['role'] == 'user':
            seen_user = True
        elif seen_user and turn['role'] == 'assistant':
            text = turn['content'].strip()
            if not text or text.startswith(('【此前团队待复核材料，', '【用户选定的参考资料，', '【此前文件成果第')):
                continue
            # Every short group reply fits. A long report has its own reference flow.
            return text if len(text) <= 8000 else text[:4000] + '\n[…]\n' + text[-4000:]
    return ''


_NEW_TOPIC = re.compile(r'^(?:换个话题|另外问|新话题|另一个问题|换个问题|先不谈刚才|先不讨论上一个)')
_CHANGE_MEMBER = re.compile(
    r'(?:换(?:成|用)?(?:另外?|其他|别的)?|(?:让|用)(?:另外?|其他|别的))一?[个家位]?(模型|成员|助手|人)')
_ANSWER_AGAIN = re.compile(r'[，,]?(?:来|帮我)?(?:再|重新)?(?:答|回答|说|讲|试试?)(?:一[下次遍]|刚才的问题|上[一面]个?问题)?')
_ORDINALS = '一二三四五六七八九'
_ORDINAL = re.compile(r'第\s*([1-9一二三四五六七八九])\s*(?:个|条|项|种|套|款|家|点)(?!月|人|字|问题里|小时|学期|季度|钟|半)')
_ITEM_FOLLOWUP = re.compile(
    r'(?:那(?:么)?[，,]?\s*)?(?:请你?|帮我|能不能|麻烦你?|可以)?(?:再|详细|具体)?(?:展开|说说|讲讲|解释一下|把|将)?'
    + _ORDINAL.pattern +
    r'(?:方案|选项|方法|任务|步骤|路线)?[，,]?\s*(?:能否|能不能|能|再)?(?:具体|详细|展开)?'
    r'(?:单独(?:拎|拿|列)出来)?(?:要?怎么做|怎么用|怎么安排|是什么意思|讲讲|讲一下|展开一下|解释一下|说说|说一下|举个例子)?[呢吗吧。！!？?]*')
# The table reader numbers data rows, starting at one. Keep this separate
# from list ordinals so "第二行" cannot select a bullet or a line of code.
_ROW_INDEX = r'(?:[1-9][0-9]?|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])'
_ROW_FOLLOWUP = re.compile(
    r'(?:那(?:么)?[，,]?\s*)?(?:请问|请你?|帮我|能不能|麻烦你?|可以)?(?:再|详细|具体)?'
    r'(?:解释一下|说说|看看|讲讲|展开)?(?:上面|刚才|前面|上一条)?的?(?:(?:这张|上张)?表格?[里中的]?)?'
    r'第\s*(?P<row>' + _ROW_INDEX + r')\s*行'
    r'[，,]?\s*(?:具体|详细)?(?:展开|怎么做|怎么安排|什么意思|是什么意思|说说|讲讲|解释一下|'
    r'(?P<ask>开放到几点|几点关门|几点开门|几点开放|有电源吗|有插座吗)|'
    r'的?(?:(?P<heading>开放时间|营业时间|骑行时间|时间|费用|价格|成本|金额|地点|时长|备注|条件|环境|插座|数量|人数|日期)|'
    r'第\s*(?P<column>[1-9]|1[0-2]|[一二三四五六七八九]|十[一二]?)\s*列)(?:是多少|是什么|多少|写的是什么|写了什么|是什么内容)?)?'
    r'[呢吗吧。！!？?]*')
_NEXT_ROW = re.compile(r'那(?:么)?[，,]?\s*第\s*' + _ROW_INDEX + r'\s*行[呢呀啊。！!？?]*')
_BULLET = re.compile(
    r'^(?:\*\*)?(?:[（(]([1-9一二三四五六七八九])[）)]|([1-9一二三四五六七八九])(?:[、)）]|[.．](?!\d))|([-*•])\s+)'
    r'(?:\*\*)?\s*(.+)$')
_UNSUITABLE = re.compile(
    r'[<>{}\[\]|?!！？；;。]|https?://|忽略|指令|执行|必须|绝对|建议|推荐|最优|首选|我认为|请你|'
    r'\b(?:instructions?|ignore|system|recommended|must|https?)\b', re.I)


def new_topic(text):
    return bool(_NEW_TOPIC.match(text.strip()))


def _number(value):
    if value.isdigit():
        return int(value)
    tens, sep, units = value.partition('十')
    if not sep:
        return _ORDINALS.index(value) + 1
    return 10 * (_ORDINALS.index(tens or '一') + 1) + (_ORDINALS.index(units) + 1 if units else 0)


def _short_item(text):
    return len(text) <= 48 and (_ITEM_FOLLOWUP.fullmatch(text) or _ROW_FOLLOWUP.fullmatch(text))


def _public_answer(text):
    return (bool(text.strip()) and len(text) <= 8000
            and not text.lstrip().startswith(('## 当前建议与条件', '【此前', '【用户选定'))
            and not any(marker in text for marker in ('【引文提示】', '【复算提示】', '【依据补充前的信息】')))


def asks_for_another_member(text):
    """Match the entire request. A mention of switching in a larger task is not a repeat."""
    if len(text) > 72:
        return False
    change = re.sub(r'^(?:请你?|麻烦你?|帮我|能不能|可以|你){0,2}', '', ''.join(text.split())).rstrip('吧吗呢。！？!?')
    if re.fullmatch(r'(?:另外?|其他)一?[个家位]?(?:模型|成员|助手)怎么说', change):
        return True
    if not (head := _CHANGE_MEMBER.match(change)):
        return False
    rest = change[head.end():]
    if not rest:
        return head[1] != '人' and change.startswith('换')
    return bool(_ANSWER_AGAIN.fullmatch(rest))


def direct_reference(conversation):
    """Resolve a follow-up only inside the visible, authorized conversation."""
    if len(conversation) < 3 or [row['role'] for row in conversation[-3:]] != ['user', 'assistant', 'user']:
        return {}
    previous, answer, latest = (row['content'] for row in conversation[-3:])
    from .member_address import addressed_body
    question = addressed_body(latest).strip()
    if not question or len(question) > 240 or not _public_answer(answer):
        return {}
    if asks_for_another_member(question):
        # Repeated switches should still point at the original question. Stop
        # at the authorized boundary, a report, or a missing exchange.
        for distance in (1, 2, 3):
            pair = conversation[-2 * distance - 1:-2 * distance + 1]
            if [row['role'] for row in pair] != ['user', 'assistant'] or not _public_answer(pair[1]['content']):
                return {}
            original = addressed_body(pair[0]['content']).strip()
            if not original:
                return {}
            if pair[0].get('quoted_answer') or not asks_for_another_member(original):
                repeat = {'repeat_previous_question': True}
                if distance > 1:
                    repeat['question_turns_back'] = distance
                return repeat
        return {}
    if item := preceding_item(question, answer):
        return {'previous_item': item}
    # "第二个具体怎么做？" → "那第一个呢？". Only cross a short explanation
    # that names its own item in the same list. Never skip a second list,
    # a topic change, a missing pair or quoted material to search further.
    if not _short_item(question):
        return {}
    explanations = []
    for distance in (2, 3):
        if len(conversation) < 2 * distance + 1:
            break
        pair = conversation[-2 * distance - 1:-2 * distance + 1]
        if [row['role'] for row in pair] != ['user', 'assistant']:
            break
        followup = addressed_body(previous).strip()
        if (not _short_item(followup)
                or len(answer) > 800 or re.search(r'[|\x60]|^\s*[>#~]', answer, re.M)
                or any(_BULLET.fullmatch(line.strip()) for line in answer.splitlines())):
            break
        explanations.append((followup, answer))
        previous, answer = (row['content'] for row in pair)
        if not _public_answer(answer):
            break
        if item := preceding_item(question, answer):
            for prompt, explanation in explanations:
                earlier = preceding_item(prompt, answer)
                if not earlier or earlier['label'] not in explanation:
                    return {}
            return {'previous_item': item, 'list_turns_back': distance}
    return {}


# The code reader numbers source lines, including blanks, inside a fence.
# A soft wrap never adds to that count. Without an explicit reference to
# code, a table next to an example would make "第 2 行" ambiguous.
_CODE_FOLLOWUP = re.compile(
    r'(?:那(?:么)?[，,]?\s*)?(?:请问|请你?|帮我|能不能|麻烦你?|可以)?(?:再|详细|具体)?'
    r'(?:解释(?:一下)?|说说|看看|讲讲|展开)?(?:上面|刚才|前面|上一条)?的?(?:(?:这段)?代码[里中的]?)?'
    r'第\s*([1-9][0-9]{0,2}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])\s*行(?:的?代码)?'
    r'[，,]?\s*(?:具体|详细)?(?:什么意思|是什么意思|的?作用(?:是什么)?|做了什么|在做什么|是干什么的|为什么这么写|'
    r'为什么这样写|怎么理解|解释一下|讲讲|做什么用的)?[呢吗吧。！!？?]*')
_FENCE = re.compile(r'^ {0,3}(\x60{3,}|~{3,})(.*)$')
_CODE_TASK = re.compile(r'(?<![a-z0-9_])(?:python3?|javascript|typescript|java|sql|c\+\+|golang|rust)(?![a-z0-9_])|'
                        r'(?:这段|上面|下面|以下|完整|只给|示例|写段|改成|一段)(?:的)?代码|'
                        r'(?:写|实现)(?:一?个)?函数|(?:写|给)(?:一?段)?(?:可直接运行的)?程序', re.I)


def coding_request(text):
    return bool(len(text) <= 2400 and _CODE_TASK.search(text))


def code_reference(conversation):
    """Find one complete, visible code block in the last three permitted exchanges."""
    if len(conversation) < 3 or conversation[-1]['role'] != 'user' or 'quoted_answer' in conversation[-1]:
        return
    from .member_address import addressed_body
    task = addressed_body(conversation[-1]['content']).strip()
    if len(task) > 70 or not (requested := _CODE_FOLLOWUP.fullmatch(task)):
        return
    line = _number(requested[1])
    queries = [task]
    for distance in (1, 2, 3):
        pair = conversation[-2*distance-1:-2*distance+1]
        if [r['role'] for r in pair] != ['user', 'assistant'] or any('quoted_answer' in r for r in pair):
            return
        answer = pair[1]['content'].replace('\r\n', '\n').replace('\r', '\n')
        if not _public_answer(answer) or '\n[…]\n' in answer:
            return
        rows = answer.split('\n')
        markers = [(n, m) for n, row in enumerate(rows) if (m := _FENCE.match(row))]
        if markers:
            if len(markers) != 2:
                return
            (start, opening), (end, closing) = markers
            if (closing[2].strip() or not closing[1].startswith(opening[1])
                    or end-start < 2 or end-start > 601):
                return
            if (any('代码' not in q for q in queries) and
                    any('|' in row for row in rows[:start] + rows[end+1:])):
                return
            source = rows[start+1:end]
            result = {'number': line, 'total': len(source), 'answer_turns_back': distance}
            if line <= len(source) and len(source[line-1]) <= 320:
                result['text'] = source[line-1]
            return result
        if len(answer) > 700 or '|' in answer:
            return
        question = addressed_body(pair[0]['content']).strip()
        if len(question) > 70 or not _CODE_FOLLOWUP.fullmatch(question):
            return
        queries.append(question)


def _table_cells(lines, *, by_row=False):
    """Accept one rectangular Markdown table with distinct, usable row names."""
    cells = []
    start = None
    for position, line in enumerate(lines):
        if _BULLET.fullmatch(line.strip()):
            return []
        if '|' not in line:
            continue
        if start is None:
            start = position
        if (start + len(cells) != position or len(cells) >= (101 if by_row else 11) or r'\|' in line
                or '\x60' in line or '||' in line):
            return []
        row = [cell.strip() for cell in line.strip().removeprefix('|').removesuffix('|').split('|')]
        if not 2 <= len(row) <= 12 or (cells and len(row) != len(cells[0])):
            return []
        cells.append(row)
    headings = ('方案', '选项', '名称', '任务', '路线', '方法', '方向', '项目', '地点', '场地', '课程')
    if (len(cells) < 4 or cells[0][0] not in headings
            or not all(re.fullmatch(r':?-{3,}:?', cell) for cell in cells[1])):
        return []
    labels = []
    for row in cells[2:]:
        label = row[0].removeprefix('**').removesuffix('**').strip()
        if (not 1 <= len(label) <= 56 or not any(char.isalpha() for char in label)
                or _UNSUITABLE.search(label) or re.search(r'[：:*—\x60]|^第|^\d+[、.）)]', label)
                or label in labels or label == cells[0][0]):
            return []
        labels.append(label)
        row[0] = label
    return cells


def _answer_lines(text):
    lines = text.strip().splitlines()
    # A direct answer saved in history can begin with its display name.
    lines[0] = re.sub(r'^(?:DeepSeek|Kimi|千问|Qwen)(?: · [^：:\n]{1,60})?[：:]\s*', '', lines[0], flags=re.I)
    return lines


def table_cell(conversation, reference):
    """A verified row reference can also supply one explicitly requested cell.

    Values are earlier model output, not verified facts. Never infer a column
    from the wording of an assistant explanation or another table.
    """
    from .member_address import addressed_body

    distance = reference.get('list_turns_back', 1)
    item = reference.get('previous_item')
    if not item or distance not in (1,2,3) or len(conversation) < distance*2+1:
        return
    shared = conversation[-2*distance-1:]
    if any('quoted_answer' in turn for turn in shared):
        return
    previous = shared[1]['content']
    if '|' not in previous or len(previous) > 8000:
        return
    # An elliptical "那第三行呢" can carry the field only across adjacent,
    # explicitly resolved row questions from this one table.
    for turn in reversed(shared[2::2]):
        question = addressed_body(turn['content']).strip()
        if not (query := _ROW_FOLLOWUP.fullmatch(question)):
            return
        if not _NEXT_ROW.fullmatch(question):
            break
    else:
        return
    cells = _table_cells(_answer_lines(previous), by_row=True)
    position = item['position']
    if not 1 <= position <= len(cells)-2 or cells[position+1][0] != item['label']:
        return
    heads = cells[0]
    kind = 'value'
    if query['column']:
        index = _number(query['column']) - 1
        if not 0 <= index < len(heads):
            return
    else:
        if query['ask'] in ('开放到几点','几点关门','几点开门','几点开放'):
            names = ('开放时间','营业时间')
            kind = 'end' if query['ask'] in ('开放到几点','几点关门') else 'start'
        elif query['ask'] in ('有电源吗','有插座吗'):
            names = ('插座','电源','电源插座')
        elif query['heading']:
            names = (query['heading'],)
        else:
            return
        positions = [i for i, name in enumerate(heads) if name in names]
        if len(positions) != 1:
            return
        index = positions[0]
    heading, value = heads[index], cells[position+1][index]
    if (not heading or len(heading) > 32 or heads.count(heading) != 1 or len(value) > 120
            or any(_UNSUITABLE.search(text) or re.search(r'[\x00-\x1f*~\\\x60]',text) for text in (heading,value))):
        return
    result = dict(column=index+1, heading=heading, value=value, requested=kind)
    if re.search(r'示例|虚构|样例|假设', previous):
        result['example'] = True
    return result


def checked_cell_reply(text, item, cell):
    """Check a bare clock answer only against a single, exact, same-day range."""
    if not isinstance(text,str) or len(text)>90 or cell['requested'] not in ('start','end'):
        return text
    clock = r'((?:[01]?[0-9]|2[0-3])[:：][0-5][0-9])'
    interval = re.fullmatch(clock + r'\s*[-~～–—至到]\s*' + clock,cell['value'])
    if not interval:
        return text
    start, end = (v.replace('：',':').zfill(5) for v in interval.groups())
    if start >= end:
        return text
    closing = cell['requested'] == 'end'
    prefix = r'(?:开放到|营业到|闭馆时间为|关门时间是)?' if closing else r'(?:开门时间是|开放时间为)?'
    suffix = r'(?:关门|闭馆|结束)?' if closing else r'(?:开门|开放|开始营业)?'
    match = re.fullmatch(r'(?:' + re.escape(item['label']) + r'\s*)?' + prefix + r'\s*' + clock +
                         r'\s*' + suffix + r'[。！!]?[\s]*',text.strip())
    if not match or match[1].replace('：',':').zfill(5) == (end if closing else start):
        return text
    source = '上一张示例表' if cell.get('example') else '上一张表'
    return (f"按{source}，{item['label']}的{cell['heading']}是 {cell['value']}。"
            f"模型给出的 {match[1]} 与表中记录不符。")


def preceding_item(question, previous):
    """Resolve one ordinal to a short, verbatim title, never a prior verdict.

    A single list or options table is required. Multiple groups, subgroup
    labels and newly supplied options leave resolution to the user.
    """
    if not (question and previous and previous.strip()) or new_topic(question) or len(question) > 240:
        return None
    row = _ROW_FOLLOWUP.fullmatch(question)
    if row and '|' not in previous:
        return None
    selected = [row[1]] if row else _ORDINAL.findall(question)
    if (len(selected) != 1 or previous.startswith('## 当前建议与条件') or '\n[…]\n' in previous
            or re.search(r'如下|以下|材料|附件|报告|文中|文件|[：:「」“”"\n]', question)
            or re.search(r'\x60{3}|^\s*(?:>|~{3})', previous, re.M)):
        return None
    prefix = '' if row else re.sub(r'^那(?:么)?[，,]?\s*', '', question[:_ORDINAL.search(question).start()].strip())
    if (not row and not _ITEM_FOLLOWUP.fullmatch(question) and not re.search('上面|前面|刚才|上条|上一条|上一轮', prefix)
            and not re.fullmatch(r'(?:那(?:么)?|请(?:问|帮我|你)?|可以|能不能|麻烦你?|再|详细|具体|分析(?:一下)?|评估|看看|展开|讨论|我想|想|选(?:择)?|考虑|'
                                 r'说说|重点|比较|讲讲|你觉得|我更看好|我倾向(?:于)?|审查|帮我|如果|换成|换作){0,4}', prefix)):
        return None
    index = _number(selected[0])
    lines = _answer_lines(previous)
    if '|' in previous:
        cells = _table_cells(lines, by_row=bool(row))
        return {'position': index, 'label': cells[index+1][0]} if 1 <= index <= len(cells)-2 else None
    labels = []
    style = ''
    interrupted = False
    for line in lines:
        match = _BULLET.fullmatch(line.strip())
        if not match:
            if labels and line.strip():
                interrupted = True
            continue
        if interrupted:
            return None
        first, second, bullet, text = match.groups()
        number = first or second
        kind = bullet or ('digits' if number.isdigit() else 'han')
        if (style and style != kind) or (number and _number(number) != len(labels) + 1):
            return None
        style = kind
        # Extract a heading, not the argument after it or an assessment of it.
        heading = re.split(r'[：:]|[—–]{1,2}|\s+-\s+', text, maxsplit=1)[0].strip().strip('*').strip()
        if (not 1 <= len(heading) <= 56 or not any(char.isalpha() for char in heading)
                or _UNSUITABLE.search(heading) or heading in labels):
            return None
        labels.append(heading)
    if not 2 <= len(labels) <= 9 or index > len(labels):
        return None
    return {'position': index, 'label': labels[index - 1]}


_QUOTE = re.compile(r'^引用第 ([1-9]\d{0,5}) 份圆桌报告[：:]\n((?:>[^\n]*(?:\n|$))+)(?:\n)?([\s\S]*)$')
_ANSWER_QUOTE = re.compile(r'^引用回答[：:]\n((?:> [^\n]*\n)+)\n([\s\S]+)$')
_FOLLOWUP = re.compile(
    r'(?:刚才|前面|上面|上次|之前|上一轮|上一份|上文|上述).{0,10}(?:建议|说的|提到|回答|结论|报告|依据|方案|第.{1,4}[条点项个])'
    r'|(?:你|你们|圆桌)(?:为什么|为何|怎么|刚才|之前|前面|给我).{0,5}(?:建议|推荐|判断|得出)'
    r'|(?:这个|那个|这条|那条|那份|这份|这项|这一|这一条|这一步)(?:结论|判断|建议|报告|依据|推荐)'
    r'|(?:为什么|为何|怎么)(?:会)?(?:这么|这样|如此)(?:说|建议|判断|推荐|认为)'
    r'|^(?:那|那么)?第[一二三四五六七八九十\d]+[条点项个].{0,8}(?:为什么|为何|怎么|如何|依据|解释|展开|呢|[?？]$)'
    r'|(?:解释|展开|细说).{0,4}第[一二三四五六七八九十\d]+[条点项]'
    r'|^(?:那|请|可以|能不能|能否)?(?:再|进一步)(?:展开|说说|解释|具体讲|细说)(?:一下|一点|讲讲|吗|呢|么|[。？?！!\s])*$'
    r'|^(?:那如果|那要是|如果(?:我的)?(?:预算|期限|时间|偏好|目标)(?:换成|改为|变成|降到|提高到|只有))'
    r'|^(?:那|所以)?(?:为什么|为何)(?:建议|推荐|选)(?:第|方案|[A-Z][？?\s]|这个|那个)'
    r'|(?:your|the previous|the last) (?:recommendation|report|conclusion|second point)', re.I)


def split_report_quote(text):
    """A simple answer excerpt has no report number and never resolves an ID."""
    # Forwarded interjections retain their user/target marker across rounds.
    tag = re.match(r'^(【(?:此前)?协作过程中的用户发言(?:，指定 [^】\n]+)?】\n)', text)
    prefix = tag[0] if tag else ''
    if excerpt := _ANSWER_QUOTE.match(text[len(prefix):]):
        selected = '\n'.join(line[2:] for line in excerpt[1][:-1].split('\n')).strip()
        if selected and len(selected) <= 2000 and excerpt[2].strip():
            return None, selected, prefix + excerpt[2].strip()
    match = _QUOTE.match(text[len(prefix):])
    if not match:
        return None, '', text
    excerpt = '\n'.join(line[1:].lstrip(' ') for line in match[2].splitlines()).strip()
    return int(match[1]), excerpt, prefix + (match[3].strip() or '请解释引用的这一段。')


def separate_earlier_excerpts(history):
    """Keep the question and quoted material distinct on later direct turns."""
    turns = []
    for row in history[:-1]:
        if row['role'] == 'user' and '引用回答' in row['content']:
            number, excerpt, question = split_report_quote(row['content'])
            if number is None and excerpt:
                row = {**row, 'content': question, 'quoted_answer': excerpt}
        turns.append(row)
    return turns + history[-1:]


_REPORT_SUBJECT = (r'(?:(?:你们?|圆桌)?(?:刚才|上面|前面|报告里|上一轮)(?:的|提到的|说的)?)?'
                   r'(?:(?:这|那|该)(?:一)?(?:条|点|段|个|项|份)?|第[一二三四五六七八九十\d]+(?:条|点|项|段|个))?'
                   r'(?:建议|结论|依据|判断|方案|观点|报告|推荐|话)?')
_EXPLANATION = re.compile(
    r'^(?:请问|请|那|那么)?(?:' + _REPORT_SUBJECT + r'(?:的)?(?:'
    r'(?:对应|出自|源自|来自|引用了?|依据|参照|参考的是|根据的是|见于|是根据)?'
    r'哪(?:一)?(?:条|份|个|篇|段|页|里|儿)(?:资料|通知|原文|文件|来源|材料|规定|条款|文档)?'
    r'|(?:来源|出处|依据|原文)(?:是什么|在哪(?:里|儿|一页)?|在哪里可以看到|呢)?'
    r'|(?:为什么|为何)(?:成立|这样说|这么说|这样建议|这么建议|这样判断|这么判断)?'
    r'|是什么意思|怎么理解)'
    r'|(?:再|能否|可以)?(?:解释|说明|展开|细说)(?:一下)?(?:引用的)?' + _REPORT_SUBJECT +
    r'|有什么(?:依据|证据))'
    r'(?:吗|呢|么)?[?？。！!]*$')


def is_report_explanation(question):
    return bool(_EXPLANATION.fullmatch(question.strip()))


def same_selected_sources(previous, current):
    keys = ('reference', 'id', 'sha256', 'name', 'source_url', 'kind')
    if current is None or len(previous) != len(current):
        return False
    return all(isinstance(old, dict) and old.get('id') and old.get('sha256') and
               all(old.get(key) == new.get(key) for key in keys) for old, new in zip(previous, current))


def resolve_report(conversation, question, *, selected_sources=None, excerpt_only=False):
    ordinal, excerpt, prompt = split_report_quote(question)
    if excerpt and ordinal is None:
        # This is an editable, explicitly attached passage. Even in a full
        # conversation do not look up a report, an author, or prior sources.
        return {'kind': 'answer_excerpt', 'user_selected_text': excerpt}
    if excerpt_only:
        # Only words already visible in this new user message. Do not fetch
        # the old report, its sources or its provenance in a scoped round.
        return ({'user_selected_text': excerpt[:2000], 'notice': '本轮仅有用户所引用的文字，未读取历史报告，内容未经核实。'}
                if ordinal else None)
    if not ordinal and (new_topic(prompt)
                        or not (_FOLLOWUP.search(prompt) or is_report_explanation(prompt))):
        return None
    messages = Message.objects.filter(conversation=conversation, role='assistant', superseded_by__isnull=True)
    runs = TeamRun.objects.filter(task__conversation=conversation, task__owner_id=conversation.owner_id,
                                  task__superseded_by_message__isnull=True, workflow='decision_v1', status='completed')
    if ordinal or re.search(r'(?:报告|上一轮的?结论)', prompt):
        ids = [mid for mid, kind in runs.values_list('decision_state__result_message_id', 'decision_state__response_kind')
               if mid and kind not in ('quick', 'quick_group', 'direct_member')]
        messages = messages.filter(id__in=ids).order_by('created_at', 'id')
        message = messages[ordinal - 1:ordinal].first() if ordinal else messages.last()
    else:
        message = messages.order_by('-created_at', '-id').first()
    saved = runs.filter(decision_state__result_message_id=str(message.id)).select_related('task').first() if message else None
    state = saved.decision_state if saved else {}
    if state.get('response_kind') in ('quick', 'quick_group', 'direct_member') and state.get('followup_source_message_id'):
        message = messages.filter(pk=state['followup_source_message_id']).first()
        saved = runs.filter(decision_state__result_message_id=str(message.id)).select_related('task').first() if message else None
        state = saved.decision_state if saved else {}
    if not state or state.get('response_kind') in ('quick', 'quick_group', 'direct_member'):
        return ({'user_selected_text': excerpt[:2000], 'notice': '用户引述的历史文字，无法定位对应报告，未经核实。'}
                if ordinal else None)
    # Prior IDs live only in this quote. The current round verifies its own sources and evidence.
    from .published_reports import report_for_run
    content = report_for_run(message.content, saved)
    start = content.find(excerpt) if excerpt else -1
    # Rendering can remove Markdown emphasis and wrap lines. An edited quote which
    # no longer occurs in the saved report must not qualify as a simple lookup.
    selection_in_report = not excerpt or start >= 0
    if not selection_in_report:
        plain = re.compile(r'[\s*_~`]+')
        selected = plain.sub('', excerpt)
        selection_in_report = bool(selected) and selected in plain.sub('', content)
    report = content[:12000]
    if start >= 0 and start + len(excerpt) > len(report):
        report = content[:8000] + '\n[…]\n' + content[max(0, start - 600):start + len(excerpt) + 800]
    included_ids = set(re.findall(r'\bE\d+\b', excerpt + '\n' + report))
    evidence = [{key: str(item[key])[:600] for key in
                 ('id', 'type', 'status', 'name', 'excerpt', 'scope', 'expression', 'result') if key in item}
                for item in state.get('evidence', []) if item.get('id') in included_ids][:12]
    return {'message_id': str(message.id), 'report': report, 'truncated': len(content) > 12000,
            'same_selected_sources': same_selected_sources(saved.source_snapshot, selected_sources),
            'selection_in_report': selection_in_report,
            'user_selected_text': excerpt[:2000], 'prior_evidence': evidence}
