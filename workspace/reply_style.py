"""Local communication preferences, scoped to the active branch of one conversation."""
import re
from contextvars import ContextVar

from django.http import JsonResponse

from .models import Message


# Full commands only. A question, quoted command or request to do additional work
# must stay on the normal conversation path. The composer uses the same grammar.
def _language(name):
    return (rf'(?:(?:说|讲|改用|换成|用){name}(?:回答|回复|交流|说|讲)?'
            rf'|(?:回答|回复)(?:时)?用{name}|{name}(?:回答|回复))')


def _length(adjective):
    return rf'(?:(?:回答|回复|说|讲|写)(?:得)?)?(?:再|稍微)?{adjective}(?:一?点(?:儿)?|一些)'


_FORMS = {
    'zh': (_language('中文'), 'language', '用中文回复'),
    'en': (_language('(?:英文|英语)'), 'language', '用英文回复'),
    'brief': (_length('(?:短|简短|简洁|简单)'), 'length', '回答简短一些'),
    'detail': (_length('(?:详细|具体)'), 'length', '回答详细一些'),
}
# Only allow known conversational introductions, never an arbitrary clause
# before the comma: “帮我审合同，说中文” also contains work for the model.
_OPENING = r'(?:(?:鸡毛的|真是的|拜托了|谢谢|哎呀|哎|唉)\s*[，,！!]\s*)?'
_MODIFIER = (r'(?:请|麻烦|拜托|你们|你|'
             r'后面|以后|之后|今后|后续|接下来|下次)')
_PREFIX = rf'(?:{_MODIFIER}(?:\s*[，,])?\s*){{0,4}}(?:都|就)?'
_ENDING = r'(?:就(?:好|行)(?:了)?|即可)?(?:吧|啊|哈)?'
_ACTION = '(?:' + '|'.join(item[0] for item in _FORMS.values()) + ')'
_PIECE = _PREFIX + _ACTION + _ENDING
_SEPARATOR = r'(?:\s*(?:[，,、。；;！!](?:\s*(?:并且|并|也))?|并且|并|也)\s*|\s+)'
# “再短一点” asks for a new version now. A future marker, an explicit
# “回答短一点”, or a combined preference still uses the local settings path.
_REVISION = (r'(?:(?:请|麻烦|拜托|你|请你)\s*){0,2}(?:(?:说|写|讲)得)?再'
             r'(?:短|简短|简洁|简单|具体|详细)(?:一?点儿?|一些)' + _ENDING + r'(?:[，,]\s*谢谢)?[。.!！]*$')
COMMAND_PATTERN = ('^' + _OPENING + '(?!' + _REVISION + ')' + _PIECE +
                   '(?:' + _SEPARATOR + _PIECE + r')*(?:[，,]\s*谢谢)?[。.!！]*$')
_ACTIONS = re.compile('|'.join(f'(?P<{code}>{item[0]})' for code, item in _FORMS.items()))
active_style = ContextVar('roundtable_reply_style', default=None)


def parse_style(text):
    if not isinstance(text, str) or len(text) > 96 or not re.fullmatch(COMMAND_PATTERN, text.strip()):
        return {}
    result = {}
    # The whole input has matched. Extract its actions in order; wrappers and
    # separators can also contain commas, so splitting on punctuation loses them.
    for match in _ACTIONS.finditer(text):
        code = match.lastgroup
        result[_FORMS[code][1]] = code
    return result


def style_chat_id(conversation_id, state):
    # Style commands are system messages from an earlier turn. They aren't
    # part of a single question or a window of user/assistant pairs.
    if state.get('question_only') or state.get('recent_pairs'):
        return None
    return conversation_id


def current_style(owner_id, conversation_id):
    if not conversation_id:
        return {}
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
