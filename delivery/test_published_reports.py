import hashlib
import uuid

from django.contrib.auth import get_user_model
from django.test import TestCase

from workspace.models import Artifact, Conversation, Message, Task
from .models import TeamRun
from .report_followups import resolve_report


class PublishedReportTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(email='reader@example.test', password='Fixture-pass-123!')
        self.client.force_login(self.owner)
        self.chat = Conversation.objects.create(owner=self.owner)
        self.task = Task.objects.create(conversation=self.chat, owner=self.owner, status='completed',
                                        goal='乙场地周三前可免费取消；同一平台询问，不预订。')
        self.advice = '确认“周三前”的具体截止时刻。“28号前”这类相对说法要问清到几点。'
        self.raw = '## 当前建议与条件\n' + self.advice + '\n\n## 主要依据\n- 引用显示格式示例：“28号前”。'
        self.message = Message.objects.create(conversation=self.chat, role='assistant', content=self.raw)
        self.artifact = Artifact.objects.create(task=self.task, owner=self.owner, name='圆桌协作成果.md', content=self.raw)
        self.run = TeamRun.objects.create(task=self.task, execution_id=uuid.uuid4(), team_revision='test',
            workflow='decision_v1', status='completed', decision_state={
                'phase': 'completed', 'result_message_id': str(self.message.pk), 'summary': {'recommendation': self.advice}})

    def test_read_preview_download_and_followup_agree_without_rewriting_history(self):
        conversation = self.client.get(f'/api/conversations/{self.chat.pk}').json()
        summary = conversation['tasks'][0]['runs'][0]['decision']['summary']['recommendation']
        self.assertIn('“周三前”', summary)
        self.assertNotIn('28号前', summary)
        public = conversation['messages'][0]['content']
        self.assertTrue(public.startswith('## 当前建议与条件\n' + summary))
        self.assertIn('引用显示格式示例：“28号前”', public)
        preview = self.client.get(f'/api/artifacts/{self.artifact.pk}/detail').json()['artifact']
        self.assertEqual(preview['summary'], public)
        self.assertEqual(preview['content'], public)
        download = self.client.get(f'/api/artifacts/{self.artifact.pk}/download')
        self.assertEqual(download.content.decode(), public)
        self.assertEqual(resolve_report(self.chat, '上一轮报告的依据是什么？')['report'], public)
        self.message.refresh_from_db()
        self.artifact.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(self.message.content, self.raw)
        self.assertEqual(self.artifact.content, self.raw)
        self.assertEqual(self.run.decision_state['summary']['recommendation'], self.advice)

    def test_report_conditions_match_conversation_artifact_and_followup_but_not_historical_quotes(self):
        from .decision_report import option_line
        from .draft_wording import qualify_progress_options
        goal = '未证实的办事时间调整能写进欢迎信吗？'
        option = {'name':'信中只写“正在核实”','tradeoffs':'马上就可以发。','conditions':'以正式通知为准。'}
        advice = '不要声称时间已经改变。欢迎信可以写“社区正在核实，有消息再通知”。'
        step = '欢迎信按“正在核实、有消息再通知”表述。'
        raw = ('## 当前建议与条件\n' + advice + '\n\n## 下一步\n- ' + step + '\n\n## 方案比较\n'
               + option_line(option) + '\n\n## 成员发言\n- ' + advice)
        self.task.goal = goal
        self.task.save(update_fields=['goal'])
        self.run.decision_state['summary'] = {'recommendation':advice,'next_steps':[step],'options':[option]}
        self.run.save(update_fields=['decision_state'])
        self.message.content = self.artifact.content = raw
        self.message.save(update_fields=['content'])
        self.artifact.save(update_fields=['content'])
        data = self.client.get(f'/api/conversations/{self.chat.pk}').json()
        public = data['messages'][0]['content']
        summary = data['tasks'][0]['runs'][0]['decision']['summary']
        self.assertIn('可先省略',summary['recommendation'])
        self.assertIn(summary['next_steps'][0], public)
        self.assertIn('只有确实已开始',summary['options'][0]['conditions'])
        self.assertIn(option_line(summary['options'][0]),public)
        self.assertEqual(public.count('只有确实已开始'),1)
        self.assertTrue(public.endswith('## 成员发言\n- ' + advice))
        self.assertEqual(public.count('社区正在核实'),1)
        self.assertEqual(self.client.get(f'/api/artifacts/{self.artifact.pk}/download').content.decode(),public)
        self.assertEqual(resolve_report(self.chat,'上一轮报告里有哪些选项？')['report'],public)
        self.assertEqual(qualify_progress_options([option],['正在核实。']),[option])
        self.assertEqual(qualify_progress_options(summary['options'],[goal]),summary['options'])
        self.message.refresh_from_db()
        self.artifact.refresh_from_db()
        self.assertEqual(self.message.content,self.artifact.content)
        self.assertEqual(self.message.content,raw)

    def test_unrelated_text_artifact_and_user_message_stay_verbatim(self):
        other = Artifact.objects.create(task=self.task, owner=self.owner, name='圆桌协作成果.md',
                                        content=self.raw + '\n用户手记')
        user_turn = Message.objects.create(conversation=self.chat, role='user', content=self.raw)
        self.assertEqual(self.client.get(f'/api/artifacts/{other.pk}/download').content.decode(), other.content)
        messages = self.client.get(f'/api/conversations/{self.chat.pk}').json()['messages']
        self.assertEqual(next(m['content'] for m in messages if m['id'] == str(user_turn.pk)), self.raw)

    def test_archived_user_quote_matches_in_json_download_and_followup_without_editing_source(self):
        quote = '甲店90元只含20张。'
        self.task.goal = '比较最新报价。' + quote
        self.task.save(update_fields=['goal'])
        text = '用户更正：' + quote
        self.run.decision_state['summary']['basis'] = [{'text': text, 'status': 'unverified', 'evidence_ids': []}]
        self.run.decision_state['evidence'] = [{'id': 'E4', 'source': 'U1', 'type': 'user', 'excerpt': quote,
            'scope': '本轮报价', 'name': '用户原话', 'source_sha256': hashlib.sha256(self.task.goal.encode()).hexdigest()}]
        self.run.save(update_fields=['decision_state'])
        raw = self.raw + '\n- [暂无法核实] ' + text
        self.message.content = self.artifact.content = raw
        self.message.save(update_fields=['content'])
        self.artifact.save(update_fields=['content'])

        chat = self.client.get(f'/api/conversations/{self.chat.pk}').json()
        shown = chat['messages'][0]['content']
        self.assertIn('[用户提供（未经外部核实）] ' + quote + '（依据 E4）', shown)
        self.assertEqual(chat['tasks'][0]['runs'][0]['decision']['report_references'][0]['ids'], ['E4'])
        self.assertEqual(self.client.get(f'/api/artifacts/{self.artifact.pk}/download').content.decode(), shown)
        followup = resolve_report(self.chat, '上一轮报告的依据是什么？')
        self.assertEqual(followup['report'], shown)
        self.assertEqual(followup['prior_evidence'][0]['excerpt'], quote)
        self.message.refresh_from_db()
        self.assertEqual(self.message.content, raw)
