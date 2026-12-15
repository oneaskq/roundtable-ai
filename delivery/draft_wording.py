"""Ground copyable third-party messages in the user's words, independently of model prose."""
import re


WORDING_GUIDANCE = (
    '替用户拟可直接发给第三方的话时，只写用户明确给出的事实、意愿与承诺。'
    '把对方的未知条件写成问题。用户未确认的远程、调班、预算、时间或付款让步不能写成用户能做到的事，'
    '包括括号和条件句里的补充。没有说明已在核实时，不写“正在核实”。用户没答应跟进时，不添加“确认后我再通知”。'
    '正文里建议用户写进信件、公告或回复的引语，也要逐条核对。不能把建议采取的动作写成已在做。'
)
SENDABLE_INSTRUCTION = (
    '用户要可直接发、贴或转给第三方的话时，在 JSON 的独立字符串字段 sendable_text 给出可直接使用的正文，'
    '不含引号、说明或“可原样发送”等前缀。逐字核对用户所说的时间范围，别把预测的周、月或季度写混。'
    '只要一句问题时只给这一句。要求简短建议时只写建议、关键数字和必要条件。其余情况省略这个字段。'
    '页面会直接显示这段正文。建议、回应和报告都不要让用户去某个 JSON 字段查看。'
)

_DRAFT_REQUEST = re.compile(
    r'原样发|直接发给|可直接发|代写|帮我写(?![^。！？\n]{0,12}(?:代码|脚本|程序)).{0,12}(?:消息|回信|邮件)|怎么(?:开口|问对方)|'
    r'给.{0,12}一句.{0,18}(?:问对方|问话|发给)|单独.{0,8}复制')
_SEND_REQUEST = re.compile(
    r'(?:^|[，,。！？!?；;\n])\s*(?:请|麻烦)?(?:帮我|替我)?(?:给我?|写|拟)(?:一|1)(?:句|小?段)'
    r'(?:现在|马上|当下)?(?:可(?:以)?|能)(?:直接|原样|马上)?(?:转发|发(?:送)?|发出)的(?:文字|话|通知|消息|文案|内容)')
_RECIPIENT_REQUEST = re.compile(
    r'(?:^|[，,。！？!?；;\n])\s*(?:请|麻烦)?(?:你)?(?:(?:按(?:照)?|根据|结合)[^，,。！？!?；;\n]{1,28}?)?'
    r'(?:给我?|(?:帮我|替我)?(?:写|拟|起草))(?:一|1)(?:小?段|句|条|份|封)(?:现在|马上)?(?:可(?:以)?|能|方便)?'
    r'(?:直接|原样)?(?:转发|粘贴|贴|发(?:送)?)(?:给|到)[^，,。！？!?；;\n]{1,16}?的'
    r'(?:简短|短|正式|简要)?(?:建议|说明|文字|话|通知|消息|邮件|回复|文案)(?=$|[，,。！？!?；;\s])')
_CANCEL_DRAFT = re.compile(
    r'(?:不要|不必|不用|无需|别|取消)(?:再)?(?:替我|帮我)?(?:重新|再|重)?'
    r'(?:代写|拟稿|起草|(?:写|拟|改写)[^，,。；;！!？?\n]{0,18}?(?:话术|消息|邮件|回信|通知|公告|短信|邀请函|文案|正文|回复|建议)|'
    r'(?:给(?:我)?|写|拟)?(?:[一1](?:小?段|[句条份封]))?(?:现在)?(?:可(?:以)?|能)?(?:原样|直接)?(?:发给|转发|贴给|发的))')
# A separate, unsolicited promise at the end of an otherwise usable notice can
# be removed without changing the supplied facts or creating a new commitment.
_NOTIFICATION = re.compile(
    r'(?:(?:有(?:了)?(?:确定|确切|正式|新)?消息|(?:一旦)?(?:核实|确认|确定)(?:之?后)?)[，,]?)?'
    r'(?:我(?:们|方)?(?:会|将|来)?(?:再|另行|及时|尽快)?|再|另行)(?:通知|告知|回复|联系)(?:大家|各位|你们?|您|同事们?)?')
_TRAILING_NOTICE = re.compile(r'[，,](?P<notice>' + _NOTIFICATION.pattern + r')(?=[。！!]|$)')
_IN_PROGRESS = re.compile(
    r'^(?:我(?:们|方)?|本[\u4e00-\u9fff]{1,6}|[\u4e00-\u9fff]{0,8}(?:社区|园区|公司|团队|主办方|负责人))?'
    r'(?:正在|已经|已)(?:(?:向|跟|和|与)[\u4e00-\u9fff]{1,18}?)?(?P<action>核实|确认|查证|联系|沟通)')
_FOLLOW_UP = re.compile(
    r'(?:确认后|之后|接下来|后续(?:的事|事宜|安排)?|剩下的事)?(?:由|交给)?我(?:们|方)?'
    r'(?:会|将|来|再|负责|另行|及时|尽快|自行|继续|单独){0,4}(?P<action>处理|跟进|落实|办理|安排|协调|对接)')
_ASK_RECIPIENT = re.compile(
    r'(?:^|[，,。！？!?；;\n])\s*(?:请|麻烦)?(?:帮我|替我)?(?:用|写|拟|给我)[一两二12]句话?[，, ]*'
    r'(?:问(?:一下|问)?|询问|向|跟)(?!我|你|自己|题)(?:对方|[^\s，。！？；,!?;]{1,10}(?:方|店|老师|同事|同学|负责人|客服|经理))')
_DRAFT_LABEL = re.compile(
    r'(?:可(?:以)?(?:单独)?复制(?:这一[句行]|的(?:问句|话术))?|(?:可(?:以)?)?(?:原样|直接)(?:复制|转)?'
    r'发(?:送|给)(?:给)?(?:招聘方|场地方|对方)?|(?:可以|直接|开口)(?:这样|这么)?问(?:对方)?'
    r'|发送这句(?:[（(][^（）()\n]{1,90}[）)])?)\s*[：:]')
_QUOTE = re.compile(r'“([^”]+)”|「([^」]+)」|『([^』]+)』|‘([^’]+)’|"([^"\n]+)"')
_ASIDE = re.compile(r'[（(]([^（）()\n]+)[）)]')
_SENTENCES = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]?')
_CLAUSES = re.compile(r'[^，,。！？!?；;\n]+[，,。！？!?；;]?')
_PUNCTUATION = ' \t\r\n，,。！？!?；;：:'
_CONFIRM = '这项承诺需要你先确认，才能写入对外回复。'

# A reference to a fee or schedule is not itself an offer. Check for an action
# by the sender and distinguish inquiries about the recipient's arrangements.
_ACTION = re.compile(r'远程|调班|排班|加班|出差|到岗|到场|到职|入职|垫付|付费|付款|支付|缴纳|'
                     r'交钱|付钱|打款|转账|承担|降薪|让步|预[订定]|确认订(?=下|好|[甲乙丙丁ABCD房票座])|下单|签约|签署|'
                     r'(?:付|交|缴|转|汇)(?:给你们?|给贵方)?(?:[一二三四五六七八九十百千万\d.]+元?)?'
                     r'(?:订金|定金|押金|租金|尾款|全款|预付款|费用|款)')
_PAYMENT = re.compile(r'钱|订金|定金|押金|付款|支付|付费|预付|垫付|交费|转账|打款|费用|全款|尾款|承担.{0,8}费')
_OFFER = re.compile(r'(?:我(?:们|方)?|本人|本方).{0,14}(?:可以|能够|愿意|承诺|保证|同意|接受|负责|会|能|就|先|'
                    r'付|交|缴|转|预订|确认订|确定预订|承担|签约|垫付)|(?:其余|其他|剩余)的?(?:时间|日子|日期|工作日|几天)'
                    r'.{0,5}(?:可以|可|能|配合)|^(?:(?:也?可(?:以)?|愿意|今天|马上|立刻|到时|届时|现在|明天|就|先))+')
_ASK = re.compile(r'请问|能否|能不能|是否|可不可以|要不要|需不需要|[吗么呢][？?]?$')
_NEGATED = re.compile(r'(?:不(?:会|能|可|必|打算|准备|同意|接受|承诺|愿意|想|要)?|(?:没(?:有)?|未)(?:曾|确认|答应|同意|承诺|准备)?|无须|无法)(?:先|再)?$')
_REPORTED = re.compile(r'(?:对方|他|她|场方|招聘方|同学|朋友).{0,5}(?:说|写|表示)|例如|举例|假设我|比如|原话')
_RETRACT_ALL = re.compile(r'(?:撤回|收回|取消)(?:刚才|之前|前面)?(?:说的|的)?(?:所有|全部)?承诺|(?:刚才|之前)(?:说的)?(?:全部|都)不算')
_DIRECT = re.compile(r'^(?:您好|你好|请问|请确认|请告知|请提供|能否|是否|我(?:们)?(?:可以|愿意|能|会))')
_META = re.compile(r'可(?:以)?(?:单独)?复制|可原样发送|先联系|主办方已|不要替|用户已|根据(?:以上|材料)|先确认，才能写入')
_NEGATIVE_LABEL = re.compile(r'(?:不要|不可|不能|不建议|避免|不宜)\s*$|(?:反例|错误示范)[：:]\s*$')
_TRAILING_REQUEST = re.compile(r'[,，](?:但|不过)?请(?:先)?(?:确认|问|说明|告知)')
_NEW_RECIPIENT = re.compile(r'另一(?:家|位|个对象)|换(?:一家|一位|个对象)|换成.{1,8}(?:方|公司)|改问')

# Only recognize an entire, formulaic instruction to consult the draft field.
# Technical discussion of this name, user quotations and code remain verbatim.
_DRAFT_POINTER = re.compile(
    r'(?P<lead>^|(?<=[。！？!?；;\n])|[，,])[ \t]*'
    r'(?P<subject>(?:可(?:以)?)?(?:(?:原样|直接)(?:发(?:送)?给[^\s，。；：、！？“”「」]{1,12}?|发送|复制)的)?'
    r'(?:问题|问句|话术|措辞|正文|文案|提问)(?:内容)?)?'
    r'\s*(?:请(?:参|详)?见|参见|详见|见|请查看|(?:已)?(?:放|写|列|附|给出)在|在)\s*(?:字段\s*)?'
    r'[`“「"]?sendable_text[`”」"]?\s*(?:字段)?(?:中|里|内)?[ \t]*(?=$|[。.!！；;：:\n])'
    r'(?P<tail>[。.!！；;：:]?)', re.MULTILINE)


def public_draft_wording(text, draft=''):
    """Remove model-to-renderer directions from assistant prose, never from quoted material."""
    if not isinstance(text, str) or 'sendable_text' not in text:
        return text

    def replace(match):
        prefix = text[:match.start()]
        # A literal description of an interface is valid prose. With no
        # independently known draft, only an explicit sending direction counts.
        if (not draft and not re.search(r'原样|直接', match['subject'] or '') or
                prefix.count('```') % 2 or prefix.rsplit('\n', 1)[-1].lstrip().startswith('>') or
                any(m.start() <= match.start() < m.end() for m in _QUOTE.finditer(text))):
            return match[0]
        return '。' if match['lead'] in ('，', ',') and match['tail'] not in ('：', ':') else ''

    revised = _DRAFT_POINTER.sub(replace, text)
    if revised == text:
        return text
    return revised.strip() or draft


def _draft_intent(turn):
    """A quoted example or a request for a question to the user isn't a draft."""
    from .decision_questions import unquoted_request, written_message_request
    request = re.sub(r'‘[^’\n]*’|`[^`\n]*`', ' ', unquoted_request(turn))
    cancelled = list(_CANCEL_DRAFT.finditer(request))
    if cancelled:
        request = request[cancelled[-1].end():]
    if written_message_request(request) or any(pattern.search(request) for pattern in (
            _DRAFT_REQUEST, _ASK_RECIPIENT, _SEND_REQUEST, _RECIPIENT_REQUEST)):
        return 'request'
    return 'cancel' if cancelled else ''


def requested_reply_question(request, draft):
    """A narrow fallback for an already displayed, directly addressed question.

    A different member may have changed the recommendation. Do not promote
    their peer's offers, appointed dates, or multi-sentence advice.
    """
    from .decision_questions import unquoted_request
    if (not isinstance(draft, str) or not re.fullmatch(r'(?:您好[，, ]*)?请问[^。！？!?；;\n\r]{3,120}[？?]', draft)
            or _OFFER.search(draft) or re.search(r'\d|我方|我们|本人|代订|预约|承诺|保证|同意|决定', draft)):
        return ''
    own = unquoted_request(request)
    match = _ASK_RECIPIENT.search(own)
    if not match or re.search(r'(?:不要|不必|无需|不用|取消委托|别再)', own):
        return ''
    # The topic after the recipient must be recognizable in the question.
    # Never combine parts of competing messages to manufacture new wording.
    topic = own[match.end():]
    if not any(topic[i:i+3] in draft for i in range(len(topic) - 2)):
        return ''
    checked = sendable_draft({'sendable_text': draft}, [request], [])
    return checked if checked == draft else ''


_CHANGE_SUBJECT = re.compile(
    r'^(?:先?换(?:一?个|个新)?(?:话题|问题)|说点别的|另(?:外|一个)(?:问|想问|的问题|问题)|'
    r'这次(?:只|先)?(?:回答|解释|介绍|计算)|new (?:topic|question)\b|unrelated\b)', re.I)
_OTHER_TASK = re.compile(
    r'^(?:(?:请你?|麻烦你?|帮我|能不能|给我|顺便|简单|详细|用一句话|用中文|用英文)\s*){0,4}'
    r'(?:什么是|为什么|如何|怎样|怎么|你知道|介绍|解释|讲讲|算一下|算算|计算|比较|对比|评估|'
    r'检查|分析|查一下|查询|搜索|推荐|安排|规划|写[^。！？]{0,32}(?:代码|程序|脚本|函数|诗|文章)|'
    r'做.{0,8}(?:计划|时间表)|\d+(?:\.\d+)?\s*[+＋×*÷/-]|(?:what is|explain|calculate|compare|recommend)\b)', re.I)
_DRAFT_REFERENCE = re.compile(r'上[一面次文]|刚[才刚]|前面|这[封段句条份篇个]|那[封段句条份篇个]|其中|原文|语气|措辞|通知|公告|邮件|草稿|文案|话术')


def _leaves_draft(turn):
    from .decision_questions import unquoted_request
    task = re.sub(r'^[@＠]\S+\s+', '', unquoted_request(turn).strip())
    return _CHANGE_SUBJECT.match(task) or (_OTHER_TASK.match(task) and not _DRAFT_REFERENCE.search(task))


def _draft_context(words):
    # A new drafting task cannot inherit a concession made to a previous
    # recipient. Keep subsequent clarifications for the current draft.
    start, intent = 0, ''
    for index, turn in enumerate(words):
        current = _draft_intent(turn)
        if intent == 'request' and not current and _leaves_draft(turn):
            # An old request must not promote a stale model field or a
            # labelled example in the answer to a new, unrelated question.
            current = 'cancel'
        if _NEW_RECIPIENT.search(turn) or (intent and current):
            start = index
            intent = ''
        intent = current or intent
    return words[start:], intent


def wants_sendable_text(conversation):
    """Use the same intent check when requesting and publishing a separate draft."""
    words = [item['content'] for item in conversation if item.get('role') == 'user']
    return _draft_context(words)[1] == 'request'


def _draft_label(text):
    for label in _DRAFT_LABEL.finditer(text):
        prefix = text[:label.start()]
        context = re.split(r'[。！？!?\n]', prefix)[-1]
        if (prefix.rsplit('\n', 1)[-1].lstrip().startswith('>') or prefix.count('```') % 2 or
                _NEGATIVE_LABEL.search(prefix) or _REPORTED.search(context) or
                any(m.start() <= label.start() < m.end() for m in _QUOTE.finditer(text))):
            continue
        return label
    return None


def _user_words(packet):
    words = [turn['content'] for turn in packet.get('conversation', [])
             if isinstance(turn, dict) and turn.get('role') == 'user' and isinstance(turn.get('content'), str)]
    words.extend(turn for turn in packet.get('earlier_user_interjections', []) if isinstance(turn, str))
    if isinstance(packet.get('question_to_you'), str):
        words.append(packet['question_to_you'])
    return words


def _authorized(statement, whole_sentence, actions, words):
    """Only affirmations in user-authored prose count. Keep limits and conditions attached."""
    monetary = _PAYMENT.search(statement)
    for turn in reversed(words):
        # Report followups embed quoted report text after a Markdown '>' marker.
        own = '\n'.join(line for line in turn.splitlines() if not line.lstrip().startswith('>'))
        for sentence in reversed(_SENTENCES.findall(_QUOTE.sub('', own))):
            if _RETRACT_ALL.search(sentence):
                return False
            if not (any(action in sentence for action in actions) or monetary and _PAYMENT.search(sentence)):
                continue
            # An independent request following the offer is not a condition
            # on it. Every other qualifier stays attached, including caps,
            # prerequisites and restrictions after a comma.
            affirmation = _TRAILING_REQUEST.split(sentence, maxsplit=1)[0]
            if _ASK.search(affirmation) or affirmation.endswith(('?', '？')) or _REPORTED.search(sentence):
                return False
            return affirmation.strip(_PUNCTUATION) in (statement, whole_sentence.strip(_PUNCTUATION))
    return False


def _unsupported(sentence, words):
    for clause in _CLAUSES.findall(sentence):
        statement = clause.strip(_PUNCTUATION)
        progress = _IN_PROGRESS.match(statement) or _FOLLOW_UP.fullmatch(statement)
        if (progress or _NOTIFICATION.fullmatch(statement)) and not (
                clause.endswith(('?', '？')) or _ASK.search(statement)
                or _authorized(statement, sentence, [progress['action']] if progress else ['通知', '告知', '回复', '联系'], words)):
            return True
        actions = list(_ACTION.finditer(statement))
        if not actions or not _OFFER.search(statement):
            continue
        actions = [action for action in actions if not _NEGATED.search(statement[:action.start()])]
        if not actions or _ASK.search(clause) or clause.endswith(('?', '？')):
            continue
        if not _authorized(statement, sentence, [action[0] for action in actions], words):
            return True
    return False


def _trim_notice(match, words):
    sentence = match[0]
    notice = _TRAILING_NOTICE.search(sentence)
    if not notice or _authorized(notice['notice'], sentence, ['通知', '告知', '回复', '联系'], words):
        return sentence
    before = sentence[:notice.start()]
    if not before or re.search(r'(?:如果|假如|只要|一旦|若|除非|等到|待)[^，,。]*$', before):
        return sentence
    return before + sentence[notice.end():]


def _clean(body, words):
    body = _SENTENCES.sub(lambda m: _trim_notice(m, words), body)
    body = _ASIDE.sub(lambda m: '' if _unsupported(m[1], words) else m[0], body)
    # Removing half of an if/then sentence could turn the condition into a new
    # promise. Remove the entire affected sentence, keeping independent questions.
    return _SENTENCES.sub(lambda m: '' if _unsupported(m[0], words) else m[0], body)


def _has_message(body):
    return body.strip(_PUNCTUATION) not in ('', '您好', '你好', _CONFIRM.strip(_PUNCTUATION))


_SUGGESTED_QUOTE = re.compile(
    r'(?P<write>(?:建议|可(?:以)?|不妨|可改为|改为)(?:直接|这样|这么)?(?:写(?:成|为|道)?|说|回复|回信|表述为)'
    r'|(?:建议|可以)?改(?:写)?[成为]|(?P<as>按))\s*[：:]?\s*$')
_NOT_SUGGESTION = re.compile(
    r'(?:不|没|别|莫|切勿|切忌|不可|不能|不要|不应|不推荐|避免|并非|不宜|能否|是否|能不能|'
    r'不应当|不建议|反例[：:]?|错误示范[：:]?)\s*$')
_FORWARDED_TEXT = re.compile(r'通知|公告|邮件|信(?:件|中|里|上)|回信|欢迎信|短信|回复|消息|发给|文案|口径|对外|群里|话术|公示|通告')
_CONDITIONAL_PROGRESS = re.compile(
    r'(?:若|如果|假如|只要|除非|待|等到|在).{0,30}(?:已经|确实|开始|正在|实际|核实后|确认后|同意|承诺|属实|为真)')


def guard_suggested_quote(text, words):
    """Check volunteered wording without treating an evidence quote as a draft."""
    if (not isinstance(text, str) or not any(mark in text for mark in ('“', '「', '『', '‘', '"'))
            or not any(_FORWARDED_TEXT.search(item) for item in [text, *words])):
        return text
    changes = []
    for quoted in _QUOTE.finditer(text):
        prefix = text[:quoted.start()]
        lead = _SUGGESTED_QUOTE.search(prefix)
        if not lead:
            continue
        context = re.split(r'[。！？!?；;\n]', prefix[:lead.start()])[-1]
        if (_NOT_SUGGESTION.search(context) or _REPORTED.search(context) or _CONDITIONAL_PROGRESS.search(context)
                or prefix.count('\x60') % 2 or prefix.rsplit('\n', 1)[-1].lstrip().startswith('>')
                or re.search(r'(?:反例|错误示范|原话|引用|举例|例如|不能|反对|不建议)[^，,]{0,15}$', context)
                or text[quoted.end():].lstrip().startswith(('吗', '?', '？', '是否', '是不', '合适吗', '的说法'))):
            continue
        tail = re.match(r'(?:表述|措辞|来写)', text[quoted.end():])
        if lead['as'] and not tail:
            continue
        original = next(part for part in quoted.groups() if part is not None)
        if not any(_IN_PROGRESS.match(part.strip(_PUNCTUATION)) or _FOLLOW_UP.fullmatch(part.strip(_PUNCTUATION))
                   or _NOTIFICATION.fullmatch(part.strip(_PUNCTUATION)) for part in _CLAUSES.findall(original)):
            continue
        revised = _clean(original, words)
        if revised == original:
            continue
        if _has_message(revised):
            changes.append((quoted.start(), quoted.end(), quoted[0].replace(original, revised)))
        else:
            end = quoted.end() + (tail.end() if lead['as'] else 0)
            changes.append((lead.start(), end, '可先省略未经确认的进展或后续承诺'))
    for start, end, replacement in reversed(changes):
        text = text[:start] + replacement + text[end:]
    return text


_PROGRESS_LIMIT = '只有确实已开始核实时，才能这样说明进展。'
_PROGRESS_OPTION = re.compile(r'(?:写(?:上|成|明)?|表述为|改为|回复|宣布|通知|发)[：:\s]*$')


def qualify_progress_options(options, words):
    """Keep the proposed alternatives distinct from the actions actually taken."""
    def qualify(item):
        if not isinstance(item, dict) or not isinstance(item.get('name'), str):
            return item
        condition = item.get('conditions','')
        if (not isinstance(condition, str) or _PROGRESS_LIMIT in condition or
                re.search(r'(?:已|开始|正在|确实).{0,12}(?:核实|查证|确认|沟通|联系)', condition)):
            return item
        for quote in _QUOTE.finditer(item['name']):
            if not _PROGRESS_OPTION.search(item['name'][:quote.start()]):
                continue
            body = next(value for value in quote.groups() if value is not None)
            progress = _IN_PROGRESS.match(body)
            if (not progress or progress['action'] not in ('核实','查证','确认')
                    or _ASK.search(body) or body.endswith(('？','?'))
                    or _authorized(body.strip(_PUNCTUATION),body,[progress['action']],words)):
                continue
            if not re.match(r'^(?:我(?:方|们)?|.{0,8}(?:社区|公司|团队|主办方))?正在', body):
                continue
            return {**item, 'conditions':_PROGRESS_LIMIT + condition}
        return item
    return [qualify(item) for item in options]


def guard_draft(text, packet):
    words, intent = _draft_context(_user_words(packet))
    if not packet.get('text_transformation'):
        text = guard_suggested_quote(text, words)
    label = _draft_label(text)
    if not label and intent != 'request':
        return text
    prefix = text[:label.end()] if label else ''
    body = text[len(prefix):]

    def clean_quote(match):
        original = next(part for part in match.groups() if part is not None)
        result = _clean(original, words)
        if original == result:
            return match[0]
        return match[0].replace(original, result) if _has_message(result) else _CONFIRM

    if matches := list(_QUOTE.finditer(body)):
        pieces, end = [], 0
        for match in matches:
            pieces.extend((_clean(body[end:match.start()], words), clean_quote(match)))
            end = match.end()
        return prefix + ''.join(pieces) + _clean(body[end:], words)
    revised = _clean(body, words)
    return prefix + revised if revised == body or _has_message(revised) else _CONFIRM


def sendable_draft(value, words, texts):
    """Return a single bounded third-party message, or nothing when ambiguous.

    For historical answers prefer an explicit label or self-contained draft.
    Never infer a draft from an evidence quotation or a substring of a report.
    """
    words, intent = _draft_context(words)
    if intent == 'cancel':
        return ''
    requested = intent == 'request'
    explicit = value.get('sendable_text') if isinstance(value, dict) else None
    candidates = []
    if requested and isinstance(explicit, str) and 0 < len(explicit) <= 1200:
        candidates.append(explicit.strip())
    for text in texts:
        if not isinstance(text, str):
            continue
        if label := _draft_label(text):
            tail = text[label.end():].strip()
            if quoted := _QUOTE.match(tail):
                candidates.append(next(part for part in quoted.groups() if part is not None))
            elif tail:
                # An unquoted legacy question can share its line with the
                # member's explanation. End at the question's own punctuation.
                line = tail.splitlines()[0]
                question = re.search(r'[？?]', line)
                candidates.append(line[:question.end()] if question else line)
        elif requested and len(text) <= 1200:
            if quoted := _QUOTE.fullmatch(text.strip()):
                candidates.append(next(part for part in quoted.groups() if part is not None))
            elif _DIRECT.match(text.strip()) and len(text.strip().splitlines()) == 1:
                candidates.append(text)
    for candidate in candidates:
        if not candidate or len(candidate) > 1200 or _META.search(candidate) or '```' in candidate:
            continue
        if quoted := _QUOTE.fullmatch(candidate):
            candidate = next(part for part in quoted.groups() if part is not None)
        # Older answers sometimes nest identical quotation marks around a
        # deadline. A fragment ending inside that quotation is not a message.
        if any(candidate.count(left) != candidate.count(right) for left, right in (('“', '”'), ('「', '」'), ('‘', '’'))):
            continue
        revised = public_draft_wording(_clean(candidate, words).strip())
        if _DRAFT_POINTER.fullmatch(revised):
            continue
        if _has_message(revised):
            return revised
    return ''


def guard_decision_wording(value, packet):
    changed = False
    if 'sendable_text' in value:
        original = value['sendable_text']
        revised = sendable_draft(value, _user_words(packet), [])
        if not revised:
            del value['sendable_text']
            changed = True
        elif revised != original:
            value['sendable_text'] = revised
            changed = True
    draft = value.get('sendable_text', '')
    for field in ('reply', 'quick_reply', 'recommendation', 'user_reply', 'next_steps'):
        original = value.get(field)
        if isinstance(original, str):
            revised = public_draft_wording(guard_draft(original, packet), draft)
        elif isinstance(original, list) and all(isinstance(item, str) for item in original):
            revised = [public_draft_wording(guard_draft(item, packet), draft) for item in original]
            # Omit a step consisting entirely of an empty pointer. Preserve
            # originally malformed blank entries for the normal shape checks.
            revised = [text for text, old in zip(revised, original) if text or not old]
        else:
            continue
        if revised != original:
            value[field] = revised
            changed = True
    # Members sometimes include a clearly labelled draft inside their final
    # stance or review instead of the intended user_reply field. Leave source
    # excerpts, claims and any reported speech intact.
    explanations = [value, *(value[k] for k in ('premise_check', 'reassessment') if isinstance(value.get(k), dict))]
    for field in ('findings', 'responses', 'reassessment'):
        if isinstance(value.get(field), list):
            explanations.extend(item for item in value[field] if isinstance(item, dict))
    for item in explanations:
        for field in ('reason', 'stance_reason', 'premise', 'effect'):
            text = item.get(field)
            if isinstance(text, str):
                revised = public_draft_wording(guard_draft(text, packet) if _draft_label(text) else text, draft)
                if revised != text:
                    item[field] = revised
                    changed = True
    return changed
