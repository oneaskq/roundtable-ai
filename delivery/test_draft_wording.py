import json
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .decision_team_engine import _call
from .draft_wording import guard_decision_wording, guard_draft, public_draft_wording, requested_reply_question, sendable_draft


class DraftWordingTests(SimpleTestCase):
    def test_user_can_request_or_rewrite_a_notice_after_addressing_a_member(self):
        from .decision_questions import requests_short_answer
        draft = '各位书友，读书会改至周二下午三点在青禾书屋举行。'
        for request in (
            '@Kimi 请帮我写一句能直接发到群里的读书会改期通知，地点在青禾书屋。只给通知。',
            '@千问 最后确认改到周二下午三点，地点不变。请重新写一句可以直接转发的通知，不用提旧时间。',
            '＠DeepSeek，请再拟一句可直接转发的通知。',
            '帮我写一句群公告。', '只给我一句可以直接转发的消息。',
        ):
            with self.subTest(request=request):
                self.assertTrue(requests_short_answer(request))
                value = {'reply': '已更新。', 'sendable_text': draft + '我会另行通知。'}
                guard_decision_wording(value, {'conversation': [{'role': 'user', 'content': request}]})
                self.assertEqual(value.get('sendable_text'), draft)
        self.assertFalse(requests_short_answer('@Kimi 帮我写一句群公告，然后详细解释。'))

    def test_discussing_a_notice_or_cancelling_it_does_not_request_a_draft(self):
        request = '@Kimi 请帮我写一条读书会改期通知。'
        draft = '读书会改到周二。'
        value = {'sendable_text': draft}
        self.assertEqual(sendable_draft(value, [request], []), draft)
        for text in ('他说“请重新写一句可以直接转发的通知”。', '这是我的读书会改期通知，帮我检查语病。',
                     '帮我写一段代码自动发送短信。', '帮我写一个脚本清理消息。',
                     '帮我写一句关于通知的评价。', '请问如何写一句群公告？', '@Kimi 这个群公告写得怎么样？',
                     '如果我写一句改期通知，会不会太短？', '不要重新写一句可以直接转发的通知。'):
            self.assertFalse(sendable_draft(value, [text], []), text)
        for cancel in ('不用重新写通知了。', '别再写这条群公告。', '取消拟稿，请只检查时间。', '不用写读书会改期通知了。'):
            self.assertFalse(sendable_draft(value, [request, cancel], ['可原样发送：' + draft]), cancel)

    def test_switching_topics_does_not_resurrect_an_old_copyable_message(self):
        from .draft_wording import wants_sendable_text
        request = '帮我写一条读书会改期通知。'
        stale = '读书会改到周二。'
        draft = {'sendable_text': stale}
        def wanted(*turns):
            return wants_sendable_text([{'role': 'user', 'content': text} for text in turns])
        for task in ('什么是光合作用？', '请帮我解释量子纠缠。', '换个话题，说说上海。',
                     '18 × 25 是多少？', '@Kimi 写一段 Python 代码。', 'Compare two job offers.'):
            with self.subTest(task):
                self.assertFalse(wanted(request, task, '再短一点。'))
                self.assertFalse(sendable_draft(draft, [request, task], ['可原样发送：' + stale]))
                self.assertTrue(wanted(request, task, request))
        for revision in ('再短一点', '定在周二', '语气改得温和些', '帮我检查这条通知的措辞',
                         '最后加上“换个话题”。'):
            self.assertTrue(wanted(request, revision), revision)

    def test_revising_a_previous_notice_does_not_revive_an_old_promise(self):
        draft = '请周二下午三点到青禾书屋二楼参加读书会。'
        bits = {'sendable_text': draft + '我们今天就付订金。'}
        for edit in ('@DeepSeek 请只把刚才通知里的青禾书屋改成青禾书屋二楼，其余文字和标点都不动。',
                     '把上一条公告里的“青禾书屋”替换为“青禾书屋二楼”。', '帮我写个读书会通知。'):
            with self.subTest(edit=edit):
                self.assertEqual(sendable_draft(bits, ['写一条群公告。我们今天就付订金。', edit], []), draft)
        for text in ('请先别把那条公告里的时间改成周二。', '你觉得把这封邮件改成短信合适吗？'):
            self.assertFalse(sendable_draft(bits, [text], []))

    def test_one_short_paragraph_is_a_brief_delivery_without_a_new_promise(self):
        from .decision_questions import requests_short_answer, requests_short_paragraph
        recommendation = '两班都达标，周三省270元，建议选周三。'
        request = '按原先定的规则，给我一小段能直接发给他的话，写清人数。'
        for text in (request, '请帮我写一小段能转发给同事的说明。', '给我1小段可以直接发的文字。'):
            self.assertTrue(requests_short_paragraph(text))
            self.assertTrue(requests_short_answer(text))
            for ending in ('人选周三班后，我另行处理。', '后续由我负责跟进。', '如果确认，我们会尽快安排。'):
                value = {'sendable_text': recommendation + ending}
                self.assertEqual(sendable_draft(value, [text], []), recommendation)
        for text in ('他说“给我一小段话”。', '不要给我一小段能直接发给他的话。',
                     '给我一小段话，然后详细分析。', '请解释我写的一小段话。', '给我一小段代码。'):
            self.assertFalse(requests_short_answer(text), text)
        cancel = '不用给我一小段能直接发给他的话。'
        self.assertFalse(sendable_draft({'sendable_text': recommendation}, [request, cancel], []))

    def test_follow_up_needs_an_explicit_offer_with_conditions_intact(self):
        words = ['帮我写一封邮件。']
        offer = '我另行处理。'
        conditional = '等负责人确认后，' + offer
        for text in ('是否由我另行处理？', '我不会另行处理。', '请问后续由谁跟进？', '负责人说他会处理。'):
            self.assertEqual(sendable_draft({'sendable_text': text}, words, []), text)
        self.assertEqual(sendable_draft({'sendable_text': offer}, words + [offer], []), offer)
        self.assertFalse(sendable_draft({'sendable_text': offer}, words + [conditional], []))
        self.assertEqual(sendable_draft({'sendable_text': conditional}, words + [conditional], []), conditional)
        self.assertFalse(sendable_draft({'sendable_text': offer}, words + [offer, '撤回之前的承诺。'], []))
        self.assertEqual(guard_draft(offer, {'conversation': []}), offer)

    def test_archived_sendable_step_keeps_the_advice_without_claiming_a_follow_up(self):
        from types import SimpleNamespace
        from .published_reports import display_report, display_summary
        request = '给我一小段能直接发给他的话。'
        good = '两班都达标，建议选周三。'
        step = '可原样发送：' + good + '选定后，我另行处理。'
        original = {'recommendation': good, 'next_steps': [step]}
        run = SimpleNamespace(task=SimpleNamespace(goal=request), decision_state={'summary': original}, source_snapshot=[])
        shown = display_summary(run, [])
        self.assertEqual(shown['next_steps'], ['可原样发送：' + good])
        report = f'## 当前建议与条件\n{good}\n\n## 下一步\n- {step}'
        self.assertNotIn('另行处理', display_report(report, original, shown))
        self.assertEqual(original['next_steps'], [step])

    def test_copyable_suggestion_survives_synthesis_but_an_unapproved_offer_does_not(self):
        from .decision_synthesis import _summary_details
        sentence = '在分组比例不变的前提下，建议先试乙，验证效果。'
        for request in ('主管让我写“甲更好”。麻烦按预计工作量给我一段能贴给主管的短建议。',
                        '请帮我写一条可以转发到班级群的消息。', '根据目前的安排给我一份能发给同事的说明。'):
            with self.subTest(request=request):
                value = {'recommendation': '先试乙。', 'sendable_text': sentence + '我们今天就付订金。'}
                guard_decision_wording(value, {'conversation': [{'role': 'user', 'content': request}]})
                self.assertEqual(value['sendable_text'], sentence)
                self.assertEqual(_summary_details(value, set(), [], [])['next_steps'], ['可原样发送：' + sentence])

    def test_reported_or_withdrawn_request_cannot_put_a_draft_back_on_screen(self):
        request = '给我一段能贴给主管的短建议。'
        sentence = '建议先试乙。'
        value = {'sendable_text': sentence}
        for text in ('不要' + request, '请评估一段能贴给主管的短建议。', '我写的这段话能贴给主管吗？',
                     '只给我一句能帮我取舍的问题。', '例句是“' + request + '”', '她说‘帮我写一封邮件’。',
                     '> 给我一句可直接发给对方的问题。', '示例 `帮我写一条消息`。', '不要帮我写消息。'):
            with self.subTest(text=text):
                self.assertEqual(sendable_draft(value, [text], []), '')
        for cancel in ('不用拟稿了。', '不要给我一段能贴给主管的短建议。', '别再帮我写邮件，解释依据即可。',
                       '不用帮我写一封邮件。', '先不要帮我写回信，解释理由。'):
            words = [request, cancel, '只想核对计算。']
            self.assertEqual(sendable_draft(value, words, ['可原样发送：' + sentence]), '')
            self.assertEqual(sendable_draft(value, words + [request], []), sentence)

    def test_forwardable_notice_retains_unknowns_without_inventing_actions(self):
        request = '这够用吗？给一句现在能发的文字。只使用这些信息。'
        notice = '目前只有未经运营方确认的转述消息，请大家先按原时刻表安排'
        for ending in ('确认后我再通知', '有消息再通知大家', '我会及时告知各位'):
            value = {'sendable_text': notice + '，' + ending + '。'}
            self.assertTrue(guard_decision_wording(value, self.packet(request)))
            self.assertEqual(value, {'sendable_text': notice + '。'})
        for claim in ('社区正在向公交公司核实，有确定消息再通知。', '我们已经联系主办方。', '如果有变动，我会再通知。'):
            self.assertFalse(sendable_draft({'sendable_text': claim}, [request], []))
        explicit = '我们正在向运营方核实。确认后我再通知。'
        self.assertEqual(sendable_draft({'sendable_text': explicit}, [request, explicit], []), explicit)
        inquiry = '请问运营方正在核实吗？'
        self.assertEqual(sendable_draft({'sendable_text': inquiry}, [request], []), inquiry)
        for text in ('不用给一句现在能发的文字。', '对方原话是“给一句现在能发的文字。”',
                     '请解释“原文”是什么意思。', '帮我用一句话回答。'):
            self.assertFalse(sendable_draft({'sendable_text': notice}, [text], []))

    def test_only_a_checked_question_in_direct_reply_to_the_latest_note_can_lead(self):
        from .run_presentation import _reply_question
        request = '帮我用一句话问场地方具体最晚几点能免费取消。'
        note = {'status': 'included', 'id': 'new', 'target_provider': ''}
        question = '请问乙场地免费取消的最晚截止时间是几点？'
        decision = {'participants': [{'id': 'p1', 'label': '甲'}],
                    'user_replies': {'review_p1': {'interjection_ids': ['other', 'new']}}}
        reply = {'role': 'review_p1', 'kind': 'assistant', 'sendable_text': question}
        self.assertEqual(_reply_question(decision, [reply], (note, request)), ('甲', question))
        for changed in ({'status': 'pending'}, {'id': 'later'}, {'target_provider': 'p2'}):
            self.assertIsNone(_reply_question(decision, [reply], ({**note, **changed}, request)))
        self.assertIsNone(_reply_question(decision, [reply, reply], (note, request)))
        for text in ('请问可以免费停车吗？', '请问能免费取消吗？那请预订吧。',
                     '请问最晚12点能免费取消吗？', '请问我们同意先付款后还能免费取消吗？'):
            self.assertEqual(requested_reply_question(request, text), '')
        for text in ('不要' + request, '示例：“' + request + '”', '刚才的问题不用问了。', '请问退票政策？'):
            self.assertEqual(requested_reply_question(text, question), '')

    def test_sole_peer_review_can_supply_a_question_only_for_the_current_group_note(self):
        from .run_presentation import _reply_question
        latest = ({'status': 'included', 'id': 'latest', 'target_provider': ''}, '帮我用一句话问场地方最晚几点能免费取消。')
        state = {'participants': [{'id': 'p1', 'label': '甲'}, {'id': 'p2', 'label': '乙'}],
                 'user_replies': {'review_p1': {'interjection_ids': ['latest']}}, 'last_update': 'U4',
                 '_update_notes': {'U4': 'latest'}, '_review_through': {'p2': 'U4'},
                 'reassessments': {'p2': {'through': 'U4'}}}
        question = '请问乙场地周三前免费取消的具体最晚时间是几点？'
        review = {'kind': 'assistant', 'role': 'review_p2', 'sendable_text': question}
        response = dict(review, role='response_p2', sendable_text='请问周三前免费取消具体最晚到几点？')
        self.assertEqual(_reply_question(state, [review, response], latest), ('乙', question))
        self.assertIsNone(_reply_question(state, [response], latest))
        self.assertIsNone(_reply_question(state, [review, review], latest))
        for change in ({'_update_notes': {'U4': 'old'}}, {'_review_through': {'p2': 'U3'}},
                       {'reassessments': {'p2': {'through': 'U3'}}}, {'last_update': 'U5'}):
            self.assertIsNone(_reply_question({**state, **change}, [review], latest))
        direct = dict(response, role='review_p1')
        self.assertEqual(_reply_question(state, [review, direct], latest), ('甲', direct['sendable_text']))

    def test_one_sentence_request_to_ask_a_recipient_survives_an_earlier_preference_change(self):
        message = '请问乙场地免费取消的最晚截止时间具体是几点？'
        for request in ('帮我用一句话问场地方具体最晚几点能免费取消。',
                        '替我写一句话问问对方是否有空位。', '请用一句话向主办方确认时间。'):
            words = ['我改主意了，优先考虑能免费取消，预算没变。', request]
            value = {'sendable_text': message + '如果可以，我们今天就付订金。'}
            with self.subTest(request=request):
                guard_decision_wording(value, self.packet(*words))
                self.assertEqual(value.get('sendable_text'), message)
                self.assertEqual(sendable_draft(value, words, []), message)
        for request in ('不要帮我用一句话问对方。', '她说：“帮我用一句话问场地方。”',
                        '帮我用一句话回答这个问题。', '用一句话问我最看重什么。'):
            self.assertFalse(sendable_draft({'sendable_text': message}, [request], []))

    request = '小林每周二、周四必须返校，两家都没说能不能每周只到岗三天。给小林一句可以原样发给招聘方的问题。'
    draft = '可原样发送：“您好，我每周二、周四需返校，请问这份暑期实习是否允许每周只到岗三天（其余时间可远程或按排班调整）？若可以，具体到岗日能否安排为周一、周三、周五？”'
    expected = draft.replace('（其余时间可远程或按排班调整）', '')

    def packet(self, *turns):
        return {'conversation': [{'role': 'user', 'content': turn} for turn in (self.request, *turns)]}

    def test_public_reply_does_not_ask_the_user_to_consult_a_json_field(self):
        intro = '只询问信息，不预订、不付订金。'
        pointer = '原样发给场地方的问题见 sendable_text。'
        question = '请问最晚几点能确认场地？'
        payload = {'user_reply': intro + pointer, 'sendable_text': question}
        self.assertTrue(guard_decision_wording(payload, self.packet()))
        self.assertEqual(payload, {'user_reply': intro, 'sendable_text': question})
        self.assertEqual(public_draft_wording(pointer, question), question)
        self.assertEqual(public_draft_wording('先确认档期，问句请见 `sendable_text` 字段。', question), '先确认档期。')
        self.assertEqual(public_draft_wording('文案见 sendable_text：' + question, question), question)
        self.assertEqual(public_draft_wording('请参见 sendable_text。', question), question)
        for original in ['问句在 sendable_text 字段中。', 'API 的 sendable_text 是否支持换行？',
                         '成员原话：“只询问信息。' + pointer + '”', '> ' + pointer, '```\n' + pointer + '\n```']:
            self.assertEqual(public_draft_wording(original), original)

    def test_question_is_publishable_without_an_unsolicited_deposit(self):
        words = ['给一句可原样发给场地方的问题。预算没批，不要答应付订金。']
        question = '您好，请问周六上午还有空场吗？'
        unsafe = question + '如果有，我们今天就付订金。'
        value = {'user_reply': '可原样发送：“' + unsafe + '”', 'sendable_text': unsafe}
        self.assertTrue(guard_decision_wording(value, self.packet(*words)))
        self.assertEqual(value, {'user_reply': '可原样发送：“' + question + '”', 'sendable_text': question})
        self.assertEqual(sendable_draft({}, words, ['可原样发送：“' + unsafe + '”']), question)
        self.assertEqual(sendable_draft({}, words, ['可原样发送：“如果有，我们今天就付订金。”']), '')

    def test_explicit_fee_and_its_restrictions_survive_punctuation(self):
        offer = '我可以承担清洁费'
        question = '请问包含哪些项目？'
        copy = offer + '。' + question
        for separator in ('，但', '。'):
            word = offer + separator + '请先确认包含哪些项目。'
            self.assertEqual(guard_draft(copy, self.packet(word)), copy)
        conditional = '如果不超过五十元，' + offer + '。'
        self.assertEqual(guard_draft(copy, self.packet(conditional)), question)
        self.assertEqual(guard_draft(conditional + question, self.packet(conditional)), conditional + question)
        self.assertEqual(guard_draft(copy, self.packet(offer + '，需等审批。')), question)
        self.assertEqual(guard_draft(copy, self.packet(offer, '之前的承诺都撤回，我不承担清洁费。')), question)

    def test_copy_has_no_explanation_and_ignores_quoted_or_negative_example_labels(self):
        question = '请问最晚几点能确认场地是否可用？'
        before = '按新取舍，先联系河西书屋。可单独复制这一行：'
        self.assertEqual(sendable_draft({}, [self.request], [before + question]), question)
        self.assertEqual(sendable_draft({}, [self.request], [before + question + '等他们回复后再决定。']), question)
        self.assertEqual(sendable_draft({}, [self.request], ['可原样发送：“请问截止“28号前”指几点？”']), '')
        self.assertEqual(sendable_draft({}, [], ['对方的邮件写：“可原样发送：这只是示范。”']), '')
        for text in ['引用材料：\n> 可原样发送：请问几点确认？', '```\n可原样发送：请问几点确认？\n```',
                     '例句是『可原样发送：请问几点确认？』']:
            self.assertEqual(sendable_draft({}, [], [text]), '')
        self.assertEqual(sendable_draft({}, [self.request], ['不建议原样发送：“我们今天就付订金。”']), '')
        self.assertEqual(sendable_draft({}, [], ['发送这句（不附加未确认的承诺）：“' + question + '”']), question)
        self.assertEqual(sendable_draft({'sendable_text': '没有人要求拟稿。'}, [], []), '')

    def test_one_recipient_cannot_inherit_another_recipients_authorization(self):
        words = ['帮我给甲方写一封邮件。我可以承担清洁费。',
                 '现在问另一家乙方，给我一句可直接发给对方的问题，只想问周六有没有空位。']
        copy = '我可以承担清洁费。请问周六还有空位吗？'
        value = {'sendable_text': copy, 'user_reply': '可以这样问：“' + copy + '”'}
        self.assertTrue(guard_decision_wording(value, self.packet(*words)))
        self.assertEqual(value['sendable_text'], '请问周六还有空位吗？')
        self.assertNotIn('清洁费', value['user_reply'])

    def test_member_publishes_the_same_grounded_reply_that_the_next_stage_receives(self):
        evidence = {'source': 'U2', 'quote': self.request, 'scope': '返校安排'}
        payload = {'user_reply': self.draft, 'claims': [{'evidence': [evidence]}]}
        after_step = Mock()
        with patch('delivery.decision_team_engine.generate_reply', return_value=json.dumps(payload)):
            result = _call('response_p1', '回应', Mock(), self.packet(), '核对', Mock(), after_step)
        self.assertEqual(result, {**payload, 'user_reply': self.expected})
        self.assertEqual(json.loads(after_step.call_args.args[1]), result)

    def test_own_offer_can_be_used_until_the_user_revises_it(self):
        offer = '我可以远程'
        text = f'“您好，{offer}。请问这三天到岗是否合适？”'
        self.assertEqual(guard_draft(text, self.packet(offer)), text)
        revised = guard_draft(text, self.packet(offer, '现在我无法远程。'))
        self.assertNotIn(offer, revised)
        self.assertIn('这三天到岗是否合适？', revised)

    def test_model_claim_third_party_quote_and_user_question_cannot_authorize_offer(self):
        offer = '我可以远程'
        packet = self.packet('同学说：“我可以远程”。', '我可以远程？')
        packet['conversation'].append({'role': 'assistant', 'content': offer})
        self.assertNotIn(offer, guard_draft(f'您好，{offer}。', packet))
        self.assertIn('先确认', guard_draft(f'您好，{offer}。', packet))
        self.assertNotIn(offer, guard_draft(f'{offer}。', self.packet('如果符合学校规定，我可以远程。')))
        mixed = '“如果安排合适，我可以加班，周末也行。请问每周能到岗三天吗？”'
        self.assertEqual(guard_draft(mixed, self.packet()), '“请问每周能到岗三天吗？”')

    def test_questions_about_arrangements_and_ordinary_analysis_remain_intact(self):
        wording = '“请问其余时间可以远程吗？我可以只到岗三天吗？”'
        self.assertEqual(guard_draft(wording, self.packet()), wording)
        text = '如果岗位允许远程，就可以再比较通勤。我可以解释两家的差异。'
        self.assertEqual(guard_draft(text, self.packet()), text)
        introduction = '对方之前写过“我愿意调班”。'
        self.assertEqual(guard_draft(introduction + self.draft, self.packet()), introduction + self.expected)

    def test_only_outgoing_fields_are_changed_when_a_draft_is_requested(self):
        source = '我愿意降薪'
        record = {'next_steps': [self.draft], 'evidence': [{'quote': source}], 'claims': [{'text': source}]}
        self.assertTrue(guard_decision_wording(record, self.packet()))
        self.assertEqual(record['next_steps'], [self.expected])
        self.assertEqual(record['evidence'][0]['quote'], source)
        self.assertEqual(record['claims'][0]['text'], source)
        self.assertEqual(guard_draft(source, {'conversation': []}), source)
