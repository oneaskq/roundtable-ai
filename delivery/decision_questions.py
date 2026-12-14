"""Respect brief comparison requests and preserve the source of open questions."""
import re


_QUOTED_REQUEST = re.compile(r'```[\s\S]*?```|“[^”]*”|「[^」]*」|『[^』]*』|"[^"\n]*"|^\s*>.*$', re.M)
_BRIEF_REQUEST = re.compile(
    r'(?:只(?:要|说|报|告诉我|回(?:复)?|给我?)(?:结论|答案|结果|选哪|哪家|推荐|[一两二12]句)'
    r'|(?:请|用|给我|给|只需|只用|控制在|写成|压缩成)[一两二12]句'
    r'|[一两二12]句话?(?:就(?:好|行|够)|即可|回答|说清|概括))')
_SHORT_PARAGRAPH = re.compile(
    r'(?:^|[，,。；;！!？?\n])\s*(?:请|麻烦)?(?:你)?(?:帮我|替我)?(?:给我?|写|拟|起草|压缩成)[一1]小段'
    r'(?=(?:能|可|直接|原样|转发|发给|给|简短|文字|说明|通知|消息|建议|回复|话))')
_MESSAGE_NOUN = r'(?:通知|公告|邀请函|消息|邮件|回信|短信|文案)'
_TOPIC = r'[^，,。；;！!？?：:\n]'
_WRITE_MESSAGE = re.compile(
    r'(?:^|[，,。；;！!？?\n])\s*(?:[@＠][^\s，,：:。；;！!？?]{1,32}[\s，,：:]+)?'
    r'(?:请|麻烦)?(?:你)?(?:帮我|替我)?'
    rf'(?!{_TOPIC}{{0,32}}(?:代码|脚本|程序|教程|示例))'
    r'(?:(?:重新|再|重)?(?:写|拟|起草|改写|只给我?|只要)(?:[一1这那]?(?P<unit>句|条|份|封|小?段|个|版))?'
    rf'{_TOPIC}{{0,24}}?{_MESSAGE_NOUN}(?=$|[，,。；;！!？?\s])'
    r'|(?:只|仅)?(?:把|将)(?:刚才|上面|之前|上一?|这|那)'
    rf'{_TOPIC}{{0,10}}?{_MESSAGE_NOUN}{_TOPIC}{{0,48}}?(?:改成|改为|替换[成为]|换成|删掉|删除|调整为))')
_EXPANDED_REQUEST = re.compile(r'(?:详细|展开|完整)(?:分析|解释|说明|报告|推导)')
_NEGATED_SHORT = re.compile(r'(?:不要|别|不能|不必|不是|并非)(?:只|(?:给我?|用|写成|限制在)[一两二12]句)')
_TRADEOFF_SUMMARY = re.compile(
    r'(?:^|[，,。；;！!？?\n])\s*(?:请|麻烦)?(?:你)?(?:只|仅)(?:要|需)?(?:给我?|说|写|列出|保留)?'
    r'[^，,。；;！!？?\n]{0,24}(?:适用条件|各自条件|适用场景|什么情况下|各自的?利弊|各自的?优缺点)'
    r'(?:[，,]?(?:和|以及|并|再|加|外加|还有|、)){1,2}(?:给我?|问我|提|附上|留)?[一1]个'
    r'(?:(?:能|可以)?(?:帮我|让我|供我)?(?:做出|做)?(?:取舍|权衡|选择|决定|判断)的?)?(?:关键)?问题')


def unquoted_request(text):
    """Exclude quoted material without joining words across a quotation."""
    from .report_followups import split_report_quote
    if not isinstance(text, str):
        return ''
    return _QUOTED_REQUEST.sub(' ', split_report_quote(text)[2])


def written_message_request(wording):
    """Match an explicit composition command in the user's unquoted request."""
    return _WRITE_MESSAGE.search(wording)


def _short_request(text):
    wording = unquoted_request(text)
    wording = re.sub(r'(?:不用|无需|不必|不要|别)(?:再)?' + _EXPANDED_REQUEST.pattern, '', wording)
    return '' if _NEGATED_SHORT.search(wording) or _EXPANDED_REQUEST.search(wording) else wording


def requests_tradeoff_summary(text):
    """A bounded comparison and one question for the user, not a message to send."""
    return bool(_TRADEOFF_SUMMARY.search(_short_request(text)))


def requests_short_answer(text):
    """Recognize an explicit request for short delivery in the user's own words."""
    wording = _short_request(text)
    message = written_message_request(wording)
    return bool(_BRIEF_REQUEST.search(wording) or _TRADEOFF_SUMMARY.search(wording)
                or _SHORT_PARAGRAPH.search(wording) or message and message['unit'] in ('句', '小段'))


def requests_short_paragraph(text):
    """Keep a requested short message distinct from a strict one-sentence limit."""
    return bool(isinstance(text, str) and '小段' in text and _SHORT_PARAGRAPH.search(_short_request(text)))


_PRIORITY = re.compile(r'(?:^|[，,。；;！!\n])\s*(?:(?:我们|我|自己|既|也|又|还|很|同样|更|都|同时)\s*){0,5}'
                       r'(?:看重|在意|在乎|重视|关注|关心|希望保留)(?:的是)?(?P<goal>[^，,。；;！!？?\n]{2,40})(?=[，,。；;！!\n]|$)')
_REVISED = re.compile(r'改为|改成|改口|撤回|撤销|作废|更正|取消|不再|说错|弄错|有误|纠正|前面.{0,6}不算|其实|放宽|更新')


def grounded_tradeoff(pairs, statements):
    """Only format two user priorities with intact source sentences chosen by the writer."""
    from .user_basis import basis_quote
    if not isinstance(pairs, list) or len(pairs) != 2:
        return ''
    turns = [s.strip() for s in statements if isinstance(s, str) and s.strip()]
    if not turns or not requests_tradeoff_summary(turns[-1]) or any(_REVISED.search(t) for t in turns):
        return ''
    # Quoted instructions, hypothetical preferences and arbitrary substrings
    # cannot be promoted to the user's goals. Keep their original order.
    own = [unquoted_request(t) for t in turns]
    goals = [m['goal'].strip() for m in _PRIORITY.finditer(own[-1])]
    if (len(goals) != 2 or len(set(goals)) != 2 or any(goal not in turns[-1] for goal in goals)
            or re.search('假如|假设|如果|比如|举例', own[-1])):
        return ''
    matched = {}
    for pair in pairs:
        if not isinstance(pair, dict):
            return ''
        goal, offered = pair.get('priority'), pair.get('option_quote')
        if (goal not in goals or not isinstance(offered, str) or not 4 <= len(offered) <= 180
                or re.search(r'[\n\r\[\]*#\x60<>「」“”]|https?:|^【', goal + offered)):
            return ''
        sentence = basis_quote(offered, own)
        if (not sentence or sentence.rstrip('。！!.') != offered.strip().rstrip('。！!.')
                or not any(sentence in source for source in turns)
                or re.search(r'[。！!？?]|假如|如果|假设|听说|据说|未确认|并非', sentence[:-1])
                or sentence in matched.values() or _PRIORITY.search(sentence)):
            return ''
        matched[goal] = sentence
    if len(matched) != 2:
        return ''
    lines = [f'就「{goal}」而言，{matched[goal]}' for goal in goals]
    return '\n\n'.join([*lines, '如果这两点不能兼得，你更不愿放弃哪一点？'])


def question_key(note):
    return note.removeprefix('待核实主张：').strip().rstrip('。？?').strip()


_QUOTES = {'“': '”', '‘': '’', '「': '」', '"': '"'}
_CUTOFF = r'截止(?:时刻|时间|日期)'
_SHORT = re.compile(
    r'(?P<owner>[\w· -]{1,32}?)\s*(?P<start>[“‘「"])(?P<term>[^“”‘’「」"\n，。；]{2,60})(?P<end>[”’」"])'
    r'(?:的)?(?:具体|确切)?' + _CUTOFF + r'(?:[（(](?:具体)?日期(?:及|和|、)(?:当天)?几点[）)])?'
)
_CONFLICT = re.compile(r'冲突|不一致|矛盾|分歧|说法不同|各执一词|需核对两方依据的适用条件')
_QUESTION = re.compile(r'是否|能否|可否|还是|有没有|[?？]')
_GAP = re.compile(r'尚未|待核|待查|待问|仍需|还需|需(?:要)?(?:确认|核实|核对|询问)|未明确|未说明|未知')


def _scope_parts(note):
    """Recognize a single question followed by a conditional addressed to the reader."""
    parts = re.split('[；;]', note)
    if len(parts) != 2 or re.search(r'[\r\n\x60\[\]<>]', note) or _CONFLICT.search(note):
        return note, ''
    question, conditional = (part.strip() for part in parts)
    left, right = (_QUOTED_REQUEST.sub(' ', part) for part in (question, conditional))
    # Don't split inside quoted material or move another open issue into a note.
    if (re.search(r"""[“”‘’「」『』《》"']""", left + right)
            or not _QUESTION.search(left) or not re.search(r'\w', left)
            or re.search(r'[。！!?？]', left.rstrip('。?？'))
            or not re.match(r'^(?:若|如果|假如|假设|倘若)[^，,。]*你[^，,。]*[，,]\s*\S', right)
            or _QUESTION.search(right) or _GAP.search(right) or re.search(r'[。！!].*\S', right)):
        return note, ''
    return question.rstrip('。?？') + '？', conditional


def separate_scope_notes(summary):
    """Keep model hypotheticals in the full report, outside the list of factual gaps."""
    questions, notes = [], {}
    for raw in summary['unknowns']:
        question, conditional = _scope_parts(raw)
        questions.append(question)
        if conditional:
            items = notes.setdefault(question_key(question), [])
            if conditional not in items:
                items.append(conditional)
    if notes:
        summary['unknowns'] = list(dict.fromkeys(questions))
        summary['scope_notes'] = notes


def _covered_by_review(short, reviews):
    match = _SHORT.fullmatch(question_key(short))
    if not match or _QUOTES[match['start']] != match['end']:
        return False
    # Match the *entire* named party and quoted term in the evidence attribution.
    # In a review mentioning two providers, a bare common policy is ambiguous.
    owner, term = match['owner'].strip(), match['term']
    if not owner:
        return False
    quoted = r'[“‘「"]' + re.escape(term) + r'[”’」"]'
    attribution = re.compile(r'(?:^|[：，。；])\s*(?:E\d+\s*)?(?:(?:只|仅)?(?:说明|提到|写明|表明|记载))?'
                             + re.escape(owner) + r'\s*' + quoted)
    # “周三前可免费取消” can be restated as “周三前免费取消”. Keep every
    # other word, in particular negation, clock times and policy qualifiers.
    restated = re.sub(r'前可(?:以)?免费', '前免费', term)
    terms = '|'.join(map(re.escape, dict.fromkeys((term, restated))))
    material = r'(?:(?:这|两|这两|该)(?:份|项)?(?:材料|资料|条款)|原文|材料|资料)?'
    unknown = r'(?:但)?' + material + r'(?:并)?(?:没有|未)(?:交代|说明|给出|明确)'
    cutoff = r'(?:具体|确切)?' + _CUTOFF
    missing = re.compile(r'(?:^|[，。；：])\s*' + unknown + r'(?:' + terms + r')的' + cutoff)
    immediate = re.compile(r'[，。；]\s*' + unknown + cutoff)
    matches = []
    for review in reviews:
        source = attribution.search(review)
        if source and len(re.findall(r'[“‘「"](?:' + terms + r')[”’」"]', review)) == 1:
            if missing.search(review, source.end()) or immediate.match(review, source.end()):
                matches.append(review)
    return len(matches) == 1 and not _CONFLICT.search(matches[0])


def unique_open_questions(notes):
    seen, result = set(), []
    for note in notes:
        key = question_key(note)
        if key not in seen:
            result.append(note)
            seen.add(key)
    reviews = [note for note in result if note.startswith('待核实主张：')]
    if not reviews:
        return result
    return [note for note in result if note.startswith('待核实主张：') or not _covered_by_review(note, reviews)]


def compact_report_questions(text):
    """Project just the generated open list in a saved complete Markdown report."""
    lines = text.splitlines(keepends=True)
    labels = [line.rstrip('\r\n') for line in lines]
    sections = [i for i, label in enumerate(labels) if label in ('## 成员核验记录', '## 重要分歧与核验')]
    if len(sections) != 1 or '## 当前建议与条件' not in labels[:sections[0]]:
        return text
    start = sections[0] + 1
    end = next((i for i in range(start, len(lines)) if labels[i].startswith('## ')), len(lines))
    if end == len(lines) or labels[end] not in ('## 成员意见分布', '## 插话前的问题说明'):
        return text
    section = labels[start:end]
    if section.count('未决事项：') != 1:
        return text
    first = start + section.index('未决事项：') + 1
    last = end
    while last > first and not labels[last - 1]:
        last -= 1
    if not all(line.startswith('- ') for line in labels[first:last]):
        return text  # Unknown layout, including multiline quoted material.
    questions = [line[2:] for line in labels[first:last]]
    keep = set(unique_open_questions(questions))
    if len(keep) == len(questions):
        return text
    kept_lines = []
    for index, question in enumerate(questions, first):
        if question in keep:
            kept_lines.append(lines[index])
            keep.remove(question)
    return ''.join(lines[:first] + kept_lines + lines[last:])


# Only a complete, affirmative answer to a single trade-off question can
# retire a generic request to choose a priority. Keep partial or hedged replies.
_CRITERION = r'[\u4e00-\u9fffA-Za-z0-9]{1,12}'
_PAIR = re.compile(
    rf'^(?:请问|对你来说|对您来说|你觉得|您觉得)?[，,]?(?P<a>{_CRITERION}?)(?:还是|和|与|、|或)(?P<b>{_CRITERION}?)'
    r'[，,]?(?:你|您)?(?:哪个更重要|哪项更重要|哪一个更重要|更看重哪(?:个|项|一个)|更倾向哪(?:个|项|一个)|哪个优先|哪项优先|如何取舍)[呢？?。]*$')
_PRIORITY_ANSWER = re.compile(
    rf'^(?:(?:我|我们)?(?:更|最|优先|首先)?(?:看重|在意|重视|偏好|考虑|关注|注重|在乎)(?:的是)?(?P<first>{_CRITERION})'
    rf'|(?:我觉得|我选|我更想选)?(?P<second>{_CRITERION}?)(?:更重要|最重要|第一|优先|为先)?)$')
_OPEN_PRIORITY = re.compile(
    r'^(?:用户的?|你的?|您的?)?(?:个人)?(?:偏好|优先级|侧重点|取舍|偏好顺序)'
    r'(?:还|尚|仍|有)?(?:未(?:确定|定|确认|说明|明确|给出|选择)|不(?:确定|明确|清楚|明)|待(?:明确|确认|确定))$')
_ASK_PRIORITY = re.compile(
    r'^(?:请|需要|需|先|请先|还需)?(?:问清|核实|确认|明确|补充|确定)(?:你的?|用户的?|您的?)?(?:偏好|优先级|侧重点|取舍)$')


def answered_priority(brief, latest):
    """Return the user's own exact reply, with no inference about other criteria."""
    questions = brief.get('questions')
    supplied = brief.get('answers')
    if (not isinstance(questions, list) or len(questions) != 1 or not isinstance(questions[0], str)
            or not isinstance(supplied, str) or supplied != latest or not 1 < len(supplied) <= 40):
        return ''
    pair = _PAIR.fullmatch(re.sub(r'\s+', '', questions[0]))
    response = _PRIORITY_ANSWER.fullmatch(re.sub(r'[ \t]', '', supplied.strip().rstrip('。!！')))
    if not pair or not response:
        return ''
    choice = response['first'] or response['second']
    options = pair['a'], pair['b']
    if (any(re.search(r'如果|前提|可能|或者|以及|[不没无都再但或与和还等]', part) for part in (*options, choice))
            or any(word in supplied for word in ('好像', '大概', '也许', '暂时', '要看', '假如', '看情况'))):
        return ''
    # The answer may specify “总成本” for “成本”, but never guess what
    # “前者”, “都要” or a different criterion means.
    matches = [option for option in options if choice == option or choice == '总' + option]
    return supplied if len(matches) == 1 else ''


def without_answered_priority(item):
    """Drop only standalone repeats of the generic question, not other missing details."""
    plain = item.strip().rstrip('。？?！!').strip()
    if _OPEN_PRIORITY.fullmatch(plain) or _ASK_PRIORITY.fullmatch(plain):
        return ''
    # In a narrow conjunction preserve the other independent check verbatim.
    both = re.fullmatch(r'((?:请|请先|先|还需)?(?:确认|核实|核对|明确)(?:费用|总价|价格|工期|时长|预算|报价|库存|交期))'
                        r'(?:和|与|及)(?:你的?|用户的?)?(?:偏好|优先级)([。！!]?)', item.strip())
    return (both[1] + both[2]) if both else item
