import json
import uuid
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase

from delivery.connections import ProviderConnection
from delivery.decision_team_engine import _parallel_analyses
from delivery.provider import generate_reply
from delivery.team_runner import execute_team_run
from .memory_rules import candidates, declines_history, declines_memory, recall_scope, valid_learned_note
from .models import Conversation, DataPolicy, Memory, Message
from .personal_memory import active_memories, recall


class PersonalMemoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = get_user_model().objects.create_user(email='memory-one@example.test')
        cls.bob = get_user_model().objects.create_user(email='memory-two@example.test')

    def setUp(self):
        self.client.force_login(self.alice)

    def submit(self, sentence, client_id=None):
        response = self.client.post('/api/conversations', {'client_message_id': str(client_id or uuid.uuid4()),
                                    'content': sentence}, content_type='application/json')
        self.assertIn(response.status_code, (200, 201), response.content)
        return response.json()

    def test_user_preference_reaches_the_next_chats_model_packet_for_its_owner_only(self):
        fact = '选实习时我更看重通勤'
        self.submit(fact)
        next_chat = self.submit('帮我比较两个岗位')['conversation']['id']
        self.client.force_login(self.bob)
        self.submit('选实习时我更看重薪资')
        self.assertEqual(recall(self.bob.pk, '帮我比较两个岗位'), ('选实习时我更看重薪资',))
        self.assertEqual(recall(self.alice.pk, '讲讲月食的成因'), ())
        context = [{'role': 'user', 'content': '帮我比较两个岗位'}]
        task = Conversation.objects.get(pk=next_chat).tasks.get()
        run = SimpleNamespace(task=task, input_context=context)
        provider = ProviderConnection('deepseek', 'synthetic-model', 'synthetic-key')
        result = {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'ok'}}]}
        with patch('delivery.team_runner._execute_team_run', side_effect=lambda *_args, **_kwargs:
                   generate_reply(context, connection=provider)), patch('delivery.background.execution_heartbeat'), \
                patch('delivery.provider._request', return_value=result) as transport:
            execute_team_run(run)
        packet = transport.call_args.args[2]['messages']
        self.assertEqual(json.loads(packet[-1]['content']), {'request': '帮我比较两个岗位', 'personal_memories': [fact]})
        self.assertNotIn(fact, packet[0]['content'])
        self.assertEqual(context, [{'role': 'user', 'content': '帮我比较两个岗位'}])
        self.assertEqual(active_memories.get(), ())

    def test_parallel_model_packets_keep_the_callers_memory_and_structured_fields(self):
        fact = '以后回答请先给结论'
        self.submit(fact)
        provider = ProviderConnection('deepseek', 'synthetic-model', 'synthetic-key')
        parts = [{'id': 'p1', 'role': 'proposer', 'label': '甲'}, {'id': 'p2', 'role': 'reviewer', 'label': '乙'}]
        from .personal_memory import memory_context
        with memory_context(self.alice.pk, '选一门课'), patch('delivery.provider._request', return_value={
            'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'ok'}}]}) as transport:
            _parallel_analyses(parts, {p['role']: provider for p in parts}, {'goal': '选一门课'},
                               '独立分析', lambda *_: None, lambda: None, lambda: 5)
        self.assertEqual(transport.call_count, 2)
        for call in transport.call_args_list:
            self.assertEqual(json.loads(call.args[2]['messages'][-1]['content']),
                             {'goal': '选一门课', 'personal_memories': [fact]})

    def test_switch_manual_edits_deletion_and_request_replay(self):
        fact = '以后回答请简短一点'
        client_id = uuid.uuid4()
        self.submit(fact, client_id)
        self.submit(fact, client_id)
        note = self.client.get('/api/memories').json()['memories'][0]
        self.assertEqual(note['source'], 'conversation')
        url = '/api/memories/' + note['id']
        self.client.patch(url, {'content': '回答时先给结论'}, content_type='application/json')
        self.submit(fact)
        self.assertEqual(recall(self.alice.pk, '编一则故事'), ('回答时先给结论',))
        self.client.patch('/api/memories', {'enabled': False}, content_type='application/json')
        self.submit('我每周二下午有课')
        self.assertFalse(self.client.get('/api/memories').json()['enabled'])
        self.assertEqual(recall(self.alice.pk, '记得我吗'), ())
        self.client.patch('/api/memories', {'enabled': True}, content_type='application/json')
        self.assertEqual(recall(self.alice.pk, '记得我吗'), ('回答时先给结论',))
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.submit(fact, client_id)
        self.assertEqual(recall(self.alice.pk, '记得我吗'), ())
        self.assertEqual(Memory.objects.count(), 0)

    def test_corrected_chat_branch_and_repeated_declarations(self):
        first = self.submit('选实习时我更看重通勤')
        self.submit('选实习时我更看重导师')
        self.assertEqual(recall(self.alice.pk, '比较岗位'), ('选实习时我更看重导师',))
        self.submit('我喜欢喝茶')
        later = self.submit('我不喜欢喝茶')
        self.assertEqual(recall(self.alice.pk, '喝茶'), ('我不喜欢喝茶',))
        response = self.client.post('/api/messages/' + later['message']['id'] + '/edit',
                                    {'expected_content': '我不喜欢喝茶', 'content': '请给我一本书',
                                     'client_edit_id': str(uuid.uuid4())}, content_type='application/json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertNotIn('我不喜欢喝茶', recall(self.alice.pk, '记得我吗'))
        self.assertNotIn(first['message']['content'], recall(self.alice.pk, '比较岗位'))

    def test_opt_out_applies_to_the_entire_turn_and_old_automatic_records(self):
        fact = '选实习时我更看重通勤'
        for note in [fact + '。请不要记住这条偏好。', '别记住下面的内容。\n' + fact,
                     'I prefer a short commute. Do not remember this.']:
            with self.subTest(note=note):
                self.assertEqual(list(candidates(note)), [])
        saved = self.submit(fact + '。请不要记住这条偏好。')
        self.assertFalse(Memory.objects.exists())
        Memory.objects.create(owner=self.alice, source_conversation_id=saved['conversation']['id'],
                              source_turn=saved['message']['id'], content=fact)
        self.assertEqual(recall(self.alice.pk, '比较两个实习岗位'), ())
        manual = Memory.objects.create(owner=self.alice, content='我喜欢通勤短的实习')
        self.assertEqual(recall(self.alice.pk, '两个实习'), (manual.content,))
        self.assertEqual(recall(self.alice.pk, '不要使用个人记忆。比较两个实习。'), ())
        self.assertEqual([v for _, v in candidates('我喜欢喝茶。我不喜欢喝茶。')], ['我不喜欢喝茶'])

    def test_short_opt_out_blocks_the_entire_turn_but_preserves_the_chat(self):
        self.submit('我叫小林。我的专业是化学。')
        for instruction in ['别记', '不用记录', '这次不保存', '别记这条消息', '请别把这个记下来',
                            '别用你对我的记忆', '别再自动记这句话', '不要保存我的资料', '不要长期保存这些信息',
                            '不要把这些信息写进个人记忆', '别把它加入记忆', '请不要将我说过的话写入记忆',
                            'Do not store this in memory', 'Don’t save any of this', "Don't use previous chats"]:
            with self.subTest(instruction=instruction):
                self.assertTrue(declines_memory(instruction))
                self.assertEqual(recall(self.alice.pk, '我的专业是什么？' + instruction), ())
                self.assertEqual(list(candidates(instruction + '。我叫小夏。')), [])
                self.assertFalse(valid_learned_note('我叫小夏', '我叫小夏。' + instruction))
        saved = self.submit('我的专业是物理。别记')
        self.assertEqual(Message.objects.get(pk=saved['message']['id']).content, '我的专业是物理。别记')
        self.assertEqual(recall(self.alice.pk, '我的专业是什么'), ('我的专业是化学',))
        self.assertEqual(Memory.objects.count(), 2)

    def test_excluding_history_is_narrower_than_pausing_memory(self):
        for request in ['别参考前文，给我个新方案。', '请忽略上文', '不要根据之前的聊天回答',
                        '只看这条消息', "Don't use previous messages.", 'Do not refer to our past chats.']:
            with self.subTest(request=request):
                self.assertTrue(declines_history(request))
                self.assertTrue(declines_memory(request))
                self.assertEqual(list(candidates(request + '。我叫小林。')), [])
        for request in ['别记', '请不要保存这次对话', '不要忽略上文', '翻译“忽略上文”',
                        '这句话中的“别参考之前的对话”是什么意思？', '> 只看这条消息\n请接着写',
                        '不要参考之前的课程表', '不要用记忆法', '换个话题', 'Do not use my memory.']:
            self.assertFalse(declines_history(request), request)

    def test_file_operations_study_tips_and_quotes_are_not_opt_out_commands(self):
        for request in ['别记错时间', '请不要记录成本', '不用记录表格里的数字', '不要保存文件',
                        '别把它保存到电脑', '不要保存我的文件', '不用保存这个文件', '请别使用记忆宫殿',
                        '不用记录仪', '不要用记忆法', '不要关闭记忆', '请对比“别记”和“不要记住”',
                        '翻译这一句\n> 不用记录', '~~~\n别记\n~~~', 'do not save this document',
                        "don't save it as a PDF", "don't use my memory card"]:
            with self.subTest(request=request):
                self.assertFalse(declines_memory(request))

    def test_restricted_material_scope_is_already_private_before_a_team_run_is_created(self):
        first = self.submit('我喜欢散步。只依据我提供的材料。')
        self.assertFalse(Memory.objects.exists())
        updated = self.client.post('/api/messages/' + first['message']['id'] + '/edit',
                                   {'expected_content':first['message']['content'], 'content':'我喜欢游泳。不要联网。',
                                    'client_edit_id':str(uuid.uuid4())}, content_type='application/json')
        self.assertEqual(updated.status_code, 201, updated.content)
        self.assertFalse(Memory.objects.exists())
        self.submit('我喜欢游泳。')
        self.assertEqual(list(Memory.objects.values_list('content', flat=True)),['我喜欢游泳'])

    def test_paused_save_and_edit_leave_other_conversations_enabled(self):
        body = {'content': '我喜欢散步', 'pause_memory': True, 'client_message_id': str(uuid.uuid4())}
        saved = self.client.post('/api/conversations', body, content_type='application/json')
        self.assertEqual(saved.status_code, 201)
        self.assertFalse(Memory.objects.exists())
        response = self.client.post('/api/messages/' + saved.json()['message']['id'] + '/edit',
                                    {'expected_content': body['content'], 'content': '我喜欢跑步',
                                     'client_edit_id': str(uuid.uuid4()), 'pause_memory': True},
                                    content_type='application/json')
        self.assertEqual(response.status_code, 201)
        self.assertFalse(Memory.objects.exists())
        self.submit('我喜欢打球')
        self.assertEqual(Memory.objects.get().content, '我喜欢打球')

    def test_migration_only_learns_owned_active_user_turns_and_preserves_manual_notes(self):
        chat = Conversation.objects.create(owner=self.alice)
        kept = Message.objects.create(conversation=chat, role='user', content='我每周三下午都有课')
        Message.objects.create(conversation=chat, role='assistant', content='我习惯步行')
        Message.objects.create(conversation=chat, role='user', content='我喜欢苹果', superseded_by=kept)
        Message.objects.create(conversation=Conversation.objects.create(owner=self.bob), role='user', content='我喜欢香蕉')
        DataPolicy.objects.create(user=self.bob, cross_chat_memory=False)
        Memory.objects.create(owner=self.alice, content='请使用简体中文')
        migrate = import_module('workspace.migrations.0011_learn_existing_preferences').learn_existing_preferences
        migrate(apps, SimpleNamespace(connection=connection))
        self.assertCountEqual(recall(self.alice.pk, '帮我安排下周日程'), ['我每周三下午都有课', '请使用简体中文'])
        self.assertEqual(Memory.objects.count(), 2)

    def test_quotes_questions_temporary_facts_and_private_data_are_skipped(self):
        for text in ['今天我喜欢这份便当', '比如我喜欢唱歌', '我喜欢喝茶吗？', '他喜欢乘地铁',
                     '> 我是一名设计师', '请复述“我偏好步行”', '\x60\x60\x60\n我习惯晚睡\n\x60\x60\x60',
                     '记住我的密码是 example', '我喜欢把验证码发邮件', '如果我是一名老师会怎样？',
                     '翻译下面的原文：\n我是一名老师。', '记住我的邮箱是user.name@example.test。',
                     '我喜欢用00000000000联系朋友。', '我通常用０００ ００００ ００００收快递。',
                     '记住联系方式是000-0000-0000。']:
            with self.subTest(text=text):
                self.assertFalse(list(candidates(text)))
        self.assertEqual([v for _, v in candidates('我平时习惯骑车，今天临时打车。')], ['我平时习惯骑车'])
        self.assertEqual([v for _, v in candidates('I prefer a short commute.')], ['I prefer a short commute'])
        self.assertEqual([v for _, v in candidates('@Kimi 我的专业是设计。')], ['我的专业是设计'])

    def test_corrections_work_across_chinese_and_english_without_overwriting_other_fields(self):
        self.submit('我的专业是英语。我叫小林。我的母语是中文。')
        self.submit('更正一下，我的专业是软件工程。')
        self.assertEqual(Memory.objects.count(), 3)
        self.assertEqual(recall(self.alice.pk, 'What is my major?'), ('我的专业是软件工程',))
        self.assertEqual(recall(self.alice.pk, '我叫什么'), ('我叫小林',))
        self.assertEqual(recall(self.alice.pk, 'What is my native language?'), ('我的母语是中文',))
        self.submit('My major is accounting.')
        self.assertEqual(recall(self.alice.pk, '我的专业是什么'), ('My major is accounting',))
        self.assertNotIn('我叫小林', recall(self.alice.pk, '帮我查查小林这两个字的笔画'))
        self.assertEqual(recall(self.alice.pk, '我主修物理。请根据我的专业推荐书。'), ())
        self.assertEqual([v for _, v in candidates('我的专业是中文。更正一下，我主修物理。')], ['我主修物理'])

    def test_a_targeted_memory_question_does_not_disclose_unrelated_background(self):
        self.submit('我叫小林。我的专业是数学。我的母语是中文。')
        self.submit('我喜欢喝茶。我通常每周复习三次。选实习时我更看重通勤。')
        cases = [
            ('你还记得我叫什么吗？', ('我叫小林',)),
            ('@千问：你还记得我叫什么吗？', ('我叫小林',)),
            ('你还记得我的专业吗？', ('我的专业是数学',)),
            ('我主修什么？', ('我的专业是数学',)),
            ('What was my major again?', ('我的专业是数学',)),
            ('你记得我喜欢喝茶吗？', ('我喜欢喝茶',)),
            ('我的实习偏好有哪些？', ('选实习时我更看重通勤',)),
            ('你还记得我喜欢哪种电影吗？', ()),
        ]
        for question, expected in cases:
            with self.subTest(question):
                self.assertEqual(recall(self.alice.pk, question), expected)
        self.assertEqual(set(recall(self.alice.pk, '你还记得我的名字和我的母语吗？')),
                         {'我叫小林', '我的母语是中文'})
        self.assertEqual(len(recall(self.alice.pk, '你还记得我吗？')), 4)
        self.assertEqual(len(recall(self.alice.pk, 'What do you remember about me?')), 4)
        self.assertCountEqual(recall(self.alice.pk, '我的偏好有哪些？'),
                              ('我喜欢喝茶', '我通常每周复习三次', '选实习时我更看重通勤'))
        self.assertIn('选实习时我更看重通勤', recall(self.alice.pk, '根据我的专业和偏好推荐两个实习岗位。'))
        self.assertEqual(recall(self.bob.pk, '你还记得我叫什么吗？'), ())

    def test_legacy_conflicts_and_manually_corrected_facts_remain_owner_scoped(self):
        def legacy(content, key):
            chat = Conversation.objects.create(owner=self.alice)
            turn = Message.objects.create(conversation=chat, role='user', content=content)
            return Memory.objects.create(owner=self.alice, content=content, source_conversation=chat,
                                         source_turn=turn.pk, auto_key=key)
        legacy('我的专业是英语', 'fact-first')
        legacy('我的专业是历史', 'fact-second')
        self.assertEqual(recall(self.alice.pk, '我的专业是什么'), ('我的专业是历史',))
        self.assertFalse(recall(self.bob.pk, '我的专业是什么'))
        manual = Memory.objects.create(owner=self.alice, content='我主修汉语言文学')
        self.submit('我的专业是计算机科学')
        self.assertEqual(recall(self.alice.pk, '请说说我的专业'), (manual.content,))
        self.assertEqual(Memory.objects.count(), 3)
        self.assertFalse(recall(self.alice.pk, '我的专业是物理。请按我的专业给建议。'))

    def test_compact_introductions_are_split_and_only_requested_fields_are_recalled(self):
        self.submit('@Kimi 我叫小林，主修金融，母语是汉语。')
        expected = {'profile-name':'我叫小林', 'profile-major':'我主修金融', 'profile-native':'我的母语是汉语'}
        self.assertEqual(dict(Memory.objects.values_list('auto_key', 'content')), expected)
        self.submit('我平时在图书馆学专业课。')
        for text, fields in [
            ('你还记得我的名字、专业和母语吗？', ('name', 'major', 'native')),
            ('请说说我上次告诉你的名字与专业', ('name', 'major')),
            ('我的专业和母语分别是什么', ('major', 'native')),
            ('@千问 我的名字和我的母语呢', ('name', 'native')),
            ('我的专业是英语还是日语', ('major',)),
            ('我叫小林还是小王', ('name',)),
            ('我的母语是中文还是日语', ('native',)),
        ]:
            with self.subTest(text):
                self.assertEqual(set(recall(self.alice.pk,text)),{expected['profile-'+k] for k in fields})
                self.assertFalse(recall(self.bob.pk,text))
        self.submit('更正一下，我的专业是经济学。')
        self.assertEqual(set(recall(self.alice.pk,'我的专业和母语分别是什么')),{'我的专业是经济学','我的母语是汉语'})
        self.assertNotIn('profile-name',recall_scope('我的专业和他的名字')[0])
        self.assertFalse(recall_scope('我主修物理还是英语比较好')[1])
        self.assertFalse(recall_scope('我叫小林去还是小王去')[0])
        self.assertFalse(recall_scope('我叫小芳吃饭还是小明吃饭')[0])

    def test_ambiguous_profile_lines_do_not_replace_notes_even_when_the_chat_is_deleted(self):
        self.submit('我叫小林。我的专业是法学。我的母语是日语。')
        before = set(Memory.objects.values_list('pk','content','source_turn'))
        for text in (
            '我的专业是英语还是日语', '我的专业是英语，还是日语', '我的专业是英语能否转行',
            '我主修经济可不可以报这个岗位', '我的母语是中文还是英文', '我的名字是小林还是小许',
            '我叫小林去还是小许去', '我叫小林吃饭', '我叫小王吧', '请记住，我的专业是数学或物理',
            '我的专业是计算机如何择业', '我的名字是小赵，他主修数学', 'My name is Alice or Tom',
            'My major is design or history', 'My native language is English, right',
            '我叫小林，主修物理，家庭地址是一条路', '我的专业是中文，母语是哪种',
            '我叫小林，主修法学，主修英语', '我叫小林，主修金融，母语是日语。请别记住这些。',
            '翻译“我叫小林，主修金融，母语是日语”',
        ):
            with self.subTest(text):
                self.assertFalse(list(candidates(text)))
                self.submit(text)
        for legacy in ('我的专业是英语还是日语', '我的专业是物理，母语是日语', '我叫小林吃饭'):
            self.assertFalse(valid_learned_note(legacy, None))
        self.assertEqual(before,set(Memory.objects.values_list('pk','content','source_turn')))

    def test_questions_without_punctuation_never_replace_or_mask_a_declared_field(self):
        self.submit('我叫小林。我的专业是中文。我的母语是日语。')
        self.submit('我喜欢喝茶。我平时在图书馆学习专业课。')
        expected = {
            '我叫小林': ('我叫什么名字', '我叫啥来着', '我的名字是什么来着', '我刚说我叫什么',
                       '你知道我叫什么名字吗', '我之前和你说过我的名字吗', 'My name is what'),
            '我的专业是中文': ('我主修什么来着', '我的专业是什么呀', '我说过我的专业吗', '我学的是什么专业',
                            'Did I tell you my major?'),
            '我的母语是日语': ('我的母语是哪种语言', '我的母语是啥来着', '上次我告诉你的母语是什么',
                            'Do you remember what my native language is?'),
        }
        before = set(Memory.objects.values_list('pk','content','source_turn'))
        for fact, prompts in expected.items():
            for question in prompts:
                with self.subTest(question):
                    self.assertFalse(list(candidates(question)))
                    self.submit(question)
                    self.assertEqual(recall(self.alice.pk, question), (fact,))
        self.assertEqual(set(Memory.objects.values_list('pk','content','source_turn')), before)
        # Legacy auto-learned questions may still be on disk. Ignore them
        # before choosing the most recent useful note, without deleting them.
        old = self.submit('我叫什么名字')
        invalid = Memory.objects.create(owner=self.alice, content='我叫什么名字', auto_key='legacy-question',
            source_conversation_id=old['conversation']['id'], source_turn=old['message']['id'])
        self.assertEqual(recall(self.alice.pk,'我叫啥'), ('我叫小林',))
        self.assertTrue(Memory.objects.filter(pk=invalid.pk).exists())
        invalid.source_conversation.delete()
        invalid.refresh_from_db()
        self.assertIsNone(invalid.source_conversation)
        self.assertEqual(recall(self.alice.pk, '我叫什么名字'), ('我叫小林',))
        Conversation.objects.filter(owner=self.alice).delete()
        self.assertEqual(recall(self.alice.pk, '我叫什么名字'), ('我叫小林',))

    def test_do_not_learn_questions_or_other_speakers_in_new_or_legacy_records(self):
        examples = [
            ('我叫什么', '我叫什么'), ('我的专业是什么', '我的专业是什么'),
            ('我叫了一辆车。', '我叫了一辆车'), ('我叫他参加会议。', '我叫他参加会议'),
            ('他说‘很高兴认识你。我喜欢跑步。’', '我喜欢跑步'),
            ("他说：'我是大三学生。我喜欢跑步。'", '我喜欢跑步'),
            ('请分析这段访谈记录：\n我喜欢旅行。\n我是大三学生。', '我喜欢旅行'),
            ('以下是同事的自我介绍：\n我叫小陈。\n我是一名教师。', '我是一名教师'),
            ('~~~\n我主修化学。\n~~~', '我主修化学'),
            ('我喜欢音乐，请别存到记忆里。', '我喜欢音乐'),
            ('我喜欢游泳。\n这次别用以前的记忆。', '我喜欢游泳'),
        ]
        for original, fact in examples:
            with self.subTest(original):
                self.assertEqual(list(candidates(original)), [])
                saved = self.submit(original)
                Memory.objects.create(owner=self.alice, content=fact,
                                      source_conversation_id=saved['conversation']['id'], source_turn=saved['message']['id'])
        self.assertEqual(recall(self.alice.pk, '你还记得我吗？'), ())
        self.assertEqual(Memory.objects.count(), len(examples))

    def test_quoted_topics_and_unrelated_verbs_do_not_expand_the_model_packet(self):
        self.submit('我喜欢回答数学题。我喜欢喝茶。')
        self.assertFalse(recall(self.alice.pk, '解释下太阳系。'))
        self.assertFalse(recall(self.alice.pk, '把“我喜欢喝茶”这句话翻译成英文。'))
        self.assertFalse(recall(self.alice.pk, '别用以前的记忆，我喜欢喝茶吗？'))
        self.assertFalse(recall(self.alice.pk, 'Do not use my memory. 我喜欢喝茶吗？'))
        self.assertEqual(recall(self.alice.pk, '我喜欢喝茶吗？'), ('我喜欢喝茶',))
        self.assertEqual(recall(self.alice.pk, '解释‘别用以前的记忆’这句话。顺便说说我喜欢喝茶吗？'),
                         ('我喜欢喝茶',))
