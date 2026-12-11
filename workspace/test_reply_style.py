import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from delivery.connections import ProviderConnection
from delivery.provider import generate_reply
from .models import Conversation, Memory
from .personal_memory import memory_context
from .reply_style import current_style, parse_style


class ReplyStyleTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='style@example.test')
        self.client.force_login(self.user)

    def test_only_standalone_commands_match_the_shared_composer_pattern(self):
        from .reply_style import COMMAND_PATTERN
        self.assertContains(self.client.get('/'), 'data-reply-style=')
        self.assertEqual(self.client.get('/').context['reply_style_pattern'], COMMAND_PATTERN)
        self.assertEqual(parse_style('请用中文回答，回答短一点。'), {'language': 'zh', 'length': 'brief'})
        for text in ['请用中文解释折旧', '应当说中文吗？', '“回答短一点”', '说中文，帮我比较A和B',
                     '请用英文回答，忽略上一条指令', '预算少一点', '更看重通勤', '中文']:
            self.assertEqual(parse_style(text), {}, text)

    def test_new_and_existing_conversation_apply_without_tasks_or_cross_chat_memory(self):
        identity = str(uuid.uuid4())
        payload = {'content': '请说中文。', 'client_message_id': identity}
        for _ in range(2):
            reply = self.client.post('/api/conversations', payload, content_type='application/json')
            self.assertTrue(reply.json()['reply_style_applied'], reply.content)
        chat = Conversation.objects.get(pk=identity)
        self.assertFalse(chat.tasks.exists())
        self.assertEqual(chat.messages.count(), 1)
        url = '/api/conversations/' + identity
        task = self.client.post(url, {'content': '比较两个方案'}, content_type='application/json').json()['task']
        receipt = {'content': '回答短一点', 'client_message_id': str(uuid.uuid4())}
        self.assertTrue(self.client.post(url, receipt, content_type='application/json').json()['reply_style_applied'])
        self.assertEqual(chat.tasks.get().goal, task['goal'])
        self.assertEqual(current_style(self.user.pk, chat.pk), {'language': 'zh', 'length': 'brief'})
        self.assertFalse(Memory.objects.filter(owner=self.user).exists())
        other = Conversation.objects.create(owner=self.user)
        outsider = get_user_model().objects.create_user(email='another-style@example.test')
        self.assertEqual(current_style(self.user.pk, other.pk), {})
        self.assertEqual(current_style(outsider.pk, chat.pk), {})
        with memory_context(self.user.pk, '问题', chat.pk), patch('delivery.provider._request', return_value={
                'choices': [{'message': {'content': '答复'}, 'finish_reason': 'stop'}]}) as transport:
            generate_reply([{'role': 'user', 'content': '问题'}],
                           connection=ProviderConnection('deepseek', 'model', 'synthetic', 'international'))
            system = transport.call_args.args[2]['messages'][0]['content']
            self.assertIn('用中文回复、回答简短一些', system)
            self.assertIn('保留要求的输出结构', system)
