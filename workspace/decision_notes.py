"""Optional private reflections and revocable, categorical feedback on an answer."""
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404

from .conversation_lock import lock_conversation
from .deletion import record_deletion
from .models import AnswerFeedback, DecisionNote, Message
from .views import APIError, api_required, payload, string_value, timestamp


NOTE_FIELDS = ('title', 'choice', 'outcome', 'change')
PAGE_SIZE = 25


def serialize_record(item):
    data = {'id': str(item.pk), 'message_id': str(item.message_id),
            'conversation_id': str(item.message.conversation_id),
            'archived': item.message.superseded_by_id is not None,
            'created_at': timestamp(item.created_at), 'updated_at': timestamp(item.updated_at)}
    if isinstance(item, AnswerFeedback):
        return {**data, 'kind': item.kind}
    return {**data, **{name: getattr(item, name) for name in NOTE_FIELDS}}


def record_set(user, model, conversations=None):
    rows = model.objects.filter(owner=user, message__conversation__owner=user, message__role='assistant')
    if conversations is not None:
        rows = rows.filter(message__conversation__in=conversations)
    return rows.select_related('message').defer('message__content', 'message__review_target', 'message__provider_context')


def _validated(model, data):
    if model is AnswerFeedback:
        if set(data) != {'kind', 'revision'} or data['kind'] not in AnswerFeedback.Kind.values:
            raise APIError('请选择一项反馈。')
        return {'kind': data['kind']}
    if set(data) != {*NOTE_FIELDS, 'revision'}:
        raise APIError('提交的复盘字段不完整。')
    fields = {}
    for name in NOTE_FIELDS:
        value = string_value(data, name, model._meta.get_field(name).max_length, allow_blank=name != 'title')
        if '\0' in value or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise APIError('文字含有无效字符，请重新输入。')
        fields[name] = value
    return fields


@api_required('GET')
def notes(request):
    try:
        page = int(request.GET.get('page', 1))
    except (TypeError, ValueError):
        page = 0
    if not 1 <= page <= 100000:
        raise APIError('页码无效。')
    start = (page - 1) * PAGE_SIZE
    records = list(record_set(request.user, DecisionNote)[start:start + PAGE_SIZE + 1])
    return JsonResponse({'notes': [serialize_record(note) for note in records[:PAGE_SIZE]],
                         'has_more': len(records) > PAGE_SIZE})


@api_required('GET', 'PUT', 'DELETE')
def answer_record(request, message_id, category):
    model = DecisionNote if category == 'decision_note' else AnswerFeedback
    messages = Message.objects.filter(conversation__owner=request.user, role=Message.Role.ASSISTANT).only(
        'id', 'conversation_id', 'superseded_by_id')
    message = get_object_or_404(messages, pk=message_id)
    if request.method == 'GET':
        item = record_set(request.user, model).filter(message=message).first()
        return JsonResponse({'record': serialize_record(item) if item else None})
    data = payload(request)
    with transaction.atomic():
        lock_conversation(request.user, message.conversation_id)
        message = get_object_or_404(messages, pk=message_id)
        item = model.objects.filter(owner=request.user, message=message).first()
        if item:
            item.message = message
        if request.method == 'DELETE':
            if set(data) != {'revision'} or not item or data['revision'] != timestamp(item.updated_at):
                raise APIError('记录已变化，请刷新后核对。', 409)
            record_deletion(category, item.pk)
            item.delete()
            return JsonResponse({'record': None})
        fields = _validated(model, data)
        if message.superseded_by_id and not item:
            raise APIError('原回答已归入编辑历史，请选择当前的回答。', 409)
        if item and all(getattr(item, name) == value for name, value in fields.items()):
            return JsonResponse({'record': serialize_record(item)})
        if data['revision'] != (timestamp(item.updated_at) if item else None):
            raise APIError('这条记录在别处有修改。请先复制你输入的内容，重新打开后再保存。', 409)
        if not item:
            item = model.objects.create(owner=request.user, message=message, **fields)
            return JsonResponse({'record': serialize_record(item)}, status=201)
        for name, value in fields.items():
            setattr(item, name, value)
        item.save(update_fields=[*fields, 'updated_at'])
        return JsonResponse({'record': serialize_record(item)})
