"""Narrow user-stated requirements shared by the prompts and publication checks."""
import re

from .decision_questions import unquoted_request


# Match one complete assertion, never the positive suffix inside a negation.
# A permission to split does not mean the user *prefers* splitting.
_SUBJECT = (
    r'(?:但(?:是)?|不过|可是)?(?:更正|纠正|补充|更新|确认)?[：:]?'
    r'(?:(?:更正|改为|改成|又?改回|还是|仍然|仍|现在|目前|这次|本次|确认|决定|已经|最终|明确|重新|依然|我们|一共|共有|有)){0,6}'
    r'(?:\d{1,5}个?[人位])?(?:大家|全体|所有人|全部人|每个人|所有成员|全员)?(?:都|仍然|还是|现在|改回)?')
_TOGETHER = r'(?:一起|全部|同时|全员|所有人)?(?:同场|在?同一(?:个)?(?:会场|场地|间会议室))'
_ROOM = re.compile(
    _SUBJECT
    + rf'(?:(?P<required>(?:必须|务必|都要|一定要|需要|要求|需){_TOGETHER}'
      r'|(?:不能|不可以|不可|不允许|禁止|不得|不许|不接受|不再允许|不再可以)分场)'
      r'|(?P<released>(?:可以|可|允许|同意|接受)分场'
      rf'|(?:不(?:再)?(?:要求|用|必|需|需要|强制)|无需){_TOGETHER}))'
      r'(?:了|即可)?')
_SCENARIO = re.compile(r'假如|假设|如果|倘若|要是|除非|万一|例如|比如|举例|试想|若|的话')
_REPORTED = re.compile(r'听说|据说|有人说|别人说|他说|她说|对方说|曾经|原先|此前|之前|原本|原来|过去|以为|当时')
_CURRENT = re.compile(r'^(?:但(?:是)?|不过|可是)?(?:我们)?(?:现在|目前|更正|纠正|改为|改成|又?改回|最终|实际|最新|这次|本次)')
_INDEFINITE = re.compile(r'可能|预计|是否|能否|大概|大约|不确定|说不准|[?？]')
_SENTENCE = re.compile(r'[^。！？!?；;\n]+[?？]?')
_CLAUSE = re.compile(r'[^，,。！？!?；;\n]+[?？]?')


def asserted_clauses(own):
    """Yield literal spans in unquoted user text, preserving their positions.

    A hypothetical can scope the entire rest of a sentence. A description
    of the past may instead precede an explicit, present-tense correction.
    """
    for sentence in _SENTENCE.finditer(own):
        reported = False
        for match in _CLAUSE.finditer(own, sentence.start(), sentence.end()):
            text = match[0].strip()
            if _SCENARIO.search(text):
                break
            if _REPORTED.search(text):
                reported = True
                continue
            if reported and not _CURRENT.search(text):
                continue
            reported = False
            if text and not _INDEFINITE.search(text):
                yield match


def room_requirement(turn):
    """Return (required, literal clause) for a clear instruction, else None."""
    if not any(word in turn for word in ('同场', '分场', '同一')):
        return None
    own = re.sub(r'^【协作过程中的用户发言[^】]*】\s*', '', unquoted_request(turn))
    current = None
    for match in asserted_clauses(own):
        text = match[0].strip()
        if len(text) > 80 or text not in turn:
            continue
        rule = _ROOM.fullmatch(re.sub(r'[ \t]', '', text))
        if rule:
            current = (bool(rule['required']), text)
    return current


# A timely reply can be helpful without being a *favourable* reply. Keep
# this check confined to conditional recommendations about an unresolved
# question just asked of the very option the sentence would select.
_WAITING_FOR_REPLY = re.compile(
    r'(?P<when>(?:如果|假如|一旦|只要|若|如)(?:能|可以)?'
    r'(?:在)?(?:(?:(?:今天|今晚|明天|明早|本周|本次|上午|下午)?'
    r'(?:回信|活动|预订|截止|提交|答复|期限|决定|[0-9]{1,2}(?:点|[:：][0-9]{2})))之?前|'
    r'(?:今天|今晚|明天|明早|周末|本周)(?:之前|前|内)?)?'
    r'(?:能|可以)?(?:得到|收到|取得|拿到|有)(?:了)?(?:对方|(?P<respondent>[甲乙丙丁ABCD])(?:方|场地方)?)?的?'
    r'(?:明确|清晰|清楚|正式|及时|书面)?(?:的)?(?:答复|回复|回应|答覆))'
    r'(?:后)?[，, ]*(?:就|便|即可|建议|可以|直接|优先)?(?:选(?:择)?|定|订)(?P<choice>[甲乙丙丁ABCD])'
    r'(?=[，,。；;！!\n]|$)')
_UNRESOLVED = re.compile(r'未知|不(?:确定|清楚|知道|明确)|尚未|还没|待确认|能否|是否|会不会|可不可以')
_REPLY_SUFFICES = re.compile(
    r'只(?:要求|需要|要|看|考虑).{0,15}(?:回复|回信|答复|回应)|谁先.{0,6}(?:回复|回信|答复|回应)|'
    r'(?:回复|答复|回信|回应).{0,6}(?:就够|就行|即可|就选|优先|就定|速度)|不(?:看|在意|管).{0,8}(?:内容|答复|回复|结果)')


def qualify_response_choice(text, words):
    """Clarify an incomplete branch without choosing a priority for the user."""
    if (not isinstance(text, str) or not _WAITING_FOR_REPLY.search(text)
            or not any(_UNRESOLVED.search(word) for word in words)
            or any(_REPLY_SUFFICES.search(word) for word in words)):
        return text, ''
    replacements = []
    for match in _WAITING_FOR_REPLY.finditer(text):
        name = match['choice']
        if match['respondent'] and match['respondent'] != name or not any(name in word for word in words):
            continue
        prefix = text[:match.start()]
        if (prefix and prefix[-1] not in '。！？!?；;\n ，,'
                or prefix.count('\x60\x60\x60') % 2 or any(prefix.count(l) > prefix.count(r)
                    for l, r in (('“','”'),('「','」'),('『','』'),('‘','’')))
                or prefix.count('"') % 2 or prefix.rsplit('\n',1)[-1].lstrip().startswith('>')):
            continue
        question = re.split(r'[。；;！!？?\n]', prefix.rstrip('。；;！!？?\n，, '))[-1]
        if (name not in question or not re.search(r'问|核实|确认|联系|了解', question)
                or re.search(r'(?:是否|能否|会不会|可否|能不能).{0,10}(?:回复|答复|回应|回信)', question)
                or re.match(r'[，,]?(?:这是|是错误|是反例|这种|并不|不代表|这不)', text[match.end():])
                or not re.search(r'能否|是否|会不会|能不能|可否|有没有|可不可以', question)
                or re.search(r'反例|错误|不要|不能|不宜|原文|说法|误区|肯定答复|满足.{0,6}要求', question)):
            continue
        replacements.append((match, name))
    if len(replacements) != 1:
        return text, ''
    match, name = replacements[0]
    revised = match['when'] + f'，且答复表明{name}符合上述要求，再考虑选{name}'
    return text[:match.start()] + revised + text[match.end():], name
