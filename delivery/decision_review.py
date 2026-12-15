"""Keep the scope of a measurement separate from the decision it is used to support."""
import re


def additional_review_candidates(responses, findings, evidence):
    """Keep substantive new evidence; a shorter citation of a reviewed correction is not new."""
    candidates = [item for item in responses if item.get('important_new_evidence')]
    if (not candidates or any(item.get('decision') != 'accept' for item in responses)
            or any(f.get('verdict') not in ('refuted', 'supported') for f in findings)):
        return candidates
    accepted = {item['finding_id'] for item in responses}
    reviews = {f['id']: f for f in findings if f['id'] in accepted}
    entries = {item['id']: item for item in evidence}
    reviewed_ids = {ref for f in reviews.values() for ref in f['evidence_ids']}

    def repeats_statement(ref, target):
        if ref in target['evidence_ids']:
            return True
        entry = entries.get(ref, {})
        if entry.get('type') != 'user' or not entry.get('source_sha256'):
            return False
        utterance = entry.get('excerpt', '').strip().rstrip('。！？!?')
        parts = [part.strip() for part in re.split(r'[，,；;]', utterance)]
        if any(len(part) < 4 for part in parts):
            return False
        source = (entry['source'], entry['source_sha256'])
        related = [entries[r] for r in reviewed_ids if r in entries and entries[r].get('type') == 'user'
                   and (entries[r].get('source'), entries[r].get('source_sha256')) == source]
        # A reviewer citing another part of the same message is insufficient.
        # Require the complete user statement in an accepted citation and an
        # affirmative attribution of each clause by the reviewer of this claim.
        if not any(row['id'] in target['evidence_ids'] for row in related):
            return False
        if not any(utterance in [s.strip() for s in re.split(r'[。！？!?\n]', row['excerpt'])] for row in related):
            return False
        connector = r'[，,\s]*(?:并要求|并且|并|且|并明确|并表示|并希望|同时要求)?[，,\s]*'
        attributed = (r'(?:用户|你)(?:已|已经)?(?:明确|说明|确认|指出|表示|要求|说)[：:，,\s]*'
                      + connector.join(re.escape(p) for p in parts))
        return any(re.search(attributed, sentence)
                   and not re.search(r'是否|尚未|不一定|不能|并非|除非|假如|如果|未确认|没有|不成立|存疑', sentence)
                   for sentence in re.split(r'[。！？!?；;\n]', target['reason']))

    result = []
    for item in candidates:
        target = reviews.get(item['finding_id'])
        refs = item['new_evidence_ids']
        if (not target or target['verdict'] != 'refuted' or not refs
                or not all(repeats_statement(ref, target) for ref in refs)):
            result.append(item)
    return result


def deadline_source_texts(user_statements, materials=(), evidence=()):
    """Use this round's own input. Forwarded reports and confirmed model summaries are not primary sources."""
    from .report_followups import split_report_quote
    texts = [split_report_quote(statement)[2] for statement in user_statements if isinstance(statement, str)]
    full_sources = set()
    for rows, ref, field in ((materials, 'reference', 'content'), (evidence, 'source', 'excerpt')):
        for row in rows or ():
            if not isinstance(row, dict) or not isinstance(row.get(field), str):
                continue
            key = row.get(ref)
            if not re.fullmatch(r'[SW][1-9]\d*', str(key)) or key in full_sources:
                continue
            texts.append(row[field])
            if field == 'content' and row[field]:
                full_sources.add(key)
    return tuple(dict.fromkeys(text for text in texts if text))


_QUOTED_TIME = re.compile(r'“([^”\n]{1,60})”|「([^」\n]{1,60})」|‘([^’\n]{1,60})’|"([^"\n]{1,60})"')
_NUMBER = r'(?:\d{1,4}|[零〇一二三四五六七八九十两]{1,4})'
_DATE = re.compile(r'(?:' + _NUMBER + r'年)?(?:' + _NUMBER + r'月)?' + _NUMBER + r'(?:日|号)'
                   r'|(?:周|星期|礼拜)[一二三四五六日天]|' + _NUMBER + r'(?:点|时)|\d{1,2}[:：]\d{2}')
_DEADLINE_WORD = re.compile(r'截止|截至|最晚|期限|之内|到期')
_PROPOSAL = re.compile(r'假设|假如|如果|若(?:约定|改为|定在|以)|建议(?:将|把|定在|另约|约定|改为|以|选)|提议'
                       r'|新约定|(?:能否|能不能|可否|可以)(?:改|定|约)(?:到|在|成|为)?|不妨|我们可以(?:把|将|约)')
_SCOPE = re.compile(r'取消|报名|付款|交付|签约|发货')
_RECEIPT_LIMIT = re.compile(r'(?:凌晨|早上|上午|中午|下午|傍晚|晚上|晚)?(?:必须|务必|最迟要)(?:拿到|收到|取到|取件)')
_DATE_NUMBER = r'[\d零〇一二三四五六七八九十两]'
_NEEDS_DATE = '（本轮可核对材料尚不能确认这项截止时间）'


def _is_cutoff(text):
    for date in _DATE.finditer(text):
        suffix = text[date.end():]
        if re.match(r'(?:以|之)?前', suffix) or _RECEIPT_LIMIT.match(suffix):
            return True
    return bool(_DEADLINE_WORD.search(text))


def _deadline_scope(text):
    scope = set(_SCOPE.findall(text))
    if re.search(r'取件|拿到|取到|收到', text):
        scope.add('取件')
    return scope


def _in_deadline_sources(phrase, source_texts, scope):
    # Check the expression within a source clause. The 8th is not the 28th,
    # an event date alone is not a deadline, and a payment cutoff with a
    # known scope cannot establish a different cancellation cutoff.
    literal = re.compile((r'(?<!' + _DATE_NUMBER + r')' if re.match(_DATE_NUMBER, phrase) else '') + re.escape(phrase))
    for source in source_texts:
        if not isinstance(source, str):
            continue
        for clause in re.split(r'[。，；！？,;!?\n]', re.sub(r'[ \t]+', '', source)):
            if phrase not in clause or not _is_cutoff(clause):
                continue
            for occurrence in literal.finditer(clause):
                prefix = clause[:occurrence.start()].rstrip('“「‘"')
                if re.search(r'(?:不是|并非|不再是|已取消|误写为|原先误写(?:成|的)?)[：:]?$', prefix):
                    continue
                source_scope = _deadline_scope(clause)
                if not scope or not source_scope or scope & source_scope:
                    return True
    return False


def guard_quoted_deadlines(text, source_texts, *, sources_complete=True):
    """Review quoted Chinese deadlines in public advice, without inventing a replacement date."""
    if not isinstance(text, str):
        return text

    def qualify(match):
        phrase = next(field for field in match.groups() if field is not None)
        if not _DATE.search(phrase):
            return match[0]
        before = re.split(r'[。！？!?；;\n]', text[:match.start()])[-1]
        after = re.split(r'[。！？!?；;\n]', text[match.end():], 1)[0]
        local_before = re.split(r'[,，]', before)[-1]
        local_after = re.split(r'[,，]', after)[0]
        # One sentence can quote a pickup time and, separately, a deadline.
        if not (_is_cutoff(phrase) or _DEADLINE_WORD.search(local_before[-18:] + local_after[:12])):
            return match[0]
        if (_PROPOSAL.search(local_before[-35:]) or re.search(r'建议(?:你们?|我们)?(?:尽量|最晚)?(?:在|于)?$', local_before)
                or re.match(r'(?:只|仅)?是(?:一个)?(?:建议|假设|提议)', local_after)
                or after.startswith(_NEEDS_DATE)):
            return match[0]
        quote = re.sub(r'\s+', '', phrase)
        scope = _deadline_scope(local_before[-16:] + phrase + local_after[:16])
        if _in_deadline_sources(quote, source_texts, scope):
            return match[0]
        if sources_complete and re.match(r'(?:这类|这种|这样的)(?:相对)?(?:日期|期限|时间|说法|表述)', after):
            return ''
        return match[0] + _NEEDS_DATE
    return _QUOTED_TIME.sub(qualify, text)


_PERIOD = r'下(?:个)?(?:星期|月|季度)|(?:下|本)(?:周|月|季度)|明年|今年|明天|今天'
_FORECAST = re.compile(rf'({_PERIOD})(?:预计|预估|计划)|(?:预计|预估)({_PERIOD})')
_COUNT_WITH_UNIT = re.compile(r'(?<![\d.,])\d{1,8}(?:单|件|人|位|份|张|台|册|本|场|箱|次|套|个)(?![/／])')


def _forecasts(text):
    from .decision_questions import unquoted_request
    for line in re.split(r'[。；;！!\n]', unquoted_request(text)):
        if _PROPOSAL.search(line) or re.search(r'[?？]|举例|改为|作废|撤回|并非|不是', line):
            continue
        sentence = re.sub(r'[ \t]+', '', line)
        hits = list(_FORECAST.finditer(sentence))
        if len(hits) != 1:
            continue
        hit = hits[0]
        period = (hit[1] or hit[2]).replace('个', '').replace('星期', '周')
        counts = set(_COUNT_WITH_UNIT.findall(sentence[hit.end():hit.end()+100]))
        if len(counts) >= 2:
            yield period, counts


def _forecast_warning(draft, sources):
    """A matching set of several quantities warrants a check, never an automatic date edit."""
    for period, counts in _forecasts(draft):
        related = {when for text in sources for when, original in _forecasts(text) if len(original & counts) >= 2}
        if len(related) == 1 and period not in related:
            return f'相同的预计数量在资料里对应“{related.pop()}”，拟稿里写的是“{period}”。请先核对时间再转发。'
    return ''


def draft_deadlines_supported(text, source_texts):
    """A private qualification belongs in the advice, never in a message to the recipient."""
    return (_NEEDS_DATE not in text and text == guard_quoted_deadlines(text, source_texts)
            and not _forecast_warning(text, source_texts))


def guard_public_deadlines(value, source_texts):
    changed = False
    def check(record, fields):
        nonlocal changed
        for key in fields:
            original = record.get(key)
            if isinstance(original, str):
                revised = guard_quoted_deadlines(original, source_texts)
            elif isinstance(original, list) and all(isinstance(s, str) for s in original):
                revised = [guard_quoted_deadlines(s, source_texts) for s in original]
            else:
                continue
            if revised != original:
                record[key] = revised
                changed = True
    check(value, ('recommendation', 'reply', 'user_reply', 'stance_reason', 'next_steps', 'conditions', 'unknowns'))
    for key in ('premise_check', 'reassessment'):
        if isinstance(value.get(key), dict):
            check(value[key], ('premise', 'effect', 'reason'))
    for key, fields in (('options', ('tradeoffs', 'conditions')), ('responses', ('reason',)),
                        ('findings', ('reason',)), ('reassessment', ('reason',))):
        for item in value.get(key, []) if isinstance(value.get(key), list) else ():
            if isinstance(item, dict):
                check(item, fields)
    draft = value.get('sendable_text')
    if isinstance(draft, str) and not draft_deadlines_supported(draft, source_texts):
        del value['sendable_text']
        if 'recommendation' in value and (warning := _forecast_warning(draft, source_texts)):
            steps = value.setdefault('next_steps', [])
            if isinstance(steps, list) and len(steps) <= 12 and all(isinstance(s, str) for s in steps):
                steps[:] = [s for s in steps if s.strip().removeprefix('可原样发送：').strip() != draft.strip()]
                if len(steps) < 12 and warning not in steps:
                    steps.append(warning)
        changed = True
    return changed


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


# These phrases affect how we describe an unverified inference. They never
# establish a relationship or promote a finding to supported.
_LIMIT_WORDING = re.compile(
    r'(?:不能|不足以|无法|难以)(?:(?:由|从|仅凭)[^，,。；;\n]{1,28})?(?:直接|完全|全部|据此)?'
    r'(?:归因于|推出|推断|证明|代表|说明|认定|判断)|不等于|缺乏依据|尚未证实'
    r'|是否[^。；;\n]{1,24}(?:没有提供|没有给出|尚不确定)')
_MIXED_CLAIM = re.compile(r'却|但是|实际上|(?<!不)足以证明|证明了|可以(?:推出|判断|证明)|必然|一定会|可见(?!性)')


def explains_metric_limit(claim, reason):
    """Preserve a reviewer's own caveat instead of attributing our warning to them."""
    from .decision_questions import unquoted_request
    original, reply = (unquoted_request(text) for text in (claim, reason))
    return (bool(_LIMIT_WORDING.search(original) and _LIMIT_WORDING.search(reply))
            and not _MIXED_CLAIM.search(reply))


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


# In a causal explanation, flag a change in *what* was measured. Keep the
# model's actual argument available. Do not silently move a number between
# metrics, rewrite evidence, or treat a proposed experiment as an observation.
_CHANGE_METRICS = ('客流量', '客流', '访问量', '订单量', '销量', '注册量', '转化率', '销售额', '营收', '利润', '价格')
_METRIC_NAMES = '|'.join(_CHANGE_METRICS)
_OBSERVED_CHANGE = re.compile(
    rf'({_METRIC_NAMES})(?:就|又|却|同比|环比|相对|实际)?(?:上涨|增长|增加|下降|减少|涨|降|跌)了?\s*\d+(?:\.\d+)?\s*[%％]')
_ATTRIBUTION = re.compile(
    rf'(?:^|[，,。；;\n])\s*(?:所以|因此|这次|本次)?(?:(涨价|降价|提价)|({_METRIC_NAMES})(?:上涨|增长|增加|下降|减少))'
    r'(?=既可能是|可能是因为|主要是因为|是由于|是因为|可能源自|的原因是)')


def _metric_notice(text, user_words, sources):
    from .decision_questions import unquoted_request
    if not isinstance(text, str) or '请核对指标' in text:
        return ''
    own = '\n'.join(unquoted_request(turn) for turn in user_words)
    metrics = set(_OBSERVED_CHANGE.findall(own))
    if len(metrics) != 1 or re.search(r'比如|假设|如果|假如|听说|不是|并非|更正|纠正', own):
        return ''
    observed = metrics.pop()
    for match in _ATTRIBUTION.finditer(unquoted_request(text)):
        metric = '价格' if match[1] else match[2]
        names = ('价',) if metric == '价格' else ('客流',) if metric.startswith('客流') else (metric,)
        if not any(name in source for name in names for source in sources):
            return f'请核对指标。你给出的百分比描述的是{observed}，下文提到的{metric}变化缺少原始数据。'
    return ''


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
    if 'analyses' in packet and not any(packet.get(k) for k in ('answer_for_review', 'followup_report', 'quoted_answer')):
        notice = _metric_notice(value.get('recommendation'), user_words, sources)
        if notice:
            value['recommendation'] = notice + '\n\n' + value['recommendation']
            changed = True
    for key in ('premise_check', 'reassessment'):
        if isinstance(value.get(key), dict):
            check(value[key], ('premise', 'effect', 'reason'))
    draft = value.get('sendable_text')
    if isinstance(draft, str) and checked(draft) != draft:
        del value['sendable_text']
        changed = True
    for key, fields in (('responses', ('reason',)), ('findings', ('reason',)),
                        ('reassessment', ('reason',)), ('options', ('tradeoffs', 'conditions'))):
        rows = value.get(key)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    check(row, fields)
    return changed
