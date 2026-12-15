"""Owner-confirmed continuation of a validated decision discussion."""

from copy import deepcopy

from django.utils.crypto import salted_hmac

from workspace.models import Message
from .decision_team_engine import VERSION, _final_opinion, _member_output, _responses, _sources
from .provider import ProviderError

LATE_UPDATE = '生成建议时收到了新补充，旧草稿已撤下。确认后可沿用已有讨论，按补充重新生成建议。'


def memory_fingerprint(text):
    return salted_hmac('roundtable-recovery-memory', text, algorithm='sha256').hexdigest()


def format_failure(error):
    return error.endswith('本轮未标记完成。') and any(
        word in error for word in ('格式', '结构化', '主张', '回应', '质疑', '观点', '依据', '意见')
    )


def legacy_checkpoint(run):
    """Only the simple, source-free first discussion has unambiguous historical input."""
    # Older JSON records have no database-enforced schema. An incomplete
    # archive stays readable even if it cannot be used as a checkpoint.
    try:
        return _validated_legacy_checkpoint(run)
    except (KeyError, TypeError, ValueError, AttributeError, ProviderError):
        return None


def _validated_legacy_checkpoint(run):
    state = run.decision_state
    if not (
        run.workflow == 'decision_v1'
        and run.status == 'failed'
        and state.get('version') == VERSION
        and format_failure(run.error)
        and state.get('brief')
        and state.get('reviews')
        and not run.source_snapshot
        and not any(
            state.get(k)
            for k in (
                'public_search_query',
                'public_research',
                'followup_report',
                'delivery_format',
                'direct_provider',
            )
        )
    ):
        return None
    if (
        run.task.runs.exclude(pk=run.pk).exists()
        or run.task.conversation.tasks.exclude(pk=run.task_id).exists()
    ):
        return None
    messages = list(
        Message.objects.filter(conversation_id=run.task.conversation_id).values_list(
            'role', 'content', 'created_at', 'superseded_by_id'
        )[:2]
    )
    if (
        len(messages) != 1
        or messages[0][:2] != ('user', run.task.goal)
        or messages[0][2] > run.created_at
        or messages[0][3]
    ):
        return None
    steps = list(run.steps.order_by('position'))
    completed = [s for s in steps if s.status == 'completed']
    participants = state['participants']
    ids = {p['id'] for p in participants if p.get('label') and p.get('role')}
    if (
        not 2 <= len(ids) <= 3
        or len(ids) != len(participants)
        or {a['participant'] for a in state['analyses']} != ids
        or any(not step.public_order for step in completed)
        or len({step.public_order for step in completed}) != len(completed)
    ):
        return None
    for prefix in ('analysis_', 'review_'):
        if {step.role for step in completed if step.role.startswith(prefix)} != {prefix + pid for pid in ids}:
            return None
    candidates = [
        s
        for s in steps
        if s.role.startswith('response_')
        and s.status in ('completed', 'failed')
        and not any(r['author'] == s.role.removeprefix('response_') for r in state['responses'])
    ]
    if (
        len(candidates) != 1
        or any(s.role.startswith('mention_') for s in steps)
        or any(s.position > candidates[0].position for s in completed)
        or len(state['analyses']) != len(state['participants'])
        or any(s.status != 'completed' for s in steps if s.role.startswith(('review_', 'analysis_')))
    ):
        return None
    stage = candidates[0].role
    public = [{'role': 'user', 'content': run.task.goal}]
    notes = list(run.interjections.order_by('public_order'))
    answers = state['brief'].get('answers')
    if answers and not state.get('brief_user_confirmed', True):
        if not notes or notes[0].content != answers or notes[0].target_provider:
            return None
        public.append({'role': 'user', 'content': notes.pop(0).content})
    original = list(public)
    people = {p['id']: p['label'] for p in state['participants']}
    discussion = [
        {'member': people[a['participant']], 'role': '独立分析', 'content': a['recommendation']}
        for a in state['analyses']
    ]
    replies = state.get('user_replies', {})
    answered = {key for reply in replies.values() for key in reply.get('interjection_ids', [])}
    pending = []
    ordered = []
    confirmed_at = (
        run.task.events.filter(kind='decision_confirmed')
        .order_by('-created_at')
        .values_list('created_at', flat=True)
        .first()
    )
    first_analysis = min(s.public_order or 0 for s in completed if s.role.startswith('analysis_'))
    for note in notes:
        if (
            note.target_provider
            or note.status != 'included'
            or not note.public_order
            or note.content.startswith(('引用第 ', '引用回答'))
            or (note.created_at <= confirmed_at if confirmed_at else note.public_order <= first_analysis)
        ):
            return None
        msg = {
            'member': '用户',
            'content': note.content,
            'target_provider': '',
            'interjection_id': str(note.pk),
        }
        ordered.append((note.public_order, msg))
        public.append({'role': 'user', 'content': '【协作过程中的用户发言】\n' + note.content})
        if str(note.pk) not in answered:
            pending.append(msg)
    for step in completed:
        if step.role == stage:
            continue
        member = step.role.split('_')[-1]
        if step.role in replies and member in people:
            ordered.append(
                (
                    step.public_order,
                    {'member': people[member], 'role': '回应用户', 'content': replies[step.role]['text']},
                )
            )
        if step.role.startswith('review_'):
            ordered.extend(
                (
                    step.public_order,
                    {
                        'member': people[member],
                        'role': '交叉核验',
                        'to': people[f['author']],
                        'claim_id': f['claim_id'],
                        'finding_id': f['id'],
                        'content': f['reason'],
                    },
                )
                for f in state['reviews']
                if f['reviewer'] == member
            )
        elif step.role.startswith('response_'):
            ordered.extend(
                (
                    step.public_order,
                    {
                        'member': people[member],
                        'role': '回应质疑',
                        'finding_id': r['finding_id'],
                        'content': r['reason'],
                    },
                )
                for r in state['responses']
                if r['author'] == member
            )
    discussion.extend(msg for _, msg in sorted(ordered, key=lambda pair: pair[0]))
    sources = _sources(public, state)
    for entry in state['evidence']:
        if entry.get('type') != 'calculation' and (
            entry.get('source') not in sources
            or sources[entry['source']]['sha256'] != entry.get('source_sha256')
        ):
            return None
    return {
        'stage': stage,
        'public': public,
        'original': original,
        'discussion': discussion,
        'pending': pending,
    }


def retry_details(run):
    late = run.error == LATE_UPDATE
    if run.status != 'failed':
        return None
    saved = run.decision_state.get('_recovery')
    transient = isinstance(saved, dict) and saved.get('interruption') == 'temporary_provider'
    if not (late or transient or format_failure(run.error)):
        return None
    checkpoint = saved or legacy_checkpoint(run)
    if not checkpoint:
        return None
    if late and (not run.input_context or not checkpoint.get('late_update')
                 or checkpoint.get('stage') != 'synthesizer' or not run.interjections.filter(status='pending').exists()):
        return None
    steps = list(run.steps.all())
    failed = next((s for s in steps if s.role == checkpoint['stage']), None)
    if not failed:
        return None
    needed = 1  # Final synthesis.
    if failed.role.startswith('reassess_'):
        needed += 1  # Retry of the interrupted member's own check.
    if failed.role.startswith('analysis_'):
        analyses = [s for s in steps if s.role.startswith('analysis_')]
        expected = {'analysis_' + p['id'] for p in run.decision_state.get('participants', [])}
        if (not run.input_context or run.input_context != checkpoint.get('public')
                or {s.role for s in analyses} != expected or len(analyses) != len(expected)
                or any(s.status == 'completed' and not s.output for s in analyses)
                or run.decision_state.get('reviews')):
            return None
        needed += sum(s.status != 'completed' for s in analyses)
    if failed.role in ('extra_review', 'extra_response'):
        needed += 2 if failed.role == 'extra_review' else 1
    if failed.role != 'synthesizer':
        authors = {f['author'] for f in run.decision_state['reviews']}
        authors.update(run.decision_state.get('_recheck_targets', []))
        authors.difference_update(run.decision_state.get('skipped_agreements', []))
        needed += sum(
            s.position >= failed.position
            and (
                (s.role.startswith('review_') and (s.role == failed.role or s.status != 'completed'))
                or s.role.startswith('response_') and s.role[9:] in authors
            )
            for s in steps
        )
        if failed.role.startswith('response_') and failed.output:
            state = run.decision_state
            claims = {c['id']: c for a in state['analyses'] for c in a['claims']}
            if cached_response(failed, state, _sources(checkpoint['public'], state), claims) is not None:
                needed -= 1
    return {
        **({'kind': 'late_update'} if late else {'kind': 'temporary_provider'} if transient else {}),
        'stage': failed.role,
        'label': failed.label,
        'remaining': max(0, run.max_calls - run.calls_used),
        'needed': needed,
        'saved': [s.label for s in steps if s.status == 'completed' and s.role != failed.role],
        'revision': run.updated_at.isoformat(),
    }


def cached_response(step, state, source_map, claims):
    """A stored response must pass today's complete parser before reuse."""
    if not step.output or not step.role.startswith('response_'):
        return None
    try:
        value = _member_output(step.output, step.label)
        author = step.role.removeprefix('response_')
        answers = _responses(value, author, state['reviews'], deepcopy(state), source_map, claims=claims)
        if answers:
            _final_opinion(value, author)
        return value
    except ProviderError:
        return None
