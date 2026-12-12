"""Bounded two-case trial. Preview and scoring never load Django or contact a service."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures' / 'roundtable_acceptance'
# One permanent attempt per arm of this authorized campaign. No CLI path override or retry.
CAMPAIGN = ROOT / 'outputs' / 'roundtable-acceptance-20261202'
CAPS = {'quote-team': 14, 'conflict-single': 1, 'conflict-team': 14}
MODELS = {'kimi': 'kimi-k3.1-pro', 'qwen': 'qwen3.7-plus'}


class TrialError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def save_new(path, obj):
    # The exclusive claim before dispatch survives a crash. Never overwrite evidence.
    with path.open('x', encoding='utf-8') as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2, default=str, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())


def fixture(group):
    case, arm = group.split('-')
    raw = (FIXTURES / (case + '.json')).read_bytes()
    spec = json.loads(raw.decode('utf-8-sig'))
    if (spec['cap'][arm] != CAPS[group] or not spec['files'] or not spec['rubric']
            or not spec['question'].strip() or not spec['confirmation'].strip()):
        raise TrialError('题目与已授权的组别上限不符。')
    return spec, hashlib.sha256(raw).hexdigest()


def token(group, digest):
    return f'{group}-{CAPS[group]}-{digest[:12]}'


def claim(group, root):
    root.mkdir(exist_ok=True, parents=True)
    folder = root / group
    try:
        folder.mkdir()
    except FileExistsError:
        raise TrialError('该组已有执行占位或结果，禁止重复调用。') from None
    return folder


def refuse(*args, **kwargs):
    raise TrialError('本轮只允许所选服务的有界文字生成，禁止搜索、流式旁路及其他请求。')


class TrialTransport:
    """Claim each actual POST before sending, including attempts with unknown costs."""
    def __init__(self, folder, send, *, models, cap):
        self.cap = cap
        self.allowed = dict(models)
        self.folder = folder
        self.send = send
        self.condition = threading.Condition()
        self.count = self.active = 0
        self.closed = False

    def __call__(self, connection, suffix, payload=None, *, timeout=50):
        bound = payload.get('max_completion_tokens', payload.get('max_tokens')) if isinstance(payload, dict) else None
        if (connection.provider not in self.allowed or connection.model != self.allowed[connection.provider]
                or suffix != '/chat/completions' or type(bound) is not int or not 0 < bound <= 4096
                or payload.get('model') != connection.model or payload.get('stream') is not False
                or any(k in payload for k in ('tools', 'functions', 'enable_search', 'web_search_options'))):
            refuse()
        with self.condition:
            if self.closed or self.count >= self.cap:
                raise TrialError('该组调用已关闭或达到上限。')
            self.count += 1
            prefix = self.folder / f'call-{self.count:02d}'
            save_new(prefix.with_suffix('.request.json'), {'started': now(), 'provider': connection.provider,
                     'model': connection.model, 'messages': payload['messages'], 'output_token_cap': bound,
                     'json_object': payload.get('response_format') == {'type': 'json_object'}})
            self.active += 1
        t = time.monotonic()
        outcome = {'status': 'unknown'}
        try:
            reply = self.send(connection, suffix, payload, timeout=timeout)
            # Record public output only. Do not persist credentials, reasoning_content or hidden context.
            choices = reply.get('choices', [])
            first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
            msg = first.get('message', {})
            usage = reply.get('usage', {})
            outcome = {'status': 'received', 'finish_reason': first.get('finish_reason'),
                       'public_content': msg.get('content') if isinstance(msg, dict) else None,
                       'usage': {k: usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens')
                                 if isinstance(usage, dict) and type(usage.get(k)) is int}}
            return reply
        except Exception as exc:
            outcome = {'status': 'failed_or_unknown', 'error_type': type(exc).__name__}
            raise
        finally:
            try:
                save_new(prefix.with_suffix('.outcome.json'), {**outcome, 'finished': now(),
                                                              'seconds': round(time.monotonic()-t, 3)})
            finally:
                with self.condition:
                    self.active -= 1
                    self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.wait_for(lambda: self.active == 0)


class Transport(TrialTransport):
    def __init__(self, group, folder, send):
        models = {'kimi': MODELS['kimi']} if group.endswith('-single') else MODELS
        super().__init__(folder, send, models=models, cap=CAPS[group])


def configure_trial(tmp):
    # This command uses an isolated process. Never fall back to a new operator key/config.
    data = ROOT / 'data'
    live = (data / 'roundtable.sqlite3').resolve(strict=True)
    if os.environ.get('ROUNDTABLE_ENV', 'development') != 'development':
        raise TrialError('仅支持本机内测配置，拒绝连接部署环境。')
    for k in ('DJANGO_SECRET_KEY', 'MFA_ENCRYPTION_KEY'):
        os.environ[k] = (data / (k.lower() + '.key')).read_text('utf-8').strip()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
    os.environ['ROUNDTABLE_IGNORE_LOCAL_MAIL'] = '1'
    from django.conf import settings
    from django.core.exceptions import ImproperlyConfigured
    if settings.configured:
        raise ImproperlyConfigured('Requires a fresh process.')
    # Keep only encrypted model/role configuration in the disposable directory.
    for filename in ('provider-connection.json', 'team-routing.json'):
        shutil.copyfile(data / filename, tmp / filename)
    named = tmp / 'provider-connections'
    named.mkdir()
    for name in ('kimi', 'qwen', 'deepseek'):
        src = data / 'provider-connections' / (name + '.json')
        if src.is_file():
            shutil.copyfile(src, named / src.name)
    settings.DATA_DIR = tmp
    settings.LOCAL_WORKER_LOCK_PATH = tmp / 'worker.lock'
    settings.DEBUG = False
    settings.SECURE_SSL_REDIRECT = False
    settings.ALLOWED_HOSTS = ['localhost']
    settings.EMAIL_DELIVERY_ENABLED = settings.EXECUTION_ENABLED = False
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': str(tmp/'trial.sqlite3')},
                          'evidence_src': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': live.as_uri()+'?mode=ro',
                                           'OPTIONS': {'uri': True}}}
    import django
    django.setup()


def perform(group, spec, digest, *, claim_folder=None, transport_factory=None):
    from django.db import connections
    from django.core.management import call_command
    from django.test import Client
    from django.contrib.auth import get_user_model
    from django.core.files.uploadedfile import SimpleUploadedFile
    from delivery import provider
    from delivery import decision_team_engine as engine
    from delivery.models import CapabilityEvidence, TeamRun
    from delivery.team_config import resolve_team, team_summary
    from delivery.run_presentation import serialize_run
    from delivery.background import process_next_run
    from operations.version import APP_VERSION
    from workspace.models import Conversation, Message, Task
    from workspace.sources import sources_revision

    # This function only runs in a fresh, dedicated CLI process. Retain the
    # denied transport on exit, including for any worker scheduled after a
    # timeout. Restoring the original transport could let a late worker bypass
    # the recorded cap.
    send = provider._request
    provider._request = provider._stream_reply = engine.lookup_public_sources = refuse

    def checked(response, status):
        if response.status_code not in status:
            error = response.json().get('error', '') if response.headers.get('Content-Type','').startswith('application/json') else ''
            raise TrialError(f'本地验收接口返回 {response.status_code} {str(error)[:300]}')
        return response.json()

    call_command('migrate', database='default', verbosity=0, interactive=False)
    fields = [f.attname for f in CapabilityEvidence._meta.fields if f.attname not in ('id','reviewer_id')]
    for row in CapabilityEvidence.objects.using('evidence_src').filter(provider__in=MODELS, enabled=True).values(*fields):
        CapabilityEvidence.objects.create(**row)
    connections['evidence_src'].close()
    team = team_summary(resolve_team())
    ids = {m['provider']: m['id'] for m in team['members'] if m['ready'] and MODELS.get(m['provider']) == m['model']}
    if set(ids) != set(MODELS):
        raise TrialError('未找到本轮所需的两个匹配且验收有效的连接。未发起模型请求。')
    user = get_user_model().objects.create_user(email='trial@example.invalid')
    client = Client(HTTP_HOST='localhost')
    client.force_login(user)
    con = Conversation.objects.create(owner=user, title='虚构验收题')
    route = f'/api/conversations/{con.pk}'
    for filename, content in spec['files']:
        checked(client.post(route+'/sources', {'file': SimpleUploadedFile(filename, content.encode('utf-8'),
                                                                          content_type='text/plain')}), (200,201))
    Message.objects.create(conversation=con,role='user',content=spec['question'])
    task = Task.objects.create(conversation=con,owner=user,goal=spec['question'],status='waiting')
    single = group.endswith('-single')
    cap = CAPS[group]
    payload = {'background': True, 'client_request_id': str(uuid.uuid4()), 'confirm_cost': True,
               'expected_team': team['revision'], 'workflow':'decision_v1','delivery_mode':'text',
               'expected_task':str(task.pk),'expected_task_updated_at':task.updated_at.isoformat(),
               'expected_sources':sources_revision(con.sources.all()),'participant_ids':[ids['kimi'],ids['qwen']],
               'round_sources_only':True,'expected_max_calls':cap,'round_audience':'member' if single else 'team'}
    if single:
        payload['direct_member_id'] = ids['kimi']
    # Protect pre-dispatch too. Enqueue is required to be entirely offline.
    with patch.object(provider, '_request', refuse), patch.object(provider, '_stream_reply', refuse):
        queued = checked(client.post(route+'/collaborate', payload, content_type='application/json'), (202,))
    run = TeamRun.objects.get(pk=queued['run']['id'])
    if run.calls_used or run.max_calls != cap or run.decision_state.get('round_sources_only') is not True:
        raise TrialError('入队后的模型用量、预算或外搜限制不符。未授权发送。')
    folder = (claim_folder or claim)(group, CAMPAIGN)
    save_new(folder/'protocol.json', {'group':group,'cap':cap,'started':now(),'version':APP_VERSION,
                                      'fixture_sha256':digest,'case':spec,'run_id':str(run.pk),
                                      'expected_team_revision':team['revision']})
    gate = (transport_factory or Transport)(group, folder, send)
    started = time.monotonic()
    with patch.object(provider, '_request', gate), patch.object(provider, '_stream_reply', refuse), \
            patch('delivery.decision_team_engine.lookup_public_sources', refuse):
        try:
            if process_next_run() != run.pk:
                raise TrialError('临时队列未处理预期任务。')
            run.refresh_from_db()
            if not single and run.status == 'awaiting_input' and run.decision_state.get('brief_draft') and not run.decision_state.get('waiting_for_budget'):
                save_new(folder/'clarification.json', {'draft':run.decision_state.get('brief_draft'),'answer':spec['confirmation']})
                checked(client.post(route+'/confirm-decision',{'run_id':str(run.pk),'answer':spec['confirmation'],
                        'confirm_continue':True,'expected_max_calls':cap,'auto_public_search':False,
                        'public_search_consent':False},content_type='application/json'), (202,))
                if process_next_run() != run.pk:
                    raise TrialError('临时队列未处理确认后的任务。')
        finally:
            gate.close()
            run.refresh_from_db()
            state = run.decision_state
            final = (Message.objects.filter(conversation=con,role='assistant',id=state['result_message_id'])
                     .values_list('content',flat=True).first()) if state.get('result_message_id') else None
            packet = {'group':group, 'run_id':str(run.pk), 'finished':now(), 'seconds':round(time.monotonic()-started,2),
                      'status':run.status,'phase':state.get('phase'),'error':run.error,'max_calls':cap,
                      'calls_used':run.calls_used,'calls_observed':gate.count,'decision_state':state,
                      'steps':list(run.steps.values('role','label','status','provider','model','output','error','public_order')),
                      'visible_run':serialize_run(run), 'final':final,'messages':list(con.messages.order_by('created_at')
                      .values('role','content')), 'source_hashes':list(con.sources.order_by('name').values('name','sha256'))}
            if hasattr(gate, 'replay_accounting'):
                packet.update(gate.replay_accounting())
            save_new(folder/'result.json', packet)
    print(f'{group}  {run.status}  {gate.count}/{cap}  {folder}', flush=True)
    return 0 if run.status == 'completed' and run.calls_used == gate.count else 2


def score(group):
    folder = CAMPAIGN / group
    packet = json.loads((folder/'result.json').read_text('utf-8'))
    frozen = json.loads((folder/'protocol.json').read_text('utf-8'))
    if (folder/'human-review.json').exists():
        raise TrialError('已有人工评分。')
    print(f"请先审阅 {folder/'result.json'} 中的完整对话和引文。任务状态 {packet['status']}。")
    rows = []
    for point in frozen['case']['rubric']:
        value = input(point+' [1=通过 / 0=未通过 / ?=无法判断] ').strip()
        if value not in ('0','1','?'):
            raise TrialError('分值无效；未保存评分。')
        rows.append({'criterion':point, 'rating':value})
    save_new(folder/'human-review.json', {'reviewed_at':now(), 'type':'human', 'criteria':rows,
              'note':input('简短依据（最多500字）：')[:500],
              'result_sha256':hashlib.sha256((folder/'result.json').read_bytes()).hexdigest()})
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('group', choices=CAPS, nargs='?')
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--live', action='store_true')
    actions.add_argument('--score', action='store_true')
    parser.add_argument('--confirm-cost', metavar='GROUP-CAP-DIGEST', help='本组预览显示的费用确认令牌')
    args = parser.parse_args(argv)
    if ((args.live or args.score) and not args.group) or (args.confirm_cost is not None and not args.live):
        parser.error('真实执行/评分须指定一组，费用确认必须与 --live 同用。')
    if args.score:
        return score(args.group)
    for group in ([args.group] if args.group else CAPS):
        spec, digest = fixture(group)
        print(f'{group}  上限 {CAPS[group]} 次，每次最多 4096 输出 tokens；仅限附件。费用确认令牌 {token(group,digest)}')
    if not args.live:
        print('仅预览；未加载模型配置、未发起请求。')
        return 0
    if (CAMPAIGN/args.group).exists():
        raise TrialError('此组已有执行记录，禁止重复。')
    confirm = args.confirm_cost
    if confirm is None and sys.stdin.isatty():
        confirm = input('本轮会产生真实费用，输入上方本组完整令牌以确认：').strip()
    if confirm != token(args.group, digest):
        raise TrialError('缺少精确的本轮费用确认。未发起请求。')
    with tempfile.TemporaryDirectory(prefix='roundtable-acceptance-') as tmp:
        configure_trial(Path(tmp))
        from django.db import connections
        try:
            return perform(args.group, spec, digest)
        finally:
            connections.close_all()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (TrialError, OSError, ValueError, EOFError) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
