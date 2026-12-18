import io
import json
from zipfile import ZipFile
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from workspace.models import Artifact, Conversation, Message, Task
from .catalog import IMPLEMENTED
from .connections import get_connection
from .models import CapabilityEvidence, RequestBudget, TeamRun
from .provider import ProviderError
from .team_config import team_summary


@override_settings(AI_MODEL='test/model', AI_GATEWAY_API_KEY='synthetic', SERVICE_REGION='test', TEAM_ROLE_CONNECTIONS={})
class FileWorkflowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='files-flow@example.test', password='ExamplePass123!')
        self.client.force_login(self.user)
        self.conversation = Conversation.objects.create(owner=self.user, title='多文件合成流程')
        self.message = Message.objects.create(conversation=self.conversation, role='user', content='生成一个Python源码和说明文件')
        self.task = Task.objects.create(owner=self.user, conversation=self.conversation, goal=self.message.content, status='waiting')
        self.url = f'/api/conversations/{self.conversation.id}/collaborate'
        connection = get_connection()
        for capability in IMPLEMENTED:
            CapabilityEvidence.objects.create(capability=capability, provider=connection.provider,
                model=connection.model, connection_fingerprint=connection.fingerprint, service_region=connection.service_region,
                evidence='Synthetic test only', verified_at=timezone.now(), expires_at=timezone.now() + timezone.timedelta(days=1),
                enabled=True, region_approved=True, compliance_approved=True)
        self.files = {'summary': '源码已准备，未进行功能运行。', 'files': [
            {'path': 'src/main.py', 'content': 'print("version one")'},
            {'path': 'README.md', 'content': '这是合成样例；尚未运行代码。'}]}
        self.responses = ['独立方案甲', '替代方案乙', '交叉审查意见', json.dumps(self.files), '{"approved":true,"issues":[]}']

    def post(self, **changes):
        body = {'confirm_cost': True, 'expected_team': team_summary()['revision'],
                'delivery_mode': 'files', 'expected_max_calls': 7, **changes}
        return self.client.post(self.url, json.dumps(body), content_type='application/json')

    def test_only_explicit_slide_counts_are_binding(self):
        for goal, n in [
            ('做一份四页 PPT，附一份 Excel 统计表。', 4),
            ('把提纲做成 6 页的演示文稿', 6), ('生成一份十一页PPT', 11),
            ('制作 PPT，一共 12 页。', 12), ('制作幻灯片，含封面共两页', 2),
            ('做个 3 到 5 页的 PPT', None), ('生成约四页的 PPT', None),
            ('制作三页PPT左右', None), ('做一份四页 PPT，不含封面', None),
            ('把 5 页 PPT 的内容做成 Word', None), ('制作 PPT，共 4 页以内', None),
            ('制作一份3页PPT，算了，改成4页PPT', None), ('生成 62 页 PPT', None),
        ]:
            with self.subTest(goal=goal):
                offer = self.client.post('/api/delivery-format', {'content': goal},
                                         content_type='application/json').json()
                self.assertEqual(offer.get('required_slides'), n)
                if n:
                    self.assertIn(f'含封面共 {n} 页', offer['native_goal'])

    def test_format_preview_distinguishes_outputs_from_inputs(self):
        for original, formats, replacements in [
            ('请帮我导出一个 PDF 文件', ['PDF'], ['HTML']),
            ('来份 PDF 吧', ['PDF'], ['HTML']),
            ('再来一个 XLSX 文件', ['XLSX'], ['CSV']),
            ('文字就行，还是给我一份 Excel', ['XLSX'], ['CSV']),
            ('读取这份 PDF，生成 XLSX 工作簿', ['XLSX'], ['CSV']),
            ('把报告导出 DOCX 和 PPTX', ['DOCX', 'PPTX'], ['Markdown']),
            ('生成 Word，Excel，PPT 和 PDF', ['DOCX', 'XLSX', 'PPT', 'PDF'], ['Markdown', 'CSV', 'HTML']),
            ('把图书馆问卷做成四页 PPT，附一份 Excel 统计表。', ['PPT', 'XLSX'], ['Markdown', 'CSV']),
            ('生成 Word 和 PDF，另附上 Excel 表格', ['DOCX', 'PDF', 'XLSX'], ['Markdown', 'HTML', 'CSV']),
            ('制作一份 PPT，我已附上 Excel 作为参考', ['PPT'], ['Markdown']),
            ('生成 PDF，不要附上 Excel', ['PDF'], ['HTML']),
            ('把这段话写入 Word', ['DOCX'], ['Markdown']),
            ('给我逐页点评PPT再导出一份PDF', ['PDF'], ['HTML']),
            ('帮我核对这份PPT并生成修改后的PPTX', ['PPTX'], ['Markdown']),
            ('帮我做一份数据分析PPT', ['PPT'], ['Markdown']),
            ('请导出一份年度总结 PPTX', ['PPTX'], ['Markdown']),
            ('将审查意见整理成幻灯片', ['PPTX'], ['Markdown']),
            ('制作一份 PowerPoint', ['PPTX'], ['Markdown']),
            ('把之前的文件改成PPTX', ['PPTX'], ['Markdown']),
            ('请生成幻灯片分析以下数据', ['PPTX'], ['Markdown']),
            ('做一份 PPT 内容包括市场分析和下一步', ['PPT'], ['Markdown']),
            ('生成一个PPT总结本月销售情况', ['PPT'], ['Markdown']),
            ('Convert input.pdf to a DOCX document', ['DOCX'], ['Markdown']),
            ('请生成 `会议记录.docx`', ['DOCX'], ['Markdown']),
            ('以 PDF 格式交付', ['PDF'], ['HTML']),
            ('请按 PDF 格式输出这份报告。', ['PDF'], ['HTML']),
            ('Could you turn this into a PDF?', ['PDF'], ['HTML']),
            ('请润色「生成一份 PDF」，并导出 DOCX', ['DOCX'], ['Markdown']),
            ('请制作“会议记录.docx”', ['DOCX'], ['Markdown']),
            ('导出 PDF，不生成 Word', ['PDF'], ['HTML']),
            ('无须生成 Word，给我一份 Excel', ['XLSX'], ['CSV']),
            ('只给译文：“发送一份 PDF”，并导出 PPT', ['PPT'], ['Markdown']),
            ('翻译：帮我导出为 DOCX，并导出 PDF', ['PDF'], ['HTML']),
            ('@Kimi：翻译：我需要 PDF，同时制作 PPT', ['PPT'], ['Markdown']),
            ('＠千问 来份 PDF 吧', ['PDF'], ['HTML']),
            ('Translate: create a PDF, then export a DOCX', ['DOCX'], ['Markdown']),
        ]:
            with self.subTest(original=original):
                offer = self.client.post('/api/delivery-format', {'content': original}, content_type='application/json').json()
                self.assertEqual(offer['requested_formats'], formats)
                self.assertEqual(offer['replacement_formats'], replacements)
                self.assertTrue(offer['replacement_goal'].startswith(original + '\n'))
        for text in ('分析附件 PDF', '怎么导出 PDF？', '请总结这份 PDF 的内容', '读取 PDF 生成 CSV',
                     '我已附上 Excel，请检查合计', '怎么把一段文字写入 Word？', '写入已有的 Excel 表格',
                     '给我逐页审查这份PPT', '帮我做一次PPT审查', '给我逐页点评PPT', '给我检查我上传的PPTX文件',
                     '请给我幻灯片第3页的改进建议', '帮我改写这份PPT的文案', '我需要对这份演示文稿进行审阅',
                     '给我 PowerPoint 的逐页修改意见', 'Give me a review of this PPTX', '需要逐页看一下这个 PPT',
                     '分析 PPTX，制作一份 Markdown 报告',
                     '请生成预算表，但这次不要生成文件', '请生成 PDF，直接用文字',
                     'Write a summary of the attached PDF', 'Make a Word cloud', 'write a 300-word summary',
                     '解释引用\n> 导出一个 PDF', '把 PDF 导出为 CSV',
                     '我需要这份 PDF 里的关键数据，直接列在聊天里。', 'Give me the highlights of this PDF in three bullet points.',
                     '给我一个 Excel 公式', 'Write an Excel formula to sum these values',
                     '给我说明 PDF 和 Word 的区别', '请生成一个可以查看 PDF 的 HTML 网页',
                     '翻译“给我一个 PDF 文件”', '把“请输出 PPT”翻成英文', '请翻译这句话：做一个 Word 文档。',
                     'Rewrite “Create a PDF” in a friendlier tone.', '不生成 PDF', '别再导出 Word',
                     '我不需要 Excel', '只给译文：生成一份 PDF。', '重写“导出 PPT”，改得更简洁',
                     '只改标点：给我一份 PDF。', '请将下文译成英语：请制作一份 Excel。',
                     'Translate into English: 请生成 PDF。', 'Rewrite this politely: Generate a Word file.',
                     '请导出 Word，无须生成任何文件', '请生成 Excel，但不生成文件',
                     '请生成 PDF，算了，文字就行，不用做文件', '我要 XLSX，改成文字，别做文件',
                     '不用做 PDF', '不要来一份 PDF', '来份 PDF 的说明', 'Word 这个单词怎么发音？',
                     '帮我翻译：我需要 PDF 文件，同时分析风险', '@DeepSeek 请翻译：请导出 PPT',
                     '翻译“我需要 PDF”，然后核对里面的数字', '润色' + '“' * 4000 + '「请生成 PDF」'):
            with self.subTest(text=text):
                self.assertEqual(self.client.post('/api/delivery-format', {'content': text},
                                 content_type='application/json').json(), {'requested_formats': []})

    @patch('delivery.file_team_engine.generate_reply')
    def test_single_writer_one_call_requires_new_consent_and_never_fabricates_a_review(self, generate):
        self.task.goal = self.message.content = '制作 Word 课堂报告'
        self.task.save()
        self.message.save()
        goal = self.client.post('/api/delivery-format', {'content': self.task.goal},
                                content_type='application/json').json()['native_goal']
        member = team_summary()['default_member_ids'][0]
        args = dict(workflow='adaptive', participant_ids=[member], expected_max_calls=1,
                    accepted_delivery_goal=goal, solo_files=True)
        for changes in ({'solo_files':False}, {'solo_files':1}, {'expected_max_calls':2},
                        {'expected_max_calls':True}, {'participant_ids':[]}, {'workflow':'fixed'}):
            self.assertEqual(self.post(**{**args, **changes}).status_code, 400)
        self.assertEqual(self.post(**{**args, 'accepted_delivery_goal':'wrong'}).status_code, 422)
        generate.assert_not_called()
        generate.return_value = json.dumps({'summary':'问卷汇报', 'files':[
            {'path':'学生问卷.docx.md','content':'# 图书馆问卷\n\n有效样本为 80 份。'}]})
        response = self.post(**args)
        self.assertEqual(response.status_code, 200, response.content[:400])
        generate.assert_called_once()
        run = TeamRun.objects.get()
        self.assertEqual((run.calls_used,run.max_calls), (1,1))
        self.assertEqual(list(run.steps.values_list('role',flat=True)),['synthesizer'])
        self.assertIn('未做交叉复核', Message.objects.get(role='assistant').content)
        artifact = Artifact.objects.get()
        self.assertTrue(artifact.validation['solo_files'])
        self.assertEqual(artifact.outputs.get().format, 'DOCX')

    @patch('delivery.file_team_engine.generate_reply')
    def test_single_writer_has_no_hidden_retry_or_unverified_output(self, generate):
        generate.return_value = json.dumps({**self.files, 'files':[{'path':'test.py','content':'print(nam)'}]})
        result = self.post(workflow='adaptive', participant_ids=team_summary()['default_member_ids'][:1],
                           expected_max_calls=1, solo_files=True)
        self.assertEqual(result.status_code, 422, result.content[:400])
        generate.assert_called_once()
        artifact = Artifact.objects.get()
        self.assertEqual(artifact.review_status,'draft')
        self.assertFalse(artifact.validation['passed'])
        self.assertFalse(artifact.outputs.exists())

    @patch('delivery.file_team_engine.generate_reply')
    def test_wrong_slide_count_is_returned_for_repair_before_model_review(self, generate):
        self.task.goal = '制作一份三页的 PPT'
        self.task.save()
        self.message.content = self.task.goal
        self.message.save()
        def deck(extra):
            return json.dumps({'summary': '问卷汇报', 'files': [
                {'path': '问卷.pptx.md', 'content': '# 汇报\n\n## 样本\n\n80 份问卷' + extra}]})
        generate.side_effect = self.responses[:3] + [deck(''), deck('\n\n## 局限\n\n抽样方法未知。'),
                                                      self.responses[-1]]
        offer = self.client.post('/api/delivery-format', {'content': self.task.goal},
                                 content_type='application/json').json()
        result = self.post(accepted_delivery_goal=offer['native_goal'])
        self.assertEqual(result.status_code, 200, result.content[:300])
        self.assertEqual(generate.call_count, 6)
        repair = json.loads(generate.call_args_list[4].args[0][0]['content'])['system_checks']
        self.assertFalse(repair['passed'])
        self.assertIn('要求含封面共 3 页，实际排版后为 2 页', repair['checks'][-1]['detail'])
        artifact = Artifact.objects.get(kind='bundle')
        self.assertIn('符合含封面共 3 页的要求', artifact.validation['exports'][0]['detail'])
        self.assertEqual(artifact.outputs.count(), 1)

    @patch('delivery.file_team_engine.generate_reply')
    def test_verified_native_files_match_the_archive_are_owned_and_cascade(self, generate):
        from workspace.models import ArtifactOutput
        from .office.exports import MIME
        self.task.goal = '为校园问卷制作 PPT、Word、Excel 和 PDF'
        self.task.save()
        self.message.content = self.task.goal
        self.message.save()
        files = {'summary': '课堂问卷结果', 'files': [
            {'path': '课堂汇报.pptx.md', 'content': '# 问卷结果\n\n## 支持人数\n\n60 ÷ 80 = 75%'},
            {'path': '情况说明.md', 'content': '# 问卷结果\n\n80 份有效问卷中，60 人支持。'},
            {'path': '表格.csv', 'content': '人数,比例\n60,75%'},
        ]}
        generate.side_effect = self.responses[:3] + [json.dumps(files), self.responses[-1]]
        offer = self.client.post('/api/delivery-format', {'content': self.task.goal}, content_type='application/json').json()
        self.assertEqual(offer['native_formats'], ['PPTX', 'DOCX', 'XLSX', 'PDF'])
        self.assertEqual(self.post(accepted_delivery_goal=offer['native_goal']+'改为别的').status_code, 422)
        generate.assert_not_called()
        result = self.post(accepted_delivery_goal=offer['native_goal'])
        self.assertEqual(result.status_code, 200, result.content[:300])
        self.assertEqual(generate.call_count, 5)
        self.assertIn('主题.pptx.md', generate.call_args_list[3].kwargs['system_instruction'])
        checks = json.loads(generate.call_args.args[0][0]['content'])['system_checks']
        self.assertTrue(checks['passed'])
        self.assertEqual(sum('生成与回读' in c['check'] for c in checks['checks']), 4)
        artifact = Artifact.objects.get(kind='bundle')
        self.assertEqual(artifact.outputs.count(), 4)
        url = f'/api/artifacts/{artifact.id}'
        detail = self.client.get(url + '/detail').json()['artifact']
        self.assertEqual([e['format'] for e in detail['exports']], offer['native_formats'])
        with ZipFile(io.BytesIO(self.client.get(url + '/download').content)) as archive:
            self.assertEqual(len(archive.namelist()), 7)
            for item in detail['exports']:
                reply = self.client.get(item['url'])
                self.assertEqual(reply.status_code, 200)
                self.assertEqual(reply['Content-Type'], MIME[item['format']])
                self.assertEqual(reply.content, archive.read(item['name']))
                self.assertIn('no-store', reply['Cache-Control'])
                self.assertEqual(len(reply.content), item['size'])
        mutated = [{**f, 'content': f['content'] + ' 修改'} if f['path'] == '情况说明.md' else f
                   for f in artifact.files]
        Artifact.objects.filter(pk=artifact.pk).update(files=mutated)
        self.assertEqual(self.client.get(url + '/exports/docx').status_code, 409)
        self.assertEqual(self.client.get(url + '/download').status_code, 409)
        Artifact.objects.filter(pk=artifact.pk).update(files=artifact.files)
        artifact.outputs.filter(format='XLSX').update(data=b'broken')
        self.assertEqual(self.client.get(url + '/exports/xlsx').status_code, 409)
        self.assertEqual(self.client.get(url + '/download').status_code, 409)
        self.client.force_login(get_user_model().objects.create_user(email='other@example.test'))
        self.assertEqual(self.client.get(url + '/exports/docx').status_code, 404)
        self.conversation.delete()
        self.assertFalse(ArtifactOutput.objects.exists())

    @patch('delivery.file_team_engine.generate_reply')
    def test_percentage_in_pptx_requires_repair_before_verifier(self, generate):
        self.task.goal = '生成 PPTX'
        self.task.save()
        def draft(rate):
            return json.dumps({'summary': '原始调查', 'files': [
                {'path': '问卷.pptx.md', 'content': f'# 问卷\n\n## 比例\n\n60 ÷ 80 = {rate}%'}]})
        offer = self.client.post('/api/delivery-format', {'content': self.task.goal}, content_type='application/json').json()
        generate.side_effect = self.responses[:3] + [draft(80), draft(75), self.responses[-1]]
        result = self.post(accepted_delivery_goal=offer['native_goal'])
        self.assertEqual(result.status_code, 200, result.content[:300])
        run = TeamRun.objects.get()
        self.assertEqual([c['passed'] for c in run.checks], [False, True])
        self.assertIn('75%', run.checks[0]['checks'][-1]['detail'])
        artifact = Artifact.objects.get(kind='bundle')
        self.assertEqual(artifact.outputs.count(), 1)
        record = artifact.validation['file_review']
        self.assertTrue(record['revised'])
        self.assertIn('75%', record['reasons'][0])
        self.assertIn('reviewer', record)

    @patch('delivery.file_team_engine.generate_reply')
    def test_failed_native_review_only_retains_the_source_draft(self, generate):
        self.task.goal = '帮我生成 Excel'
        self.task.save()
        offer = self.client.post('/api/delivery-format', {'content': self.task.goal}, content_type='application/json').json()
        bad = '{"approved":false,"issues":["没有给出数据来源"]}'
        raw = json.dumps({'summary':'数据', 'files':[{'path':'数据.csv','content':'成本,数量\n20,5'}]})
        generate.side_effect = self.responses[:3] + [raw, bad, raw, bad]
        self.assertEqual(self.post(accepted_delivery_goal=offer['native_goal']).status_code, 422)
        artifact = Artifact.objects.get(kind='bundle')
        self.assertEqual(artifact.review_status, 'draft')
        self.assertFalse(artifact.outputs.exists())
        self.assertEqual(self.client.get(f'/api/artifacts/{artifact.id}/exports/xlsx').status_code, 409)

    @patch('delivery.file_team_engine.generate_reply')
    def test_confirmed_substitute_is_frozen_before_queue_and_replays_once(self, generate):
        original = '把季度预算导出成 XLSX'
        self.task.goal = original
        self.task.save()
        self.message.content = original
        self.message.save()
        offer = self.client.post('/api/delivery-format', {'content': original}, content_type='application/json').json()
        args = {'background': True, 'client_request_id': str(uuid.uuid4()), 'expected_task': str(self.task.pk),
                'expected_task_updated_at': self.task.updated_at.isoformat()}
        for options in ({}, {'accepted_delivery_goal': '另一个任务'}, {'delivery_mode': 'text'}):
            self.assertEqual(self.post(**args, **options).json()['code'], 'unsupported_delivery_format')
        self.assertFalse(TeamRun.objects.exists())
        self.assertFalse(RequestBudget.objects.filter(attempts__gt=0).exists())
        self.assertEqual(self.post(**args, accepted_delivery_goal=offer['replacement_goal']).status_code, 202)
        run = TeamRun.objects.get()
        self.assertEqual(run.decision_state['delivery_format'], offer)
        self.assertIn(offer['replacement_goal'], run.input_context[-1]['content'])
        self.assertEqual(Message.objects.get(role='user').content, original)
        self.assertTrue(self.post(**args, accepted_delivery_goal=offer['replacement_goal']).json()['replayed'])
        self.assertEqual(TeamRun.objects.count(), 1)
        generate.assert_not_called()

    @patch('delivery.file_team_engine.generate_reply')
    def test_missing_confirmed_file_type_is_repaired_before_delivery(self, generate):
        self.task.goal = '生成 XLSX'
        self.task.save()
        wrong = {'summary': '说明', 'files': [{'path': 'notes.md', 'content': '预算说明'}]}
        right = {'summary': '预算表', 'files': [{'path': 'budget.csv', 'content': '部门,预算\n研发,100'}]}
        generate.side_effect = ['独立方案', '替代方案', '审查意见', json.dumps(wrong), json.dumps(right),
                                '{"approved":true,"issues":[]}']
        offer = self.client.post('/api/delivery-format', {'content': self.task.goal}, content_type='application/json').json()
        result = self.post(accepted_delivery_goal=offer['replacement_goal'])
        self.assertEqual(result.status_code, 200, result.content)
        run = TeamRun.objects.get()
        self.assertFalse(run.checks[0]['passed'])
        self.assertTrue(run.checks[1]['passed'])
        self.assertEqual(Artifact.objects.get(kind='bundle').files, right['files'])

    @patch('delivery.file_team_engine.generate_reply')
    def test_file_mode_requires_explicit_seven_call_limit(self, generate):
        self.assertEqual(self.post(expected_max_calls=5).status_code, 400)
        self.assertEqual(self.post(expected_max_calls=True).status_code, 400)
        self.assertEqual(self.post(delivery_mode='execute').status_code, 400)
        generate.assert_not_called()
        self.assertFalse(TeamRun.objects.exists())

    @patch('delivery.file_team_engine.generate_reply')
    def test_complete_bundle_and_continue_modifying_create_separate_versions(self, generate):
        generate.side_effect = self.responses
        self.assertEqual(self.post().status_code, 200)
        first = Artifact.objects.get(kind='bundle')
        self.assertEqual((first.revision, first.review_status), (1, 'ready'))
        run = TeamRun.objects.get()
        self.assertEqual((run.max_calls, run.calls_used, run.delivery_mode), (7, 5, 'files'))
        self.assertTrue(run.checks[0]['passed'])
        self.assertEqual(run.steps.filter(status='skipped').count(), 2)
        response = self.client.post(f'/api/conversations/{self.conversation.id}',
                                   json.dumps({'content': '把输出改成version two，保留说明文件'}), content_type='application/json')
        self.assertEqual(response.status_code, 201)
        changed = {**self.files, 'files': [{**self.files['files'][0], 'content': 'print("version two")'}, self.files['files'][1]]}
        generate.side_effect = self.responses[:3] + [json.dumps(changed), self.responses[-1]]
        self.assertEqual(self.post().status_code, 200)
        context = json.loads(generate.call_args_list[5].args[0][0]['content'])['conversation']
        self.assertTrue(any('src/main.py' in entry['content'] and 'version one' in entry['content'] for entry in context))
        self.assertEqual(list(Artifact.objects.filter(kind='bundle').order_by('revision').values_list('revision', flat=True)), [1, 2])
        first.refresh_from_db()
        self.assertIn('version one', first.files[0]['content'])
        self.assertEqual(len(self.client.get(f'/api/conversations/{self.conversation.id}/artifacts').json()['artifacts']), 2)

    @patch('delivery.file_team_engine.generate_reply')
    def test_failed_recheck_preserves_draft_and_does_not_publish_final_message(self, generate):
        rejected = '{"approved":false,"issues":["需要改进说明"]}'
        generate.side_effect = self.responses[:4] + [rejected, self.responses[3], rejected]
        self.assertEqual(self.post().status_code, 422)
        artifact = Artifact.objects.get(kind='bundle')
        self.assertEqual(artifact.review_status, 'draft')
        self.assertEqual(TeamRun.objects.get().status, 'needs_review')
        self.assertFalse(Message.objects.filter(role='assistant').exists())
        self.assertEqual(RequestBudget.objects.get().attempts, 7)
        generate.side_effect = self.responses
        # A coarse Windows clock can give the next run the same timestamp as
        # this draft. Its empty review must not hide the preceding rejection.
        TeamRun.objects.update(created_at=artifact.created_at - timezone.timedelta(microseconds=1))
        with patch('django.utils.timezone.now', return_value=artifact.created_at):
            self.assertEqual(self.post().status_code, 200)
        packet = generate.call_args_list[7].args[0][0]['content']
        self.assertIn('需要改进说明', packet)

    @patch('delivery.file_team_engine.generate_reply')
    def test_later_provider_failure_keeps_downloadable_candidate_as_draft(self, generate):
        generate.side_effect = self.responses[:4] + [ProviderError('合成服务中断')]
        self.assertEqual(self.post().status_code, 502)
        artifact = Artifact.objects.get(kind='bundle')
        self.assertEqual(artifact.review_status, 'draft')
        self.assertEqual(self.client.get(f'/api/artifacts/{artifact.id}/download').status_code, 200)
        self.assertFalse(Message.objects.filter(role='assistant').exists())
        self.assertEqual(generate.call_count, 5)

    @patch('delivery.file_team_engine.generate_reply')
    def test_large_delivered_file_still_fits_followup_edit_context(self, generate):
        large = {'summary': '待实际运行的较大源码样例', 'files': [
            {'path': 'main.py', 'content': '# ' + 'x' * 17000 + '\nprint(1)\n'}]}
        generate.side_effect = self.responses[:3] + [json.dumps(large, ensure_ascii=False), self.responses[-1]]
        self.assertEqual(self.post().status_code, 200)
        self.client.post(f'/api/conversations/{self.conversation.id}', json.dumps({'content': '最后一行改为print(2)'}),
                         content_type='application/json')
        revised = {'summary': '已修改末行，仍未运行', 'files': [
            {'path': 'main.py', 'content': large['files'][0]['content'].replace('print(1)', 'print(2)')}]}
        generate.side_effect = self.responses[:3] + [json.dumps(revised, ensure_ascii=False), self.responses[-1]]
        response = self.post()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Artifact.objects.filter(kind='bundle').count(), 2)

    @patch('delivery.file_team_engine.generate_reply')
    def test_pause_before_repair_does_not_spend_remaining_budget(self, generate):
        invalid = json.dumps({**self.files, 'files': [{'path': 'main.py', 'content': 'def broken('}]})
        calls = iter(self.responses[:3] + [invalid])
        def pause(*args, **kwargs):
            result = next(calls)
            if 'broken' in result:
                self.client.post(f'/api/tasks/{self.task.id}/transition', json.dumps({'action': 'pause'}), content_type='application/json')
            return result
        generate.side_effect = pause
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(generate.call_count, 4)
        self.assertFalse(Artifact.objects.exists())
