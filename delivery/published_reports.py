"""Present older decision reports with current wording checks, leaving their records intact."""
from .decision_integrity import DecisionCheck
from .decision_questions import compact_report_questions
from .decision_review import deadline_source_texts, guard_quoted_deadlines
from .draft_wording import guard_draft, guard_suggested_quote, public_draft_wording, qualify_progress_options
from .user_basis import recorded_user_basis


def display_summary(run, user_notes):
    state = run.decision_state
    summary = state.get('summary')
    if not isinstance(summary, dict):
        return summary
    answers = (state.get('brief') or {}).get('answers', '')
    words = [run.task.goal, answers, *(text for text, _ in user_notes)]
    sources = deadline_source_texts(words, evidence=state.get('evidence', []))
    # Completed runs discard full material bodies. An excerpt can positively
    # identify a date but cannot establish its absence from the full document.
    complete = not (run.source_snapshot or (state.get('public_research') or {}).get('sources'))

    def checked(text):
        if not isinstance(text, str):
            return text
        text = guard_suggested_quote(text, words)
        if text.startswith('可原样发送：'):
            text = guard_draft(text, {'conversation': [{'role': 'user', 'content': w} for w in words if w]})
        return guard_quoted_deadlines(public_draft_wording(text), sources, sources_complete=complete)

    result = dict(summary)
    if isinstance(summary.get('options'), list):
        result['options'] = qualify_progress_options(summary['options'], words)
    if isinstance(summary.get('basis'), list):
        from .report_followups import split_report_quote
        statements = [split_report_quote(run.task.goal)[2], answers]
        for raw, target in user_notes:
            text = split_report_quote(raw)[2]
            prefix = '【协作过程中的用户发言' + (f'，指定 {target}' if target else '') + '】\n'
            statements.extend((text, prefix + text))
        result['basis'] = [recorded_user_basis(item, state.get('evidence', []), statements) for item in summary['basis']]
    if 'recommendation' in summary:
        result['recommendation'] = checked(summary['recommendation'])
    for field in ('conditions', 'next_steps'):
        if isinstance(summary.get(field), list):
            result[field] = [checked(line) for line in summary[field]]
    check = DecisionCheck(words, state)
    if check.overlap and isinstance(result.get('basis'), list):
        result['basis'] = [check.overlap.checked_basis(item) for item in result['basis']]
    # Don't interpret the report's own annotated conflict notice as advice.
    prefix, marker, advice = (result.get('recommendation') or '').partition('\n\n')
    notice = marker and prefix.startswith('有 ') and '支持和反驳依据并存，暂无法核实。' in prefix
    if notice:
        result['recommendation'] = advice
    check.apply(result)
    if notice:
        result['recommendation'] = prefix + marker + result['recommendation']
    return result


_REPORT_START = '## 当前建议与条件\n'


def display_report(text, original, displayed):
    """Replace only identified prose with its own citations at the original location."""
    if not text.startswith(_REPORT_START) or not isinstance(original, dict) or not isinstance(displayed, dict):
        return text
    advice = original.get('recommendation')
    if isinstance(advice, str) and advice and text.startswith(_REPORT_START + advice):
        text = _REPORT_START + displayed['recommendation'] + text[len(_REPORT_START) + len(advice):]
    for field, heading in (('conditions', '成立条件：'), ('next_steps', '## 下一步')):
        old, new = original.get(field), displayed.get(field)
        if old == new or not isinstance(old, list) or not isinstance(new, list):
            continue
        before, marker, section = text.partition('\n\n' + heading + '\n')
        if marker:
            items, end, rest = section.partition('\n\n')
            replacements = {'- ' + left: '- ' + right for left, right in zip(old, new)
                            if isinstance(left, str) and isinstance(right, str) and left != right}
            text = before + marker + '\n'.join(replacements.get(line, line) for line in items.split('\n')) + end + rest
    if original.get('options') != displayed.get('options') and isinstance(original.get('options'), list):
        from .decision_report import option_line
        before, marker, remainder = text.partition('\n\n## 方案比较\n')
        if marker:
            body, end, rest = remainder.partition('\n\n## ')
            changes = {option_line(old):option_line(new) for old, new
                       in zip(original['options'], displayed.get('options') or [])
                       if old != new and isinstance(old, dict) and 'name' in old and 'tradeoffs' in old
                       and isinstance(new, dict) and 'name' in new and 'tradeoffs' in new}
            text = before + marker + '\n'.join(changes.get(line,line) for line in body.split('\n')) + end + rest
    if original.get('basis') != displayed.get('basis'):
        from .decision_report import _basis_line, _citation_suffix
        before, marker, remainder = text.partition('\n\n## 主要依据\n')
        if marker:
            body, end, rest = remainder.partition('\n\n## ')
            def line_for(item):
                return '- ' + _basis_line(item) + _citation_suffix(item.get('evidence_ids', []))

            changes = {line_for(old): line_for(new)
                       for old, new in zip(original['basis'], displayed['basis']) if old != new}
            text = before + marker + '\n'.join(changes.get(line, line) for line in body.split('\n')) + end + rest
    return compact_report_questions(text)


def report_for_run(text, run, *, public_run=None):
    """Use the same published wording for the conversation and its artifacts."""
    if run.decision_state.get('response_kind') in ('quick_group', 'direct_member'):
        from .quick_answers import quick_transcript
        if public_run is None:
            from .run_presentation import serialize_run
            public_run = serialize_run(run)
        decision = public_run['decision']
        turns = [item for item in public_run['discussion'] if item['kind'] == 'assistant']
        if any('full_text' in item for item in turns):
            labels = {(p['provider'], p['model']): p['label'] for p in decision.get('participants', [])
                      if p.get('provider') and p.get('model') and p.get('label')}
            return '\n\n'.join(
                labels.get((item['provider'], item['model']), item['provider']) + '：' +
                item.get('full_text', item['content']) for item in turns)
        if run.decision_state.get('_direct_checked'):
            return text
        return quick_transcript(text, decision.get('concise_reply'))
    if not text.startswith(_REPORT_START):
        return text
    if public_run is None:
        notes = [(note.content, note.target_provider) for note in run.interjections.all()
                 if note.status in ('included', 'answered')]
        summary = display_summary(run, notes)
    else:
        summary = public_run['decision'].get('summary')
    return display_report(text, run.decision_state.get('summary'), summary)


def artifact_report(artifact):
    # Older text artifacts predate a run FK. Require an exact match to that
    # task's saved assistant result before applying any report presentation.
    text = artifact.content
    if artifact.kind != 'text' or artifact.name != '圆桌协作成果.md':
        return text
    from workspace.models import Message
    from .models import TeamRun
    runs = TeamRun.objects.filter(task_id=artifact.task_id, task__owner_id=artifact.owner_id,
                                  workflow='decision_v1', status='completed').select_related('task')
    ids = {str(mid) for mid in Message.objects.filter(conversation_id=artifact.task.conversation_id,
           role='assistant', content=text).values_list('id', flat=True)}
    matching = [run for run in runs if run.decision_state.get('result_message_id') in ids]
    return report_for_run(text, matching[0]) if len(matching) == 1 else text
