"""Keep the scope of a measurement separate from the decision it is used to support."""
import re


def metric_link(value):
    if not isinstance(value, dict):
        return None
    fields = (value.get('measured'), value.get('concluded'))
    if not all(isinstance(x, str) and 1 < len(x.strip()) <= 100 for x in fields):
        return None
    measured, concluded = (x.strip() for x in fields)
    if measured != concluded:
        return {'measured': measured, 'concluded': concluded}
    return None


def bridge_is_cited(link, finding, entries, sources=None):
    # The reviewer must point to the part of an actual cited source which
    # connects the two measures. A quote about the first measure is insufficient.
    quote = finding.get('bridge_quote')
    if not isinstance(quote, str) or not 0 < len(quote) <= 500:
        return False
    if not all(term in quote for term in link.values()) or not _LINK_VERB.search(quote):
        return False
    for entry in entries:
        if quote not in entry.get('excerpt', ''):
            continue
        # A model may crop a positive-looking substring from a denial. When
        # the primary source is available, inspect the whole source sentence.
        source = (sources or {}).get(entry.get('source'), {}).get('content', entry['excerpt'])
        if any(quote in sentence and not _NEGATED.search(sentence) for sentence in _SENTENCE.findall(source)):
            return True
    return False


_DISTANCE = r'(?:[\d一二三四五六七八九十几]+\s*(?:分钟|公里))'
_TRAVEL = re.compile(r'(?:通勤|路程|路途)(?:时间|距离)?(?:更|较|很|只要|仅需)?(?:远|近|长|短|便利|' + _DISTANCE
                     + r')?|交通便利|离(?:家|学校)近|步行\s*' + _DISTANCE)
_CONTACT = re.compile(r'(?:联系|联络|沟通|发消息)(?:的)?(?:时间)?成本')
_TRANSFER = re.compile(r'[\s，,、]*(?:(?:所以|因此|因而|意味着|说明|就是|只是|便是|相当于|使得|降低了?|反映的?是?|也就)'
                       r'[\s，,、]*(?:其|它的|相应的?|实际的?|给[^，,。]{1,5})?)?')
_CONTACT_CHANNEL = re.compile(r'(?:联系|联络|沟通|咨询|递交|投递|提交|登记)')
_ONSITE = re.compile(r'(?:现场|当面|到场|线下)')
_ONLINE = re.compile(r'(?:线上|在线|网上)(?:上)?(?:发(?:送)?(?:同一句)?(?:话|消息|信息)|联系|沟通|咨询|投递|提交|递交)')
_LINK_VERB = re.compile(r'影响|导致|决定|取决于|因为|由于|增加|减少|降低|提高|越.+越|因此|必须|需要|requires?|affects?|because', re.I)
_NEGATED = re.compile(r'不(?:能|等于|是|代表|意味着|构成|足以|影响|决定|导致|一定)|并非|无法|无关|混淆|错当|误当|误把|区分|缺乏依据|没有(?:关系|证据)|未(?:证实|发现)|并不|\bnot\b|unrelated', re.I)
_SENTENCE = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]?')
_LIMIT = '路程反映到场成本。按联系成本决定先后，还需要知道联系是否必须到场。'


def _onsite_required(sentence, sources):
    # A trip to an interview is not evidence that the first enquiry requires travel.
    if re.search(r'(?:如果|假如|若|只有|仅当)[^，,。]{0,30}(?:现场|当面|到场|线下)[^，,。]{0,6}(?:联系|沟通|咨询|提交|递交|投递|登记)', sentence):
        return True
    # Differing channels make an unconditional inference unsafe, even when
    # another source specifies an in-person procedure.
    for source in sources:
        for clause in re.split(r'[。！？!?；;\n，,]', source):
            if (_ONSITE.search(clause) and _CONTACT_CHANNEL.search(clause)
                    and re.search(r'必须|只能|均需|须|要求', clause)
                    and not re.search(r'是否|能否|假如|如果|并非|不用|无需|不是|不必|不要求|不需要|不一定|还没|没有要求', clause)
                    and (clause.strip() in sentence or re.search(r'两家都|两边都|双方都|均需|全部|一律', clause))):
                return True
    return False


def review_contact_inference(text, sources=(), user_words=()):
    """Catch an explicit transfer to contact costs, even when introduced in synthesis.

    We do not infer a contact channel from an address. Conditional comparisons
    of in-person contact and comparisons of the journey itself remain intact.
    """
    def replace(match):
        sentence = match[0]
        contact, travel = _CONTACT.search(sentence), _TRAVEL.search(sentence)
        if not contact or not travel or sentence.endswith(('？', '?')):
            return sentence
        if travel.end() <= contact.start():
            between = sentence[travel.end():contact.start()]
            prefix = re.split(r'[，,、]', sentence[:travel.start()])[-1]
            if (not _TRANSFER.fullmatch(between) or _NEGATED.search(prefix)
                    or (not between.strip(' ，,、') and not re.search(r'因为|因|由于|理由是', prefix))):
                return sentence
        else:
            between = sentence[contact.end():travel.start()]
            if not re.fullmatch(r'(?:更|较)?低[，,]?\s*(?:因(?:为)?|是由于|源于)[^，,。]{0,8}', between):
                return sentence
        suffix = re.split(r'[，,、]', sentence[max(contact.end(), travel.end()):], 1)[0]
        if _NEGATED.search(suffix) or re.search(r'无关|不成立|无依据|有误|错误|需撤回|待核实', sentence):
            return sentence
        # Qualify an actual online comparison only when the user explicitly
        # gave that channel for the alternatives; a question is not a fact.
        for turn in reversed(user_words):
            if _ONSITE.search(turn) and _CONTACT_CHANNEL.search(turn):
                break
            if any(_ONLINE.search(part) and re.search(r'均|都|分别|两家|双方', part)
                   and not re.search(r'不|没|别|不能|或许|如果|是否|能否|[?？“”]', part)
                   for part in _SENTENCE.findall(turn)):
                if not _onsite_required(sentence, ()):
                    return '用户已说明可以在线联系。到场路程不能作为先给哪一方发消息的理由。'
                return sentence
        if _onsite_required(sentence, sources):
            return sentence
        return _LIMIT
    return _SENTENCE.sub(replace, text)


def guard_metric_wording(value, packet):
    """Check decision-facing prose, including late answers. Leave cited excerpts intact."""
    changed = False
    user_words = [row['content'] for row in packet.get('conversation', [])
                  if isinstance(row, dict) and row.get('role') == 'user' and isinstance(row.get('content'), str)]
    sources = list(user_words)
    sources.extend(row['content'] for row in packet.get('sources', [])
                   if isinstance(row, dict) and isinstance(row.get('content'), str))
    findings = [*packet.get('reviews', []), *packet.get('findings', []),
                *(packet.get('extra_round') or {}).get('reviews', [])]
    links = [finding['unproven_metric_link'] for finding in findings
             if isinstance(finding, dict) and finding.get('unproven_metric_link')]
    if link := metric_link(value.get('metric_link')):
        if not bridge_is_cited(link, value, packet.get('evidence', [])):
            links.append(link)

    def checked(text):
        revised = review_contact_inference(text, sources, user_words)
        for link in links:
            measured, concluded = link['measured'], link['concluded']
            def qualify(match):
                sentence = match[0]
                if (measured in sentence and concluded in sentence and _LINK_VERB.search(sentence) and not _NEGATED.search(sentence)
                        and not re.search(r'若|如果|是否|需核|还需|尚待|未知|[?？]', sentence)):
                    return f'现有材料不足以从「{measured}」直接推出「{concluded}」。'
                return sentence
            revised = _SENTENCE.sub(qualify, revised)
        return revised

    def check(record, fields):
        nonlocal changed
        for field in fields:
            text = record.get(field)
            if isinstance(text, str):
                revised = checked(text)
            elif isinstance(text, list) and all(isinstance(s, str) for s in text):
                revised = [checked(s) for s in text]
            else:
                continue
            if text != revised:
                record[field] = revised
                changed = True
    check(value, ('recommendation', 'stance_reason', 'user_reply', 'reply', 'conditions', 'next_steps'))
    draft = value.get('sendable_text')
    if isinstance(draft, str) and checked(draft) != draft:
        del value['sendable_text']
        changed = True
    for key, fields in (('responses', ('reason',)), ('findings', ('reason',)),
                        ('options', ('tradeoffs', 'conditions'))):
        rows = value.get(key)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    check(row, fields)
    return changed


def question_key(note):
    return note.removeprefix('待核实主张：').strip().rstrip('。？?').strip()


def unique_open_questions(notes):
    seen, result = set(), []
    for note in notes:
        key = question_key(note)
        if key not in seen:
            result.append(note)
            seen.add(key)
    return result
