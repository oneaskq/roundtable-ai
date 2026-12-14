"""Private stdin/stdout bridge between Playwright and a synthetic Django test session.

No listening socket. Imports only test configuration, creates a fresh disposable
database and denies outbound connections, including unexpected provider calls.
"""
import base64
from contextlib import nullcontext
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import traceback
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
HOST = 'roundtable.invalid'


def offline(*args, **kwargs):
    raise AssertionError('Browser tests must never contact an external service.')


def serve(directory):
    sys.path.insert(0, str(ROOT))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.test_settings'
    from config import test_settings
    test_settings.DATABASES['default']['NAME'] = Path(directory) / 'fixture.sqlite3'
    test_settings.ALLOWED_HOSTS = [HOST]
    test_settings.MEDIA_ROOT = Path(directory) / 'media'
    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.db import connections
    from django.test import Client
    from delivery.background import process_next_run
    from delivery.models import AgentStep, TeamRun
    from workspace.models import Memory
    from delivery.test_decision_team import connections as roster, fixture

    call_command('migrate', verbosity=0, interactive=False)
    client = Client(enforce_csrf_checks=True)
    if '--guest' not in sys.argv:
        client.force_login(get_user_model().objects.create_user(email='browser@example.test'))
    team = roster()
    examples = json.loads((ROOT / 'tests/fixtures/answer_charts.json').read_text('utf8'))
    main = threading.get_ident()
    calls = []
    failed_once = False

    def generate(messages, **kwargs):
        nonlocal failed_once
        packet = json.loads(messages[0]['content'])
        provider = kwargs['connection'].provider
        if threading.get_ident() == main:
            stage = AgentStep.objects.get(status='running').role
        else:
            name = {'deepseek':'p1', 'kimi':'p2', 'qwen':'p3'}[provider]
            stage = ('review_' if 'other_analyses' in packet else 'analysis_') + name
        calls.append({'provider':provider, 'step':stage,
                      'history':len(packet.get('conversation', [])), 'current':packet.get('question_only', False)})
        if packet.get('schedule_check'):
            calls[-1]['minutes'] = packet['schedule_check']['task_minutes']
        if stage.startswith('quick_'):
            latest = packet['conversation'][-1]['content']
            for example in examples.values():
                if example['request'] in latest:
                    return json.dumps(dict(reply=example['reply'], visual=example['visual']))
            if '安排阅读、休息和口语' in latest:
                return json.dumps({'reply':'14:00–14:30 阅读，14:25–14:40 休息，14:40–15:30 口语。', 'visual':'timeline'})
            if '核对我校正的报价' in latest:
                sources = packet.get('sources') or []
                calls[-1]['only_corrected'] = (len(sources) == 1
                    and sources[0].get('content') == '报价单：工作日每小时 125 元。'
                    and '校正版' in sources[0].get('extraction_note', ''))
                return json.dumps({'reply':'根据校正版，工作日每小时 125 元。[S1]',
                                   'source_quotes':[{'source':'S1','quote':'工作日每小时 125 元。'}]})
            if '只把刚才通知' in latest:
                return json.dumps({'reply':'已修改。','sendable_text':'大家好，活动改到周一下午三点，地点为青禾书屋二楼。'})
            if '青禾书屋' in latest and '群通知' in latest:
                return json.dumps({'reply':'可直接转发。','sendable_text':'各位书友，读书会改至周二下午三点，\n地点为青禾书屋。'})
            if 'verified_calculation' in packet:
                return '{"reply":"答案是 75。"}'
            if packet.get('output_rules', {}).get('json_only'):
                return '{"reply":{"price":0.1234567890123456789012345,"name":"**原文**"}}'
            return json.dumps({'reply':'1. 先确认范围\n2. 约定回复时间'})
        if stage == 'review_p1' and 'answer_for_review' in packet and not failed_once:
            failed_once = True
            return '{"findings":'
        value = fixture(stage)
        schedule = examples['schedule']
        if any(schedule['request'] in item.get('content', '') for item in packet.get('conversation', [])):
            if stage == 'clarifier':
                value.update(goal='安排下午的学习', metrics='任务时长', constraints='从14点开始',
                             unknowns='', questions=[])
            if stage.startswith('analysis_'):
                value.update(recommendation='把背单词拆成三段，每段半小时。', stance_reason='长短任务交替。', unknowns=[])
                value['claims'][0].update(text='六段任务之间的休息共40分钟。', proposal='分段学习', metric='休息分钟数')
            if stage.startswith('review_'):
                finding = value['findings'][0]
                finding.update(reason='六段任务之间有五次休息，应把口语前的十分钟也算上。', impact='结束时间')
                if 'calculation' in finding:
                    finding['calculation'] = {'expression':'5*10', 'scope':'五次休息，每次十分钟'}
            if stage.startswith('response_'):
                value.update(stance_subject='分段学习', stance_reason='每段之间留十分钟。')
                value['responses'][0]['reason'] = '补上口语前的十分钟，五次休息一共五十分钟。'
            if stage == 'synthesizer':
                value.update(recommendation=schedule['reply'], visual=schedule['visual'],
                             conditions=[], next_steps=[], basis=[], unknowns=[])
        if stage == 'synthesizer' and any('方案 A 每月 100 元' in item.get('content', '')
                                          for item in packet.get('conversation', [])):
            value.update(visual='comparison', options=[
                dict(name='方案 A', tradeoffs='月费更低，交付较慢。', conditions='确认六个月内没有额外费用。'),
                dict(name='方案 B', tradeoffs='交付更快，费用更高。', conditions='总价仍需向对方确认。'),
            ])
        if (stage.startswith('analysis_') or stage == 'synthesizer') and 'answer_for_review' in packet:
            value['review_quote'] = '每月100元，6个月只要500元。'
            if stage == 'synthesizer':
                value.update(recommendation='原回答缺少能解释价差的计费条件。没有其他优惠时，不能直接得出 500 元。',
                             conditions=['按原文每月 100 元，连续计费 6 个月。'],
                             next_steps=['核对报价单是否包含一个月的减免。'], unknowns=['是否有未写明的优惠。'])
        if stage.startswith('response_'):
            value['responses'][0]['finding_id'] = packet['findings'][0]['id']
        return json.dumps(value, ensure_ascii=False)

    def handle(request):
        if request.get('op') == 'stats':
            runs = TeamRun.objects.order_by('created_at')
            scopes = [{'pause':bool(r.decision_state.get('pause_memory')),
                       'local':bool(r.decision_state.get('round_sources_only'))} for r in runs]
            return {'calls':calls, 'runs':list(runs.values('status', 'max_calls', 'calls_used', 'error')),
                    'scopes':scopes, 'notes':Memory.objects.count()}
        path = request['path']
        if not (path == '/' or path.startswith('/api/')):
            raise ValueError('Unexpected path in test client')
        headers = request.get('headers', {})
        response = client.generic(request['method'], path, secure=True, HTTP_HOST=HOST,
                                  data=base64.b64decode(request['body']),
                                  content_type=headers.get('content-type', 'application/octet-stream'),
                                  HTTP_X_CSRFTOKEN=headers.get('x-csrftoken',''),
                                  HTTP_ORIGIN=headers.get('origin','https://' + HOST),
                                  HTTP_REFERER='https://' + HOST + '/')
        # Preserve the real queued response and let the UI get worker results
        # on its ordinary status poll. No worker is started outside this test.
        if response.status_code == 202 and TeamRun.objects.filter(status='queued').exists():
            process_next_run()
        content = {key.lower():value for key,value in response.items()
                   if key.lower() in ('content-type','content-security-policy','location','cache-control')}
        if 'csrftoken' in response.cookies:
            content['set-cookie'] = response.cookies['csrftoken'].OutputString()
        return {'status':response.status_code,'headers':content,
                'body':base64.b64encode(response.content).decode('ascii')}

    try:
        with (patch('delivery.team_config.resolve_team', return_value=team),
              patch('delivery.team_config.chat_available', return_value=True),
              patch('delivery.views.current_connection', return_value=team['proposer']),
              (nullcontext() if '--native-ocr' in sys.argv else patch('workspace.visual_sources.extract_document',
                  return_value=('报价单：工作日每小时 120 元。', {'ocr':True,'scope':'测试图片文字，请核对。'}))),
              patch('delivery.decision_team_engine.generate_reply', side_effect=generate)):
            for raw in sys.stdin:
                request = json.loads(raw.lstrip('\ufeff'))
                try:
                    result = handle(request)
                except Exception:
                    traceback.print_exc(file=sys.stderr)
                    result = {'error':'Django test request failed'}
                print(json.dumps({'id':request['id'], **result}), flush=True)
    finally:
        connections.close_all()


if __name__ == '__main__':
    scratch = ROOT / 'work' / 'test-tmp'
    scratch.mkdir(exist_ok=True, parents=True)
    with (tempfile.TemporaryDirectory(prefix='browser-', dir=scratch) as temp,
          patch.object(socket.socket, 'connect', offline), patch.object(socket, 'create_connection', offline)):
        serve(temp)
