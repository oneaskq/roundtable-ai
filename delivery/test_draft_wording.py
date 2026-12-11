import json
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .decision_team_engine import _call
from .draft_wording import guard_decision_wording, guard_draft


class DraftWordingTests(SimpleTestCase):
    request = '小林每周二、周四必须返校，两家都没说能不能每周只到岗三天。给小林一句可以原样发给招聘方的问题。'
    draft = '可原样发送：“您好，我每周二、周四需返校，请问这份暑期实习是否允许每周只到岗三天（其余时间可远程或按排班调整）？若可以，具体到岗日能否安排为周一、周三、周五？”'
    expected = draft.replace('（其余时间可远程或按排班调整）', '')

    def packet(self, *turns):
        return {'conversation': [{'role': 'user', 'content': turn} for turn in (self.request, *turns)]}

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
