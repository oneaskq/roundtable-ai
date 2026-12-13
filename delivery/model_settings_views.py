"""Owner-scoped web APIs for managing personal BYOK keys and team mode."""
import json
from functools import wraps

from django.conf import settings
from django.db import IntegrityError, OperationalError, transaction
from django.http import JsonResponse
from django.utils import timezone

from accounts.attempts import attempt_key, blocked, count_attempt
from .connections import ConnectionError, ENDPOINTS, ProviderConnection
from .models import UserProviderConnection, UserTeamConfig
from .provider import ProviderError, list_models
from .team_config import team_summary
from .user_connections import (
    PROVIDER_METADATA,
    auto_routes_from_providers,
    build_user_connection,
    encrypt_api_key,
    mask_api_key,
    resolve_personal_team,
    selected_providers_from_routes,
    serialize_user_connection,
    user_connection_verified,
    user_team_mode,
    probe_user_connection,
)


def _api(*methods):
    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse({'error': '请先登录。'}, status=401)
            if request.method not in methods:
                response = JsonResponse({'error': '请求方式不支持。'}, status=405)
                response['Allow'] = ', '.join(methods)
                return response
            try:
                if request.method in ('POST', 'PUT', 'PATCH'):
                    if len(request.body) > 32768:
                        return JsonResponse({'error': '提交内容过长。'}, status=413)
                    request.payload = json.loads(request.body or b'{}')
                    if not isinstance(request.payload, dict):
                        raise ValueError
                else:
                    request.payload = {}
                return view(request, *args, **kwargs)
            except (ValueError, UnicodeDecodeError):
                return JsonResponse({'error': '请求内容格式无效。'}, status=400)
            except IntegrityError:
                return JsonResponse({'error': '配置状态已变化，请刷新后重试。'}, status=409)
            except OperationalError:
                return JsonResponse({'error': '记录暂时无法更新，请稍后重试。'}, status=503)
        return wrapped
    return decorate


def _settings_payload(user):
    mode = user_team_mode(user)
    config = UserTeamConfig.objects.filter(owner=user).first()
    records = list(UserProviderConnection.objects.filter(owner=user).order_by('provider'))
    serialized = [serialize_user_connection(rec) for rec in records]
    verified_providers = [item['provider'] for item in serialized if item['verified']]
    routes = config.routes if config and isinstance(config.routes, dict) else {}
    selected = [p for p in selected_providers_from_routes(routes) if p in verified_providers]
    if len(selected) < 2 and len(verified_providers) >= 2:
        selected = verified_providers[:3]

    server = {} if settings.INVITED_TRIAL else team_summary()
    personal_ready = False
    personal_hint = ''
    try:
        personal_conns, verified_fps = resolve_personal_team(user)
        personal_summary = team_summary(
            personal_conns, verified_fingerprints=verified_fps, key_source='personal',
        )
        personal_ready = bool(personal_summary.get('decision_ready'))
        personal_hint = personal_summary.get('decision_hint', '')
    except ConnectionError as exc:
        personal_hint = str(exc)

    return {
        'mode': mode,
        'personal_only': settings.INVITED_TRIAL,
        'server_available': bool(server.get('decision_ready')),
        'server_members': [
            {
                'provider': m.get('provider', ''),
                'provider_label': m.get('provider_label', ''),
                'model': m.get('model', ''),
                'ready': bool(m.get('ready')),
            }
            for m in server.get('members', [])
        ],
        'providers': PROVIDER_METADATA,
        'connections': serialized,
        'selected_providers': selected,
        'routes': routes,
        'personal_ready_count': len(verified_providers),
        'personal_team_ready': personal_ready,
        'personal_hint': personal_hint,
    }


@_api('GET')
def model_settings(request):
    return JsonResponse(_settings_payload(request.user))


@_api('POST')
def save_user_connection_view(request):
    provider = request.payload.get('provider', '')
    model = request.payload.get('model', '')
    raw_key = request.payload.get('api_key', '')
    service_region = request.payload.get('service_region', '')
    service_platform = request.payload.get('service_platform', '')
    reasoning_effort = request.payload.get('reasoning_effort', '')

    if not isinstance(provider, str) or provider not in ENDPOINTS:
        return JsonResponse({'error': '请选择已支持的模型服务商。'}, status=400)
    if not isinstance(model, str) or not model.strip():
        return JsonResponse({'error': '请填写模型名称。'}, status=400)
    if not isinstance(raw_key, str):
        return JsonResponse({'error': 'API 密钥格式无效。'}, status=400)
    if not isinstance(service_region, str) or not isinstance(service_platform, str) or not isinstance(reasoning_effort, str):
        return JsonResponse({'error': '连接参数格式无效。'}, status=400)

    provider = provider.strip()
    model = model.strip()
    raw_key = raw_key.strip()
    service_platform = service_platform.strip() if provider == 'qwen' else ''
    service_region = service_region.strip() or ('cn-beijing' if provider == 'qwen' else 'local-development')
    reasoning_effort = reasoning_effort.strip()

    with transaction.atomic():
        record = UserProviderConnection.objects.select_for_update().filter(
            owner=request.user, provider=provider
        ).first()
        if raw_key:
            api_key = raw_key
        elif record is not None:
            try:
                api_key = build_user_connection(record).api_key
            except ConnectionError as exc:
                return JsonResponse({'error': str(exc)}, status=400)
        else:
            return JsonResponse({'error': '请填写 API 密钥。'}, status=400)

        try:
            connection = ProviderConnection(
                provider=provider,
                model=model,
                api_key=api_key,
                service_region=service_region,
                reasoning_effort=reasoning_effort,
                service_platform=service_platform,
            )
        except ConnectionError as exc:
            return JsonResponse({'error': str(exc)}, status=400)

        if provider == 'qwen':
            from .provider import QWEN_TEXT_MODELS
            if connection.model not in QWEN_TEXT_MODELS:
                return JsonResponse({'error': '当前千问仅支持列表内已适配的文字模型，请从列表中选择。'}, status=400)

        keep_verified = (
            record is not None
            and record.verified_fingerprint == connection.fingerprint
            and user_connection_verified(record)
        )
        defaults = {
            'model': connection.model,
            'encrypted_api_key': encrypt_api_key(connection.api_key),
            'key_hint': mask_api_key(connection.api_key),
            'service_region': connection.service_region,
            'reasoning_effort': connection.reasoning_effort,
            'service_platform': connection.service_platform,
            'connection_fingerprint': connection.fingerprint,
            'verified_fingerprint': record.verified_fingerprint if keep_verified else '',
            'verified_at': record.verified_at if keep_verified else None,
        }
        if record is None:
            record = UserProviderConnection.objects.create(owner=request.user, provider=provider, **defaults)
        else:
            for field, val in defaults.items():
                setattr(record, field, val)
            record.save()

    return JsonResponse({
        'connection': serialize_user_connection(record),
        'settings': _settings_payload(request.user),
    }, status=200)


@_api('DELETE')
def delete_user_connection_view(request, provider):
    if provider not in ENDPOINTS:
        return JsonResponse({'error': '不支持的模型服务商。'}, status=400)
    with transaction.atomic():
        deleted, _ = UserProviderConnection.objects.filter(owner=request.user, provider=provider).delete()
        if not deleted:
            return JsonResponse({'error': '未找到该服务商的个人配置。'}, status=404)
        config = UserTeamConfig.objects.select_for_update().filter(owner=request.user).first()
        if config and isinstance(config.routes, dict) and provider in config.routes.values():
            remaining = [
                rec.provider for rec in UserProviderConnection.objects.filter(owner=request.user).order_by('provider')
                if user_connection_verified(rec)
            ]
            if len(remaining) >= 2:
                config.routes = auto_routes_from_providers(remaining[:3])
            else:
                config.routes = {}
                if settings.INVITED_TRIAL:
                    config.mode = UserTeamConfig.MODE_PERSONAL
                elif config.mode == UserTeamConfig.MODE_PERSONAL:
                    config.mode = UserTeamConfig.MODE_SERVER
            config.save(update_fields=['mode', 'routes', 'updated_at'])
    return JsonResponse({'ok': True, 'settings': _settings_payload(request.user)})


@_api('POST')
def verify_user_connection_view(request, provider):
    if provider not in ENDPOINTS:
        return JsonResponse({'error': '不支持的模型服务商。'}, status=400)
    if request.payload.get('confirm_cost') is not True:
        return JsonResponse({'error': '请确认发起 1 次测试请求（使用你自己的服务商额度）。'}, status=400)
    throttle = attempt_key('user-model-verify', str(request.user.pk))
    if blocked(throttle, 15):
        return JsonResponse({'error': '测试过于频繁，请 15 分钟后再试。'}, status=429)
    count_attempt(throttle)
    record = UserProviderConnection.objects.filter(owner=request.user, provider=provider).first()
    if not record:
        return JsonResponse({'error': '请先保存该服务商的密钥与模型名称。'}, status=404)
    # The provider request can outlive a key rotation. Publish its result only
    # while the exact connection that was tested is still selected for this row.
    provider_error = None
    try:
        sample_chars = probe_user_connection(record)
    except ConnectionError as exc:
        return JsonResponse({'error': str(exc)}, status=502)
    except ProviderError as exc:
        provider_error = str(exc)

    with transaction.atomic():
        current = UserProviderConnection.objects.select_for_update().filter(
            pk=record.pk, connection_fingerprint=record.connection_fingerprint,
        ).first()
        if current is None:
            return JsonResponse({'error': '测试期间连接配置已改变，请重新测试。'}, status=409)
        if provider_error is not None:
            current.verified_fingerprint = ''
            current.verified_at = None
            current.save(update_fields=['verified_fingerprint', 'verified_at', 'updated_at'])
            return JsonResponse({'error': provider_error}, status=502)

        current.verified_fingerprint = current.connection_fingerprint
        current.verified_at = timezone.now()
        current.save(update_fields=['verified_fingerprint', 'verified_at', 'updated_at'])
        verified_providers = [
            rec.provider for rec in UserProviderConnection.objects.filter(owner=request.user).order_by('provider')
            if user_connection_verified(rec)
        ]
        if len(verified_providers) >= 2:
            config, _ = UserTeamConfig.objects.select_for_update().get_or_create(owner=request.user)
            current_selected = [p for p in selected_providers_from_routes(config.routes) if p in verified_providers]
            if len(current_selected) < 2:
                config.routes = auto_routes_from_providers(verified_providers[:3])
                config.save(update_fields=['routes', 'updated_at'])

        return JsonResponse({
            'verified': True, 'verified_at': current.verified_at.isoformat(), 'sample_chars': sample_chars,
            'connection': serialize_user_connection(current),
            'settings': _settings_payload(request.user),
        })


@_api('POST')
def discover_user_models_view(request):
    provider = request.payload.get('provider', '')
    raw_key = request.payload.get('api_key', '')
    if not isinstance(provider, str) or provider not in ENDPOINTS:
        return JsonResponse({'error': '请选择已支持的模型服务商。'}, status=400)
    if provider == 'qwen':
        from .provider import QWEN_TEXT_MODELS
        return JsonResponse({'models': sorted(QWEN_TEXT_MODELS), 'source': 'supported_catalog'})
    if not isinstance(raw_key, str):
        return JsonResponse({'error': 'API 密钥格式无效。'}, status=400)
    throttle = attempt_key('user-model-list', str(request.user.pk))
    if blocked(throttle, 15):
        return JsonResponse({'error': '读取模型列表过于频繁，请 15 分钟后再试。'}, status=429)
    count_attempt(throttle)

    api_key = raw_key.strip()
    if not api_key:
        existing = UserProviderConnection.objects.filter(owner=request.user, provider=provider).first()
        if existing is None:
            return JsonResponse({'error': '请先填写 API 密钥后再读取模型列表。'}, status=400)
        try:
            api_key = build_user_connection(existing).api_key
        except ConnectionError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
    try:
        connection = ProviderConnection(provider=provider, model='', api_key=api_key, service_region='local-development')
        models = list_models(connection)
    except (ConnectionError, ProviderError) as exc:
        return JsonResponse({'error': str(exc)}, status=502)
    return JsonResponse({'models': models[:200], 'source': 'provider_api'})


@_api('POST')
def update_user_team_view(request):
    mode = request.payload.get('mode', '')
    if settings.INVITED_TRIAL and mode != UserTeamConfig.MODE_PERSONAL:
        return JsonResponse({'error': '受邀试用仅支持你自己的 API 密钥。'}, status=403)
    selected = request.payload.get('selected_providers')
    if mode not in (UserTeamConfig.MODE_SERVER, UserTeamConfig.MODE_PERSONAL):
        return JsonResponse({'error': '请选择「服务器默认」或「使用我自己的密钥」。'}, status=400)

    with transaction.atomic():
        config, _ = UserTeamConfig.objects.select_for_update().get_or_create(owner=request.user)
        if mode == UserTeamConfig.MODE_SERVER:
            config.mode = UserTeamConfig.MODE_SERVER
            config.save(update_fields=['mode', 'updated_at'])
        else:
            verified = [
                rec.provider for rec in UserProviderConnection.objects.filter(owner=request.user).order_by('provider')
                if user_connection_verified(rec)
            ]
            if selected is None:
                chosen = [p for p in selected_providers_from_routes(config.routes) if p in verified]
                if len(chosen) < 2:
                    chosen = verified[:3]
            else:
                if (not isinstance(selected, list) or not 2 <= len(selected) <= 3
                        or any(not isinstance(item, str) for item in selected)
                        or len(set(selected)) != len(selected)):
                    return JsonResponse({'error': '请选择 2 至 3 个不同的已连通服务商。'}, status=400)
                chosen = selected
            if len(chosen) < 2 or any(item not in verified for item in chosen):
                return JsonResponse({'error': '请先配置并测试通过至少 2 个不同服务商，再切换到自己的密钥。'}, status=400)
            try:
                config.routes = auto_routes_from_providers(chosen)
            except ConnectionError as exc:
                return JsonResponse({'error': str(exc)}, status=400)
            config.mode = UserTeamConfig.MODE_PERSONAL
            config.save(update_fields=['mode', 'routes', 'updated_at'])

    return JsonResponse({'ok': True, 'settings': _settings_payload(request.user)})
