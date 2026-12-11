"""Local communication preferences, scoped to the active branch of one conversation."""
import re
from contextvars import ContextVar

from django.http import JsonResponse

from .models import Message


# Full commands only. A question, quoted command or request to do additional work
# must stay on the normal conversation path. The composer uses the same grammar.
_FORMS = {
    'zh': (r'(?:说中文|用中文(?:回答|回复|交流)?|用中文说)', 'language', '用中文回复'),
    'en': (r'(?:说英语|说英文|用(?:英文|英语)(?:回答|回复|交流)?)', 'language', '用英文回复'),
    'brief': (r'(?:(?:回答|回复|说)(?:再)?(?:短|简短|简洁)(?:一?点|一些)|(?:简短|简洁)(?:一?点|一些))', 'length', '回答简短一些'),
    'detail': (r'(?:(?:回答|回复|说)(?:再)?详细(?:一?点|一些)|详细(?:一?点|一些))', 'length', '回答详细一些'),
}
_PREFIX = r'(?:(?:请|麻烦)(?:你们|你)?|你们|你)?'
_PIECE = _PREFIX + '(?:' + '|'.join(item[0] for item in _FORMS.values()) + ')'
_SEPARATOR = r'[，,、。；;]\s*'
COMMAND_PATTERN = '^' + _PIECE + '(?:' + _SEPARATOR + _PIECE + ')*[。.!！]?$'
active_style = ContextVar('roundtable_reply_style', default=None)


def parse_style(text):
    if not isinstance(text, str) or len(text) > 96 or not re.fullmatch(COMMAND_PATTERN, text.strip()):
        return {}
    result = {}
    for part in re.split(_SEPARATOR, text.strip().rstrip('。.!！')):
        for code, (pattern, key, _) in _FORMS.items():
            if re.fullmatch(_PREFIX + pattern, part):
                result[key] = code
                break
    return result


def current_style(owner_id, conversation_id):
    return (Message.objects.filter(conversation__owner_id=owner_id, conversation_id=conversation_id,
                                   role=Message.Role.SYSTEM, superseded_by__isnull=True, reply_style__isnull=False)
            .order_by('-created_at', '-id').values_list('reply_style', flat=True).first() or {})


def _labels(style):
    return [label for code, (_, key, label) in _FORMS.items() if style.get(key) == code]


def style_instruction():
    labels = _labels(active_style.get() or {})
    if not labels:
        return ''
    return ('本对话的表达偏好是' + '、'.join(labels) + '。应用于面向用户的自然语言。'
            '保留要求的输出结构、原文引述、必要依据和不确定性说明；有本次更具体的要求时以本次为准。')


def save_style(conversation, update, receipt):
    """Called inside the same conversation write lock as the normal input path."""
    from .views import serialize_conversation, serialize_message

    text = '已设置本对话的表达偏好：' + '、'.join(_labels(update)) + '。之后发起的回复会采用这个设置。'
    message = Message.objects.filter(pk=receipt).first() if receipt else None
    replayed = message is not None
    if replayed:
        if (message.conversation_id != conversation.pk or message.role != Message.Role.SYSTEM
                or message.content != text or not message.reply_style or message.superseded_by_id):
            return JsonResponse({'error': '消息标识已使用，请刷新后重试。'}, status=409)
    else:
        style = {**current_style(conversation.owner_id, conversation.pk), **update}
        message = Message.objects.create(**({'id': receipt} if receipt else {}), conversation=conversation,
                                         role=Message.Role.SYSTEM, content=text, reply_style=style)
        conversation.save(update_fields=['updated_at'])
    return JsonResponse({'accepted': True, 'reply_style_applied': True, 'id': str(message.pk),
                         'message': serialize_message(message), 'conversation': serialize_conversation(conversation)},
                        status=200 if replayed else 201)
