"""Keep proposed messages in the user's voice grounded in their own words."""
import re


WORDING_GUIDANCE = (
    '替用户拟可直接发给第三方的话时，只写用户明确给出的事实、意愿与承诺。'
    '把对方的未知条件写成问题。用户未确认的远程、调班、预算、时间或让步不能写成用户能做到的事，'
    '包括括号里的补充。核验他人的话术时也要核对这一点。'
)

_DRAFT_REQUEST = re.compile(r'原样发|直接发给|可直接发|代写|帮我写.{0,12}(?:消息|回信|邮件)|怎么(?:开口|问对方)|给.{0,10}一句.{0,12}(?:问题|问话)')
_DRAFT_LABEL = re.compile(r'(?:原样|直接)(?:复制|转)?发(?:送|给)|(?:可以|直接|开口)(?:这样|这么)?问[：:]')
_QUOTE = re.compile(r'“([^”]+)”|「([^」]+)」|"([^"\n]+)"')
_ASIDE = re.compile(r'[（(]([^（）()\n]+)[）)]')
# Review concrete offers. Questions about the recipient's policy are legitimate.
_OFFER = re.compile(
    r'^(?:另外|此外|同时|而且|但(?:是)?)?(?:(?:我(?:们|方)?|本人)\s*(?:也|都|还|随时)?'
    r'(?:可以|能够|愿意|承诺|保证|同意|接受|负责|会|能)'
    r'|(?:其余|其他|剩余)的?(?:时间|日子|日期|工作日|几天)(?:我也?|也)?(?:可以|可|能|配合)'
    r'|也?可(?:以)?|愿意)')
_COMMITMENT = re.compile(r'远程|调班|排班|加班|出差|到岗|到场|到职|入职|垫付|付费|承担|降薪|让步')
_QUESTION = re.compile(r'请问|能否|能不能|是否|可不可以|[吗么呢][？?]?$')
_CLAUSES = re.compile(r'[^，,。！？!?；;\n]+[，,。！？!?；;]?')
_SENTENCES = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]?')
_PUNCTUATION = ' ，,。！？!?；;：:'
_CONFIRM = '这项承诺需要你先确认，才能写入对外回复。'


def guard_draft(text, packet):
    """Remove unsupported offers from copyable wording, keeping grounded questions.

    Operate only on public wording, never on stored source excerpts or claims.
    Prefer losing an unconfirmed offer over putting it in a sendable message.
    """
    words = [turn['content'] for turn in packet.get('conversation', [])
             if isinstance(turn, dict) and turn.get('role') == 'user' and isinstance(turn.get('content'), str)]
    words.extend(turn for turn in packet.get('earlier_user_interjections', []) if isinstance(turn, str))
    if question := packet.get('question_to_you'):
        words.append(question)
    label = _DRAFT_LABEL.search(text)
    if not label and not any(_DRAFT_REQUEST.search(turn) for turn in words):
        return text

    def unsupported(clause):
        statement = clause.strip(_PUNCTUATION)
        topics = _COMMITMENT.findall(statement)
        if not topics or not _OFFER.match(statement) or _QUESTION.search(clause) or clause.rstrip().endswith(('?', '？')):
            return False
        # A later correction on the same subject supersedes an earlier offer.
        # Quoted speech and questions are never evidence of user consent.
        for turn in reversed(words):
            for piece in reversed(_SENTENCES.findall(_QUOTE.sub('', turn))):
                if any(topic in piece for topic in topics):
                    return piece.rstrip().endswith(('?', '？')) or piece.strip(_PUNCTUATION) != statement
        return True

    def clean(body):
        body = _ASIDE.sub(lambda m: '' if any(unsupported(c) for c in _CLAUSES.findall(m[1])) else m[0], body)
        # Removing one half of a conditional can turn its other half into a new
        # promise. Withhold the sentence as a unit and keep separate questions.
        return _SENTENCES.sub(
            lambda m: '' if any(unsupported(c) for c in _CLAUSES.findall(m[0])) else m[0], body)

    def has_message(body):
        return body.strip(_PUNCTUATION).strip() not in ('', '您好', '你好')

    def clean_quote(match):
        body = next(part for part in match.groups() if part is not None)
        revised = clean(body)
        if revised == body:
            return match[0]
        if not has_message(revised):
            return _CONFIRM
        return match[0].replace(body, revised)

    # An introductory paragraph can quote evidence before offering the draft.
    # Keep that paragraph verbatim, including quoted first-person statements.
    prefix = text[:label.end()] if label else ''
    draft = text[len(prefix):]
    if _QUOTE.search(draft):
        return prefix + _QUOTE.sub(clean_quote, draft)
    # Direct replies can be the message itself without an introductory label.
    separator = re.match(r'^[\s：:]*', draft)[0]
    body = draft[len(separator):]
    revised = clean(body)
    return prefix + separator + revised if revised == body or has_message(revised) else _CONFIRM


def guard_decision_wording(value, packet):
    changed = False
    for field in ('reply', 'quick_reply', 'recommendation', 'user_reply', 'next_steps'):
        original = value.get(field)
        if isinstance(original, str):
            revised = guard_draft(original, packet)
        elif isinstance(original, list) and all(isinstance(item, str) for item in original):
            revised = [guard_draft(item, packet) for item in original]
        else:
            continue
        if revised != original:
            value[field] = revised
            changed = True
    return changed
