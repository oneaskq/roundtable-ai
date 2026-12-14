"""Build the synthesis request and validate the resulting advice against reviewed claims."""

import re
from dataclasses import dataclass

from . import decision_prompts as prompts
from .decision_arithmetic import arithmetic_warning
from .decision_checks import (
    add_synthesis_checks, current_rechecks, rechecked_claims, revised_claims, scope_reminder, update_sources,
)
from .decision_counts import confirmed_overlap
from .decision_evidence import _evidence, _items, _text
from .decision_integrity import claim_key
from .decision_questions import (
    answered_priority,
    question_key,
    requests_short_answer,
    requests_tradeoff_summary,
    separate_scope_notes,
    unique_open_questions,
)
from .provider import ProviderError
from .team_engine import _compact_discussion
from .user_basis import basis_quote, complete_user_quote, recorded_user_basis


@dataclass
class ReviewedClaims:
    claims: dict
    findings: list
    conflicts: list
    open_groups: list


@dataclass
class SynthesisRequest:
    packet: dict
    instruction: str
    preference_claims: dict
    archive_brief: bool


def _summarize_claim_reviews(claims, findings, open_claim_groups):
    findings_by_claim = {}
    for finding in findings:
        findings_by_claim.setdefault(finding['claim_id'], []).append(finding)

    groups = {}
    for claim in claims.values():
        key = (claim_key(claim['text']), claim['proposal'].strip(), claim['metric'].strip())
        # Without the proposal or metric, identical wording can refer to different things.
        if not all(key):
            key = (claim['id'],)
        groups.setdefault(key, []).append(claim)

    conflicts = []
    for group in groups.values():
        sides = {'supported': [], 'refuted': []}
        for claim in group:
            related = findings_by_claim.get(claim['id'], [])
            verdicts = {finding['verdict'] for finding in related}
            claim['verification_status'] = next(iter(verdicts)) if len(verdicts) == 1 else 'unverified'
            # Keep the actual addressee of each review in the members' histories.
            claim['verification_ids'] = [finding['id'] for finding in related]
            for finding in related:
                if finding['verdict'] in sides:
                    sides[finding['verdict']].extend(finding['evidence_ids'])
        if all(sides.values()):
            for claim in group:
                claim['verification_status'] = 'unverified'
            sides = {verdict: list(dict.fromkeys(ids)) for verdict, ids in sides.items()}
            first = group[0]
            conflicts.append({
                'claim_id': first['id'], 'claim_ids': [claim['id'] for claim in group],
                'text': first['text'], 'status': 'unverified', 'evidence_by_verdict': sides,
                'evidence_ids': list(dict.fromkeys(sides['supported'] + sides['refuted'])),
            })
            question = first['text'].rstrip()
            if not question.endswith(('。', '？', '?', '！', '!')):
                question += '。'
            open_claim_groups.append((conflicts[-1]['claim_ids'], f'待核实主张：{question}需核对两方依据的适用条件。'))
        else:
            for claim in group:
                related = findings_by_claim.get(claim['id'], [])
                if not related or claim['verification_status'] not in ('unverified', 'user_decision'):
                    continue
                questions = [f['open_question'] for f in related if f.get('open_question')]
                # Supported and refuted reviews omit this field by design.
                # Only an older *open* review needs a fallback. A peer's
                # verdict must not turn an intentional blank into a question.
                legacy = [f for f in related if f['verdict'] in ('unverified', 'user_decision')
                          and 'open_question' not in f]
                preference = any(f.get('categories') == ['preference'] and f['verdict'] == 'user_decision'
                                 for f in related)
                if not questions and (preference or legacy and _question_like(claim['text'])):
                    questions = [claim['text']]
                if not questions:
                    questions = [f['reason'] for f in legacy if f.get('verdict') == 'unverified'
                                 and _question_like(f.get('reason', ''))]
                for question in questions:
                    open_claim_groups.append(([claim['id']], '待核实主张：' + question))
    return conflicts


def _question_like(text):
    """Only fall back to a short, specific unresolved question or gap."""
    return (len(text) <= 160 and not re.search(r'[。？！?!；;].*\S', text.rstrip('。？！?!'))
            and bool(re.search(r'是否|能否|尚未|仍待|有待|还需|需(?:要)?(?:确认|核实|核对)|未知$|[?？]$', text.rstrip('。'))))


def _answered_preference_claims(findings, responses, evidence, updates):
    user_refs = {entry['id']: entry['source'] for entry in evidence
                 if entry['type'] == 'user' and entry.get('source') in updates}
    accepted = {}
    for reply in responses:
        refs = [user_refs[e] for e in reply['new_evidence_ids'] if e in user_refs]
        if refs and reply['decision'] == 'accept' and reply['changed']:
            accepted[reply['finding_id']] = max(refs, key=updates.index)
    # A contested or factual finding keeps the claim open even when another
    # reviewer treats the same claim as a preference the user can settle.
    eligible, blocked = {}, set()
    for finding in findings:
        if (finding['verdict'] == 'user_decision' and finding['categories'] == ['preference']
                and finding['id'] in accepted):
            later = updates[updates.index(accepted[finding['id']]) + 1:]
            eligible.setdefault(finding['claim_id'], set()).update(later)
        else:
            blocked.add(finding['claim_id'])
    return {key: sorted(later, key=updates.index) for key, later in eligible.items() if key not in blocked}


def _conflict_notice(conflicts, evidence):
    first = conflicts[0]
    entries = {item['id']: item for item in evidence}
    def preview(text):
        text = ' '.join(text.split())
        return text if len(text) <= 80 else text[:79] + '…'

    lines = [f'有 {len(conflicts)} 项主张的支持和反驳依据并存，暂无法核实。',
             f'待核实：{preview(first["text"])}']
    for side, label in (('supported', '支持依据'), ('refuted', '反驳依据')):
        item = entries[first['evidence_by_verdict'][side][0]]
        detail = (f'{item["expression"]} = {item["result"]}' if item['type'] == 'calculation'
                  else item['excerpt'])
        lines.append(f'{label}（{item["id"]}）：{preview(detail)}')
    lines.append('涉及该分歧的建议需先核对依据，全部引文见完整报告。')
    return '\n'.join(lines)


def assess_claims(state, claims):
    """Preserve provisional questions in the checkpoint even if synthesis fails."""
    all_findings = state['reviews'] + ((state.get('extra_round') or {}).get('reviews') or [])
    open_groups = []
    conflicts = _summarize_claim_reviews(claims, all_findings, open_groups)
    old_claim_notes = {'待核实主张：' + claim['text'] for claim in claims.values()}
    unresolved = [note for note in state['unresolved'] if note not in old_claim_notes]
    unresolved.extend(note for _, note in open_groups)
    state['unresolved'] = list(dict.fromkeys(unresolved))
    return ReviewedClaims(claims, all_findings, conflicts, open_groups)


def synthesis_request(state, reviewed, original, public, discussion, source_map, has_updates):
    last_user_text = next((turn['content'] for turn in reversed(public) if turn.get('role') == 'user'), '')
    short_delivery = requests_short_answer(last_user_text)
    review_checks = {}
    add_synthesis_checks(review_checks, state)
    tradeoff_only = requests_tradeoff_summary(last_user_text)
    from .answer_charts import allow_view_instruction
    allow_view = not state.get('answer_review') and allow_view_instruction(last_user_text)
    summary_prompt = prompts.synthesis_prompt(review_checks, tradeoff_only=tradeoff_only, allow_view=allow_view)
    if state.get('discussion_mode') == 'deep':
        summary_prompt += prompts.DEEP_SYNTHESIS
    revisions = (row for check in current_rechecks(state).values() for row in rechecked_claims(check))
    if any(item.get('calculation_warning') for item in (*state['final_opinions'], *revisions)):
        summary_prompt += ('\n成员意见和复评中的 calculation_warning 来自程序复算。先按 conversation 里的实际约束确定数量、'
                           '口径和适用方案，再重算总量与差额。不要沿用错误时长、总价、差额或从它们衍生的条件和待办。'
                           '算式算对也不代表前提成立。逐项排除重复计数和违反已明确要求的备选方案。')
    if has_updates:
        summary_prompt += ('\n将 brief 的每项假设、未知项和补问与用户后续发言对照。仍会影响判断且尚未回答的部分'
                           '逐项保留在 unknowns；日常插话或对其他事项的回答不能解决这些问题。')
    synthesis_brief = state['brief']
    if short_delivery and not tradeoff_only:
        summary_prompt += ('\n用户要简短交付。recommendation 直接给出结论和决定性理由；如要求转发，把限定句数的成稿'
                           '放进 sendable_text，省去转发说明及重复的下一步。逐项问：在用户最新明确的标准下，'
                           '这个未知量的哪种答案会改变选择？仅把能这样说明的缺口列入 unknowns。'
                           '保留真实分歧、限制和可能改变可行性的风险。模型曾猜测的比较维度本身不构成新的待办。')
        if state.get('brief_user_confirmed') is False:
            # The clarifiers' speculative list predates the user's chosen scope.
            # Their actual questions, the user's replies, all analyses and all
            # reviewed risks remain available when checking feasibility.
            synthesis_brief = {key: value for key, value in synthesis_brief.items() if key not in ('assumptions', 'unknowns')}
    preference_context = {}
    candidates = {}
    if updates := update_sources(original, public):
        all_responses = state['responses'] + ((state.get('extra_round') or {}).get('responses') or [])
        candidates = _answered_preference_claims(reviewed.findings, all_responses, state['evidence'], updates)
        if candidates:
            preference_context['preference_claims_to_recheck'] = sorted(candidates)
            preference_context['later_user_turns'] = {
                claim: {ref: source_map[ref]['content'] for ref in refs} for claim, refs in candidates.items() if refs}
            summary_prompt += ('\n逐项核对 preference_claims_to_recheck。作者接受的用户取舍仍然成立且已完整回答时，'
                               '将其主张编号列入 resolved_user_decisions。逐条审阅 later_user_turns，'
                               '在 unchanged_after 对象里以主张编号为键，只列出未改变该取舍的后续用户消息编号。'
                               '跟进措辞或另外追问不推翻已定取舍。后续撤回、更改、部分回答或仍有争议时保留未决。')
    packet = {
        **preference_context, 'conversation': public, 'brief': synthesis_brief,
        'analyses': state['analyses'], 'reviews': state['reviews'], 'responses': state['responses'],
        'final_opinions': state['final_opinions'],
        'conflicting_claim_groups': [basis['claim_ids'] for basis in reviewed.conflicts],
        'unlinked_review_counts': state.get('unlinked_review_counts', {}),
        'extra_round': state['extra_round'], 'evidence': state['evidence'],
        'discussion': _compact_discussion(discussion, drop_roles=('独立分析', '交叉核验', '回应质疑')),
        **review_checks,
    }
    # Historical claim IDs identify the original wording, not the corrected
    # figures in later replies. Give the writer a closed list of usable IDs.
    checks = packet.get('reassessments', {})
    if any('by_claim' in check for check in checks.values()):
        summary_prompt += '\nby_claim 列出同一成员针对不同主张的复评。逐条核对，不要算成多位成员的意见。'
    revised = revised_claims(checks)
    packet['supported_premise_ids'] = [
        key for key, claim in reviewed.claims.items()
        if claim.get('verification_status') == 'supported' and key not in revised
    ]
    if tradeoff_only:
        # Give the writer the original preferences after all interpretations
        # without duplicating user input or suppressing a minority view.
        packet['conversation'] = packet.pop('conversation')
    archive_brief = has_updates or (short_delivery and state.get('brief_user_confirmed') is False)
    return SynthesisRequest(packet, summary_prompt, candidates, archive_brief)


def _retire_preferences(state, value, candidates, open_claim_groups):
    reported = value.get('resolved_user_decisions')
    audits = value.get('unchanged_after')
    resolved = [claim for claim, later in candidates.items() if isinstance(reported, list) and claim in reported
                and (not later or isinstance(audits, dict) and audits.get(claim) == later)]
    state.pop('resolved_user_decisions', None)
    retired_questions = set()
    if resolved:
        state['resolved_user_decisions'] = resolved
        # Identical wording can describe separate proposals; keep the note if any group still needs it.
        kept = {note for ids, note in open_claim_groups if not set(ids).issubset(resolved)}
        retired = {note for _, note in open_claim_groups} - kept
        retired_questions = {question_key(note) for note in retired} - {question_key(note) for note in kept}
        state['unresolved'] = [note for note in state['unresolved'] if note not in retired]
    return retired_questions


def _summary_details(value, retired_questions, conflicts, evidence):
    summary = {'recommendation': _text(value.get('recommendation', ''), '最终建议', 3000, required=True)}
    if 'visual' in value:
        from .answer_charts import selection
        summary['visual'] = selection(value['visual'])
    if conflicts:
        warning = _conflict_notice(conflicts, evidence)
        summary['recommendation'] = warning + '\n\n' + summary['recommendation']
    for key in ('conditions', 'next_steps', 'unknowns'):
        entries = (_text(x, key, 1000, required=True) for x in _items(value.get(key, []), key, 12))
        if key == 'unknowns':
            entries = (entry for entry in entries if question_key(entry) not in retired_questions)
        summary[key] = list(dict.fromkeys(entries))
    # The original report, its downloads and selectable excerpts share these
    # next steps. Include a separately supplied, already checked message there.
    if draft := value.get('sendable_text'):
        summary_texts = [summary['recommendation'], *summary['next_steps']]
        if not any(draft in text for text in summary_texts):
            summary['next_steps'].append('可原样发送：' + draft)
    summary['options'] = []
    for item in _items(value.get('options', []), '方案比较', 8):
        if not isinstance(item, dict):
            raise ProviderError('方案比较格式无效，本轮未标记完成。')
        summary['options'].append({
            'name': _text(item.get('name', ''), '方案名称', 300, required=True),
            'tradeoffs': _text(item.get('tradeoffs', ''), '方案权衡', 1000, required=True),
            'conditions': _text(item.get('conditions', ''), '方案条件', 1000),
        })
    return summary


def _user_statement(text, state, source_map, user_statements):
    """Resolve the U source ourselves. Model-supplied E IDs cannot establish attribution."""
    unverified = {'text': text, 'status': 'unverified', 'evidence_ids': []}
    existing = recorded_user_basis(unverified, state['evidence'], user_statements)
    if existing['status'] == 'user_stated':
        return existing
    quote = basis_quote(text, user_statements) or complete_user_quote(text, user_statements)
    if not quote:
        return unverified
    sources = [ref for ref, src in source_map.items() if ref.startswith('U')
               and src['content'] in user_statements and basis_quote(quote, [src['content']]) == quote]
    if len(sources) != 1:
        return unverified
    citation = {'source': sources[0], 'quote': quote, 'scope': '用户在本轮提供的信息，外部真实性未经独立核实。'}
    refs = _evidence([citation], state, source_map)
    if not refs:
        return unverified
    return {'text': quote, 'status': 'user_stated', 'evidence_ids': refs}


def _match_basis(item, basis, reviewed, conflicting_ids, revised):
    """Bind each supported/refuted line to an actual review of the same claim."""
    if 'claim_id' in item:
        claim_id = item['claim_id']
        candidates = {claim_id} if isinstance(claim_id, str) and claim_id in reviewed.claims else set()
    else:
        candidates = {key for key, claim in reviewed.claims.items() if claim['text'] == basis['text']}
    if candidates and candidates <= conflicting_ids:
        return None  # Already included with the evidence for both verdicts.
    if basis['status'] not in ('supported', 'refuted'):
        return basis
    if basis['status'] == 'supported':
        # A historical peer citation cannot reconfirm an author's withdrawn
        # claim or transfer to the replacement text. Retain refutations.
        candidates -= revised
    matching_ids = {ref for finding in reviewed.findings
                    if finding['verdict'] == basis['status'] and finding['claim_id'] in candidates
                    and reviewed.claims[finding['claim_id']]['verification_status'] == basis['status']
                    for ref in finding['evidence_ids']}
    refs = [ref for ref in basis['evidence_ids'] if ref in matching_ids]
    if not refs:
        if conflicting_ids & candidates:
            return None
        basis['status'] = 'unverified'
    elif 'claim_id' in item:
        basis['claim_id'] = item['claim_id']
        basis['text'] = reviewed.claims[item['claim_id']]['text']
    basis['evidence_ids'] = refs
    return basis


def _summary_basis(items, state, reviewed, source_map, user_statements):
    overlap = confirmed_overlap(user_statements)
    conflicting_ids = {key for basis in reviewed.conflicts for key in basis['claim_ids']}
    revised = set(revised_claims(current_rechecks(state)))
    result = list(reviewed.conflicts)
    for item in _items(items, '依据摘要', 12):
        if isinstance(item, str):
            # Legacy-style plain text cannot establish review by itself.
            basis = {'text': _text(item, '依据摘要', 1000, required=True), 'status': 'unverified', 'evidence_ids': []}
            if any(reviewed.claims[key]['text'] == basis['text'] for key in conflicting_ids):
                continue
        elif isinstance(item, dict):
            text = _text(item.get('text', ''), '依据摘要', 1000, required=True)
            status = item.get('status', 'unverified')
            ids = _items(item.get('evidence_ids', []), '依据编号', 8)
            if (status not in ('supported', 'refuted', 'unverified', 'inference', 'user_stated')
                    or any(not isinstance(ref, str) for ref in ids)):
                raise ProviderError('依据摘要格式无效，本轮未标记完成。')
            if status == 'user_stated':
                basis = _user_statement(text, state, source_map, user_statements)
            else:
                known_ids = {entry['id'] for entry in state['evidence']}
                basis = {'text': text, 'status': status,
                         'evidence_ids': list(dict.fromkeys(ref for ref in ids if ref in known_ids))}
            basis = _match_basis(item, basis, reviewed, conflicting_ids, revised)
            if basis is None:
                continue
        else:
            raise ProviderError('依据摘要格式无效，本轮未标记完成。')
        basis = recorded_user_basis(basis, state['evidence'], user_statements)
        if basis['status'] in ('inference', 'unverified') and (warning := arithmetic_warning(basis['text'])):
            basis = {'text': warning + '该算式的适用条件仍需核对。', 'status': 'unverified', 'evidence_ids': []}
        elif overlap:
            basis = overlap.checked_basis(basis)
        if basis['status'] != 'user_stated' or basis not in result:
            result.append(basis)
    return result


def _brief_notes(state):
    # Keep the original brief available for comparison. After an interjection,
    # the synthesis identifies which parts remain open under the latest terms.
    brief_notes = []
    for key in ('unknowns', 'assumptions'):
        # A model's guess isn't an outstanding user decision. Keep its draft
        # in the log; surface actual questions and the reviewed unknowns.
        if state['brief'].get(key) and state.get('brief_user_confirmed', True):
            brief_notes.append(('用户尚未确定：' if key == 'unknowns' else '待核实假设：') + state['brief'][key])
    if not state['brief'].get('answers'):
        brief_notes.extend('用户未回答：' + question for question in state['brief'].get('questions', []))
    return brief_notes


def record_summary(state, reviewed, request, value, *, source_map, user_statements, pending_count, user_updated):
    retired = _retire_preferences(state, value, request.preference_claims, reviewed.open_groups)
    if pending_count:
        state['unresolved'].append(f'讨论结束时，还有 {pending_count} 条用户插话未收到直接答复。')
    summary = _summary_details(value, retired, reviewed.conflicts, state['evidence'])
    if summary['options']:
        from .draft_wording import qualify_progress_options
        summary['options'] = qualify_progress_options(summary['options'], user_statements)
    summary['basis'] = _summary_basis(value.get('basis', []), state, reviewed, source_map, user_statements)
    if (not user_updated and state.get('brief_user_confirmed') is False and user_statements
            and (priority := answered_priority(state['brief'], user_statements[-1]))
            and any(ref.startswith('U') and row.get('content') == priority for ref, row in source_map.items())):
        summary['priority_quote'] = priority
    state['summary'] = summary
    brief_notes = _brief_notes(state)
    if request.archive_brief:
        state['initial_brief_notes'] = brief_notes
    else:
        state['unresolved'].extend(brief_notes)
    if (state['unresolved'] or summary['unknowns']) and request.packet.get('repeated_review_targets'):
        if quote := scope_reminder(value.get('scope_match'), user_statements):
            summary['scope_quote'] = quote
            separate_scope_notes(summary)
    state['unresolved'].extend(summary['unknowns'])
    if user_updated:
        state['user_updates_during_discussion'] = True
        # A synthesis checkpoint from an older release can contain this process note.
        state['unresolved'] = [note for note in state['unresolved']
                               if note != '独立分析基于插话前的条件；如果补充改变了目标或硬约束，需要重新开展独立分析。']
    state['unresolved'] = unique_open_questions(state['unresolved'])
    # Evidence links use the heading that was actually saved with this report.
    state['review_section_title'] = '成员核验记录'
