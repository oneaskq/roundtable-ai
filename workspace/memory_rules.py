"""Small, local rules for user-authored long-term preferences and background."""
import hashlib
import re
import unicodedata


EXPLICIT = re.compile(r'^(?:(?:请|麻烦)?(?:你|圆桌)?(?:帮我)?(?:记住|记一下|记下|记得)(?!吗)|'
                      r'(?:please\s+)?remember\b(?:\s+that\b)?)\s*[，,：:]?\s*', re.I)
STYLE = re.compile(r'^(?:我希望(?:你|圆桌)?|请你?|你)?(?:以后|今后|后续|每次|默认)?(?:都|请)?(?:回答|回复|答复|沟通)|'
                   r'^(?:以后|今后)?我希望(?:你|圆桌)(?:以后|今后|一直|每次|默认)|称呼我|叫我|先[给说看]结论|开门见山|分点|长话短说|长篇大论|简明扼要|'
                   r'(?:默认|请|偏好|习惯)(?:使?用)?(?:简体中文|繁体中文|中文|英文|英语)|'
                   r'\b(?:responses?|replies|answers?|call me|bullet points?)\b', re.I)
PREFERENCE = re.compile(
    r'^(?:(?:在|对于|关于|选择?|挑|比较|找|做)[^，,。！？]{1,25}[时上]?[,，]?\s*)?'
    r'(?:我(?:的.{0,14}?(?:偏好|习惯|专业|母语|职业|名字|昵称|目标|预算|方向)(?:是|叫)|'
    r'(?:一直|平时|通常|一般|一向|向来|以后|更|最|比较|特别|尤其|不太|不再|不)?'
    r'(?:更?喜欢|更?看重|重视|偏好|偏向|倾向|习惯|优先|在意|擅长|惯用|常用)|'
    r'平时|通常|每(?:天|周|星期|月|个星期)|是一(?:名|个|位)|是(?:大[一二三四]|研[一二三]|学生|老师|教师|程序员|设计师)|'
    r'希望(?:你|圆桌)?(?:以后|今后|一直|每次|默认|回答时)|是[^，,。！？]{1,12}专业的?学生|主修|从事)|'
    r'(?:以后|今后|往后|后续|每次|默认|一直)(?:都)?(?:请|用|叫|回答|回复|希望|先)|'
    r'(?:以后|今后)?请(?:一直|始终|默认|以后)|'
    r"(?:I(?:'m| am) (?:an? |a student\b)|my (?:name|major|goal|native language) is\b|"
    r"I (?:usually|always|prefer|value|prioriti[sz]e|work as|study)\b|(?:always|in future|from now on)\b))", re.I)
PRIVATE = re.compile(r'密码|验证码|身份证|银行卡|住址|家庭地址|手机号|确诊|患有|病史|过敏|'
                     r'password|passcode|api[\s_-]?key|access[\s_-]?token|secret key|diagnosed', re.I)
# Check the complete turn before splitting on punctuation. A period in an
# email address can otherwise turn the first half into an apparent fact.
_CONTACT = re.compile(r'[\w.+-]@[\w.-]+\.[a-z]{2,}|sk-[\w-]{8,}|\d(?:[ \t()（）.-]?\d){10}', re.I)
_ADDRESSEE = re.compile(r'^[@＠](?:deepseek|深度求索|kimi|qwen|千问|通义千问|圆桌)[,，:：\s]+', re.I)
TRANSIENT = re.compile(r'今天|今日|今晚|昨天|明天|这两天|这次|本次|这一次|这回|暂时|刚才|如果|假如|假设|比如|举例|'
                       r'不要记|不用记|别记|忘掉|忘记|发烧|发热|生病|'
                       r'\b(?:today|this time|for now|if|for example|forget)\b', re.I)
QUOTED = re.compile(r'\x60{3}[\s\S]*?(?:\x60{3}|\Z)|~{3}[\s\S]*?(?:~{3}|\Z)|\x60[^\x60\n]*\x60|'
                    r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|‘[^’]*(?:’|$)|『[^』]*(?:』|$)|'
                    r"""(?:^|[\s:：，,])'[^'\n]+'|"[^"\n]*"|^[ \t]*>.*$""", re.M)
_PASSAGE = re.compile(
    r'^(?=[^\n]*(?:示例|原文|翻译|改写|转述|原话|访谈|采访|聊天记录|对话记录|自我介绍|'
    r'example|translate|transcript))[^\n]*[:：][ \t]*\n[\s\S]*?(?=\n[ \t]*\n|\Z)', re.M | re.I)
_CORRECTION = re.compile(r'^(?:更正|纠正|修正|改正)(?:一下)?[，,：:]\s*|^我说错了[，,：:]\s*')
_NOT_A_FACT = re.compile(
    # People often omit punctuation or end a question with “名字” or “来着”.
    # In particular, “我叫什么名字” must not replace a saved name.
    r'(?:什么|啥|哪[个里儿种一门些]|多少|是谁|怎样|怎么|是否|是不是|你还记得|对不对)'
    r'(?:名字?|专业|语言|母语|来着)?(?:呀|啊|哦)?$|'
    r'^我(?:的(?:名字|专业|母语)|叫|主修).{0,8}(?:什么|啥|哪[个里儿种一门些]|是否|是不是|怎么)|'
    r'(?:对吗|对吧|吗|呢|来着)[呀啊哦]?$|'
    r'^my (?:name|major|native language) is (?:what|which|who|whether)\b|'
    r'^(?:我(?:的(?:专业|母语|职业|名字|昵称)(?:是|叫)|叫|主修|是一[个名位]|喜欢|偏好)|'
    r'my (?:name|major|native language) is)$', re.I)
# A single unambiguous declaration can supersede the previous value. Goals,
# likes, budgets and jobs may coexist and must not share one catch-all key.
_PROFILE = {
    'profile-major': re.compile(r'(?:我的专业(?:是|改成了?|换成了?)|我(?:现在)?主修(?:的是)?|my major is\s+)[^，,。！？!?；;]{1,60}', re.I),
    'profile-native': re.compile(r'(?:我的母语是|my native language is\s+)[^，,。！？!?；;]{1,48}', re.I),
    'profile-name': re.compile(r'(?:我的名字(?:是|叫)|我叫(?![了过他她你它我人车外]|.{0,4}[去来帮做把给])|my name is\s+)'
                               r'(?:[\u3400-\u9fff]{1,5}|[a-zA-Z][a-zA-Z .’\x27-]{0,47})', re.I),
}
# Only these fields have a single current value. Do not treat an either-or
# question or a request for advice as a correction to the stored value.
_DECLARATION = re.compile(r'^(?:我的(?:专业|名字|母语)(?:是|叫|改成|换成)|我叫|我(?:现在)?主修|'
                          r'my (?:name|major|native language) is\b)', re.I)
_UNCERTAIN = re.compile(
    r'还是|或|能否|能不能|可不可以|会不会|该不该|好不好|行不行|有没有|应不应该|'
    r'什么|哪些|如何|是不是|是否|怎么|要不要|也许|可能是|不确定|到底|的话|对不对|'
    r'[吧吗呢](?:$|[，,])|(?:对|是)不$|'
    r'\b(?:or|maybe|perhaps|what|which|whether|how|can i|should i|do i|is it)\b|,\s*right$', re.I)
_SPOKEN = r'(?:刚才?|之前|上次|先前)?(?:和你|跟你)?(?:说过?|提过|告诉过?你)'
_REPORTED = rf'我(?:{_SPOKEN})?的'
_FIELD_NAMES = {'名字': 'profile-name', '专业': 'profile-major', '母语': 'profile-native'}
_FIELD_LIST = re.compile(_REPORTED + r'(?:名字|专业|母语)'
                         r'(?:\s*(?:[、,，]|和|与|及|以及|还有)\s*(?:我的)?(?:名字|专业|母语)){1,2}'
                         r'(?=$|[，,。？?、\s]|分别|是|叫|来着|有哪些|吗|呢)')
_CHOICE = re.compile(r'(?:请问|你还记得|还记得|你记得)?'
                     r'(?:(?:我的(?P<field>名字|专业|母语)(?:是|叫))|(?P<name>我叫)|我主修(?:的是)?)'
                     r'(?P<left>[\u3400-\u9fffA-Za-z]{1,18})[，,]?还是(?P<right>[\u3400-\u9fffA-Za-z]{1,18})')
_CHOOSING = re.compile(r'更好|较好|好点|合适|适合|推荐|怎么选|该选|应该|建议|想选|打算|选择|值得|'
                       r'毕业后|要不要|就业|更有|比较|更容易|^我主修(?!的是)')
_CALLING = re.compile(r'[去来帮做把给]|吃饭|出门|开会|上车|负责|送餐|过来|一下|一声')
_PROFILE_QUESTIONS = {
    'profile-major': re.compile(_REPORTED + r'专业|我(?:学的?|读的?|主修的?).{0,5}专业|我主修|\bmy major\b', re.I),
    'profile-native': re.compile(_REPORTED + r'母语|\bmy native language\b', re.I),
    'profile-name': re.compile(_REPORTED + r'名字|我叫(?:什么|啥)(?:名字|名)?|\bmy name\b', re.I),
}
TOPICS = {
    'work': ('实习', '求职', '岗位', '工作机会', '职业', '工程师', '设计师', '程序员', 'offer', '面试', '通勤', 'internship', 'job'),
    'study': ('课程', '课表', '上课', '选课', '学校', '专业', '考试', '复习', '学生', '学习', 'study', 'class'),
    'schedule': ('每周', '时间表', '日程', '排期', '安排', '规划', '计划', 'schedule'),
    'food': ('饮食', '吃饭', '吃什么', '口味', '餐厅', '晚餐', '早餐', '午餐', '菜谱', '食谱', '素食', '甜食', '点餐', 'food', 'meal'),
    'travel': ('旅行', '旅游', '行程', '出游', 'travel', 'trip'),
}
_ABOUT = re.compile(
    r'(?:关于我[，, ]*)?你?(?:还|都)?(?:记得我(?:什么|哪些事)?|记住了什么|知道我什么|了解我多少)(?:吗|呢)?|'
    r'(?:请)?(?:说说|告诉我|列出|总结一下)?(?:关于我的记忆|我的(?:记忆|背景))(?:有哪些|是什么)?|'
    r'what do you (?:remember|know) about me|do you (?:still )?remember me', re.I)
_PREFERENCES = re.compile(
    r'(?:请)?(?:说说|告诉我|列出|总结一下|你还记得)?我的(?:偏好|习惯)(?:有哪些|是什么|吗)?|'
    r'(?:what are |do you remember )?my preferences', re.I)
_QUESTION_WORDS = re.compile(
    r'请问|请|你|还|都|可以|能否|能|告诉我|记得|记住|说说|提醒我|知道|一下|的|是|叫|什么|啥|吗|呢|和|以及|还有|'
    rf'我{_SPOKEN}|刚才?|之前|上次|先前|来着|呀|啊|分别|有哪些|'
    r'\b(?:what|s|is|was|my|do|did|i|you|mention|remember|know|again|and|please|remind|me|of|tell|can|still)\b|[\W_]', re.I)
# Also embedded in the composer so the confirmation reflects the server's
# decision. Keep the syntax common to Python and JS. A bare “别记” is a
# request, but “别记错时间” and “不要保存文件” refer to other actions.
_MEMORY = (r'(?:你对我的|你的|我的|个人|以往|以前|之前|过去|历史|长期|跨对话|本轮|的){0,4}'
           r'记忆(?!法|宫殿|力|卡|技巧|曲线|训练|方法)')
_PAST_CHAT = (r'(?:(?:我(?:们)?的)?(?:以往|以前|之前|过去|历史|上次|上轮|先前|前面)的?(?:对话|聊天|消息|回复|回答|问答)|'
              r'上文|前文|上下文|对话历史|聊天记录)')
_NEGATIVE = r'(?:(?:不用|不要|不许|不必|别|请勿|禁止|不想让你|不需要|不希望你?)|(?:这|本)(?:轮|次|条)不)'
_EN_NEGATIVE = r"\b(?:do not|don[’']t|never)\s+"
# Removing earlier turns is stronger than “别记” (which only pauses personal
# memory). Match explicit requests, never a generic change of topic.
_NO_HISTORY = re.compile(
    rf'{_NEGATIVE}\s*(?:再)?(?:使用|用|调用|读取|参考|根据|带上?|结合|考虑|依赖|查看|引用){_PAST_CHAT}|'
    rf'(?:^|[\s。！!？?，,;；]|请|这次|本轮)(?:忽略|不看|不参考|不带){_PAST_CHAT}|'
    r'(?:只|仅)(?:使用|看|用|参考|根据|带上?)(?:当前|本次|这次|这条|本条|这一条)的?(?:消息|问题|提问)|'
    rf'{_EN_NEGATIVE}(?:use|include|read|refer to|rely on) (?:my |the |our |any )?'
    r'(?:(?:past|previous|earlier) (?:chats?|conversations?|messages?|replies)|chat history)\b', re.I)
_PERSONAL_INFO = (r'(?:我(?:刚才|之前)?说(?:过)?的|我刚才的|我的?|这(?:些|个|段|条|次|轮|句|件)?|'
                  r'本(?:轮|次|条)|刚才的?|以上|以下|下面|上面|它)?'
                  r'(?:个人)?(?:信息|资料|隐私|消息|对话|内容|聊天|偏好|名字|姓名|专业|母语|背景|情况|话|事)')
_SENTENCE_END = r'(?:了|吧|啦|哦|哈|啊)?\s*(?=$|[，,。.!！?？;；：:\n])'
_NO_MEMORY = re.compile(
    _NEGATIVE +
    r'(?:\s*(?:再|自动|帮我|给我|长期|永久)){0,3}\s*'
    rf'(?:(?:把|将)(?:{_PERSONAL_INFO}|这[个些]|它|我刚才说的)\s*)?'
    rf'(?:记住|记下|{_MEMORY}|记了|记在心里|'
    rf'(?:记录|记|保存|存储|存|保留)\s*(?:{_PERSONAL_INFO}|(?:我(?:刚才)?说的|它|这[个些])?{_SENTENCE_END})|'
    rf'(?:保存|存|加|写|记|记录)(?:进|入|到|在){_MEMORY}|'
    rf'(?:使用|用|调用|读取|参考|根据|写入){_MEMORY})'
    rf'|(?:^|[\s。！!？?，,;；]|请|帮我|本轮|这次)(?:关闭|暂停|禁用|停用){_MEMORY}'
    r'|只在(?:这|本)(?:次|轮|个)对话里?用|(?:忘掉|忘记)(?:刚才|这条|以下|下面|我说|上面)'
    rf'|{_EN_NEGATIVE}(?:remember|memori[sz]e|'
    r'use (?:my |the |our )?(?:memories|memory(?! (?:card|palace)))|'
    r'(?:save|store|keep|add) (?:my (?:name|details|(?:personal )?(?:data|information))|'
    r'(?:(?:any of )?(?:it|this|that) )?(?:in|to) (?:your )?memory|'
    r'(?:any of )?(?:this|that|it)(?=\s*(?:$|[,.:;!?，。！？；]|please\b|for later\b|in mind\b))))\b', re.I)


NO_MEMORY_PATTERN = _NO_MEMORY.pattern
NO_HISTORY_PATTERN = _NO_HISTORY.pattern
# Python's \Z is a strict end-of-input anchor, also in multiline mode.
QUOTED_PATTERN = QUOTED.pattern.replace(r'\Z', r'(?![\s\S])')


def declines_memory(content):
    """A request not to remember a turn can precede or follow the preference."""
    text = QUOTED.sub(' ', content)
    return bool(_NO_MEMORY.search(text) or _NO_HISTORY.search(text))


def declines_history(content):
    return bool(_NO_HISTORY.search(QUOTED.sub(' ', content)))


def topics(text):
    return {key for key, words in TOPICS.items() if any(word in text.lower() for word in words)}


def profile_key(text):
    return next((key for key, pattern in _PROFILE.items() if pattern.fullmatch(text.strip(' \t。.!！'))), None)


def _choice_field(text):
    """Distinguish recall from choosing a future subject or asking someone to act."""
    choice = _CHOICE.fullmatch(text)
    if not choice or _CHOOSING.search(text):
        return None
    if choice['name']:
        for name in (choice['left'], choice['right']):
            if _CALLING.search(name) or profile_key('我叫' + name) != 'profile-name':
                return None
    return _FIELD_NAMES[choice['field'] or ('名字' if choice['name'] else '专业')]


def recall_scope(text):
    """Separate a whole-profile request from a question about one field."""
    text = _ADDRESSEE.sub('', text).strip(' \t\n。.!！?？')
    if field := _choice_field(text):
        return {field}, True, False, False
    # In “我的名字、专业和母语” the possessive belongs to all three
    # fields. Stop at any different subject, e.g. “我的专业和他的名字”.
    def expand(match):
        return '和'.join('我的' + field for field in re.findall(r'名字|专业|母语', match[0]))

    text = _FIELD_LIST.sub(expand, text)
    asked = {key for key, pattern in _PROFILE_QUESTIONS.items() if pattern.search(text)}
    remainder = text
    for field in asked:
        remainder = _PROFILE_QUESTIONS[field].sub(' ', remainder)
    fields_only = bool(asked) and not _QUESTION_WORDS.sub('', remainder)
    return asked, fields_only, bool(_ABOUT.fullmatch(text)), bool(_PREFERENCES.fullmatch(text))


def own_words(content):
    return _PASSAGE.sub(' ', QUOTED.sub(' ', content)).strip()


def memory_key(text):
    profile = profile_key(text)
    if profile:
        return profile
    if STYLE.search(text):
        for key, pattern in [('language', r'中文|英文|英语|汉语|日语|法语|chinese|english|japanese|french'),
                             ('length', r'简短|简洁|精简|详细|长话短说|brief|concise|detailed|short'),
                             ('address', r'称呼|叫我|call me')]:
            if re.search(pattern, text, re.I):
                return 'style-' + key
    if re.search('看重|最在意|优先考虑|prioriti[sz]e', text, re.I):
        subject = sorted(topics(text))
        if len(subject) == 1:
            return 'priority-' + subject[0]
    preference = re.fullmatch(r'我(?:一直|平时|通常|一般|一向|向来)?(?:更|最|比较|特别|不太|不再|不)?喜欢(.+)', text)
    identity = '喜欢' + preference[1] if preference else text
    normalized = re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', identity).casefold())
    return 'fact-' + hashlib.sha256(normalized.encode()).hexdigest()


def _declarations(fact):
    """Split only a complete and unambiguous first-person profile list."""
    if not _DECLARATION.match(fact):
        return [fact]
    if _UNCERTAIN.search(fact):
        return []
    parts = re.split(r'\s*[,，]\s*', fact)
    if len(parts) > 3:
        return []
    fields = set()
    for i, part in enumerate(parts):
        if i and part.startswith('主修'):
            parts[i] = '我' + part
        elif i and part.startswith(('名字是', '名字叫', '专业是', '母语是')):
            parts[i] = '我的' + part
        key = profile_key(parts[i])
        if (not key or key in fields or _NOT_A_FACT.search(parts[i])
                or (parts[i].startswith('我叫') and _CALLING.search(parts[i]))):
            return []
        fields.add(key)
    return parts


def candidates(content):
    if declines_memory(content):
        return
    # Discard quoted material, including an unfinished code fence or block quote.
    clean = _ADDRESSEE.sub('', own_words(content))
    if _CONTACT.search(unicodedata.normalize('NFKC', clean)):
        return
    facts = {}
    for sentence in re.split(r'(?<=[。！？!?.；;])\s*|\n+', clean):
        line = sentence.strip()
        # A separate request often follows a self-description on the same line.
        line = re.split(r'[,，]\s*(?=请帮|能否|你觉得|你能|帮我|这次|今天|这回)', line, maxsplit=1)[0]
        if not line or line.endswith(('?', '？', '吗', '吗。')) or TRANSIENT.search(line) or PRIVATE.search(line):
            continue
        explicit = EXPLICIT.match(line)
        fact = _CORRECTION.sub('', line[explicit.end():] if explicit else line).strip(' \t，,：:。.!！；;')
        if not 3 <= len(fact) <= 260 or _NOT_A_FACT.search(fact):
            continue
        for part in _declarations(fact):
            if not (explicit or PREFERENCE.match(part) or profile_key(part)):
                continue
            key = memory_key(part)
            if key in facts or len(facts) < 3:
                facts[key] = part
    yield from facts.items()


def valid_learned_note(content, original):
    """Review an old automatic note without changing it or manual records."""
    if original:
        return content in dict(candidates(original)).values()
    # Deleting the chat unlinks the note. An explicit instruction to save
    # it may have been in the lost message, but a question is still not a fact.
    return (3 <= len(content) <= 260 and not _NOT_A_FACT.search(content)
            and _declarations(content) == [content]
            and not PRIVATE.search(content) and not TRANSIENT.search(content)
            and not _CONTACT.search(unicodedata.normalize('NFKC', content))
            and not declines_memory(content))


_GENERIC_TERMS = re.compile(
    r'我?(?:一直|通常|一般|平时|一向|更|最|比较|特别|不太|不再|不)?(?:喜欢|习惯|偏好|希望|看重|在意|优先考虑)|'
    r'我(?:的|是|叫)|帮我|怎么|一个|可以|请问|需要|什么|能否|一下')


def terms(text):
    # Split before forming character pairs. Removing just “喜欢” afterwards
    # would leave “我喜” and “欢喝” as evidence for unrelated preferences.
    text = _GENERIC_TERMS.sub(' ', text)
    result = set(re.findall(r'[a-z0-9]{2,}', text.casefold()))
    for word in re.findall(r'[\u3400-\u9fff]+', text):
        result.update(word[index:index + 2] for index in range(len(word) - 1))
    return result - {'the', 'and', 'you', 'for', 'with', 'my', 'is', 'am', 'to', 'me', 'what',
                     'usually', 'always', 'prefer', 'like', 'about', 'please', 'can', 'help'}


def relevance(fact, query_terms, query_topics, about):
    overlap = terms(fact) & query_terms
    return (2 * min(5, len(overlap)) + 5 * len(topics(fact) & query_topics)
            + 4 * bool(STYLE.search(fact)) + 3 * about)
