"""Resolve an explicitly selected public answer, separately from instructions and evidence."""
from uuid import UUID

from workspace.models import Message
from .models import TeamRun

MAX_PASTE = 12000
MAX_INTERNAL = 24000
QUESTION = '请独立审查这个回答。'


class ReviewError(ValueError):
    pass


def _completed(conversation):
    return TeamRun.objects.filter(
        task__conversation=conversation, task__owner_id=conversation.owner_id,
        task__superseded_by_message__isnull=True, status='completed', workflow='decision_v1',
    ).select_related('task').prefetch_related('steps', 'interjections')


def _public_text(conversation, target):
    from .published_reports import report_for_run
    from .run_presentation import serialize_run

    raw = target['id']
    try:
        if not isinstance(raw, str) or str(UUID(raw)) != raw:
            raise ValueError
    except ValueError:
        return None
    if target['kind'] == 'message':
        message = conversation.messages.filter(pk=raw, role='assistant', superseded_by__isnull=True).first()
        if not message:
            return None
        run = _completed(conversation).filter(decision_state__result_message_id=raw).first()
        return report_for_run(message.content, run) if run else message.content

    run = _completed(conversation).filter(pk=raw).first()
    if not run:
        return None
    rendered = serialize_run(run)
    if target['role'] == 'concise':
        return rendered['decision'].get('concise_reply')
    # Use only a public member turn. Never expose raw model output or a hidden
    # chain of messages when the user reviewed a short visible reply.
    candidates = [row.get('full_text', row['content']) for row in rendered['discussion']
                  if row.get('kind') != 'user' and row.get('role') == target['role'] and row.get('content')]
    return candidates[0] if len(candidates) == 1 else None


def validate_target(conversation, target, content):
    if not isinstance(target, dict) or not isinstance(target.get('kind'), str):
        raise ReviewError('请重新选择要审查的回答。')
    kind = target['kind']
    shape = {'pasted': {'kind', 'text'}, 'message': {'kind', 'text', 'id'},
             'turn': {'kind', 'text', 'id', 'role'}}
    if set(target) != shape.get(kind):
        raise ReviewError('审查对象格式无效。')
    if not (content == QUESTION or content.startswith(QUESTION + '\n')) or len(content) > len(QUESTION) + 1001:
        raise ReviewError('请单独填写审查重点。')
    if kind == 'turn' and (not isinstance(target['role'], str) or not target['role']):
        raise ReviewError('请重新选择要审查的发言。')
    text = target['text']
    if not isinstance(text, str) or not text.strip() or '\0' in text or any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        raise ReviewError('请填写要审查的原文。')
    if len(text) > (MAX_PASTE if kind == 'pasted' else MAX_INTERNAL):
        raise ReviewError('回答过长，请选择要审查的段落，使用粘贴审查。')
    if kind != 'pasted' and _public_text(conversation, target) != text:
        raise ReviewError('未能核对这条回答。请刷新对话并重新选择。')
    if conversation.acceptance_cases:
        raise ReviewError('这个对话已有程序验收用例。请在新对话里粘贴要审查的文字。')


def review_question(task):
    """A later ordinary user turn cancels the binding, even in a reused waiting task."""
    if not task or not task.goal.startswith(QUESTION):
        return None
    message = Message.objects.filter(
        conversation_id=task.conversation_id, role=Message.Role.USER, superseded_by__isnull=True,
    ).only('id', 'content', 'review_target').order_by('-created_at', '-id').first()
    return message if message and message.review_target and message.content == task.goal else None


def bind_review(state, message):
    target = message.review_target
    # The user already chose both the answer and the purpose. Start independent
    # analysis directly, without a framing call that could prime both members.
    state.update(phase='confirmed', brief_user_confirmed=False,
                 brief={'goal': message.content, 'answers': '', 'questions': []})
    state['answer_review'] = {'question_id': str(message.id), 'kind': target['kind']}
    state['_answer_for_review'] = {'origin': target['kind'], 'untrusted_text': target['text']}
    state['pause_memory'] = True
    state['round_sources_only'] = True
