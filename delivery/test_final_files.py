"""Through the same queue, selected roster and saved-artifact path as the browser."""
import io
import json
from unittest.mock import patch
import uuid

from django.test import TestCase, override_settings
from openpyxl import load_workbook
from pptx import Presentation

from workspace.models import Artifact
from . import test_file_team_views as file_views
from .background import process_next_run
from .models import AgentStep, TeamRun
from .team_config import team_summary
from .test_adaptive_team import plan_fixture
from .test_decision_team import connections

GOAL = '帮我做一份4页的图书馆调查PPT，附一份Excel。共80人，其中60人支持，两个文件必须一致。'
GOOD = '选项,人数（人）,占比\n支持,60,75%\n其他,20,25%\n合计,80,100%'
BAD = '选项,人数（人）,占比\n支持,48,60%\n其他,32,40%\n合计,80,100%'
APPROVE = '{"approved":true,"issues":[]}'


def files(sheet=GOOD, title='课堂汇报', slides=4):
    pages = [f'# {title}', '## 问卷\n\n支持率：60 ÷ 80 = 75%', '## 范围\n\n仅限受访者', '## 建议\n\n补充调查']
    return json.dumps({'summary': title, 'files': [
        {'path': '调查.pptx.md', 'content': '\n\n'.join(pages[:slides])},
        {'path': '问卷.xlsx.csv', 'content': sheet}]})


@override_settings(AI_MODEL='test/model', AI_GATEWAY_API_KEY='synthetic', SERVICE_REGION='test',
                   TEAM_ROLE_CONNECTIONS={}, EXECUTION_ENABLED=False)
class FinalFiles(TestCase):
    setUp = file_views.FileWorkflowTests.setUp
    post = file_views.FileWorkflowTests.post

    def run_files(self, first, *, repair=None, votes=None, work=2, people=3, goal=GOAL):
        self.task.goal = self.message.content = goal
        self.task.save()
        self.message.save()
        offer = self.client.post('/api/delivery-format', {'content': goal}, content_type='application/json').json()
        self.assertEqual(offer['native_formats'], ['PPTX', 'XLSX'])
        roster = connections()
        calls = {}

        def generate(messages, **params):
            step = AgentStep.objects.get(status='running')
            packet = json.loads(messages[0]['content'])
            calls[step.role] = packet
            self.assertEqual(step.model, params['connection'].model)
            if step.role == 'planner':
                return json.dumps(plan_fixture(work))
            if step.role == 'synthesizer':
                return first
            if step.role == 'repair':
                self.assertIsNotNone(repair)
                return repair
            if 'final_draft' in packet:
                return (votes or {}).get(step.role, APPROVE)
            return '合稿前的成员意见'

        with (patch('delivery.team_config.resolve_team', return_value=roster),
              patch('delivery.team_config.chat_available', return_value=True),
              patch('delivery.views.current_connection', return_value=roster['proposer']),
              patch('delivery.adaptive_team_engine.generate_reply', side_effect=generate),
              patch('delivery.file_team_engine.generate_reply', side_effect=generate)):
            ids = team_summary()['default_member_ids'][:people]
            response = self.post(accepted_delivery_goal=offer['native_goal'], workflow='adaptive',
                                 participant_ids=ids, expected_max_calls=10, background=True,
                                 client_request_id=str(uuid.uuid4()), expected_task=str(self.task.pk),
                                 expected_task_updated_at=self.task.updated_at.isoformat())
            self.assertEqual(response.status_code, 202, response.content[:150])
            run = TeamRun.objects.get(pk=process_next_run())
            self.assertEqual(run.calls_used, len(calls))
            self.assertLessEqual(len(calls), 10)
            self.assertIn(run.status, ('completed', 'needs_review'), run.error)
        return calls, Artifact.objects.get(kind='bundle')

    def test_two_blind_reviews_after_one_objection_and_bounded_work(self):
        reject = '{"approved":false,"issues":["请把标题改成课堂问卷，原题外的个人备注需删除"]}'
        calls, artifact = self.run_files(files(), repair=files(title='课堂问卷'), work=4, votes={'verifier': reject})
        self.assertEqual(len(calls), 10)
        self.assertEqual(calls['synthesizer']['final_assignment']['id'], 'worker_4')
        self.assertIn('原题外的个人备注', str(calls['repair']['final_review']))
        for role, title in (('verifier', '课堂汇报'), ('recheck', '课堂问卷')):
            self.assertEqual(calls[role], calls['peer_' + role])
            self.assertEqual(calls[role]['final_draft']['summary'], title)
            self.assertNotIn('原题外的个人备注', str(calls[role]))
            self.assertNotIn('合稿前的成员意见', str(calls[role]))
        self.assertEqual(artifact.review_status, 'ready')
        record = artifact.validation['file_review']
        self.assertEqual({m['model'] for m in record['reviewers']}, {'synthetic-b', 'synthetic-c'})
        self.assertEqual(record['changes'][0]['before'], '# 课堂汇报')
        self.assertEqual(record['changes'][0]['after'], '# 课堂问卷')
        self.assertIn('原题外的个人备注', record['reasons'][0])

    def test_peer_veto_after_repair_keeps_draft_without_native_downloads(self):
        objection = '{"approved":false,"issues":["缺少老师要求的抽样方法"]}'
        calls, artifact = self.run_files(files(), repair=files(), votes={'peer_verifier': objection,
                                                                         'peer_recheck': objection})
        self.assertIn('缺少老师要求', str(calls['repair']))
        self.assertEqual(artifact.review_status, 'draft')
        self.assertEqual(artifact.outputs.count(), 0)
        self.assertIn('缺少老师要求', str(artifact.validation['file_review']['unresolved']))

    def test_system_conflict_skips_first_vote_then_reads_back_both_downloads(self):
        calls, artifact = self.run_files(files(BAD), repair=files())
        self.assertNotIn('verifier', calls)
        self.assertNotIn('peer_verifier', calls)
        self.assertIn('数据冲突', str(calls['repair']['system_checks']))
        self.assertIn('原要求', str(calls['recheck']['system_checks']))
        self.assertEqual(artifact.review_status, 'ready')
        self.assertIn('C2', artifact.validation['file_review']['comparisons'][0]['detail'])
        base = f'/api/artifacts/{artifact.id}/exports/'
        excel = load_workbook(io.BytesIO(self.client.get(base+'xlsx').content))
        self.assertEqual((excel.active['B2'].value, excel.active['C2'].value), (60, .75))
        excel.close()
        deck = Presentation(io.BytesIO(self.client.get(base+'pptx').content))
        self.assertEqual(len(deck.slides), 4)
        self.assertIn('75%', ''.join(getattr(s, 'text', '') for s in deck.slides[1].shapes))
        for message, expected in [('只把标题改成读者反馈，其他不变', 4), ('请精简到3页', 3), ('放宽页数', None)]:
            response = self.client.post('/api/delivery-format', {'content': message,
                                        'previous_artifact': str(artifact.id)}, content_type='application/json')
            self.assertEqual(response.json().get('required_slides'), expected)

    def test_persistent_wrong_total_stops_at_draft(self):
        wrong = files(GOOD.replace('20,', '30,'))
        calls, artifact = self.run_files(wrong, repair=wrong)
        self.assertEqual(artifact.review_status, 'draft')
        self.assertNotIn('recheck', calls)
        self.assertIn('90', str(artifact.validation['file_review']['unresolved']))
        self.assertIn('90', str(artifact.validation['checks']))
        self.assertNotIn('缺少与这份稿件一致的文件回读记录', str(artifact.validation))
        self.assertNotIn('exports', artifact.validation)
        self.assertFalse(artifact.outputs.exists())

    def test_removing_the_conflicting_metric_cannot_turn_a_draft_into_an_approval(self):
        calls, artifact = self.run_files(files(BAD), repair=files('项目,说明\n结论,多数认同'))
        self.assertNotIn('recheck', calls)
        self.assertEqual(artifact.review_status, 'draft')
        self.assertIn('无法再次对照', str(artifact.validation['file_review']['unresolved']))
        self.assertFalse(artifact.outputs.exists())

    def test_removing_a_wrong_percentage_column_is_not_a_repair(self):
        calls, artifact = self.run_files(files(GOOD.replace('75%', '80%')),
                                        repair=files('回答,人数\n支持,60\n其他,20\n合计,80'))
        self.assertNotIn('recheck', calls)
        self.assertEqual(artifact.review_status, 'draft')
        self.assertIn('无法再次复算占比', str(artifact.validation['file_review']['unresolved']))

    def test_two_model_selection_never_adds_a_third(self):
        calls, artifact = self.run_files(files(slides=2), repair=files(), people=2)
        self.assertEqual(artifact.review_status, 'ready')
        self.assertNotIn('peer_recheck', calls)
        self.assertEqual(len(artifact.validation['file_review']['reviewers']), 1)
        self.assertFalse(AgentStep.objects.filter(model='synthetic-c').exists())
