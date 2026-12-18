import json
import os
import uuid
from functools import wraps
from urllib.parse import quote

from django.db import IntegrityError, OperationalError, transaction
from django.conf import settings
from django.db.models import F
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from workspace.models import Artifact, Conversation, Message, Task, TaskEvent
from workspace.conversation_lock import lock_conversation
from .catalog import capability_catalog, chat_available, connection_revision, connection_summary, current_connection
from .delivery_formats import continuation_offer, delivery_format_offer
from .provider import ProviderError, generate_reply, usage_tracking
from .models import AgentStep, RequestBudget, TeamRun


def api(method):
    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse({'error': '请先登录。'}, status=401)
            if request.method != method:
                return JsonResponse({'error': '请求方式不支持。'}, status=405)
            try:
                request.payload = json.loads(request.body or b'{}') if method == 'POST' else {}
                if not isinstance(request.payload, dict):
                    raise ValueError
                return view(request, *args, **kwargs)
            except (ValueError, UnicodeDecodeError):
                return JsonResponse({'error': '请求内容无效。'}, status=400)
            except IntegrityError:
                return JsonResponse({'error': '任务状态已改变，请刷新后再操作。'}, status=409)
            except OperationalError:
                return JsonResponse({'error': '记录暂时无法更新，请刷新状态；不会自动重试模型调用。'}, status=503)
        return wrapped
    return decorate


@api('POST')
def delivery_format(request):
    content = request.payload.get('content')
    if not isinstance(content, str) or len(content) > 30000:
        return JsonResponse({'error': '请提供最多 30000 字的需求。'}, status=400)
    offer = delivery_format_offer(content)
    if not offer['requested_formats'] and 'previous_artifact' in request.payload:
        try:
            key = uuid.UUID(str(request.payload['previous_artifact']))
        except (ValueError, TypeError):
            return JsonResponse({'error': '请刷新后重新选择文件版本。'}, status=400)
        prior = owned_artifact(request.user, key)
        if not prior:
            return JsonResponse({'error': '未找到原文件。'}, status=404)
        offer = continuation_offer(content, prior)
        if not offer:
            return JsonResponse({'error': '无法沿用原格式，请指定所需文件类型。'}, status=409)
    return JsonResponse(offer)


def unsupported_format_response(offer):
    names = '、'.join(offer['native_formats'])
    return JsonResponse({'error': f'请先确认制作 {names} 文件和参与模型。',
                         'code': 'unsupported_delivery_format', **offer}, status=422)


def recent_round_usage(owner):
    """Show one actual example per comparable mode and roster, without conversation content."""
    rows = TeamRun.objects.filter(task__owner=owner, task__conversation__owner=owner, status='completed',
                                  finished_at__isnull=False, calls_used__gt=0).order_by('-finished_at', '-id').values(
        'delivery_mode', 'workflow', 'created_at', 'finished_at', 'calls_used',
        'decision_state__direct_provider', 'decision_state__direct_participant',
        'decision_state__selected_members', 'decision_state__participants',
        'decision_state__token_usage', 'decision_state__discussion_mode', 'decision_state__solo_files')[:40]
    examples = {}
    for row in rows:
        roster = row['decision_state__selected_members'] or row['decision_state__participants'] or []
        models = sorted((p['provider'], p['model']) for p in roster if p.get('provider') and p.get('model'))
        single = bool(row['decision_state__direct_provider'])
        if single:
            people = row['decision_state__participants'] or []
            direct = row['decision_state__direct_participant']
            if direct:
                people = [p for p in people if p['id'] == direct]
            else:
                people = [p for p in people if p['provider'] == row['decision_state__direct_provider']]
            models = [(p['provider'], p['model']) for p in people]
            if len(models) != 1:
                continue
        if row['decision_state__solo_files'] is True:
            single = True
        if not models:
            continue
        mode = row['decision_state__discussion_mode']
        if mode not in ('quick', 'roundtable', 'deep'):
            mode = None
        key = row['workflow'], row['delivery_mode'], single, tuple(models), mode
        seconds = round((row['finished_at'] - row['created_at']).total_seconds())
        if key not in examples and seconds >= 0:
            entry = {'workflow': row['workflow'], 'mode': row['delivery_mode'], 'single': single, 'models': models,
                     'calls': row['calls_used'], 'seconds': seconds}
            if mode:
                entry['discussion_mode'] = mode
            token_usage = row['decision_state__token_usage']
            if isinstance(token_usage, dict) and type(token_usage.get('total_tokens')) is int and token_usage['total_tokens'] > 0:
                entry['total_tokens'] = token_usage['total_tokens']
            examples[key] = entry
    return list(examples.values())


@api('GET')
def capabilities(request):
    from .budget import budget_snapshot
    from .connections import ConnectionError
    from .team_config import team_summary
    from .user_connections import (resolve_personal_primary_connection, resolve_personal_team,
                                   user_uses_personal_keys)
    uses_personal = user_uses_personal_keys(request.user)
    if uses_personal:
        connection, verified = resolve_personal_primary_connection(request.user)
        catalog = capability_catalog(connection, verified_override=verified)
        try:
            personal_conns, verified_fps = resolve_personal_team(request.user)
            team = team_summary(personal_conns, verified_fingerprints=verified_fps, key_source='personal')
        except ConnectionError as exc:
            team = team_summary({}, verified_fingerprints=set(), key_source='personal')
            team['decision_hint'] = str(exc)
            team['notice'] = str(exc)
        budget = budget_snapshot(request.user, uses_server_key=False)
    else:
        connection = current_connection()
        catalog = capability_catalog(connection)
        team = team_summary()
        budget = RequestBudget.snapshot(request.user)
    return JsonResponse({'capabilities': catalog, 'connection': connection_summary(connection, catalog), 'team': team,
        'key_source': 'personal' if uses_personal else 'server',
        'hourly_budget': budget,
        'recent_round_usage': recent_round_usage(request.user),
        'material_tools': [
            {'id': 'document_text', 'name': '文档正文提取', 'status': 'available',
             'description': '在本机读取文本、DOCX 和 PDF 正文，扫描页和 PNG/JPG 截图可使用本机文字识别。'},
            {'id': 'public_page', 'name': '公开网页读取', 'status': 'available',
             'description': '按你提供的 HTTPS 链接读取公开文字正文并保留出处；不进行通用搜索或自动事实核验。'}],
        'release': {
        'stage': 'internal', 'label': '内部测试', 'public_ready': False,
        'blockers': (['通用对话真实任务验收待完成'] if catalog[0]['status'] != 'available' else []) + ['团队执行与多模态能力待交付',
                     '生产邮件、安全审查、备份恢复与服务区域验收待完成'],
        'policy': '内部测试 → 小范围公测 → 正式开放。已正式上线的能力向所有普通用户开放。',
    }})


@api('GET')
def release_readiness(request):
    """Admin-only read-only configuration check, not a release approval."""
    if not request.user.is_superuser:
        return JsonResponse({'error': '只有管理员可以查看上线准备。'}, status=403)
    from operations.readiness import build_release_report
    from .catalog import ALL_CAPABILITIES, IMPLEMENTED
    report = build_release_report(settings, os.environ,
                                  implemented_capabilities=IMPLEMENTED, required_capabilities=ALL_CAPABILITIES)
    return JsonResponse({'report': report})


def task_data(task):
    return {'id': str(task.id), 'goal': task.goal, 'status': task.status,
            'updated_at': task.updated_at.isoformat()}


@api('POST')
def transition(request, task_id):
    action = request.payload.get('action')
    targets = {'pause': ('paused', ['draft', 'waiting', 'running']), 'resume': ('waiting', ['paused'])}
    if action not in targets:
        return JsonResponse({'error': '不支持的任务操作。'}, status=400)
    status, sources = targets[action]
    with transaction.atomic():
        task = Task.objects.filter(id=task_id, owner=request.user, conversation__owner=request.user).first()
        if not task:
            return JsonResponse({'error': '任务不存在。'}, status=404)
        lock_conversation(request.user, task.conversation_id)
        updated = Task.objects.filter(id=task.id, status__in=sources).update(status=status, execution_id=None, updated_at=timezone.now())
        if not updated:
            return JsonResponse({'error': '当前任务状态不支持此操作，请刷新。'}, status=409)
        if action == 'pause':
            from .decision_lifecycle import invalidate_waiting_decisions
            invalidate_waiting_decisions(task.conversation, request.user, '任务已暂停，问题说明未继续。', status='paused')
            runs = TeamRun.objects.filter(task=task, status__in=['queued', 'running', 'awaiting_input'])
            for run in runs.filter(workflow='decision_v1'):
                decision = dict(run.decision_state)
                decision.pop('sources', None)
                decision['phase'] = 'paused'
                decision['stop_reason'] = '任务已暂停；已发出请求可能仍计费。'
                decision.setdefault('unresolved', []).append('本轮没有完成全部核验与回应。')
                TeamRun.objects.filter(pk=run.pk).update(decision_state=decision)
            AgentStep.objects.filter(run__in=runs, status='running').update(
                status='failed', error='任务已暂停，此步骤的迟到结果不会写入。', updated_at=timezone.now())
            AgentStep.objects.filter(run__in=runs, status='pending').update(status='skipped', updated_at=timezone.now())
            runs.update(status='paused', input_context=[], finished_at=timezone.now(), updated_at=timezone.now())
        TaskEvent.objects.create(task=task, kind=action, content=(
            '任务已暂停；已发送的模型请求可能仍在服务端处理，其结果不会自动写入。' if action == 'pause'
            else '已恢复为等待处理；不会自动发起模型调用。'))
        task.refresh_from_db()
    return JsonResponse({'task': task_data(task)})


@api('GET')
def artifacts(request, task_id):
    from .artifact_bundles import artifact_metadata
    task = Task.objects.filter(id=task_id, owner=request.user, conversation__owner=request.user).first()
    if not task:
        return JsonResponse({'error': '任务不存在。'}, status=404)
    return JsonResponse({'artifacts': [artifact_metadata(item)
        for item in Artifact.objects.filter(task=task, owner=request.user).order_by(
            '-updated_at', '-created_at', '-revision', '-id')]})


@api('GET')
def conversation_artifacts(request, conversation_id):
    from .artifact_bundles import artifact_metadata
    conversation = Conversation.objects.filter(id=conversation_id, owner=request.user).first()
    if not conversation:
        return JsonResponse({'error': '会话不存在。'}, status=404)
    items = Artifact.objects.filter(owner=request.user, task__owner=request.user,
                                     task__conversation=conversation).order_by(
                                         '-updated_at', '-created_at', '-revision', '-id')
    return JsonResponse({'artifacts': [artifact_metadata(item) for item in items]})


def owned_artifact(user, artifact_id):
    return Artifact.objects.filter(id=artifact_id, owner=user, task__owner=user,
                                   task__conversation__owner=user).first()


def attachment_response(content, filename, content_type='text/plain; charset=utf-8'):
    response = HttpResponse(content, content_type=content_type)
    safe_name = filename.replace('\r', '').replace('\n', '').replace('/', '_').replace('\\', '_')[:120]
    response['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(safe_name)}"
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'no-store'
    return response


@api('POST')
def office_export(request):
    """Format a confirmed text selection without running models or keeping a copy."""
    from .office.exports import MIME, FormatError, render
    fmt = request.payload.get('format')
    content = request.payload.get('content')
    plain = request.payload.get('plain', False)
    if (not isinstance(fmt, str) or fmt not in MIME or not isinstance(content, str)
            or not isinstance(plain, bool) or set(request.payload) - {'format', 'content', 'plain'}):
        return JsonResponse({'error': '请选择文件格式，并填写要导出的正文。'}, status=400)
    try:
        if fmt == 'XLSX':
            from .office.spreadsheet import pasted_table
            content = pasted_table(content)
        data, _ = render(fmt, content, plain=plain)
    except FormatError as error:
        return JsonResponse({'error': str(error)}, status=400)
    return attachment_response(data, '圆桌导出.' + fmt.lower(), MIME[fmt])


@api('GET')
def artifact_export(request, artifact_id, fmt):
    from .office.exports import MIME, FormatError, download_data
    from .bundles import BundleError
    artifact = owned_artifact(request.user, artifact_id)
    fmt = fmt.upper()
    if not artifact or fmt not in MIME:
        return JsonResponse({'error': '成果不存在。'}, status=404)
    try:
        name, data = download_data(artifact, fmt)
    except (BundleError, FormatError):
        return JsonResponse({'error': '没有可下载的对应版本或文件校验失败。'}, status=409)
    return attachment_response(data, name, MIME[fmt])


@api('GET')
def download(request, artifact_id):
    artifact = owned_artifact(request.user, artifact_id)
    if not artifact:
        return JsonResponse({'error': '成果不存在。'}, status=404)
    if artifact.kind == Artifact.Kind.BUNDLE:
        from .artifact_bundles import artifact_bundle
        from .bundles import BundleError, zip_bundle
        from .office.exports import FormatError, exported_files, download_data
        try:
            bundle = artifact_bundle(artifact)
            native = [download_data(artifact, e['format']) for e in exported_files(artifact)]
            return attachment_response(zip_bundle(bundle, native=native), artifact.name, 'application/zip')
        except (ProviderError, BundleError, FormatError):
            return JsonResponse({'error': '文件成果格式无效，无法安全下载，请重新生成。'}, status=409)
    from .published_reports import artifact_report
    return attachment_response(artifact_report(artifact), artifact.name)


@api('GET')
def artifact_detail(request, artifact_id):
    from .artifact_bundles import artifact_bundle, artifact_metadata
    from .bundles import BundleError
    artifact = owned_artifact(request.user, artifact_id)
    if not artifact:
        return JsonResponse({'error': '成果不存在。'}, status=404)
    detail = artifact_metadata(artifact)
    detail['summary'] = artifact.content
    detail['validation'] = artifact.validation
    detail['checks'] = artifact.validation.get('checks', []) if isinstance(artifact.validation, dict) else []
    detail['files'] = []
    if artifact.kind == Artifact.Kind.BUNDLE:
        try:
            bundle = artifact_bundle(artifact)
        except (ProviderError, BundleError):
            return JsonResponse({'error': '文件成果格式无效，无法安全预览，请重新生成。'}, status=409)
        detail['files'] = [{**item, 'index': index,
                            'url': f'/api/artifacts/{artifact.id}/files/{index}'}
                           for index, item in enumerate(bundle['files'])]
    else:
        from .published_reports import artifact_report
        detail['summary'] = detail['content'] = artifact_report(artifact)
    return JsonResponse({'artifact': detail})


@api('GET')
def artifact_file(request, artifact_id, index):
    from .artifact_bundles import artifact_bundle
    from .bundles import BundleError
    artifact = owned_artifact(request.user, artifact_id)
    if not artifact or artifact.kind != Artifact.Kind.BUNDLE:
        return JsonResponse({'error': '成果文件不存在。'}, status=404)
    try:
        bundle = artifact_bundle(artifact)
    except (ProviderError, BundleError):
        return JsonResponse({'error': '文件成果格式无效，无法安全下载，请重新生成。'}, status=409)
    if index < 0 or index >= len(bundle['files']):
        return JsonResponse({'error': '成果文件不存在。'}, status=404)
    item = bundle['files'][index]
    # The stored path is display/archive data only. It never touches a filesystem.
    return attachment_response(item['content'], item['path'].rsplit('/', 1)[-1])


@api('POST')
def brief(request, task_id):
    with transaction.atomic():
        task = Task.objects.filter(id=task_id, owner=request.user, conversation__owner=request.user).first()
        if not task:
            return JsonResponse({'error': '任务不存在。'}, status=404)
        content = '# 圆桌 · 需求记录\n\n这是已保存的用户需求记录，不是 AI 分析或执行成果。\n\n'
        content += f'当前状态：{task.status}\n\n'
        for item in Message.objects.filter(conversation=task.conversation, role='user', superseded_by__isnull=True).order_by('created_at'):
            content += f'## {item.created_at.isoformat()}\n\n{item.content}\n\n'
        artifact, _ = Artifact.objects.update_or_create(task=task, owner=request.user, name='需求记录.md', defaults={'content': content})
    return JsonResponse({'artifact': {'id': str(artifact.id), 'name': artifact.name,
                                     'url': f'/api/artifacts/{artifact.id}/download'}})


@api('POST')
def respond(request, conversation_id):
    conversation = Conversation.objects.filter(id=conversation_id, owner=request.user).first()
    if not conversation:
        return JsonResponse({'error': '会话不存在。'}, status=404)
    with transaction.atomic():
        from django.contrib.auth import get_user_model
        User = get_user_model()
        if not User.objects.filter(pk=request.user.pk, is_active=True).update(is_active=F('is_active')):
            return JsonResponse({'error': '账号不可用，请重新登录。'}, status=401)
        # All run entry points share the acceptance editor's write lock. The
        # legacy text reply cannot bypass an owner's saved acceptance cases.
        conversation = lock_conversation(request.user, conversation_id)
        if conversation.sources.filter(owner=request.user).exists():
            return JsonResponse({'error': '本会话包含参考资料，请使用团队协作入口核对资料后开始。',
                                 'code': 'sources_mode_required'}, status=400)
        if conversation.acceptance_cases:
            return JsonResponse({'error': '本会话已有输入输出验收用例，请使用按任务分工的多文件团队协作进行验收。需求和用例已保留。',
                                 'code': 'acceptance_mode_required'}, status=400)
        from .user_connections import resolve_personal_primary_connection, user_uses_personal_keys
        uses_server_key = not user_uses_personal_keys(request.user)
        if uses_server_key:
            connection = current_connection()
            is_available = chat_available(connection)
        else:
            connection, is_available = resolve_personal_primary_connection(request.user)
        if not is_available:
            return JsonResponse({'error': '通用对话尚未通过当前模型的全部验收。需求已保存，不会生成模拟回复。',
                                 'code': 'capability_pending'}, status=503)
        if request.payload.get('confirm_cost') is not True:
            return JsonResponse({'error': '请确认本次调用可能使用模型服务额度。'}, status=400)
        expected = request.payload.get('expected_connection')
        if not isinstance(expected, str) or not constant_time_compare(expected, connection_revision(connection)):
            return JsonResponse({'error': '模型连接已改变，请刷新连接状态并重新确认后再生成回复。',
                                 'code': 'connection_changed'}, status=409)
        from .budget import BudgetExceeded, consume_budget
        task = Task.objects.filter(conversation=conversation, owner=request.user,
                                   superseded_by_message__isnull=True).order_by('-created_at').first()
        if not task or task.status not in ('waiting', 'failed'):
            return JsonResponse({'error': '没有可处理的任务，或任务正在处理/已暂停。'}, status=409)
        from .answer_review import review_question
        if review_question(task):
            return JsonResponse({'error': '回答审查需要单独确认参与模型。', 'code': 'review_required'}, status=409)
        offer = delivery_format_offer(task.goal)
        if offer['requested_formats']:
            return unsupported_format_response(offer)
        try:
            consume_budget(request.user, 1, uses_server_key=uses_server_key)
        except BudgetExceeded as exc:
            return JsonResponse({'error': str(exc)}, status=429)
        execution_id = uuid.uuid4()
        changed = Task.objects.filter(id=task.id, status=task.status).update(status='running', execution_id=execution_id, updated_at=timezone.now())
        if not changed:
            return JsonResponse({'error': '任务已被处理，请刷新。'}, status=409)
        TaskEvent.objects.create(task=task, kind='model_requested', content='已请求通用对话模型；本次没有代码执行或联网工具。')
        from workspace.memory_rules import declines_history
        current_only = declines_history(task.goal)
        if current_only:
            context = [{'role': 'user', 'content': task.goal}]
        else:
            context = []
            for item in Message.objects.filter(conversation=conversation, role__in=['user', 'assistant'],
                                               superseded_by__isnull=True).order_by('created_at', 'id'):
                entry = {'role': item.role, 'content': item.content}
                if item.role == 'assistant' and item.provider_context:
                    entry['_provider_context'] = item.provider_context
                context.append(entry)

    usage = None

    def reply_response(payload, status=200):
        if usage:
            payload['usage'] = usage
        return JsonResponse(payload, status=status)

    def acceptance_changed():
        # Called inside a transaction holding the conversation lock. Keep a
        # paused/replaced execution intact and never preserve an untested reply.
        reason = '验收用例已改变，旧文字回复已停止；请使用按任务分工的多文件团队协作，未写入本次结果。'
        if Task.objects.filter(id=task.id, status='running', execution_id=execution_id).update(
                status='failed', execution_id=None, updated_at=timezone.now()):
            TaskEvent.objects.create(task=task, kind='error', content=reason)
        return reply_response({'error': reason, 'code': 'acceptance_changed'}, status=409)

    with transaction.atomic():
        current_conversation = lock_conversation(request.user, conversation_id)
        if current_conversation.acceptance_cases:
            return acceptance_changed()
        if not Task.objects.filter(id=task.id, status='running', execution_id=execution_id).exists():
            return JsonResponse({'error': '任务已暂停或结束，未发起本次模型请求。'}, status=409)
    try:
        from workspace.personal_memory import memory_context
        style_chat = None if current_only else conversation_id
        with usage_tracking() as tracker, memory_context(request.user.pk, context[-1]['content'], style_chat,
                                                       paused=current_only):
            content = generate_reply(context, connection=connection)
            usage = getattr(content, 'usage', None)
    except ProviderError as error:
        usage = tracker.snapshot()
        if usage:
            usage.pop('calls_with_usage')
        with transaction.atomic():
            if Task.objects.filter(id=task.id, status='running', execution_id=execution_id).update(status='failed', execution_id=None, updated_at=timezone.now()):
                TaskEvent.objects.create(task=task, kind='error', content=str(error))
        return reply_response({'error': str(error)}, status=502)
    if uses_server_key:
        current = current_connection()
        still_ready = chat_available(current)
    else:
        current, still_ready = resolve_personal_primary_connection(request.user)
    if current.fingerprint != connection.fingerprint or not still_ready:
        with transaction.atomic():
            if Task.objects.filter(id=task.id, status='running', execution_id=execution_id).update(status='failed', execution_id=None, updated_at=timezone.now()):
                TaskEvent.objects.create(task=task, kind='error', content='模型连接或验收状态已改变，本次结果未保存；服务方可能已计费。请确认连接后再试。')
        return reply_response({'error': '模型连接或验收状态已改变，本次结果未保存；服务方可能已计费。'}, status=409)
    with transaction.atomic():
        current_conversation = lock_conversation(request.user, conversation_id)
        if current_conversation.acceptance_cases:
            return acceptance_changed()
        # Atomic status claim ensures a pause while the provider ran wins over late results.
        changed = Task.objects.filter(id=task.id, status='running', execution_id=execution_id).update(status='completed', execution_id=None, updated_at=timezone.now())
        if not changed:
            return reply_response({'error': '任务已暂停或结束，本次模型结果未写入。'}, status=409)
        message = Message.objects.create(conversation=conversation, role='assistant', content=str(content),
                                         provider_context=getattr(content, 'continuation', ''))
        Artifact.objects.create(task=task, owner=request.user, name='圆桌回复.md', content=content)
        TaskEvent.objects.create(task=task, kind='completed', content='本轮文字回复已保存。尚未验收用户的整体目标，没有执行额外工具。')
        conversation.updated_at = timezone.now()
        conversation.save(update_fields=['updated_at'])
        task.refresh_from_db()
    return reply_response({'message': {'id': str(message.id), 'role': 'assistant', 'content': content},
                           'task': task_data(task)})
