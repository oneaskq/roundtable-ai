"""Validate participant records, bind citations to source text and execute bounded arithmetic."""

import hashlib
import re

from django.utils import timezone

from .decision_arithmetic import arithmetic_warning, calculate, checked_expressions
from .decision_checks import answer_required, current_rechecks, rechecked_claims
from .decision_integrity import survey_limit
from .decision_review import bridge_is_cited, explains_metric_limit, metric_link, review_contact_inference
from .provider import ProviderError
from .source_quotes import usable_quote
from .team_engine import _public_context
from .user_basis import basis_quote

CATEGORIES = {'fact', 'reasoning', 'preference', 'information'}
VERDICTS = {'supported', 'refuted', 'unverified', 'user_decision'}


def _text(value, name, limit=1200, *, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ProviderError(f'讨论成员的{name}格式无效，本轮未标记完成。')
    return value.strip()


def _items(value, name, limit=12):
    if not isinstance(value, list) or len(value) > limit:
        raise ProviderError(f'讨论成员的{name}格式无效，本轮未标记完成。')
    return value


def _decision_conversation(context, *, direct_report=None):
    from .report_followups import split_report_quote
    # Old assistant reports are only used via the explicit read-only reference.
    # Filter before sizing the packet: long unrelated reports shouldn't crowd out this question.
    if not isinstance(context, list):
        raise ProviderError('团队对话内容格式无效。')
    pending = []
    for item in context:
        if not isinstance(item, dict) or not isinstance(item.get('content'), str):
            raise ProviderError('团队对话内容格式无效。')
        if item.get('role') != 'assistant':
            pending.append({**item, 'content': split_report_quote(item['content'])[2]})
        elif direct_report is not None and not (
                item['content'].startswith('## 当前建议与条件\n') or item['content'] == direct_report.get('report')):
            # A single member still needs preceding ordinary answers. Reports
            # belong only in the selected, bounded, read-only followup field.
            pending.append(item)
    return _public_context(pending)


def _calculate(expression):
    return calculate(_text(expression, '计算式', 120, required=True))


def _user_source(reference, name, text):
    return {'reference': reference, 'kind': 'user', 'name': name, 'content': text,
            'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(), 'url': ''}


def _sources(context, state):
    messages = (item['content'] for item in _decision_conversation(context) if item['role'] == 'user')
    sources = {}
    for index, text in enumerate(messages, 1):
        key = f'U{index}'
        sources[key] = _user_source(key, '用户原话', text)
    for item in state.get('sources', []):
        sources[item['reference']] = item
    if state.get('brief_user_confirmed', True):
        brief = state['brief']
        fields = ('goal', 'metrics', 'constraints', 'preferences', 'answers')
        confirmed = '\n'.join(brief[key] for key in fields if brief.get(key))
        sources['B1'] = _user_source('B1', '用户确认的问题说明', confirmed)
    return sources


def _model_sources(source_map):
    return [{key: source[key] for key in ('reference', 'name', 'content', 'retrieved_at', 'extraction_note', 'presentation') if key in source}
            for source in source_map.values()]


def _recorded_citation(item, allowed, source_map):
    # A reference may only reuse evidence attached to this claim or finding.
    # Do not let a model replace its original excerpt, source or scope.
    if isinstance(item, str):
        match = re.fullmatch(r'(E[1-9][0-9]*)(?:\s*[:：]\s*(.+))?', item.strip(), re.DOTALL)
        if not match:
            return None
        ref, quote = match.groups()
        fields = {'quote': quote} if quote is not None else {}
    else:
        ref = item.get('evidence_id', item.get('id', item.get('source')))
        fields = item
    entry = allowed.get(ref) if isinstance(ref, str) else None
    if (not entry or set(fields) - {'source', 'evidence_id', 'id', 'quote', 'excerpt', 'scope'}
            or any(fields[k] != ref for k in ('evidence_id', 'id') if k in fields)):
        return None
    if fields.get('scope', entry['scope']) != entry['scope']:
        return None
    if entry['type'] == 'calculation':
        # Some providers echo the expression in quote. Never parse a model's
        # explanation as a new calculation, or accept a different scope/result.
        if (entry.get('status') != 'executed' or 'excerpt' in fields
                or 'quote' in fields and fields['quote'] != entry.get('expression')):
            return None
        try:
            if _calculate(entry.get('expression')) != entry.get('result'):
                return None
        except ProviderError:
            return None
        return ref if fields.get('source', ref) == ref else None
    source = source_map.get(entry.get('source'))
    if (not source or source['sha256'] != entry.get('source_sha256') or not entry.get('excerpt')
            or not usable_quote(source['content'], entry['excerpt'])
            or fields.get('source', ref) not in (ref, entry['source'])
            or any(fields[k] != entry['excerpt'] for k in ('quote', 'excerpt') if k in fields)):
        return None
    return ref


def _evidence(candidates, state, source_map, *, related_ids=()):
    ids = []
    allowed = {e['id']: e for e in state['evidence'] if e['id'] in related_ids}
    for item in _items(candidates, '引用依据', 8):
        if isinstance(item, str) or (isinstance(item, dict) and (
                'evidence_id' in item or 'id' in item or str(item.get('source', '')).startswith('E'))):
            existing_id = _recorded_citation(item, allowed, source_map)
            if existing_id:
                ids.append(existing_id)
            continue
        if not isinstance(item, dict):
            continue
        ref, quote = item.get('source'), item.get('quote')
        scope = item.get('scope', '')
        if (not isinstance(ref, str) or not isinstance(quote, str) or not quote.strip()
                or len(quote) > 1000 or not isinstance(scope, str) or not scope.strip() or len(scope) > 500
                or ref not in source_map or not usable_quote(source_map[ref]['content'], quote)):
            continue
        source = source_map[ref]
        key = hashlib.sha256((source['sha256'] + '\0' + quote).encode('utf-8')).hexdigest()
        existing = next((e for e in state['evidence'] if e.get('key') == key
                         and e.get('source') == ref and e.get('scope') == scope.strip()), None)
        if existing is None:
            existing = {'id': f'E{len(state["evidence"]) + 1}', 'key': key, 'type': source['kind'],
                        'source': ref, 'name': source['name'], 'url': source.get('url', ''),
                        'source_sha256': source['sha256'], 'excerpt': quote, 'scope': scope.strip(),
                        'recorded_at': timezone.now().isoformat()}
            state['evidence'].append(existing)
            for field in ('retrieved_at', 'attribution'):
                if source.get(field):
                    existing[field] = source[field]
        ids.append(existing['id'])
    return list(dict.fromkeys(ids))


def _calculation(value, state):
    if not isinstance(value, dict):
        return None
    expression = value.get('expression', '')
    scope = value.get('scope', '')
    if not isinstance(expression, str) or not isinstance(scope, str) or not scope.strip() or len(scope) > 500:
        return None
    try:
        result = _calculate(expression)
        status, detail = 'executed', result
    except ProviderError as error:
        status, detail = 'not_run', str(error)
    key = hashlib.sha256(('calculation\0' + expression).encode('utf-8')).hexdigest()
    existing = next((e for e in state['evidence'] if e.get('key') == key and e.get('scope') == scope.strip()), None)
    if existing is None:
        existing = {'id': f'E{len(state["evidence"]) + 1}', 'key': key, 'type': 'calculation',
                    'expression': expression, 'result': detail, 'status': status, 'scope': scope.strip(),
                    'recorded_at': timezone.now().isoformat()}
        state['evidence'].append(existing)
    return existing


def _analysis_result(part, value, state, source_map):
    stance = value.get('stance', 'conditional')
    if stance not in ('support', 'oppose', 'conditional'):
        raise ProviderError('成员意见状态无效，本轮未标记完成。')
    analysis = {'participant': part['id'], 'recommendation': _text(value.get('recommendation', ''), '建议', required=True),
                'stance': stance, 'stance_reason': _text(value.get('stance_reason', ''), '意见理由', required=True),
                'claims': [], 'unknowns': [_text(x, '未知项', 600, required=True)
                    for x in _items(value.get('unknowns', []), '未知项', 10)]}
    for index, item in enumerate(_items(value.get('claims', []), '主张', 8), 1):
        if not isinstance(item, dict):
            raise ProviderError('主张格式无效，本轮未标记完成。')
        claim = {'id': f'{part["id"].upper()}C{index}', 'author': part['id'],
                 'text': _text(item.get('text', ''), '主张', required=True),
                 'proposal': _text(item.get('proposal', ''), '所属方案', 500),
                 # A qualitative claim may have no metric. Explicit JSON null
                 # has the same meaning as omission, never stringify it.
                 'metric': '' if item.get('metric') is None else _text(item['metric'], '相关指标', 500),
                 'evidence_ids': _evidence(item.get('evidence', []), state, source_map)}
        if link := metric_link(item.get('metric_link')):
            claim['metric_link'] = link
        analysis['claims'].append(claim)
    if not analysis['claims']:
        raise ProviderError('成员未列出可核验的主张，本轮未标记完成。')
    return analysis


def _review_evidence(item, field, related_ids, state, source_map):
    """Apply identical citation and calculation rules to challenges and replies."""
    refs = _evidence(item.get(field, []), state, source_map, related_ids=related_ids)
    value = item.get('calculation')
    if value is None:
        return refs, False
    expressions = checked_expressions(value.get('expression')) if isinstance(value, dict) else []
    if not expressions:
        # Preserve a failed attempt for the report. Never attach a successful
        # prefix of a broken series, even if the reviewer also cited a source.
        _calculation(value, state)
        return refs, True
    records = [_calculation({**value, 'expression': expression}, state) for expression in expressions]
    if not all(entry and entry['status'] == 'executed' for entry in records):
        return refs, True
    return list(dict.fromkeys(refs + [entry['id'] for entry in records])), False


def _finding(item, reviewer, claim, state, source_map, sequence):
    categories = _items(item.get('categories', []), '分歧类型', 4)
    if not categories or any(c not in CATEGORIES for c in categories):
        raise ProviderError('交叉核验的分歧类型无效，本轮未标记完成。')
    verdict = item.get('verdict', 'unverified')
    if verdict not in VERDICTS:
        raise ProviderError('交叉核验状态无效，本轮未标记完成。')
    reason = _text(item.get('reason', ''), '质疑理由', 1200, required=True)
    impact = _text(item.get('impact', ''), '受影响指标', 600, required=True)
    refs, failed_calculation = _review_evidence(item, 'evidence', claim['evidence_ids'], state, source_map)
    # A model's agreement, invented quote or unexecuted calculation is not evidence.
    requested_support = verdict == 'supported'
    target = ''
    if verdict == 'refuted' and 'refuted_quote' in item:
        # The reviewer has identified a particular statement to refute.
        # Never transfer the verdict to a different claim or a paraphrase.
        quote = item['refuted_quote']
        quote = quote.strip() if isinstance(quote, str) else ''
        original = claim.get('text', '')
        if quote and usable_quote(original, quote) and (quote == original or sum(c.isalnum() for c in quote) >= 4):
            target = quote
        else:
            verdict = 'unverified'
    scope_changed = item.get('tested_under', 'original') != 'original'
    if verdict in ('supported', 'refuted') and scope_changed:
        verdict = 'unverified'
        reason = '这次核验没有确认采用原主张的条件，暂时不能据此支持或反驳原判断。'
    if failed_calculation and verdict in ('supported', 'refuted'):
        verdict = 'unverified'
        reason = '提交的算式未能完整核实，所引材料只能用来核对原始条件。' if refs else '提交的算式未能完整核实。'
    if verdict in ('supported', 'refuted') and not refs:
        verdict = 'unverified'
    link = claim.get('metric_link') or metric_link(item.get('metric_link'))
    cited = (entry for entry in state['evidence'] if entry['id'] in refs)
    missing_bridge = link and not bridge_is_cited(link, item, cited, source_map)
    explains_limit = False
    if requested_support:
        if limit := survey_limit(claim.get('text', ''), (s['content'] for s in source_map.values())):
            reason, verdict = limit, 'unverified'
        elif missing_bridge:
            verdict = 'unverified'
            if not (scope_changed or failed_calculation):
                explains_limit = explains_metric_limit(claim.get('text'), reason)
                if not explains_limit:
                    reason = f'材料涉及「{link["measured"]}」。要据此判断「{link["concluded"]}」，还需核对两者的关系。'
        else:
            original = claim.get('text', '')
            user_words = [s['content'] for ref, s in source_map.items() if ref.startswith('U')]
            checked = review_contact_inference(original, [s['content'] for s in source_map.values()], user_words)
            if checked != original:
                reason = checked
                verdict = 'unverified'
    result = {'id': f'R{sequence}', 'claim_id': claim['id'], 'reviewer': reviewer,
            'author': claim['author'], 'categories': list(dict.fromkeys(categories)),
            'verdict': verdict, 'reason': reason, 'impact': impact,
            'important': item.get('important') is True, 'evidence_ids': refs}
    if target and verdict == 'refuted':
        result['refuted_quote'] = target
    if reason != item['reason'].strip():
        result['submitted_reason'] = item['reason'].strip()
    if missing_bridge:
        result['unproven_metric_link'] = link
        if explains_limit:
            result['metric_limit_explained'] = True
    question = item.get('open_question')
    if verdict in ('unverified', 'user_decision') and isinstance(question, str) and 0 < len(question.strip()) <= 600:
        result['open_question'] = question.strip()
    elif verdict == 'unverified':
        # A blank question is intentional. Keep the fallback for older
        # submissions that did not supply a question field at all.
        if explains_limit or isinstance(question, str) and not question.strip():
            result['open_question'] = ''
        elif missing_bridge:
            result['open_question'] = f'从「{link["measured"]}」推断「{link["concluded"]}」还缺什么依据？'
    return result


def _linked_findings(value, reviewer, eligible, state, source_map, offset, stage):
    findings = []
    unlinked = 0
    for item in _items(value.get('findings', []), '质疑', 12):
        if not isinstance(item, dict):
            raise ProviderError('交叉核验格式无效，本轮未标记完成。')
        claim_id = item.get('claim_id')
        claim = eligible.get(claim_id.strip().upper()) if isinstance(claim_id, str) else None
        if not claim:
            # Never guess an addressee from similar wording, even if the rest looks credible.
            unlinked += 1
            continue
        finding = _finding(item, reviewer['id'], claim, state, source_map, offset + len(findings) + 1)
        if not any(all(old[key] == val for key, val in finding.items() if key != 'id') for old in findings):
            findings.append(finding)
    if unlinked:
        state.setdefault('unlinked_review_counts', {})[stage] = unlinked
        state['unresolved'].append(f'{reviewer["label"]} 的 {unlinked} 条核验未能对应本次可回应的成员主张，未纳入结论。')
    return findings


def _confirmed_correction(value, finding, state, source_map):
    """A sole reply can accept a correction already quoted by the reviewer.

    Require three matching records: this author's revision, the peer's
    refutation and the actual quote. Never promote a new scope or infer an
    addressee across multiple findings.
    """
    revision = current_rechecks(state).get(finding['author'])
    if (not revision or revision['source'] != state.get('last_update') or finding.get('verdict') != 'refuted'
            or not any(item['decision'] == 'revise' and item['claim_id'] == finding['claim_id']
                       and item['kind'] in ('fact', 'priority') for item in rechecked_claims(revision))):
        return []
    allowed = {e['id']: e for e in state['evidence'] if e['id'] in finding['evidence_ids'] and e['type'] == 'user'}
    if 'evidence' not in value:
        # The author's accepted finding must have exactly one source: a
        # complete statement in the same user update the author cited.
        if len(finding['evidence_ids']) != 1 or len(allowed) != 1:
            return []
        key, evidence = next(iter(allowed.items()))
        if (evidence['source'] == revision['source'] and _recorded_citation(key, allowed, source_map)
                and basis_quote(evidence['excerpt'], [source_map[evidence['source']]['content']]) == evidence['excerpt']):
            return [key]
        return []
    citations = value['evidence']
    if not isinstance(citations, list) or not 0 < len(citations) <= 8:
        return []
    matched = []
    for citation in citations:
        if not isinstance(citation, dict) or set(citation) != {'source', 'quote', 'scope'}:
            return []
        quote = citation['quote']
        if not isinstance(quote, str) or not quote.strip() or len(quote) > 1000:
            return []
        ids = [key for key, e in allowed.items() if e['source'] == citation['source']
               and _recorded_citation(key, allowed, source_map)
               and (quote == e['excerpt'] or basis_quote(quote, [e['excerpt']]) == quote)]
        if len(ids) != 1:
            return []
        if citation['source'] == revision['source']:
            matched.append(ids[0])
    return matched if len(matched) == 1 else []


def _responses(value, author, findings, state, source_map, *, claims=None):
    expected = {f['id']: f for f in findings if f['author'] == author}
    required = {key for key, finding in expected.items() if answer_required(finding)}
    result, seen = [], set()
    replies = _items(value.get('responses', []), '回应', 30)
    for item in replies:
        if not isinstance(item, dict) or item.get('finding_id') not in expected or item['finding_id'] in seen:
            raise ProviderError('回应没有对应有效质疑，本轮未标记完成。')
        decision = item.get('decision')
        if decision not in ('accept', 'reject', 'undetermined'):
            raise ProviderError('回应状态无效，本轮未标记完成。')
        reason = _text(item.get('reason', ''), '回应理由', 1200, required=True)
        changed = item.get('changed', False)
        if type(changed) is not bool:
            raise ProviderError('观点变化记录无效，本轮未标记完成。')
        previous_keys = {e['key'] for e in state['evidence']}
        finding = expected[item['finding_id']]
        claim = (claims or {}).get(finding['claim_id'], {})
        related_ids = set(finding['evidence_ids']) | set(claim.get('evidence_ids', []))
        refs, _ = _review_evidence(item, 'new_evidence', related_ids, state, source_map)
        change_basis = item.get('change_basis', 'none')
        reused_correction = False
        if (changed and change_basis == 'new_evidence' and decision == 'accept'
                and len(replies) == 1 and not refs
                and (len(expected) == 1 or 'evidence' not in value and required == {finding['id']})
                and item.get('new_evidence', []) == [] and item.get('calculation') is None):
            refs = _confirmed_correction(value, finding, state, source_map)
            reused_correction = bool(refs)
        new_evidence = any(e['id'] in refs and e['key'] not in previous_keys for e in state['evidence'])
        if change_basis not in ('none', 'new_evidence', 'corrected_reasoning'):
            raise ProviderError('观点修改依据无效，本轮未标记完成。')
        if changed and (change_basis == 'none' or (change_basis == 'new_evidence' and not refs)):
            raise ProviderError('观点修改缺少可追溯的新依据或被纠正的推理，本轮未标记完成。')
        impact = _text(item.get('new_evidence_impact', ''), '新增依据影响', 600)
        result.append({'finding_id': item['finding_id'], 'author': author, 'decision': decision,
                       'reason': reason, 'changed': changed, 'change_basis': change_basis, 'new_evidence_ids': refs,
                       'important_new_evidence': bool(item.get('important_new_evidence') is True and new_evidence and impact),
                       'new_evidence_impact': impact})
        if reused_correction:
            result[-1]['reused_correction'] = True
        seen.add(item['finding_id'])
    # A routine positive check is already recorded as the reviewer's finding.
    # Its author need not echo it. Never infer agreement from an omitted reply.
    if required - seen:
        raise ProviderError('仍有质疑没有得到逐项回应，本轮未标记完成。')
    return result


def _final_opinion(value, participant):
    stance = value.get('stance')
    if stance not in ('support', 'oppose', 'conditional'):
        raise ProviderError('成员最终意见状态无效，本轮未标记完成。')
    reason = _text(value.get('stance_reason', ''), '最终意见理由', 1000, required=True)
    warning = arithmetic_warning(reason)
    return {'participant': participant, 'stance': stance,
            'subject': _text(value.get('stance_subject', ''), '意见对象', 500),
            'reason': reason, **({'calculation_warning': warning} if warning else {})}
