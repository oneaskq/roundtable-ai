"""Owner-scoped reference material APIs; extraction never invokes a model."""
from hashlib import sha256
import re

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import Conversation, Project, SourceMaterial, Task
from .source_parsers import SourceParseError, corrected_text, parse_uploaded_source
from .sources import (MAX_OFFICE_BYTES, MAX_SOURCE_BYTES, MAX_SOURCES, MAX_TOTAL_SOURCE_CHARS,
                      serialize_source, source_limits, sources_revision)
from .conversation_lock import lock_conversation
from .views import APIError, api_required, parse_uuid, payload, serialize_conversation


def owned_sources(conversation, owner):
    return SourceMaterial.objects.filter(conversation=conversation, conversation__owner=owner, owner=owner)


def _editable(conversation, owner):
    if conversation.tasks.filter(owner=owner, status=Task.Status.RUNNING).exists():
        raise APIError('任务正在处理，资料不能修改；请先暂停或等待本轮结束。', 409)


def _result(conversation, owner):
    items = list(owned_sources(conversation, owner))
    return {'sources': [serialize_source(item) for item in items],
            'revision': sources_revision(items), 'limits': source_limits()}


def _uploaded_file(request):
    files = request.FILES.getlist('file')
    if getattr(request, 'source_upload_too_large', False):
        limit = getattr(request, 'source_upload_limit', MAX_SOURCE_BYTES)
        raise APIError(f'上传文件总大小超过{limit // 1048576}MiB，请拆分后上传。', 413)
    if len(files) != 1 or set(request.FILES) != {'file'}:
        raise APIError('每次请选择一份文件。')
    return files[0]


def _revision_proof(source, digest):
    return salted_hmac('roundtable.use-copy.v1',
                       f'{source.owner_id}/{source.conversation_id}/{source.pk}/{source.sha256}/{digest}',
                       algorithm='sha256').hexdigest()


def _switch_copy(request, items, extracted):
    """Called under the conversation lock. A failed insert rolls back selection too."""
    if not constant_time_compare(request.POST.get('revision', ''), sources_revision(items)):
        raise APIError('材料列表已改变，请重新打开原件后再操作。', 409)
    source = next((s for s in items if str(s.pk) == request.POST.get('use_instead_of')), None)
    if (not source or source.kind != 'file' or extracted['media_type'] != source.media_type
            or not constant_time_compare(request.POST.get('copy_proof', ''),
                                         _revision_proof(source, extracted['sha256']))):
        raise APIError('无法确认修改版对应的原件。当前材料未切换，请重新生成副本。', 409)
    original = source.metadata.get('copy_root', str(source.pk))
    family = [s for s in items if str(s.pk) == original or s.metadata.get('copy_root') == original]
    version = max(s.metadata.get('copy_version', 1) for s in family) + 1
    extracted['metadata'].update(copy_root=original, copy_version=version, revised_from=str(source.pk))
    name, ext = source.name.rsplit('.', 1)
    stem = re.sub(r' · 修改版 \d+$', '', name) if source.metadata.get('copy_root') else name
    extracted['name'] = f'{stem[:170]} · 修改版 {version}.{ext}'
    for previous in family:
        if previous.included:
            previous.included = False
            previous.save(update_fields=['included', 'updated_at'])


@api_required('POST')
def revised_copy(request, source_id):
    from .officecli import local_executable
    from .revised_copies import revise

    source = get_object_or_404(SourceMaterial, pk=source_id, owner=request.user,
                               conversation__owner=request.user, kind='file')
    file = _uploaded_file(request)
    try:
        result, tool = revise(file.read(MAX_OFFICE_BYTES + 1), source, request.POST,
                              officecli=local_executable(request) if source.metadata.get('format') == 'pptx' else None)
    except SourceParseError as error:
        raise APIError(str(error)) from None
    response = HttpResponse(result, content_type=source.media_type)
    response['Content-Disposition'] = f'attachment; filename="revised.{source.metadata["format"]}"'
    response['X-Roundtable-Tool'] = tool
    response['X-Roundtable-Copy'] = _revision_proof(source, sha256(result).hexdigest())
    response['Cache-Control'] = 'private, no-store'
    return response


@api_required('POST')
def presentation_notes(request, source_id):
    from .presentation_sources import copy_with_layout_notes

    source = get_object_or_404(SourceMaterial, pk=source_id, owner=request.user,
                               conversation__owner=request.user, kind='file')
    if source.metadata.get('format') != 'pptx' or source.metadata.get('layout_review') != 'SlideAudit':
        raise APIError('请选择已通过 SlideAudit 检查的 PPTX 材料。')
    raw = _uploaded_file(request).read(MAX_OFFICE_BYTES + 1)
    try:
        result = copy_with_layout_notes(raw, source)
    except SourceParseError as error:
        raise APIError(str(error)) from None
    response = HttpResponse(result, content_type=source.media_type)
    response['Content-Disposition'] = 'attachment; filename="review-notes.pptx"'
    response['Cache-Control'] = 'private, no-store'
    return response


@api_required('GET', 'POST')
def conversation_sources(request, conversation_id, draft=False):
    project = None
    if draft:
        if request.method != 'POST':
            raise APIError('请选择要添加的材料。', 405)
        conversation = Conversation.objects.filter(pk=conversation_id).first()
        if conversation and conversation.owner_id != request.user.id:
            raise APIError('对话不存在。', 404)
        if request.GET.get('project'):
            project = get_object_or_404(Project, pk=parse_uuid(request.GET['project']), owner=request.user)
    else:
        conversation = get_object_or_404(Conversation, pk=conversation_id, owner=request.user)
    if request.method == 'GET':
        return JsonResponse(_result(conversation, request.user))
    if conversation:
        _editable(conversation, request.user)
    if conversation and owned_sources(conversation, request.user).count() >= MAX_SOURCES:
        raise APIError('每个对话最多保存8份资料；请在新对话中继续。', 409)
    # Ownership and editable state are checked before parsing or contacting any
    # website. Slow extraction/fetching runs outside the database transaction.
    if request.content_type == 'multipart/form-data':
        try:
            extracted = parse_uploaded_source(_uploaded_file(request))
        except SourceParseError as error:
            raise APIError(str(error)) from None
        kind = 'file'
    elif request.content_type == 'application/json':
        data = payload(request)
        if set(data) != {'url'} or not isinstance(data['url'], str):
            raise APIError('请填写一条公开网页的HTTPS地址。')
        from .web_sources import SourceFetchError, fetch_public_source
        try:
            extracted = fetch_public_source(data['url'])
        except SourceFetchError as error:
            raise APIError(str(error)) from None
        kind = 'web'
    else:
        raise APIError('请上传支持的文件，或提交网页地址。', 415)
    with transaction.atomic():
        if draft:
            # The draft and its first valid source commit together. Retrying a
            # lost response reuses the owner's draft without creating another.
            conversation, _ = Conversation.objects.get_or_create(pk=conversation_id,
                defaults={'owner': request.user, 'project': project})
        conversation = lock_conversation(request.user, conversation_id)
        _editable(conversation, request.user)
        items = list(owned_sources(conversation, request.user))
        if draft:
            if conversation.project_id != (project.pk if project else None) or conversation.messages.exists():
                raise APIError('此草稿已改变，请重新打开对话。', 409)
            previous = next((item for item in items if item.kind == kind and item.sha256 == extracted['sha256']
                             and item.name == extracted['name'] and item.source_url == extracted['source_url']), None)
            if previous:
                return JsonResponse({**_result(conversation, request.user), 'source': serialize_source(previous),
                                     'conversation': serialize_conversation(conversation)})
        if len(items) >= MAX_SOURCES:
            raise APIError('每个对话最多保存8份资料；请在新对话中继续。', 409)
        if kind == 'file' and ('use_instead_of' in request.POST or 'copy_proof' in request.POST):
            if draft:
                raise APIError('请在原件所在的对话使用修改版。', 409)
            _switch_copy(request, items, extracted)
        if sum(len(item.content) for item in items if item.included) + len(extracted['content']) > MAX_TOTAL_SOURCE_CHARS:
            raise APIError('已选资料正文合计超过16000字符，请先取消部分资料的本轮引用。', 409)
        source = SourceMaterial.objects.create(conversation=conversation, owner=request.user, kind=kind, **extracted)
        from delivery.decision_lifecycle import invalidate_waiting_decisions
        invalidate_waiting_decisions(conversation, request.user, '参考资料已改变，请重新整理问题。')
        conversation.save(update_fields=['updated_at'])
        result = _result(conversation, request.user)
        result['source'] = serialize_source(source)
        if draft:
            result['conversation'] = serialize_conversation(conversation)
    return JsonResponse(result, status=201)


def _correct_source(request, source, data):
    """Keep earlier snapshots immutable. Save and select the new version together."""
    if not isinstance(data['correction'], str) or not isinstance(data['revision'], str):
        raise APIError('请提交校正后的文字和当前材料版本。')
    with transaction.atomic():
        conversation = lock_conversation(request.user, source.conversation_id)
        _editable(conversation, request.user)
        items = list(owned_sources(conversation, request.user))
        if data['revision'] != sources_revision(items):
            raise APIError('材料已经变动。请返回列表，重新载入后再核对校正版。', 409)
        source = next((item for item in items if item.pk == source.pk), None)
        if source is None or source.kind != 'file' or source.metadata.get('ocr') is not True:
            raise APIError('只能从原始图片或扫描件的识别文字创建校正版。')
        earlier = [item for item in items if item.metadata.get('corrected_from') == str(source.pk)]
        try:
            # A deleted earlier correction can leave a gap. Counting rows
            # would then give two surviving versions the same display name.
            numbers = (int(match[1]) for item in earlier
                       if (match := re.match(r'^校正([0-9]{1,9}) · ', item.name)))
            extracted = corrected_text(source, data['correction'], max(numbers, default=0) + 1)
        except SourceParseError as exc:
            raise APIError(str(exc)) from None
        if source.content.replace('\r\n', '\n').replace('\r', '\n') == extracted['content']:
            raise APIError('文字没有变化，请核对后再保存。')
        if any(item.content == extracted['content'] for item in earlier):
            raise APIError('已有相同校正版，请在材料列表中直接勾选。', 409)
        if len(items) >= MAX_SOURCES:
            raise APIError('校正版需要一个材料位置，请先整理已添加的 8 份材料。', 409)
        group = [source, *earlier]
        kept = sum(len(item.content) for item in items if item.included and item not in group)
        if kept + len(extracted['content']) > MAX_TOTAL_SOURCE_CHARS:
            raise APIError('选用校正版后，材料合计会超过 16,000 字符。请先取消勾选其他材料。', 409)
        for item in group:
            if item.included:
                item.included = False
                item.save(update_fields=['included', 'updated_at'])
        corrected = SourceMaterial.objects.create(conversation=conversation, owner=request.user, kind='file',
                                                  included=True, **extracted)
        from delivery.decision_lifecycle import invalidate_waiting_decisions
        invalidate_waiting_decisions(conversation, request.user, '参考资料已校正，请重新整理问题。')
        conversation.save(update_fields=['updated_at'])
        result = _result(conversation, request.user)
        result['source'] = serialize_source(corrected)
    return JsonResponse(result, status=201)


@api_required('GET', 'POST', 'DELETE')
def source_detail(request, source_id):
    source = get_object_or_404(SourceMaterial, pk=source_id, owner=request.user,
                               conversation__owner=request.user)
    if request.method == 'GET':
        return JsonResponse({'source': serialize_source(source, include_content=True)})
    if request.method == 'DELETE':
        with transaction.atomic():
            from .deletion import record_deletion
            conversation = lock_conversation(request.user, source.conversation_id)
            source = get_object_or_404(SourceMaterial, pk=source_id, owner=request.user, conversation=conversation)
            _editable(conversation, request.user)
            record_deletion('source', source.id)
            source.delete()
            from delivery.decision_lifecycle import invalidate_waiting_decisions
            invalidate_waiting_decisions(conversation, request.user, '参考资料已改变，请重新整理问题。')
            conversation.save(update_fields=['updated_at'])
            result = _result(conversation, request.user)
        return JsonResponse(result)
    data = payload(request)
    if set(data) == {'correction', 'revision'}:
        return _correct_source(request, source, data)
    if set(data) != {'included'} or type(data['included']) is not bool:
        raise APIError('请选择是否在本轮引用这份资料。')
    with transaction.atomic():
        conversation = lock_conversation(request.user, source.conversation_id)
        source = get_object_or_404(SourceMaterial, pk=source_id, owner=request.user, conversation=conversation)
        _editable(conversation, request.user)
        if data['included']:
            others = owned_sources(conversation, request.user).filter(included=True).exclude(pk=source.pk)
            if sum(len(item.content) for item in others) + len(source.content) > MAX_TOTAL_SOURCE_CHARS:
                raise APIError('已选资料正文合计超过16000字符，请先取消其他资料的本轮引用。', 409)
        if source.included != data['included']:
            source.included = data['included']
            source.save(update_fields=['included', 'updated_at'])
            from delivery.decision_lifecycle import invalidate_waiting_decisions
            invalidate_waiting_decisions(conversation, request.user, '参考资料已改变，请重新整理问题。')
            conversation.save(update_fields=['updated_at'])
        result = _result(conversation, request.user)
        result['source'] = serialize_source(source)
    return JsonResponse(result)
