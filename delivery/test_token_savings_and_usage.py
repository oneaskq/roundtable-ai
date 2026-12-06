"""Tests for outbound packet deduplication and per-run token usage tracking."""
from io import BytesIO
import json
import uuid
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from workspace.models import Conversation, Message, Task
from .adaptive_team_engine import run_adaptive_team
from .catalog import IMPLEMENTED
from .connections import ProviderConnection, get_connection
from .decision_team_engine import make_state, run_decision
from .file_team_engine import run_file_team
from .models import CapabilityEvidence, TeamRun
from .provider import (ProviderError, ProviderReply, _parse_usage, generate_reply, merge_token_usage,
                       record_reply_usage, usage_tracking)
from .team_config import ROLES, team_summary
from .team_views import serialize_run


def _sse(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return f'data: {text}\n\n'.encode('utf-8')


class TokenUsageParsingTests(SimpleTestCase):
    def test_parse_usage_handles_standard_reasoning_cached_and_rejects_bad_values(self):
        self.assertIsNone(_parse_usage(None))
        self.assertIsNone(_parse_usage({}))
        self.assertIsNone(_parse_usage({'prompt_tokens': True, 'completion_tokens': -5}))
        self.assertEqual(
            _parse_usage({
                'prompt_tokens': 1200,
                'completion_tokens': 350,
                'total_tokens': 1550,
                'completion_tokens_details': {'reasoning_tokens': 120},
                'prompt_tokens_details': {'cached_tokens': 800},
            }),
            {
                'prompt_tokens': 1200,
                'completion_tokens': 350,
                'total_tokens': 1550,
                'reasoning_tokens': 120,
                'cached_tokens': 800,
            },
        )
        # DeepSeek prompt_cache_hit_tokens and inferred total_tokens.
        self.assertEqual(
            _parse_usage({'input_tokens': 400, 'output_tokens': 100, 'prompt_cache_hit_tokens': 250}),
            {'prompt_tokens': 400, 'completion_tokens': 100, 'total_tokens': 500, 'cached_tokens': 250},
        )

    def test_non_streaming_reply_attaches_usage_and_uses_compact_json(self):
        connection = ProviderConnection('deepseek', 'deepseek-chat', 'synthetic-key', 'cn')
        body = json.dumps({
            'choices': [{'message': {'role': 'assistant', 'content': '好的'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 300, 'completion_tokens': 45, 'total_tokens': 345,
                      'prompt_cache_hit_tokens': 120},
        }).encode('utf-8')
        with patch('delivery.provider.urllib.request.build_opener') as opener, usage_tracking() as tracker:
            opener.return_value.open.return_value.__enter__.return_value = BytesIO(body)
            reply = generate_reply([{'role': 'user', 'content': '测试'}], connection=connection, max_output_tokens=128)
            record_reply_usage(reply)
            raw_sent = opener.return_value.open.call_args.args[0].data.decode('utf-8')
        self.assertEqual(str(reply), '好的')
        self.assertEqual(reply.usage, {'prompt_tokens': 300, 'completion_tokens': 45,
                                       'total_tokens': 345, 'cached_tokens': 120})
        self.assertEqual(tracker.snapshot(), {**reply.usage, 'calls_with_usage': 1})
        self.assertNotIn(': ', raw_sent)

    def test_streaming_reply_requests_and_captures_usage_chunk(self):
        connection = ProviderConnection('deepseek', 'deepseek-chat', 'synthetic-key', 'cn')
        stream = (
            _sse({'choices': [{'index': 0, 'delta': {'content': '片段'}, 'finish_reason': None}]}) +
            _sse({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}) +
            _sse({'choices': [], 'usage': {'prompt_tokens': 510, 'completion_tokens': 90, 'total_tokens': 600}}) +
            _sse('[DONE]')
        )
        chunks = []
        with patch('delivery.provider.urllib.request.build_opener') as opener, usage_tracking() as tracker:
            opener.return_value.open.return_value.__enter__.return_value = BytesIO(stream)
            reply = generate_reply([{'role': 'user', 'content': '测试'}], connection=connection,
                                   max_output_tokens=128, on_text=chunks.append)
            record_reply_usage(reply)
            sent_payload = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(chunks, ['片段'])
        self.assertEqual(sent_payload.get('stream_options'), {'include_usage': True})
        self.assertEqual(reply.usage, {'prompt_tokens': 510, 'completion_tokens': 90, 'total_tokens': 600})
        self.assertEqual(tracker.snapshot(), {**reply.usage, 'calls_with_usage': 1})

    def test_truncated_responses_record_reported_usage_once(self):
        connection = ProviderConnection('deepseek', 'deepseek-chat', 'synthetic-key', 'cn')
        raw_usage = {'prompt_tokens': 100, 'completion_tokens': 80, 'prompt_cache_hit_tokens': 50}
        expected = {'prompt_tokens': 100, 'completion_tokens': 80, 'total_tokens': 180,
                    'cached_tokens': 50, 'calls_with_usage': 1}
        limited_choice = {'message': {'role': 'assistant', 'content': '部分输出'}, 'finish_reason': 'length'}
        body = json.dumps({'choices': [limited_choice], 'usage': raw_usage}).encode('utf-8')
        stream = (_sse({'choices': [{'delta': {'content': '部分输出'}, 'finish_reason': 'length'}],
                        'usage': {'prompt_tokens': 100}}) +
                  _sse({'choices': [], 'usage': raw_usage}) + _sse('[DONE]'))
        for response, on_text in [(body, None), (stream, Mock())]:
            with self.subTest(streaming=on_text is not None), usage_tracking() as tracker:
                with patch('delivery.provider.urllib.request.build_opener') as opener:
                    opener.return_value.open.return_value.__enter__.return_value = BytesIO(response)
                    with self.assertRaises(ProviderError) as caught:
                        generate_reply([{'role': 'user', 'content': '测试'}], connection=connection, on_text=on_text)
                self.assertEqual(caught.exception.diagnostic_code, 'output_limit')
                self.assertEqual(tracker.snapshot(), expected)

    def test_merge_token_usage_accumulates_without_mutating(self):
        first = {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120, 'calls_with_usage': 1}
        second = {'prompt_tokens': 250, 'completion_tokens': 80, 'total_tokens': 330,
                  'reasoning_tokens': 40, 'calls_with_usage': 2}
        merged = merge_token_usage(first, second)
        self.assertEqual(merged, {'prompt_tokens': 350, 'completion_tokens': 100, 'total_tokens': 450,
                                  'reasoning_tokens': 40, 'calls_with_usage': 3})
        self.assertEqual(first['total_tokens'], 120)


class PacketDeduplicationTests(SimpleTestCase):
    def setUp(self):
        self.connections = {
            'proposer': ProviderConnection('deepseek', 'ds-a', 'key-a', 'cn'),
            'challenger': ProviderConnection('kimi', 'kimi-b', 'key-b', 'cn'),
            'reviewer': ProviderConnection('qwen', 'qwen3.7-plus', 'key-c', 'cn-beijing', service_platform='bailian'),
            'synthesizer': ProviderConnection('deepseek', 'ds-a', 'key-a', 'cn'),
            'verifier': ProviderConnection('kimi', 'kimi-b', 'key-b', 'cn'),
        }

    @patch('delivery.adaptive_team_engine.generate_reply')
    def test_adaptive_engine_omits_duplicate_outputs_in_review_synthesis_and_verify(self, generate):
        plan = {
            'goal': '对比两个可选方案',
            'criteria': ['给出可执行理由'],
            'work_items': [
                {'id': 'worker_1', 'specialty': 'analysis', 'instruction': '独立分析方案一并列出依据', 'depends_on': []},
                {'id': 'worker_2', 'specialty': 'critique', 'instruction': '独立分析方案二并列出风险', 'depends_on': []},
            ],
            'required_tools': [],
        }
        w1 = '工作一唯一正文' * 20
        w2 = '工作二唯一正文' * 20
        rev = '审查唯一正文' * 20
        draft = '综合草稿唯一正文' * 20
        generate.side_effect = [json.dumps(plan), w1, w2, rev, draft, '{"approved":true,"issues":[]}']

        def inject_user(stage, public, discussion):
            if stage == 'reviewer':
                discussion.append({'member': '用户', 'content': '别忘了成本上限', 'interjection_id': 'u1'})
                discussion.append({'member': 'DeepSeek', 'role': '回应用户', 'content': '已注意成本上限'})

        run_adaptive_team([{'role': 'user', 'content': '帮我做方案'}], self.connections,
                          Mock(), Mock(), before_discussion=inject_user)
        packets = [json.loads(call.args[0][0]['content']) for call in generate.call_args_list]
        # Sibling worker still sees prior public discussion.
        self.assertEqual([item['content'] for item in packets[2]['discussion']], [w1])
        # Reviewer gets work_outputs once, NOT repeated in discussion; user interjection is preserved.
        reviewer_raw = generate.call_args_list[3].args[0][0]['content']
        self.assertEqual(reviewer_raw.count(w1), 1)
        self.assertEqual(reviewer_raw.count(w2), 1)
        self.assertEqual([item['content'] for item in packets[3]['discussion']], ['别忘了成本上限', '已注意成本上限'])
        # Synthesizer gets work_outputs + review once, NOT repeated in discussion.
        synth_raw = generate.call_args_list[4].args[0][0]['content']
        self.assertEqual(synth_raw.count(w1), 1)
        self.assertEqual(synth_raw.count(rev), 1)
        self.assertEqual([item['content'] for item in packets[4]['discussion']], ['别忘了成本上限', '已注意成本上限'])
        # Verifier gets review + final_draft once, NOT repeated in discussion.
        verify_raw = generate.call_args_list[5].args[0][0]['content']
        self.assertEqual(verify_raw.count(rev), 1)
        self.assertEqual(verify_raw.count(draft), 1)
        self.assertEqual([item['content'] for item in packets[5]['discussion']],
                         [w1, w2, '别忘了成本上限', '已注意成本上限'])

    @patch('delivery.file_team_engine.generate_reply')
    def test_file_engine_omits_duplicate_proposals_and_review_in_discussion(self, generate):
        p1 = '文件提案甲' * 15
        p2 = '文件提案乙' * 15
        rev = '文件审查结论' * 15
        bundle = json.dumps({'summary': '已生成', 'files': [{'path': 'main.py', 'content': 'print(1)'}]})
        generate.side_effect = [p1, p2, rev, bundle, '{"approved":false,"issues":["缺少说明"]}',
                                bundle, '{"approved":true,"issues":[]}']

        run_file_team([{'role': 'user', 'content': '生成 Python 脚本'}], self.connections, Mock(), Mock())
        reviewer_raw = generate.call_args_list[2].args[0][0]['content']
        synth_raw = generate.call_args_list[3].args[0][0]['content']
        self.assertEqual(reviewer_raw.count(p1), 1)
        self.assertEqual(reviewer_raw.count(p2), 1)
        self.assertEqual(synth_raw.count(p1), 1)
        self.assertEqual(synth_raw.count(rev), 1)
        for stage, call in zip(('verify', 'repair', 'recheck'), generate.call_args_list[4:], strict=True):
            with self.subTest(stage=stage):
                packet = json.loads(call.args[0][0]['content'])
                self.assertEqual([item['content'] for item in packet['discussion']], [p1, p2])
                self.assertEqual(packet['review'], rev)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_decision_engine_deduplicates_discussion_while_preserving_user_turns(self, generate):
        state = make_state(self.connections, [], count=2)
        state['phase'] = 'confirmed'
        state['brief'] = {'goal': '选方案', 'metrics': '成本', 'constraints': '',
                          'preferences': '', 'assumptions': '', 'unknowns': '', 'answers': ''}
        a1 = '成员甲独有建议文本' * 10
        a2 = '成员乙独有建议文本' * 10
        r1 = '成员甲核验质疑文本' * 10
        resp2 = '成员乙回应质疑文本' * 10
        answers = [
            json.dumps({'recommendation': a1, 'stance': 'support', 'stance_reason': '低成本',
                        'claims': [{'text': '甲主张', 'proposal': 'A', 'metric': '成本', 'evidence': []}], 'unknowns': []}),
            json.dumps({'recommendation': a2, 'stance': 'conditional', 'stance_reason': '需确认',
                        'claims': [{'text': '乙主张', 'proposal': 'B', 'metric': '成本', 'evidence': []}], 'unknowns': []}),
            json.dumps({'findings': [{'claim_id': 'P2C1', 'categories': ['reasoning'], 'verdict': 'unverified',
                                      'reason': r1, 'impact': '成本', 'important': True, 'evidence': [], 'calculation': None}]}),
            json.dumps({'findings': []}),
            json.dumps({'stance': 'conditional', 'stance_subject': 'B', 'stance_reason': '保留',
                        'responses': [{'finding_id': 'R1', 'decision': 'accept', 'reason': resp2, 'changed': False,
                                       'change_basis': 'none', 'new_evidence': [], 'calculation': None,
                                       'important_new_evidence': False, 'new_evidence_impact': ''}]}),
            json.dumps({'recommendation': '综合选 A', 'conditions': [], 'basis': [], 'options': [],
                        'next_steps': [], 'unknowns': []}),
        ]
        generate.side_effect = answers

        def inject(stage, public, discussion):
            if stage == 'synthesizer':
                discussion.append({'member': '用户', 'content': '补充约束：三天内完成', 'interjection_id': 'u-sync'})

        run_decision([{'role': 'user', 'content': '帮我选方案 A 还是 B'}], self.connections, state,
                     Mock(), Mock(), Mock(), before_discussion=inject)
        # Review p1 packet has p2's recommendation once (in other_analyses, not repeated in discussion).
        review_p1_raw = generate.call_args_list[2].args[0][0]['content']
        self.assertEqual(review_p1_raw.count(a2), 1)
        # Response p2 packet has its own analysis and finding R1 once (not repeated in discussion).
        response_p2_raw = generate.call_args_list[4].args[0][0]['content']
        self.assertEqual(response_p2_raw.count(a2), 1)
        self.assertEqual(response_p2_raw.count(r1), 1)
        # Synthesizer packet sends analyses/reviews/responses once; discussion only keeps user interjection.
        synth_raw = generate.call_args_list[5].args[0][0]['content']
        synth_packet = json.loads(synth_raw)
        self.assertEqual(synth_raw.count(a1), 1)
        self.assertEqual(synth_raw.count(a2), 1)
        self.assertEqual(synth_raw.count(r1), 1)
        self.assertEqual(synth_raw.count(resp2), 1)
        self.assertEqual([item['content'] for item in synth_packet['discussion']], ['补充约束：三天内完成'])


@override_settings(AI_MODEL='test/model', AI_GATEWAY_API_KEY='synthetic', SERVICE_REGION='test',
                   TEAM_ROLE_CONNECTIONS={}, EXECUTION_ENABLED=False, EXECUTION_IMAGES={})
class RunTokenUsagePersistenceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='usage@example.test', password='ExamplePass123!')
        self.client.force_login(self.user)
        self.conversation = Conversation.objects.create(owner=self.user, title='用量记录')
        Message.objects.create(conversation=self.conversation, role='user', content='帮我制定计划')
        self.task = Task.objects.create(owner=self.user, conversation=self.conversation, goal='制定计划', status='waiting')
        connection = get_connection()
        for capability in IMPLEMENTED:
            CapabilityEvidence.objects.create(
                capability=capability, provider=connection.provider, model=connection.model,
                connection_fingerprint=connection.fingerprint, service_region=connection.service_region,
                evidence='Synthetic fixture', verified_at=timezone.now(),
                expires_at=timezone.now() + timezone.timedelta(days=1),
                enabled=True, region_approved=True, compliance_approved=True,
            )

    @patch('delivery.team_engine.generate_reply')
    def test_fixed_run_persists_aggregated_token_usage_and_exposes_in_api(self, generate):
        generate.side_effect = [
            ProviderReply('提案一', usage={'prompt_tokens': 100, 'completion_tokens': 40, 'total_tokens': 140}),
            ProviderReply('提案二', usage={'prompt_tokens': 110, 'completion_tokens': 50, 'total_tokens': 160}),
            ProviderReply('审查', usage={'prompt_tokens': 200, 'completion_tokens': 60, 'total_tokens': 260}),
            ProviderReply('综合成果', usage={'prompt_tokens': 300, 'completion_tokens': 80, 'total_tokens': 380,
                                             'reasoning_tokens': 30}),
            ProviderReply('{"approved":true,"issues":[]}',
                          usage={'prompt_tokens': 250, 'completion_tokens': 20, 'total_tokens': 270}),
        ]
        response = self.client.post(
            f'/api/conversations/{self.conversation.id}/collaborate',
            json.dumps({'confirm_cost': True, 'expected_team': team_summary()['revision'],
                        'workflow': 'fixed', 'delivery_mode': 'text'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        run = TeamRun.objects.get()
        expected = {
            'prompt_tokens': 960,
            'completion_tokens': 250,
            'total_tokens': 1210,
            'reasoning_tokens': 30,
            'calls_with_usage': 5,
        }
        self.assertEqual(run.decision_state.get('token_usage'), expected)
        serialized = serialize_run(run)
        self.assertEqual(serialized['token_usage'], expected)
        self.assertNotIn('token_usage', serialized['decision'])

    def test_recent_round_usage_includes_total_tokens_when_recorded(self):
        now = timezone.now()
        members = [{'id': 'p1', 'provider': 'kimi', 'model': 'test-a'},
                   {'id': 'p2', 'provider': 'qwen', 'model': 'test-b'}]
        run = TeamRun.objects.create(
            task=self.task, status='completed', execution_id=uuid.uuid4(), workflow='decision_v1',
            calls_used=8, finished_at=now,
            decision_state={'participants': members,
                            'token_usage': {'prompt_tokens': 1500, 'completion_tokens': 500,
                                            'total_tokens': 2000, 'calls_with_usage': 8}},
        )
        TeamRun.objects.filter(pk=run.pk).update(created_at=now - timezone.timedelta(seconds=42))
        response = self.client.get('/api/capabilities')
        self.assertEqual(response.status_code, 200)
        examples = response.json()['recent_round_usage']
        self.assertEqual(len(examples), 1)
        self.assertEqual(examples[0]['total_tokens'], 2000)

    def test_parallel_decision_analyses_aggregate_usage_across_worker_threads(self):
        connections = {
            'proposer': ProviderConnection('deepseek', 'ds-a', 'key-a', 'cn'),
            'challenger': ProviderConnection('kimi', 'kimi-b', 'key-b', 'cn'),
            'reviewer': ProviderConnection('qwen', 'qwen3.7-plus', 'key-c', 'cn-beijing', service_platform='bailian'),
            'synthesizer': ProviderConnection('deepseek', 'ds-a', 'key-a', 'cn'),
            'verifier': ProviderConnection('kimi', 'kimi-b', 'key-b', 'cn'),
        }
        state = make_state(connections, [], count=2)
        state['phase'] = 'confirmed'
        state['brief'] = {'goal': '选方案', 'metrics': '成本', 'constraints': '',
                          'preferences': '', 'assumptions': '', 'unknowns': '', 'answers': ''}

        def fake_reply(messages, **kwargs):
            packet = json.loads(messages[0]['content'])
            if 'other_analyses' in packet:
                return ProviderReply(json.dumps({'findings': []}),
                                     usage={'prompt_tokens': 200, 'completion_tokens': 30, 'total_tokens': 230})
            if 'analyses' in packet:
                return ProviderReply(json.dumps({'recommendation': '选 A', 'conditions': [], 'basis': [],
                                                 'options': [], 'next_steps': [], 'unknowns': []}),
                                     usage={'prompt_tokens': 300, 'completion_tokens': 50, 'total_tokens': 350})
            return ProviderReply(json.dumps({
                'recommendation': '建议选 A', 'stance': 'support', 'stance_reason': '清晰',
                'claims': [{'text': '主张', 'proposal': 'A', 'metric': '成本', 'evidence': []}], 'unknowns': [],
            }), usage={'prompt_tokens': 150, 'completion_tokens': 40, 'total_tokens': 190})

        with patch('delivery.decision_team_engine.generate_reply', side_effect=fake_reply), usage_tracking() as tracker:
            run_decision([{'role': 'user', 'content': '帮我选方案'}], connections, state,
                         Mock(), Mock(), Mock(), parallel_analysis=True)
            totals = tracker.snapshot()
        # 2 parallel analyses (2*190) + 2 reviews (2*230) + 1 synthesis (350) = 1190 tokens across 5 calls.
        self.assertEqual(totals, {
            'prompt_tokens': 1000,
            'completion_tokens': 190,
            'total_tokens': 1190,
            'calls_with_usage': 5,
        })
