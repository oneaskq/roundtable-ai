"""End-to-end mode, review and late correction contracts with fictional members."""
import json
import uuid
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from . import test_named_members as members
from .background import process_next_run
from .decision_checks import add_synthesis_checks, needs_recheck, record_recheck, record_shared_check
from .decision_report import attach_reassessments, discussion_checks
from .models import AgentStep, RequestBudget, TeamRun
from .run_presentation import serialize_run
from .test_decision_team import fixture


def hypothesis(**changes):
    return {'own_claim_id': 'P1C1', 'peer_claim_id': 'P2C1',
            'premise': '两种报价可能都按连续半年使用计算。', 'alternative': '实际可能只有两个月需要服务。',
            'test': '核对使用日历和按月报价。', 'effect': '只用两个月时改比短租总价。', **changes}


class CheckAttributionTests(SimpleTestCase):
    def setUp(self):
        self.state = {
            'discussion_mode': 'deep',
            'participants': [{'id': 'p1', 'label': '甲'}, {'id': 'p2', 'label': '乙'}],
            'analyses': [{'participant': f'p{i}', 'claims': [
                {'id': f'P{i}C1', 'author': f'p{i}', 'text': f'按半年计算的报价{i}'}]} for i in (1, 2)],
        }
        self.own = self.state['analyses'][0]
        self.peer = self.state['analyses'][1]['claims'][0]

    def record(self, **changes):
        record_shared_check(self.state, {'shared_check': hypothesis(**changes)}, self.own, {'P2C1': self.peer})

    def test_shared_hypothesis_requires_two_different_authors_and_a_test(self):
        for invalid in ({'own_claim_id': 'P2C1'}, {'peer_claim_id': 'P1C1'}, {'test': []}, {'premise': ''},
                        {'effect': hypothesis()['test']}, {'alternative': 'x' * 241}):
            self.record(**invalid)
            self.assertNotIn('shared_checks', self.state)
        self.record(reviewer='p2', author='p1', evidence_ids=['E1'])
        shared = discussion_checks(self.state)['shared']
        self.assertEqual((shared[0]['by'], shared[0]['about']), ('甲', '乙'))
        self.assertEqual(shared[0]['peer_claim'], self.peer['text'])
        self.assertNotIn('evidence_ids', self.state['shared_checks']['p1'])
        self.state['last_update'] = 'U2'
        packet = {}
        add_synthesis_checks(packet, self.state)
        self.assertNotIn('shared_checks', packet)
        self.assertNotIn('shared', discussion_checks(self.state))
        self.state['discussion_mode'] = 'roundtable'
        self.state.pop('shared_checks')
        self.record()
        self.assertNotIn('shared_checks', self.state)

    def test_a_reason_is_attributed_only_to_the_exact_user_note_and_its_author(self):
        updates = ['U2', 'U3']
        self.state.update(last_update='U3', _update_sources=updates, _update_notes={'U2': 'n1', 'U3': 'n2'})
        change = {'claim_id': 'P1C1', 'source': 'U3', 'reason': '只用两个月，先比较按月价格。',
                  'kind': 'fact', 'decision': 'revise'}
        record_recheck(self.state, {'reassessment': change}, self.own, updates)
        self.assertTrue(needs_recheck(self.state, 'p1'))
        change['effects'] = {'U2': '保留了原来的价格上限。'}
        record_recheck(self.state, {'reassessment': change}, self.own, updates)
        self.assertFalse(needs_recheck(self.state, 'p1'))
        notes = {key: {'content': '相同原文'} for key in ('n0', 'n1', 'n2')}
        attach_reassessments(self.state, notes)
        self.assertNotIn('reassessment', notes['n0'])
        for key in ('n1', 'n2'):
            self.assertEqual(notes[key]['reassessment']['missing'], ['乙'])
        self.assertEqual(notes['n1']['reassessment']['changes'][0],
                         {'by': '甲', 'reason': change['effects']['U2'], 'label': '影响'})
        self.assertEqual(notes['n2']['reassessment']['changes'][0]['label'], '修正原主张')


class DiscussionModeTests(TestCase):
    setUp = members.NamedMembersTests.setUp
    submit = members.NamedMembersTests.submit

    def test_mode_cannot_expand_cost_silently_or_change_a_replayed_request(self):
        quick = {'round_audience': 'member', 'direct_member_id': self.ids[0], 'expected_max_calls': 1}
        for override in [
            {'discussion_mode': None}, {'discussion_mode': []}, {'discussion_mode': 'auto'},
            {'discussion_mode': 'deep', **quick}, {'discussion_mode': 'roundtable', **quick},
            {'discussion_mode': 'quick', 'round_audience': 'team'},
            {'discussion_mode': 'quick', 'round_audience': 'auto', 'expected_max_calls': 1},
            {'discussion_mode': 'deep', 'workflow': 'adaptive', 'delivery_mode': 'files'},
            {'discussion_mode': 'deep', 'round_audience': 'auto'},
        ]:
            self.assertEqual(self.submit(**override).status_code, 400, override)
        self.assertFalse(TeamRun.objects.exists())
        self.assertEqual(self.submit(discussion_mode='quick', **quick).status_code, 202)
        self.assertEqual(self.submit(discussion_mode='deep', round_audience='team').status_code, 409)
        with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"早上好。"}') as send:
            process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used, run.max_calls, send.call_count), ('completed', 1, 1, 1))
        self.assertEqual(run.decision_state['discussion_mode'], 'quick')
        self.assertEqual([m['id'] for m in serialize_run(run)['decision']['selected_members']], self.ids[:1])

    def begin(self, mode='deep'):
        response = self.submit(discussion_mode=mode, round_audience='team')
        self.assertEqual(response.status_code, 202, response.content)
        self.run = TeamRun.objects.get()
        self.calls, self.inputs, self.prompts = [], {}, {}
        self.late = self.late_response = self.invalid = self.malformed = False
        self.again = False
        self.enterContext(patch('delivery.decision_team_engine.generate_reply', side_effect=self.reply))

    def note(self, text='预算改为450元。'):
        reply = self.client.post(self.base + '/team-messages',
            {'run_id': str(self.run.pk), 'content': text, 'client_request_id': str(uuid.uuid4())},
            content_type='application/json')
        self.assertEqual(reply.status_code, 201, reply.content)

    def reply(self, messages, **kwargs):
        role = AgentStep.objects.get(status='running').role
        self.calls.append(role)
        packet = self.inputs[role] = json.loads(messages[0]['content'])
        self.prompts[role] = kwargs['system_instruction']
        if role == 'clarifier':
            # Even a misclassified topic must follow the explicitly approved discussion.
            value = {'mode': 'quick', 'quick_reply': '跳过审查的旧回复。'}
        elif role.startswith('review_'):
            value = fixture(role)
            value['findings'][0]['claim_id'] = next(iter(packet['review_targets']))
            if role == 'review_p1':
                value['shared_check'] = hypothesis()
        elif role.startswith('response_'):
            value = fixture(role)
            value['responses'][0]['finding_id'] = next(iter(packet['response_targets']))
            if self.late_response and role == 'response_p2':
                self.note()
        elif role.startswith('reassess_'):
            if self.again and role == 'reassess_p1_U2':
                self.note('再更正，预算以400元为准。')
            if self.malformed:
                self.malformed = False
                return 'bad reply'
            value = {'responses': [], 'reassessment': {
                'source': packet['updates_after_analysis'][-1], 'kind': 'fact', 'decision': 'revise',
                'claim_id': 'P9C1' if self.invalid else next(iter(packet['recheck_own_claims'])),
                'reason': role.split('_')[1] + ' 已超出新的预算上限，改看短租。'}}
            if self.again and 'U3' in packet['updates_after_analysis']:
                value['reassessment']['effects'] = {'U2': '450元已由400元替代。'}
        elif role == 'synthesizer':
            value = fixture(role)
            if self.late and self.calls.count(role) == 1:
                self.note()
                value['recommendation'] = '过时的草稿不得公布。'
            if 'last_update' in packet:
                value['recommendation'] = '按400元重新比价。' if self.again else '按450元的新上限重新比价。'
                value['user_reply'] = '原报价已超出预算。'
        else:
            value = fixture(role)
        return json.dumps(value, ensure_ascii=False)

    def process(self, status='completed'):
        self.assertEqual(process_next_run(), self.run.pk)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, status, self.run.error)
        return serialize_run(self.run)

    def resume(self, consent=True):
        return self.client.post(self.base + f'/runs/{self.run.pk}/continue',
            {'revision': self.run.updated_at.isoformat(), 'confirm_cost': consent}, content_type='application/json')

    def test_deep_adds_a_grounded_hypothesis_without_an_extra_model_call(self):
        self.begin()
        public = self.process()
        self.assertEqual(self.run.calls_used, 8)
        self.assertNotIn('other_analyses', self.inputs['analysis_p1'])
        self.assertNotIn('shared_check', self.inputs['review_p2'])
        self.assertIn('shared_check', self.prompts['review_p1'])
        self.assertEqual(list(self.inputs['review_p1']['own_claims_for_audit']), ['P1C1'])
        self.assertEqual(self.inputs['synthesizer']['shared_checks']['p1']['test'], hypothesis()['test'])
        self.assertIn('可能共同忽略的前提', self.conversation.messages.get(role='assistant').content)
        self.assertEqual(public['decision']['discussion_checks']['shared'][0]['effect'], hypothesis()['effect'])

    def test_roundtable_does_not_turn_a_shared_conjecture_into_a_verified_fact(self):
        self.begin('roundtable')
        public = self.process()
        self.assertNotIn('shared_check', self.prompts['review_p2'])
        self.assertNotIn('shared_checks', self.inputs['synthesizer'])
        self.assertNotIn('shared_checks', public['decision'])
        self.assertEqual(self.run.calls_used, 8)

    def test_last_response_note_receives_independent_rechecks_and_retires_old_votes(self):
        self.begin()
        self.late_response = True
        public = self.process()
        self.assertEqual(self.calls[-3:], ['reassess_p1_U2', 'reassess_p2_U2', 'synthesizer'])
        for stage in self.calls[-3:-1]:
            self.assertNotIn('reviews', self.inputs[stage])
            self.assertNotIn('reassessments', self.inputs[stage])
            self.assertIn('预算改为450元', self.inputs[stage]['conversation'][-1]['content'])
        self.assertEqual(self.inputs['synthesizer']['final_opinions'], [])
        self.assertNotIn('shared_checks', self.inputs['synthesizer'])
        self.assertEqual(set(self.inputs['synthesizer']['reassessments']), {'p1', 'p2'})
        self.assertFalse(any(turn['role'].startswith('reassess_') for turn in public['discussion']))
        note = next(turn for turn in public['discussion'] if turn['kind'] == 'user')
        self.assertEqual(len(note['reassessment']['changes']), 2)
        self.assertEqual(note['reassessment']['missing'], [])

    def test_second_correction_during_recheck_retires_the_first_before_synthesis(self):
        self.begin()
        self.late_response = self.again = True
        final = self.process()
        self.assertEqual(self.calls[-4:], ['reassess_p1_U2', 'reassess_p1_U3', 'reassess_p2_U3', 'synthesizer'])
        self.assertEqual(self.calls.count('synthesizer'), 1)
        summary = self.inputs['synthesizer']
        self.assertIn('400元', summary['conversation'][-1]['content'])
        self.assertEqual([check['through'] for check in summary['reassessments'].values()], ['U3', 'U3'])
        self.assertEqual(len(summary['new_user_messages']), 2)
        notes = [item['reassessment'] for item in final['discussion'] if item['kind'] == 'user']
        self.assertEqual([len(note['changes']) for note in notes], [2, 2])
        self.assertEqual(notes[0]['changes'][0]['label'], '影响')
        self.assertEqual(notes[1]['changes'][0]['label'], '修正原主张')

    def test_late_note_waits_for_consent_and_never_replays_completed_steps(self):
        self.begin('roundtable')
        self.late = True
        first = self.process('failed')
        self.assertNotIn('过时的草稿', str(first))
        self.assertEqual(first['decision']['recovery']['kind'], 'late_update')
        self.assertEqual(self.resume(False).status_code, 400)
        self.assertEqual(self.resume().status_code, 202)
        self.assertEqual(self.resume().status_code, 409)
        before = len(self.calls)
        public = self.process()
        self.assertEqual(self.calls[before:], ['reassess_p1_U2', 'reassess_p2_U2', 'synthesizer'])
        self.assertEqual(public['decision']['discussion_checks']['missing'], [])
        self.assertEqual(self.run.calls_used, len(self.calls))
        self.assertEqual(self.conversation.messages.filter(role='assistant').count(), 1)

    def test_last_call_reserved_for_advice_without_claiming_member_agreement(self):
        self.begin()
        self.late = True
        self.process('failed')
        with patch.object(RequestBudget, 'HOURLY_LIMIT', self.run.calls_used + 1):
            self.assertEqual(self.resume().status_code, 202)
            before = len(self.calls)
            final = self.process()
        self.assertEqual(self.calls[before:], ['synthesizer'])
        self.assertEqual(len(final['decision']['discussion_checks']['missing']), 2)
        self.assertFalse(final['decision']['final_opinions'])
        self.assertEqual(self.inputs['synthesizer']['updates_without_recorded_effect'], ['U2'])

    def test_unmetered_hourly_snapshot_still_reserves_last_approved_call(self):
        self.begin()
        self.late_response = True
        from .team_runner import TeamExecution
        original = TeamExecution.prepare_reassessment

        def without_hourly_counter(execution, role, part):
            with patch.object(RequestBudget, 'snapshot', return_value={'unlimited': True, 'remaining': None}):
                return original(execution, role, part)

        TeamRun.objects.filter(pk=self.run.pk).update(max_calls=9)
        with patch.object(TeamExecution, 'prepare_reassessment', without_hourly_counter):
            public = self.process()
        self.assertEqual(self.run.calls_used, 9)
        self.assertEqual(self.calls[-2:], ['reassess_p1_U2', 'synthesizer'])
        self.assertEqual(set(self.inputs['synthesizer']['reassessments']), {'p1'})
        self.assertEqual(len(public['decision']['discussion_checks']['missing']), 1)

    def test_invalid_ids_do_not_generate_receipts_or_repeat_calls(self):
        self.begin()
        self.invalid = self.late_response = True
        public = self.process()
        self.assertEqual(self.run.calls_used, 10)
        self.assertEqual(self.inputs['synthesizer']['reassessments'], {})
        self.assertEqual(len(public['decision']['discussion_checks']['missing']), 2)

    def test_broken_member_check_resumes_once_at_the_failed_member(self):
        self.begin()
        self.malformed = self.late_response = True
        public = self.process('failed')
        self.assertEqual(public['decision']['recovery']['needed'], 2)
        before = len(self.calls)
        self.assertEqual(self.resume().status_code, 202)
        final = self.process()
        self.assertEqual(self.calls[before:], ['reassess_p1_U2', 'reassess_p2_U2', 'synthesizer'])
        self.assertEqual(final['decision']['discussion_checks']['missing'], [])
        self.assertFalse(self.run.steps.filter(status='pending').exists())
