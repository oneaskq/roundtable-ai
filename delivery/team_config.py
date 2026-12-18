"""Role routing for the local text team; reading configuration never calls a provider."""
import json
import os
from pathlib import Path
import tempfile

from django.conf import settings
from django.utils.crypto import salted_hmac

from .catalog import chat_available, connection_revision
from .connections import ConnectionError, get_connection, load_named_connection


ROLES = (
    ('proposer', '方案成员'),
    ('challenger', '独立提案成员'),
    ('reviewer', '交叉审查成员'),
    ('synthesizer', '综合交付成员'),
    ('verifier', '最终核验成员'),
)
SOURCES = ('current', 'deepseek', 'kimi', 'gateway', 'qwen')
FLOW_VERSION = 'team-decision-v1-group-chat-v10'
MAX_CALLS = 5
MODE_MAX_CALLS = {'text': 5, 'files': 7}
ADAPTIVE_MODE_MAX_CALLS = {'text': 8, 'files': 10}
DECISION_MAX_CALLS = 14
FILE_EXTRA_ROLES = (('repair', '修订成员'), ('recheck', '再次核验成员'))
MAX_OUTPUT_TOKENS = 4096
MAX_ROUTING_BYTES = 8192


def file_review_roles(connections):
    """Prefer two different non-author models, strictly within the selected roster."""
    def identity(role):
        member = connections[role]
        return member.provider, member.model
    seen = {identity('synthesizer')}
    roles = []
    for role in ('verifier', 'reviewer', 'challenger', 'proposer'):
        if identity(role) not in seen:
            seen.add(identity(role))
            roles.append(role)
            if len(roles) == 2:
                break
    return tuple(roles) or ('verifier',)


def routing_path():
    return Path(getattr(settings, 'TEAM_ROUTING_PATH', Path(settings.DATA_DIR) / 'team-routing.json'))


def validate_routes(routes):
    if not isinstance(routes, dict) or set(routes) - {role for role, _ in ROLES}:
        raise ConnectionError('团队角色配置无效，请重新配置。')
    if any(not isinstance(source, str) or source not in SOURCES for source in routes.values()):
        raise ConnectionError('团队成员必须选择当前连接或已支持的命名连接。')
    return {role: routes.get(role, 'current') for role, _ in ROLES}


def load_routes():
    override = getattr(settings, 'TEAM_ROLE_CONNECTIONS', None)
    if override is not None:
        return validate_routes(override)
    try:
        with routing_path().open('rb') as stream:
            raw = stream.read(MAX_ROUTING_BYTES + 1)
    except FileNotFoundError:
        return validate_routes({})
    except OSError:
        raise ConnectionError('无法读取本地团队配置。') from None
    try:
        if len(raw) > MAX_ROUTING_BYTES:
            raise ValueError
        document = json.loads(raw)
        if not isinstance(document, dict) or set(document) != {'version', 'roles'} or document['version'] != 1:
            raise ValueError
        return validate_routes(document['roles'])
    except (ValueError, TypeError, RecursionError):
        raise ConnectionError('本地团队配置格式无效，请重新配置。') from None


def resolve_team(routes=None):
    routes = load_routes() if routes is None else validate_routes(routes)
    connections = {}
    result = {}
    for role, _ in ROLES:
        source = routes[role]
        if source not in connections:
            connection = get_connection() if source == 'current' else load_named_connection(source)
            if connection is None:
                raise ConnectionError(f'团队指定的 {source} 连接尚未保存，请先配置该服务。')
            connections[source] = connection
        result[role] = connections[source]
    return result


def resolve_team_for_owner(owner, *, key_source):
    """Return (connections, uses_server_key, verified_fingerprints)."""
    from .user_connections import resolve_personal_team, user_uses_personal_keys
    if key_source != 'personal':
        return resolve_team(), True, None
    if not user_uses_personal_keys(owner):
        raise ConnectionError('已切换回服务器默认模型，请刷新后重新开始。')
    connections, verified = resolve_personal_team(owner)
    return connections, False, verified


def summary_for_owner(connections, uses_server_key, verified_fingerprints):
    if uses_server_key:
        return team_summary(connections)
    return team_summary(connections, verified_fingerprints=verified_fingerprints, key_source='personal')


def run_team_context(run):
    key_source = run.decision_state.get('key_source') or 'server'
    configured, uses_server_key, verified_fingerprints = resolve_team_for_owner(run.task.owner, key_source=key_source)
    selected = run.decision_state.get('selected_members')
    if selected is None:
        return configured, uses_server_key, verified_fingerprints
    return select_team(configured, [member['id'] for member in selected]), uses_server_key, verified_fingerprints


def team_revision(connections):
    if set(connections) != {role for role, _ in ROLES}:
        raise ConnectionError('团队成员配置不完整，请重新配置。')
    if not all(connection.configured for connection in connections.values()):
        return ''
    from .execution import policy_fingerprint
    identity = {'flow_version': FLOW_VERSION, 'max_calls': MAX_CALLS, 'delivery_modes': MODE_MAX_CALLS,
                'adaptive_modes': ADAPTIVE_MODE_MAX_CALLS, 'decision_max_calls': DECISION_MAX_CALLS,
                'execution_policy': policy_fingerprint(),
                'max_output_tokens': MAX_OUTPUT_TOKENS,
                'roles': {role: connections[role].fingerprint for role, _ in ROLES}}
    return salted_hmac('roundtable.public-team-version', json.dumps(identity, sort_keys=True),
                       algorithm='sha256').hexdigest()


def member_info(connection):
    return {'id': connection_revision(connection), 'provider': connection.provider,
            'provider_label': connection.provider_label, 'model': connection.model}


def select_team(connections, member_ids):
    """Retain matching role assignments and fill vacant roles only from the consented roster."""
    by_id = {connection_revision(c): c for c in connections.values() if c.configured}
    if any(member_id not in by_id for member_id in member_ids):
        raise ConnectionError('选定的模型连接已改变，请刷新后重新选择。')
    selected = [by_id[member_id] for member_id in member_ids]
    if len(selected) == 1:
        # A direct reply has no peers. Preserve the shape for worker rechecks.
        return {role: selected[0] for role, _ in ROLES}
    selected_fingerprints = {member.fingerprint for member in selected}
    assigned = {role: c for role, c in connections.items() if c.fingerprint in selected_fingerprints}
    paired = {'proposer': 'challenger', 'challenger': 'proposer',
              'synthesizer': 'verifier', 'verifier': 'synthesizer'}
    for role, _ in ROLES:
        if role not in assigned:
            peer = assigned.get(paired.get(role))
            assigned[role] = next(c for c in selected if peer is None or c.fingerprint != peer.fingerprint)
    return assigned


def team_summary(connections=None, *, verified_fingerprints=None, key_source='server'):
    try:
        connections = resolve_team() if connections is None else connections
        revision = team_revision(connections)
        # Repeated roles on one connection share the same acceptance result.
        readiness = {}
        roles, members = [], []
        for role, label in ROLES:
            connection = connections[role]
            if connection.fingerprint not in readiness:
                readiness[connection.fingerprint] = (
                    connection.fingerprint in verified_fingerprints
                    if verified_fingerprints is not None
                    else chat_available(connection)
                )
                if connection.configured:
                    members.append({**member_info(connection), 'ready': readiness[connection.fingerprint]})
            roles.append({'role': role, 'label': label, 'provider': connection.provider, 'provider_label': connection.provider_label,
                          'model': connection.model, 'ready': readiness[connection.fingerprint]})
        configured = all(connection.configured for connection in connections.values())
        available = configured and all(item['ready'] for item in roles)
        ready_count = sum(bool(ready) for ready in readiness.values())
        decision_ready = available and ready_count >= 2
        personal = key_source == 'personal'
        quick_ready = bool(revision and ready_count)
        if decision_ready:
            decision_hint = ''
        elif quick_ready and ready_count == 1:
            decision_hint = '已有 1 个模型可用。可用 Low 快速回答或制作文件，选择至少 2 个模型后可讨论。'
        elif quick_ready:
            decision_hint = '部分模型未就绪，可选择其余已通过测试的模型。'
        elif personal:
            decision_hint = '请先在「模型与密钥」中测试一个服务商，或切回默认模型。'
        else:
            decision_hint = '请先配置并验收至少一个模型。'
        source = '使用自己的 API 密钥，由服务商向你计费。' if personal else '使用服务器默认模型。'
        notice = source + (decision_hint or (
            f'快速回答只调用 1 次，文字讨论最多 {DECISION_MAX_CALLS} 次，'
            f'文件任务最多 {ADAPTIVE_MODE_MAX_CALLS["files"]} 次。'))
        return {'configured': configured, 'decision_ready': decision_ready, 'quick_ready': quick_ready,
                'solo_files': True,
                'key_source': key_source,
                'members': members, 'default_member_ids': [m['id'] for m in members if m['ready']][:3],
                'ready_connections': ready_count, 'decision_hint': decision_hint,
                'readiness': 'available' if available else 'pending' if configured else 'unconfigured',
                'revision': revision, 'roles': roles, 'max_calls': MAX_CALLS,
                'delivery_modes': [{'id': key, 'max_calls': value} for key, value in MODE_MAX_CALLS.items()],
                'default_workflow': 'decision_v1', 'decision_max_calls': DECISION_MAX_CALLS,
                'adaptive_modes': [{'id': key, 'max_calls': value} for key, value in ADAPTIVE_MODE_MAX_CALLS.items()],
                'max_output_tokens': MAX_OUTPUT_TOKENS,
                'notice': notice}
    except ConnectionError as error:
        return {'configured': False, 'readiness': 'pending', 'revision': '', 'decision_ready': False, 'quick_ready': False,
                'key_source': key_source, 'members': [], 'default_member_ids': [],
                'decision_hint': str(error),
                'delivery_modes': [{'id': key, 'max_calls': value} for key, value in MODE_MAX_CALLS.items()],
                'default_workflow': 'decision_v1', 'decision_max_calls': DECISION_MAX_CALLS,
                'adaptive_modes': [{'id': key, 'max_calls': value} for key, value in ADAPTIVE_MODE_MAX_CALLS.items()],
                'roles': [{'role': role, 'label': label, 'provider': '', 'model': '', 'ready': False}
                          for role, label in ROLES],
                'max_calls': MAX_CALLS, 'max_output_tokens': MAX_OUTPUT_TOKENS,
                'notice': str(error)}


def save_routes(routes):
    routes = validate_routes(routes)
    target = routing_path()
    temporary = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                         prefix='.team-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({'version': 1, 'roles': routes}, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except OSError:
        raise ConnectionError('无法保存团队配置，请检查本地数据目录权限。') from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return routes
