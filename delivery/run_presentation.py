"""Project saved steps and user turns into the public timeline and report."""
from .acceptance_cases import case_revision
from .decision_questions import requests_short_answer, unique_open_questions
from .decision_recovery import format_failure, retry_details
from .models import RequestBudget
from .provider import ProviderError
from .team_engine import parse_review


def quoted_member_turn(item):
    """Resolve the original, published words separately from the user's question."""
    if not item.reply_to_step_id:
        return None
    step = item.reply_to_step
    if step.run.workflow == 'decision_v1' and not step.role.startswith('mention_'):
        state = step.run.decision_state
        ids = state.get('user_replies', {}).get(step.role, {}).get('interjection_ids', [])
        notes = {str(key): content for key, content in step.run.interjections.filter(id__in=ids)
                 .values_list('id', 'content')} if ids else {}
        value = _decision_step_output(step)
        turn = _discussion_turn(step, value, state, notes)
        text = (turn or {}).get('text') or discussion_output(step, value)
    else:
        text = discussion_output(step)
    return {'step_id': str(step.id), 'member': step.provider, 'content': text[:1600]}


def _decision_step_output(step):
    from .decision_team_engine import _parse
    try:
        return _parse(step.output, step.label)
    except ProviderError:
        return None


def _valid_reasons(rows):
    return isinstance(rows, list) and all(
        isinstance(row, dict) and isinstance(row.get('reason'), str) and row['reason'].strip()
        for row in rows
    )


_STANCES = {'support': '支持', 'oppose': '反对', 'conditional': '有条件支持'}


def _format_responses(step, value):
    responses = value.get('responses')
    if not _valid_reasons(responses):
        raise ValueError
    stance = value.get('stance')
    lines = []
    if responses:
        decisions = {'accept': '接受', 'reject': '不接受', 'undetermined': '待确定'}
        lines.append('逐项回应：')
        for item in responses:
            label = decisions.get(item.get('decision'), '未说明')
            change = '（已调整观点）' if item.get('changed') is True else ''
            lines.append(f'- {label}：{item["reason"]}{change}')
    else:
        # A rewritten rationale alone does not establish a changed stance.
        if not any(value.get(key) for key in ('stance', 'stance_subject', 'stance_reason')):
            return ''
        if stance not in _STANCES:
            raise ValueError
        participant = step.role.removeprefix('response_') if step.role.startswith('response_') else None
        initial = next((item for item in step.run.decision_state.get('analyses', [])
                        if isinstance(item, dict) and item.get('participant') == participant), None)
        if not initial or initial.get('stance') not in _STANCES or initial['stance'] == stance:
            return ''
    if stance:
        subject = ' · ' + str(value['stance_subject']) if value.get('stance_subject') else ''
        lines.append('最终意见：' + _STANCES.get(stance, str(stance)) + subject)
        if value.get('stance_reason'):
            lines.append(str(value['stance_reason']))
    return '\n'.join(lines)


def discussion_output(step, output=None):
    if getattr(getattr(step, 'run', None), 'workflow', '') == 'decision_v1':
        from .quick_answers import final_quick_text
        if step.role.startswith('mention_'):
            return step.output
        try:
            value = _decision_step_output(step) if output is None else output
            if step.role.startswith('quick_'):
                reply = str(value.get('reply', ''))
                if step.run.decision_state.get('_direct_checked'):
                    return reply
                return final_quick_text(reply)
            if step.role.startswith('reassess_'):
                return ''  # Validated reasons are attached to the exact user note below.
            if step.role in ('clarifier', 'clarifier_peer'):
                state = step.run.decision_state
                if step.role == 'clarifier' and state.get('response_kind') in ('quick', 'quick_group'):
                    return final_quick_text(str(value.get('quick_reply', '')))
                groups = state.get('clarification_questions')
                questions = (groups.get(step.role, []) if groups is not None else
                             state.get('brief_draft', {}).get('questions', []))
                return '\n\n'.join(questions)
            if step.role.startswith('analysis_'):
                claims = value.get('claims', [])
                return str(value.get('recommendation', '')) + ('\n关键主张：\n' + '\n'.join(
                    '- ' + str(item.get('text', '')) for item in claims if isinstance(item, dict)) if claims else '')
            if step.role.startswith('review_') or step.role == 'extra_review':
                findings = value.get('findings')
                if not _valid_reasons(findings):
                    raise ValueError
                if not findings:
                    return ''
                return '模型的核验意见（核验状态请以阶段记录为准）：\n' + '\n'.join(
                    '- ' + item['reason'] for item in findings)
            if step.role.startswith('response_') or step.role == 'extra_response':
                return _format_responses(step, value)
            if step.role == 'synthesizer':
                return '整理建议：' + str(value.get('recommendation', ''))
        except (ValueError, TypeError, AttributeError):
            return '成员回复格式未识别，请查看阶段记录。'
    if step.role not in ('verifier', 'recheck', 'peer_verifier', 'peer_recheck'):
        return step.output
    try:
        review = parse_review(step.output)
        issues = review['issues']
        return ('【模型核验结果】\n通过标志：' + ('是' if review['approved'] else '否') +
                '\n问题：' + ('\n' + '\n'.join('- ' + issue for issue in issues) if issues else '无'))
    except (ValueError, TypeError, RecursionError):
        return '【模型核验原始回复，格式未识别】\n' + step.output


def _member_turn_candidates(step, state, rows, review):
    """Prefer findings actually accepted for this role; never infer an author from prose."""
    participants = {p['id']: p for p in state.get('participants', []) if isinstance(p, dict) and p.get('id')}
    extra = step.role.startswith('extra_')
    if extra:
        matches = [p['id'] for p in participants.values()
                   if (p.get('provider'), p.get('model')) == (step.provider, step.model)]
        speaker = matches[0] if len(matches) == 1 else None
    else:
        speaker = step.role.partition('_')[2]
    if speaker not in participants:
        return [(row, None) for row in rows]
    record = (state.get('extra_round') or {}) if extra else state
    findings = [f for f in record.get('reviews', []) if isinstance(f, dict)]
    if review:
        excluded = state.get('unlinked_review_counts', {}).get(step.role, 0)
        claims = {c['id']: (a['participant'], c.get('text')) for a in state.get('analyses', [])
                  if isinstance(a, dict) and a.get('participant') for c in a.get('claims', [])
                  if isinstance(c, dict) and c.get('id') and c.get('author') == a['participant']}
        checked = {}
        for finding in findings:
            if finding.get('reviewer') == speaker:
                submitted = finding.get('submitted_reason', finding.get('reason'))
                checked.setdefault((finding.get('claim_id'), submitted), []).append(finding)
    else:
        challenges = {f['id']: f for f in findings if f.get('id') and f.get('author') == speaker}
    linked = []
    for row in rows:
        if review:
            claim_id = row.get('claim_id')
            if not isinstance(claim_id, str):
                continue
            key = claim_id.strip().upper()
            # An extra review concerns one designated claim. Only its processed
            # record establishes that an otherwise-real claim was in scope.
            matches = checked.get((key, row['reason'].strip()), [])
            if (extra or checked or excluded) and not matches:
                continue
            source = claims.get(key)
        else:
            ref = row.get('finding_id')
            finding = challenges.get(ref) if isinstance(ref, str) else None
            source = (finding.get('reviewer'), finding.get('reason')) if finding else None
            if finding:
                row = {**row, '_reply_verdict': finding.get('verdict')}
        if source:
            peer, source_text = source
            person = participants.get(peer, {})
            if peer != speaker and person.get('label') and isinstance(source_text, str) and source_text.strip():
                reference = {'kind': 'member', 'label': person['label'], 'text': source_text}
                if review and len(matches) == 1 and matches[0].get('author') == peer and matches[0].get('evidence_ids'):
                    reference['evidence_ids'] = matches[0]['evidence_ids']
                if review and len(matches) == 1 and matches[0].get('submitted_reason'):
                    row = {**row, 'reason': matches[0]['reason']}
                linked.append((row, reference))
    if linked or (review and excluded):
        return linked
    return [(row, None) for row in rows]


def _reply_calculations(step, value, state):
    """Show only a calculation that can be tied to this exact review and reply."""
    if not step.role.startswith('review_') or not isinstance(value, dict):
        return []
    rows = value.get('findings')
    if not _valid_reasons(rows) or len(rows) != 1 or not isinstance(rows[0].get('calculation'), dict):
        return []
    candidates = _member_turn_candidates(step, state, rows, True)
    if len(candidates) != 1 or not candidates[0][1]:
        return []
    from .decision_arithmetic import checked_expressions
    calculation = rows[0]['calculation']
    expressions = checked_expressions(calculation.get('expression'))
    scope = calculation.get('scope')
    if not expressions or not isinstance(scope, str) or not scope.strip():
        return []
    refs = candidates[0][1].get('evidence_ids', [])
    records = [row for row in state.get('evidence', []) if isinstance(row, dict) and row.get('id') in refs]
    ids = []
    for expression in expressions:
        matches = [row['id'] for row in records if row.get('type') == 'calculation' and row.get('status') == 'executed'
                   and row.get('scope') == scope.strip() and row.get('expression') == expression]
        if len(matches) != 1:
            return []
        ids.extend(matches)
    return list(dict.fromkeys(ids))


def _discussion_turn(step, value, state, notes):
    """Show one complete thought, with a reply link only when its source resolves."""
    reply = state.get('user_replies', {}).get(step.role) or {}
    ids = reply.get('interjection_ids')
    if (isinstance(reply.get('text'), str) and reply['text'].strip() and isinstance(ids, list)
            and ids and all(isinstance(key, str) and key in notes for key in ids)):
        reference = {'kind': 'user', 'label': '你', 'text': '\n\n'.join(notes[key] for key in ids)}
        if calculated := _reply_calculations(step, value, state):
            reference['evidence_ids'] = calculated
        return {'text': reply['text'].strip(), 'detail_label': '完整发言', 'reply_to': reference}
    if not isinstance(value, dict):
        return None
    role = step.role
    if role.startswith('analysis_'):
        if not isinstance(value.get('claims', []), list):
            return None
        candidates = [value.get('recommendation')] + [
            claim.get('text') for claim in value.get('claims') or [] if isinstance(claim, dict)]
        text = next((s.strip() for s in candidates if isinstance(s, str) and 0 < len(s.strip()) <= 220), '')
        return {'text': text, 'detail_label': '完整分析'}

    review = role.startswith('review_') or role == 'extra_review'
    if not review and not (role.startswith('response_') or role == 'extra_response'):
        return None
    rows = value.get('findings' if review else 'responses')
    if not rows or not _valid_reasons(rows):
        return None
    # Present one complete reason. Prefer a consequential one, then a shorter
    # one of equal importance. The stage record retains every original row.
    candidates = _member_turn_candidates(step, state, rows, review)
    if not candidates:
        return {'text': '', 'detail_label': f'未关联的核验原文（{len(rows)} 条）'}
    priority = 'important' if review else 'changed'
    relevant = [(row, ref) for row, ref in candidates if row.get(priority) is True] or candidates
    selected, reference = next(((row, ref) for row, ref in relevant if len(row['reason'].strip()) <= 220), relevant[0])
    text = selected['reason'].strip()
    turn = {'text': text, 'detail_label': ('完整核验' if review else '完整回应') + f'（{len(rows)} 条）'}
    if not review and isinstance(selected.get('decision'), str):
        subject = '核验意见' if reference and selected.get('_reply_verdict') == 'supported' else '质疑'
        turn['decision'] = {'accept': '接受' + subject, 'reject': '不接受' + subject,
                            'undetermined': '待确定'}.get(selected['decision'], '')
    if reference:
        turn['reply_to'] = reference
    return turn


def _step_sendable_text(step, output, turn, goal, user_notes, prior_order, state):
    from .decision_integrity import DecisionCheck
    from .decision_review import deadline_source_texts, draft_deadlines_supported
    from .draft_wording import sendable_draft

    # A note arriving while the model was already answering cannot authorize
    # its promises. Independent analyses shared a frozen input. Later stages
    # can use notes received by the previous stage, or acknowledged directly.
    receipts = state.get('user_replies', {}).get(step.role, {}).get('interjection_ids', [])
    # A carried note was written before the current question. In particular,
    # a fresh request must not inherit a promise to an earlier recipient.
    words_then = [text for note, text in user_notes if note.get('forwarded_from')] + [goal]
    later_words = []
    for note, text in user_notes:
        if note.get('forwarded_from'):
            continue
        before_stage = (not step.role.startswith('analysis_') and note['order'] is not None
                        and note['order'] <= prior_order)
        sent_directly = (step.role.startswith('quick_') and state.get('direct_provider') == step.provider
                         and note['status'] == 'answered' and note['target_provider'] in ('', step.provider))
        received = note['id'] in receipts or before_stage or sent_directly
        (words_then if received else later_words).append(text)
    texts = [(turn or {}).get('text')]
    if step.role == 'synthesizer':
        summary = state.get('summary', {})
        texts.extend(summary.get('next_steps', []))
        texts.append(summary.get('recommendation'))
    if isinstance(output, dict):
        texts.extend(output.get(k) for k in ('user_reply', 'reply', 'quick_reply', 'recommendation'))
    draft = sendable_draft(output, words_then, texts)
    if draft and later_words:
        # Later user statements may revoke an offer, never retroactively grant it.
        draft = sendable_draft({}, words_then + later_words, ['可原样发送：' + draft])
    if draft:
        answers = (state.get('brief') or {}).get('answers', '')
        check = DecisionCheck([goal, answers, *(text for _, text in user_notes)], state)
        advice = (state.get('summary') or {}).get('recommendation', '')
        if check.draft_issue(draft, advice):
            return ''
        sources = deadline_source_texts([*words_then, answers], evidence=state.get('evidence'))
        if not draft_deadlines_supported(draft, sources):
            return ''
    return draft


def _mark_analysis_updates(discussion, state):
    analyses = [item for item in discussion if item['kind'] == 'assistant'
                and item['role'].startswith('analysis_')]
    if not analyses:
        return
    cutoff = state.get('_analysis_input_order')
    if not isinstance(cutoff, int):
        # All independent analyses share the same input. For older records a
        # note arriving after even one published analysis was certainly absent.
        orders = [item['order'] for item in analyses if item['order'] is not None]
        if not orders:
            return
        cutoff = min(orders)
    later = [item['id'] for item in discussion if item['kind'] == 'user'
             and item['order'] is not None and item['order'] > cutoff]
    if later:
        for item in analyses:
            item['later_user_notes'] = later


def _public_order(item):
    # Legacy rows have timestamps only. For new rows, use the same public
    # order for the conversation and for references to user corrections.
    order = item['order']
    return order is not None, order if order is not None else item['created_at']


def _user_turns(run):
    origins = run.decision_state.get('_forwarded_from', {})
    return [
        {'id': str(item.id), 'kind': 'user', 'provider': '', 'role': 'user',
         'content': item.content, 'created_at': item.created_at.isoformat(),
         'target_provider': item.target_provider, 'status': item.status, 'order': item.public_order,
         **({'forwarded_from': origins[str(item.id)]} if str(item.id) in origins else {}),
         **({'reply_to_step': str(item.reply_to_step_id)} if item.reply_to_step_id else {})}
        for item in run.interjections.all()
    ]


def _missed_direct_notes(run, step, user_notes):
    """A single reply can appear below a new note that arrived after dispatch."""
    direct = run.decision_state.get('direct_provider')
    if not (direct and run.status == 'completed' and step.role.startswith('quick_')
            and step.provider == direct and step.public_order is not None):
        return []
    # Completion marks notes captured in the call as answered. Carrying the
    # rest into a later round must not make this earlier reply look current.
    return [note['id'] for note, _ in user_notes
            if note['status'] in ('pending', 'forwarded') and note['target_provider'] in ('', direct)
            and note['order'] is not None and note['order'] < step.public_order]


def _unseen_turn_notes(run, step, user_notes):
    """Flag a late reply that appears below a note it could not have used."""
    state = run.decision_state
    supplied = state.get('_turn_inputs', {}).get(step.role)
    cutoff = state.get('_analysis_input_order')
    if not isinstance(supplied, list) or type(cutoff) is not int or step.public_order is None:
        return []
    return [note['id'] for note, _ in user_notes if note['id'] not in supplied
            and note['order'] is not None and cutoff < note['order'] < step.public_order]


def _full_member_text(item):
    """Copy and review only text cleared for the public conversation."""
    text = item['content']
    if (draft := item.get('sendable_text')) and draft not in text:
        text += '\n\n【拟稿】\n' + draft
    if caution := (item.get('output_format') or {}).get('calculation_warning'):
        text = '【复算提示】' + caution + '\n\n' + text
    if item.get('later_user_notes'):
        text = '【依据补充前的信息】\n' + text
    if warning := item.get('source_warning'):
        text += '\n\n【引文提示】' + warning
    return text


def _member_turns(run, steps, discussion, goal, user_notes):
    from .answer_review import review_passage
    from .draft_wording import public_draft_wording
    notes = {item['id']: item['content'] for item in discussion}
    final_draft = ''
    updated_replies = {}
    prior_order = 0
    for step in steps:
        if (step.status != 'completed' or not step.output or step.role == 'planner' or step.role.startswith('reassess_')
                or (run.delivery_mode == 'files' and step.role in ('synthesizer', 'repair'))):
            continue
        role, label = step.role, step.label
        output = turn = None
        if run.workflow == 'decision_v1':
            if role.startswith('mention_'):
                # Live mentions and clarification mentions use different lengths
                # of the original note's UUID when they create an AgentStep.
                prefix = role.removeprefix('mention_')
                addressed = [item for item in discussion if item['kind'] == 'user' and item['target_provider'] == step.provider
                             and len(prefix) in (18, 22) and item['id'].replace('-', '').startswith(prefix)]
                if len(addressed) == 1:
                    turn = {'text': step.output, 'detail_label': '完整发言',
                            'reply_to': {'kind': 'user', 'label': '你', 'text': addressed[0]['content']}}
            else:
                output = _decision_step_output(step)
                turn = _discussion_turn(step, output, run.decision_state, notes)
        content = discussion_output(step, output)
        draft = ''
        missed = []
        passage = review_passage(run.decision_state, role, output) if run.workflow == 'decision_v1' else None
        output_format = run.decision_state.get('_direct_format') or {}
        if (run.workflow != 'decision_v1' or output_format.get('role') != role
                or run.decision_state.get('direct_provider') != step.provider):
            output_format = {}
        references = run.decision_state.get('_direct_references') or {}
        if (run.workflow != 'decision_v1' or references.get('role') != role
                or run.decision_state.get('direct_provider') != step.provider):
            references = {}
        if run.workflow == 'decision_v1':
            missed = _missed_direct_notes(run, step, user_notes) or _unseen_turn_notes(run, step, user_notes)
            if not missed and not references.get('warning') and not output_format.get('calculation_warning'):
                draft = _step_sendable_text(step, output, turn, goal, user_notes, prior_order, run.decision_state)
            content = public_draft_wording(content, draft)
            if turn and isinstance(turn.get('text'), str):
                cleaned = public_draft_wording(turn['text'], draft)
                if cleaned != turn['text']:
                    turn = {**turn, 'text': cleaned}
                    reply = run.decision_state.get('user_replies', {}).get(step.role)
                    if reply:
                        updated_replies[step.role] = {**reply, 'text': cleaned}
            if step.public_order and not step.role.startswith('mention_'):
                prior_order = max(prior_order, step.public_order)
            if role == 'synthesizer' and run.status == 'completed':
                final_draft = draft
        if isinstance(output, dict) and output.get('responses') == [] and content.startswith('最终意见：'):
            role, label = 'opinion_update', '意见更新'
        if turn and turn.get('reply_to', {}).get('kind') == 'user':
            # The synthesizer's recommendation already appears in the final report.
            if not content or role == 'synthesizer':
                content = turn['text']
            elif content != turn['text']:
                content = turn['text'] + '\n\n' + content
        if not content.strip():
            continue
        # Some providers put only "please copy the following" in the reply.
        # If the separate draft was overtaken, don't leave that instruction
        # as the apparent answer or publish the withheld draft.
        separate = output.get('sendable_text') if missed and isinstance(output, dict) else None
        withheld = isinstance(separate, str) and separate.strip() and separate.strip() not in content
        draft_first = (draft and not turn and all(note.get('forwarded_from') for note, _ in user_notes)
                       and run.status == 'completed'
                       and run.decision_state.get('response_kind') in ('direct_member', 'quick_group')
                       and (role == 'clarifier' or role.startswith('quick_')) and requests_short_answer(goal))
        view = {}
        if (run.workflow == 'decision_v1' and run.status == 'completed'
                and (role.startswith('quick_') or role == 'clarifier') and isinstance(output, dict)
                and run.decision_state.get('response_kind') in ('direct_member', 'quick', 'quick_group')
                and (role == 'clarifier' or run.decision_state.get('response_kind') == 'direct_member')
                and not (draft or withheld or turn or passage or missed or references.get('warning')
                         or output_format.get('calculation_warning') or output_format.get('issues')
                         or output_format.get('type') == 'json')):
            from .answer_charts import answer_view, selection
            choice = selection(output['visual']) if 'visual' in output else None
            view = answer_view(content, goal, choice)
            if view.get('answer_chart'):
                for key in ('schedule_warning', 'number_warning'):
                    if caution := output_format.get(key):
                        view = {key: caution}
                        break
        format_notes = {k:v for k, v in output_format.items() if k not in ('role', 'schedule_warning', 'number_warning')}
        discussion.append({'id': str(step.id), 'kind': 'assistant', 'provider': step.provider,
            **view,
            'role': role, 'label': label, 'model': step.model, 'content': content,
            'created_at': step.updated_at.isoformat(), 'target_provider': '', 'status': step.status,
            'order': step.public_order, **({'turn': turn} if turn is not None else {}),
            **({'later_user_notes': missed} if missed else {}),
            **({'review_passage': passage} if passage else {}),
            **({'draft_change':output_format['draft_change']} if draft and output_format.get('draft_change') else {}),
            **({'output_format': format_notes}
               if format_notes and not output_format.get('draft_change')
               and (not missed or output_format.get('calculation_warning')) and not draft else {}),
            **({'source_quotes': references['quotes']} if references.get('quotes') else {}),
            **({'source_warning': references['warning']} if references.get('warning') else {}),
            **({'draft_withheld': True} if withheld else {}),
            **({'draft_first': True} if draft_first else {}),
            **({'sendable_text': draft} if draft else {})})
    # Historical steps can share a timestamp. Their stored position already
    # supplies the tie-breaker, whereas sorting UUIDs can put a reply first.
    discussion.sort(key=_public_order)
    if run.workflow == 'decision_v1':
        _mark_analysis_updates(discussion, run.decision_state)
        for item in discussion:
            if item['kind'] != 'assistant':
                continue
            text = _full_member_text(item)
            if text != item['content']:
                item['full_text'] = text
    return final_draft, updated_replies


def _reply_question(decision, discussion, latest):
    """Prefer a direct answer, then a sole review that saw the same request."""
    from .decision_checks import current_rechecks
    from .draft_wording import requested_reply_question
    note, text = latest
    if note['status'] not in ('included', 'answered') or note['target_provider']:
        return None
    direct, reviewed = [], []
    through = decision.get('last_update')
    known = through and decision.get('_update_notes', {}).get(through) == note['id']
    names = {m['id']: m['label'] for m in decision.get('participants', [])}
    for item in discussion:
        if (item['kind'] != 'assistant' or not item.get('sendable_text')
                or not item['role'].startswith(('review_', 'response_'))):
            continue
        role = item['role']
        member = role.split('_', 1)[1]
        if member not in names:
            continue
        question = requested_reply_question(text, item['sendable_text'])
        if not question:
            continue
        reply = decision.get('user_replies', {}).get(role, {})
        if note['id'] in reply.get('interjection_ids', []):
            direct.append((names[member], question))
        elif (known and role.startswith('review_')
              and decision.get('_review_through', {}).get(member) == through
              and member in current_rechecks(decision)):
            # A group note is answered once. A peer can still have supplied a
            # checked draft in its own review of that exact batch of messages.
            reviewed.append((names[member], question))
    candidates = direct or reviewed
    return candidates[0] if len(candidates) == 1 else None


def _timeline(run, steps, decision):
    from .report_followups import split_report_quote
    discussion = _user_turns(run)
    discussion.sort(key=_public_order)
    goal = split_report_quote(run.task.goal)[2] if run.workflow == 'decision_v1' else ''
    user_notes = [(item, split_report_quote(item['content'])[2]) for item in discussion]
    final_draft, updated_replies = _member_turns(run, steps, discussion, goal, user_notes)
    if (decision.get('response_kind') == 'quick_group' and run.status == 'completed'
            and all(not item.get('turn') and not item.get('sendable_text') and
                    (item['role'] == 'clarifier' or item['role'].startswith('quick_')) for item in discussion)):
        from .quick_answers import concise_group_reply
        if concise := concise_group_reply(goal, [item['content'] for item in discussion]):
            decision['concise_reply'] = concise
    if isinstance(decision.get('unresolved'), list) and all(isinstance(item, str) for item in decision['unresolved']):
        decision['unresolved'] = unique_open_questions(decision['unresolved'])
    if updated_replies:
        decision['user_replies'] = {**decision['user_replies'], **updated_replies}
    included = [(note, text) for note, text in user_notes if note['status'] in ('included', 'answered')]
    if included and run.workflow == 'decision_v1':
        from .decision_report import attach_reassessments
        attach_reassessments(run.decision_state, {note['id']: note for note, _ in included})
    latest_request = next((text for note, text in reversed(included) if not note.get('forwarded_from')), goal)
    if run.workflow == 'decision_v1' and run.status == 'completed' and decision.get('summary'):
        from .decision_report import discussion_checks
        from .published_reports import display_summary
        if checks := discussion_checks(run.decision_state, {note['id']: text for note, text in included}):
            decision['discussion_checks'] = checks
        decision['summary'] = display_summary(run, [(text, note['target_provider']) for note, text in included])
        if requests_short_answer(latest_request):
            decision['short_delivery'] = True
            if not final_draft and user_notes:
                if fallback := _reply_question(run.decision_state, discussion, user_notes[-1]):
                    decision['draft_from'], final_draft = fallback
        if not (final_draft or decision.get('short_delivery') or decision.get('review_target')
                or run.decision_state.get('answer_review')):
            from .answer_charts import answer_view
            summary = decision['summary']
            decision.update(answer_view(summary.get('recommendation'), goal, summary.get('visual'),
                                        latest=latest_request, options=summary.get('options')))
    if final_draft:
        if requests_short_answer(latest_request):
            decision['draft_first'] = True
        decision['sendable_text'] = final_draft
    if run.workflow == 'decision_v1' and run.status == 'completed' and decision.get('reviews'):
        from .review_groups import matching_steps
        groups = matching_steps(decision, steps)
        for item in discussion:
            if item['role'] in groups:
                item['equivalence'] = groups[item['role']]
    return discussion


def _add_run_details(run, decision):
    if recovery := retry_details(run):
        decision['recovery'] = recovery
        recovery['budget'] = RequestBudget.snapshot(run.task.owner, uses_server_key=decision.get('key_source') != 'personal')
    elif run.workflow == 'decision_v1' and run.status == 'failed' and format_failure(run.error):
        decision['recovery_unavailable'] = '无法完整核对失败步骤的原输入或前序记录。可查看已保存的讨论，再确认开始新一轮。'
    if decision.get('direct_provider') and decision.get('selected_members'):
        # The worker retains the frozen routing configuration. Show only the
        # member actually addressed in this one-call round to the user.
        if decision.get('direct_member_id'):
            decision['selected_members'] = [member for member in decision['selected_members']
                                            if member['id'] == decision['direct_member_id']]
        else:
            decision['selected_members'] = [member for member in decision['selected_members']
                                            if member['provider'] == decision['direct_provider']]
    if run.workflow == 'decision_v1' and run.status == 'completed' and decision.get('result_message_id'):
        from .report_followups import report_receipts
        if receipts := report_receipts(decision):
            decision['acknowledgements'] = receipts


def serialize_run(run):
    steps = list(run.steps.all())
    decision = {key: value for key, value in run.decision_state.items()
                if key not in ('sources', 'followup_report', 'token_usage') and not key.startswith('_')}
    discussion = _timeline(run, steps, decision)
    _add_run_details(run, decision)
    if run.workflow == 'decision_v1' and decision.get('result_message_id') and decision.get('evidence'):
        from .decision_report import report_references
        decision['report_references'] = report_references(decision)
    return {'id': str(run.id), 'task_id': str(run.task_id), 'status': run.status,
            'background': run.background,
            'started_at': run.started_at.isoformat() if run.started_at else None,
            'finished_at': run.finished_at.isoformat() if run.finished_at else None,
            'error': run.error,
            'source_revision': run.source_revision, 'sources': run.source_snapshot,
            'delivery_mode': run.delivery_mode, 'checks': run.checks,
            'workflow': run.workflow, 'plan': run.plan,
            'decision': decision,
            'acceptance_cases': run.acceptance_cases,
            'acceptance_revision': case_revision(run.acceptance_cases),
            'acceptance_source': 'user' if run.acceptance_cases else None,
            'created_at': run.created_at.isoformat(), 'max_calls': run.max_calls,
            'calls_used': run.calls_used, 'token_usage': run.decision_state.get('token_usage'), 'discussion': discussion,
            'steps': [{'role': step.role, 'label': step.label, 'status': step.status,
                       'provider': step.provider, 'model': step.model,
                       'output': step.output, 'error': step.error}
                      for step in steps]}
