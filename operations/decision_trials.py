"""Single-case, bounded trials using the real decision API. Preview is entirely offline."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from unittest.mock import patch
import uuid

from . import roundtable_acceptance as trial

CASES = trial.ROOT / 'tests' / 'fixtures' / 'decision_trials.json'
OUTPUT = trial.ROOT / 'outputs' / 'decision-trials'
MODELS = {'deepseek': 'deepseek-flash', 'kimi': 'kimi-k3.1-pro'}
UPDATE_MODELS = {**MODELS, 'qwen': 'qwen3.7-plus'}
UPDATE_MODES = ('roundtable', 'deep')
ARMS = (*MODELS, 'team')
CONFIRM = '没有别的补充。请仅按我给出的信息继续，没说的条件保留为未知。'
TEAM_CALLS = 14


def cases(bank='base'):
    if bank not in ('base', 'holdout', 'updates'):
        raise trial.TrialError('题库不存在。')
    path = CASES if bank == 'base' else CASES.with_name(f'decision_{bank}.json')
    rows = json.loads(path.read_text(encoding='utf-8'))
    result = {}
    for row in rows:
        key = row['id']
        if (not re.fullmatch('[a-z]{2,24}', key) or key in result
                or row.get('explicit_mode', 'roundtable') not in ('roundtable', 'deep')
                or not isinstance(row['rubric'], list) or len(row['rubric']) != 3
                or not isinstance(row['updates'], list) or len(row['updates']) > 2
                or not all(isinstance(t, str) and 0 < len(t.strip()) <= 1000
                           for t in [row['question'], row['focus'], *row['updates'], *row['rubric']])):
            raise trial.TrialError('题目或评分要求无效。')
        result[key] = row
    return result


def protocol(row, arm, series, *, update_mode=None):
    if arm not in ARMS or not re.fullmatch('[a-z0-9][a-z0-9-]{0,39}', series):
        raise trial.TrialError('组别或批次名无效。')
    cap = TEAM_CALLS if arm == 'team' else 1 + bool(row['updates'])
    models = MODELS if arm == 'team' else {arm: MODELS[arm]}
    if update_mode is not None:
        if arm != 'team' or update_mode not in UPDATE_MODES or not row['updates'] or 'explicit_mode' in row:
            raise trial.TrialError('三成员插话复测必须使用指定题目和讨论方式。')
        row = {**row, 'explicit_mode': update_mode}
        models = UPDATE_MODELS
    spec = dict(case=row, series=series, arm=arm, cap=cap, models=models, confirmation=CONFIRM)
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {**spec, 'digest': digest, 'token': f"{series}-{row['id']}-{arm}-{cap}-{digest[:12]}"}


def _roster(models):
    from django.core.management import call_command
    from django.db import connections
    from delivery.models import CapabilityEvidence
    from delivery.team_config import resolve_team, team_summary

    call_command('migrate', database='default', verbosity=0, interactive=False)
    fields = [f.attname for f in CapabilityEvidence._meta.fields if f.attname not in ('id', 'reviewer_id')]
    rows = CapabilityEvidence.objects.using('evidence_src').filter(provider__in=models, enabled=True)
    for row in rows.values(*fields):
        CapabilityEvidence.objects.create(**row)
    connections['evidence_src'].close()
    team = team_summary(resolve_team())
    ids = {m['provider']: m['id'] for m in team['members'] if m['ready'] and models.get(m['provider']) == m['model']}
    if set(ids) != set(models):
        raise trial.TrialError('本机缺少验收有效的指定连接。请核对预览里的模型列表。')
    return team['revision'], ids


def _turn(spec, text, client, conversation, roster, gate):
    from delivery.background import process_next_run
    from delivery.decision_team_engine import _Discussion
    from delivery.models import TeamRun
    from delivery.run_presentation import serialize_run
    from workspace.models import Message, Task
    from workspace.sources import sources_revision

    def post(path, payload, expected):
        route = f'/api/conversations/{conversation.pk}/{path}'
        response = client.post(route, payload, content_type='application/json')
        if response.status_code != expected:
            raise trial.TrialError(f'{path} 返回 {response.status_code}。')
        return response.json()

    def advance():
        if process_next_run() != run.pk:
            raise trial.TrialError('未领取预期的临时任务。')
        run.refresh_from_db()

    revision, ids = roster
    team = spec['arm'] == 'team'
    cap = TEAM_CALLS if team else 1
    Message.objects.create(conversation=conversation, role='user', content=text)
    task = Task.objects.create(conversation=conversation, owner=conversation.owner, goal=text, status='waiting')
    payload = dict(background=True, client_request_id=str(uuid.uuid4()), confirm_cost=True, expected_team=revision,
                   workflow='decision_v1', delivery_mode='text', expected_task=str(task.pk),
                   expected_task_updated_at=task.updated_at.isoformat(), expected_sources=sources_revision(conversation.sources.all()),
                   participant_ids=[ids[name] for name in (spec['models'] if team else MODELS)],
                   round_sources_only=True, expected_max_calls=cap,
                   round_audience='team' if team else 'member')
    if not team:
        payload['direct_member_id'] = ids[spec['arm']]
    if spec['case'].get('explicit_mode'):
        payload['discussion_mode'] = spec['case']['explicit_mode'] if team else 'quick'
        if not team:
            payload['participant_ids'] = [payload['direct_member_id']]
    queued = post('collaborate', payload, 202)
    run = TeamRun.objects.get(pk=queued['run']['id'])
    if run.calls_used or run.max_calls != cap or run.decision_state.get('round_sources_only') is not True:
        raise trial.TrialError('入队后的预算或外搜限制不匹配。')

    # The only timing hook. Post real user messages after all initial opinions have
    # been recorded, before the first reviewer reads pending messages.
    review = _Discussion.review
    posted = []

    def interject(discussion, *args, **kwargs):
        if team and not posted:
            for content in spec['case']['updates']:
                post('team-messages', dict(run_id=str(run.pk), client_request_id=str(uuid.uuid4()), content=content), 201)
                posted.append(content)
        return review(discussion, *args, **kwargs)

    from delivery import provider
    with patch.object(provider, '_request', gate), patch.object(_Discussion, 'review', interject):
        advance()
        if team and run.status == 'awaiting_input' and run.decision_state.get('brief_draft'):
            post('confirm-decision', dict(run_id=str(run.pk), answer=CONFIRM, confirm_continue=True,
                 expected_max_calls=cap, auto_public_search=False, public_search_consent=False), 202)
            advance()
    state = serialize_run(run)['decision']
    final = Message.objects.filter(conversation=conversation, role='assistant', id=state.get('result_message_id')).first()
    return dict(status=run.status, error=run.error, posted=posted, calls=run.calls_used, decision=state,
                final=final.content if final else '', notes=list(run.interjections.values('content', 'status', 'public_order')))


def run_case(spec, root):
    """One fresh CLI process, one synthetic account, no previous conversation history."""
    from django.contrib.auth import get_user_model
    from django.test import Client
    from delivery import provider, decision_team_engine
    from workspace.models import Conversation

    send = provider._request
    provider._request = provider._stream_reply = decision_team_engine.lookup_public_sources = trial.refuse
    roster = _roster(spec['models'] if spec['arm'] == 'team' else MODELS)
    user = get_user_model().objects.create_user(email='trial@example.invalid')
    client = Client(HTTP_HOST='localhost')
    client.force_login(user)
    con = Conversation.objects.create(owner=user, title='独立验收')
    row = spec['case']
    group = row['id'] + '-' + spec['arm']
    folder = trial.claim(group, root)
    trial.save_new(folder / 'protocol.json', {**spec, 'started': trial.now()})
    gate = trial.TrialTransport(folder, send, models=spec['models'], cap=spec['cap'])
    started = time.monotonic()
    turns = []
    try:
        turns.append(_turn(spec, row['question'], client, con, roster, gate))
        if spec['arm'] != 'team' and row['updates'] and turns[-1]['status'] == 'completed':
            turns.append(_turn(spec, '\n'.join(row['updates']), client, con, roster, gate))
    finally:
        gate.close()
        seconds = round(time.monotonic() - started, 2)
        valid = (len(turns) == (1 if spec['arm'] == 'team' else spec['cap'])
                 and all(t['status'] == 'completed' and t['final'] for t in turns)
                 and gate.count == sum(t['calls'] for t in turns)
                 and (spec['arm'] != 'team' or turns[0]['posted'] == row['updates']))
        trial.save_new(folder / 'result.json', dict(valid=bool(valid), turns=turns, seconds=seconds,
                                                   calls=gate.count, finished=trial.now(), digest=spec['digest']))
    print(f'{group} {"OK" if valid else "未完成"} {gate.count}/{spec["cap"]} {seconds}s', flush=True)
    return 0 if valid else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bank', choices=('base', 'holdout', 'updates'), default='base')
    parser.add_argument('--mode', choices=UPDATE_MODES, help='仅用于 updates 题库的三成员同题比较')
    parser.add_argument('--case')
    parser.add_argument('--arm', choices=ARMS)
    parser.add_argument('--series', default='trial')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--confirm-cost')
    args = parser.parse_args(argv)
    if (args.bank == 'updates') != bool(args.mode) or (args.mode and args.arm not in (None, 'team')):
        parser.error('updates 题库仅支持 team，须用 --mode 选择 roundtable 或 deep。其他题库沿用预设方式。')
    bank = cases(args.bank)
    if args.case is not None and args.case not in bank:
        parser.error('指定题目不在当前题库。')
    if args.live and not (args.case and args.arm) or args.confirm_cost and not args.live:
        parser.error('实测须指定一个题目、一个组别及对应的费用确认令牌。')
    arms = [args.arm] if args.arm else (('team',) if args.mode else ARMS)
    specs = [protocol(bank[key], arm, args.series, update_mode=args.mode)
             for key in ([args.case] if args.case else bank) for arm in arms]
    if not args.live:
        print('仅预览。真实请求可能收费。每次最多 4096 输出 tokens。')
        if args.mode:
            print('三成员插话复测', 'High' if args.mode == 'roundtable' else 'Max')
        for spec in specs:
            print(f"{spec['token']}  上限 {spec['cap']} 次  {spec['case']['focus']}  {spec['models']}")
        return 0
    spec = specs[0]
    if args.confirm_cost != spec['token']:
        raise trial.TrialError('未确认本组题目、模型和费用上限。')
    root = OUTPUT / args.series
    if (root / (args.case + '-' + args.arm)).exists():
        raise trial.TrialError('该批次已有此组记录，不再调用。')
    with tempfile.TemporaryDirectory(prefix='roundtable-quality-') as tmp:
        trial.configure_trial(Path(tmp))
        from django.db import connections
        try:
            return run_case(spec, root)
        finally:
            connections.close_all()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (trial.TrialError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
