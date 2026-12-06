"""Per-user encrypted BYOK provider connections and team resolution.

Server-default configuration remains the default for every account. Users can
optionally save, test, and enable their own provider keys in the web UI; when
personal mode is active, calls use only their keys and do not consume the
server's shared global hourly budget.
"""
from cryptography.fernet import InvalidToken
from django.utils import timezone

from .connections import ConnectionError, ENDPOINTS, ProviderConnection, QWEN_REGIONS, _cipher
from .models import UserProviderConnection, UserTeamConfig
from .provider import ProviderError, QWEN_TEXT_MODELS, generate_reply
from .team_config import ROLES


PROVIDER_METADATA = (
    {
        'id': 'deepseek',
        'label': 'DeepSeek',
        'supports_model_list': True,
        'default_model': 'deepseek-chat',
        'default_region': 'cn',
        'hint': '填写 DeepSeek 开放平台的 API 密钥和模型名称（如 deepseek-chat）。',
    },
    {
        'id': 'kimi',
        'label': 'Kimi',
        'supports_model_list': True,
        'default_model': 'kimi-k2.5',
        'default_region': 'cn',
        'hint': '填写 Moonshot / Kimi 平台的 API 密钥和模型名称。',
    },
    {
        'id': 'qwen',
        'label': '千问',
        'supports_model_list': False,
        'default_model': 'qwen3.7-plus',
        'default_region': 'cn-beijing',
        'regions': QWEN_REGIONS,
        'platforms': (
            {'id': 'bailian', 'label': '阿里云百炼（华北2·北京）'},
            {'id': 'qwencloud', 'label': 'QwenCloud（按量付费）'},
        ),
        'supported_models': sorted(QWEN_TEXT_MODELS),
        'hint': '选择创建密钥时对应的平台与地区（百炼仅支持北京），再填写模型名。',
    },
    {
        'id': 'gateway',
        'label': 'AI Gateway',
        'supports_model_list': True,
        'default_model': '',
        'default_region': 'global',
        'hint': '填写 Vercel AI Gateway 密钥与模型名称。',
    },
)


def mask_api_key(api_key):
    if not isinstance(api_key, str) or len(api_key) < 8:
        return '****'
    return '****' + api_key[-4:]


def encrypt_api_key(api_key):
    return _cipher().encrypt(api_key.encode('utf-8')).decode('ascii')


def decrypt_api_key(encrypted_api_key):
    if not isinstance(encrypted_api_key, str) or not encrypted_api_key:
        raise ConnectionError('个人模型密钥无法读取，请重新填写。')
    try:
        return _cipher().decrypt(encrypted_api_key.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError, UnicodeError):
        raise ConnectionError('个人模型密钥无法解密，请重新填写。') from None


def build_user_connection(record):
    api_key = decrypt_api_key(record.encrypted_api_key)
    return ProviderConnection(
        provider=record.provider,
        model=record.model,
        api_key=api_key,
        service_region=record.service_region,
        reasoning_effort=record.reasoning_effort,
        service_platform=record.service_platform,
    )


def user_connection_verified(record):
    return bool(
        record
        and record.verified_fingerprint
        and record.verified_at
        and record.verified_fingerprint == record.connection_fingerprint
        and record.verified_at <= timezone.now()
    )


def serialize_user_connection(record):
    label = (
        '千问 · 阿里云百炼' if record.provider == 'qwen' and record.service_platform == 'bailian'
        else '千问 · QwenCloud' if record.provider == 'qwen'
        else {'deepseek': 'DeepSeek', 'kimi': 'Kimi', 'gateway': 'AI Gateway'}.get(record.provider, record.provider)
    )
    return {
        'provider': record.provider,
        'provider_label': label,
        'model': record.model,
        'key_hint': record.key_hint or '****',
        'service_region': record.service_region,
        'service_platform': record.service_platform,
        'reasoning_effort': record.reasoning_effort,
        'verified': user_connection_verified(record),
        'verified_at': record.verified_at.isoformat() if record.verified_at and user_connection_verified(record) else None,
        'updated_at': record.updated_at.isoformat(),
    }


def auto_routes_from_providers(providers):
    """Map 2 or 3 distinct provider IDs onto the five internal team roles."""
    ordered = list(dict.fromkeys(providers))
    if len(ordered) < 2 or len(ordered) > 3 or any(p not in ENDPOINTS for p in ordered):
        raise ConnectionError('请选择 2 至 3 个不同的已支持服务商组成圆桌。')
    first, second = ordered[0], ordered[1]
    third = ordered[2] if len(ordered) == 3 else first
    return {
        'proposer': first,
        'challenger': second,
        'reviewer': third,
        'synthesizer': first,
        'verifier': second,
    }


def selected_providers_from_routes(routes):
    if not isinstance(routes, dict):
        return []
    seen = []
    for role, _label in ROLES:
        provider = routes.get(role)
        if isinstance(provider, str) and provider in ENDPOINTS and provider not in seen:
            seen.append(provider)
    return seen


def user_team_mode(user):
    if not user or not getattr(user, 'is_authenticated', False):
        return UserTeamConfig.MODE_SERVER
    config = UserTeamConfig.objects.filter(owner=user).only('mode').first()
    return config.mode if config and config.mode == UserTeamConfig.MODE_PERSONAL else UserTeamConfig.MODE_SERVER


def user_uses_personal_keys(user):
    return user_team_mode(user) == UserTeamConfig.MODE_PERSONAL


def resolve_personal_team(user):
    """Resolve the 5-role dict strictly from `user`'s own saved connections.

    Returns (connections_by_role, verified_fingerprints_set). Never falls back to
    server-shared keys when personal mode is selected.
    """
    config = UserTeamConfig.objects.filter(owner=user).first()
    records = {rec.provider: rec for rec in UserProviderConnection.objects.filter(owner=user)}
    routes = config.routes if config and isinstance(config.routes, dict) else {}
    if set(routes) != {role for role, _ in ROLES}:
        verified_providers = [p for p, rec in records.items() if user_connection_verified(rec)]
        if len(verified_providers) >= 2:
            routes = auto_routes_from_providers(verified_providers[:3])
        else:
            raise ConnectionError('请先在「模型与密钥」中配置并测试至少 2 个不同服务商，或切回服务器默认模型。')
    resolved = {}
    decrypted = {}
    verified_fingerprints = set()
    for role, _label in ROLES:
        provider = routes.get(role, '')
        record = records.get(provider)
        if record is None:
            raise ConnectionError(f'你的个人圆桌指定的 {provider or "未选择"} 尚未保存密钥，请先完成配置或切回服务器默认模型。')
        if provider not in decrypted:
            connection = build_user_connection(record)
            decrypted[provider] = connection
            if user_connection_verified(record) and connection.fingerprint == record.connection_fingerprint:
                verified_fingerprints.add(connection.fingerprint)
        resolved[role] = decrypted[provider]
    return resolved, verified_fingerprints


def resolve_personal_primary_connection(user):
    """Return (ProviderConnection, is_verified) for single-model endpoints in personal mode."""
    records = {rec.provider: rec for rec in UserProviderConnection.objects.filter(owner=user)}
    config = UserTeamConfig.objects.filter(owner=user).first()
    preferred = []
    if config and isinstance(config.routes, dict):
        preferred.extend(selected_providers_from_routes(config.routes))
    preferred.extend(p for p in records if p not in preferred)
    for provider in preferred:
        record = records.get(provider)
        if record is not None:
            conn = build_user_connection(record)
            return conn, user_connection_verified(record) and conn.fingerprint == record.connection_fingerprint
    return ProviderConnection(provider='', model='', api_key=''), False


def verify_user_connection(record):
    """Run one explicit, bounded streaming check against the user's saved key."""
    connection = build_user_connection(record)
    if not connection.configured:
        raise ConnectionError('请先填写完整的服务商、模型名称和密钥。')
    try:
        reply = generate_reply(
            [{'role': 'user', 'content': '请只回复“已连通”三个字，不要附加其他内容。'}],
            connection=connection,
            max_output_tokens=64,
            on_text=lambda _fragment: None,
            include_memories=False,
        )
    except ProviderError:
        if record.verified_fingerprint:
            record.verified_fingerprint = ''
            record.verified_at = None
            record.save(update_fields=['verified_fingerprint', 'verified_at', 'updated_at'])
        raise
    now = timezone.now()
    record.connection_fingerprint = connection.fingerprint
    record.verified_fingerprint = connection.fingerprint
    record.verified_at = now
    record.save(update_fields=['connection_fingerprint', 'verified_fingerprint', 'verified_at', 'updated_at'])
    return {
        'verified': True,
        'verified_at': now.isoformat(),
        'sample_chars': len(str(reply).strip()),
    }
