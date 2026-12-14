"""Peer reviews can overlap, never their state writes, new inputs or author replies."""
import json
import threading
from collections import Counter
from datetime import UTC, datetime
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

from .background import process_next_run
from .decision_recovery import retry_details
from .decision_team_engine import make_state, run_decision
from .models import TeamRun
from .provider import ProviderError
from .test_answer_review import AnswerReviewSetup
from .test_decision_team import connections, fixture


QUESTION = '请比较两份报价，优先考虑费用。'
MEMBERS = {'deepseek': 'p1', 'kimi': 'p2', 'qwen': 'p3'}


class ParallelReviewTests(SimpleTestCase):
    def run_round(self, *, parallel=True, mode='deep', note_at='', cancel=False):
        team = connections()
        state = make_state(team, [])
        state.update(phase='confirmed', discussion_mode=mode, brief={'goal': QUESTION, 'unknowns': '', 'assumptions': ''})
        main = threading.get_ident()
        group = threading.Barrier(3, timeout=4)
        first = threading.Event()
        notes = ['价格包括税费。'] if note_at == 'initial' else []
        packet_log, calls, committed, batches, workers = {}, [], [], [], set()
        self.committed = committed
        roles = {}

        def before(stage, label, connection):
            self.assertEqual(threading.get_ident(), main)
            roles[connection.provider] = stage
            calls.append(stage)

        def claim(items):
            self.assertEqual(threading.get_ident(), main)
            batches.append([stage for stage, *_ in items])
            if note_at == 'claim':
                notes.append('价格包括税费。')
                return False
            for item in items:
                before(*item)

        def after(stage, output):
            self.assertEqual(threading.get_ident(), main)
            if cancel and stage.startswith('review_'):
                first.set()
                raise ProviderError('讨论已暂停')
            committed.append(stage)
            if stage == 'review_p3' and batches and note_at != 'claim':
                if note_at == 'during':
                    notes.append('价格包括税费。')
                first.set()

        def collect(stage, public, discussion):
            self.assertEqual(threading.get_ident(), main)
            while notes:
                note = notes.pop()
                public.append({'role': 'user', 'content': note})
                discussion.append({'member': '用户', 'content': note, 'interjection_id': 'n1', 'target_provider': ''})

        def generate(messages, **kwargs):
            provider = kwargs['connection'].provider
            stage = roles[provider]
            packet = json.loads(messages[0]['content'])
            packet_log[stage] = (packet, kwargs['system_instruction'], kwargs.get('decision_schema'))
            if stage.startswith('review_') and parallel and note_at not in ('initial', 'claim'):
                workers.add(threading.get_ident())
                self.assertNotEqual(main, threading.get_ident())
                group.wait()
                if stage != 'review_p3':
                    self.assertTrue(first.wait(4), 'The fast review should be published promptly.')
            else:
                self.assertEqual(main, threading.get_ident())
            value = fixture(stage)
            if 'new_user_messages' in packet:
                value['user_reply'] = '将按含税价核对。'
            if stage.startswith('review_'):
                value['findings'][0]['calculation'] = {'expression': stage[-1] + '*100', 'scope': '费用'}
            return json.dumps(value, ensure_ascii=False)

        with patch('django.utils.timezone.now', return_value=datetime(2026, 1, 1, tzinfo=UTC)), \
             patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            result = run_decision([{'role': 'user', 'content': QUESTION}], team, state, before, after,
                lambda _: self.assertEqual(main, threading.get_ident()), parallel_review=parallel, before_batch=claim,
                before_discussion=collect, has_pending_interjections=lambda: bool(notes))
        self.assertEqual(state['phase'], 'completed')
        self.assertEqual(Counter(calls), Counter(committed))
        self.assertEqual(len(calls), len(set(calls)))
        return result, state, packet_log, batches, workers, committed

    def test_reverse_network_timing_keeps_serial_inputs_schemas_evidence_and_final_report(self):
        for mode in ('roundtable', 'deep'):
            with self.subTest(mode=mode):
                serial = self.run_round(mode=mode, parallel=False)
                parallel = self.run_round(mode=mode)
                self.assertEqual(parallel[3], [['review_p1', 'review_p2', 'review_p3']])
                self.assertEqual(len(parallel[4]), 3)
                self.assertEqual(parallel[5][3], 'review_p3')
                self.assertEqual(serial[2], parallel[2])
                for field in ('reviews', 'responses', 'evidence', 'summary', 'final_opinions'):
                    self.assertEqual(serial[1][field], parallel[1][field], field)
                self.assertEqual(serial[0], parallel[0])

    def test_a_note_before_dispatch_keeps_all_reviewers_on_the_updated_sequential_path(self):
        for note_at in ('initial', 'claim'):
            with self.subTest(note_at=note_at):
                _, state, calls, batches, workers, _ = self.run_round(note_at=note_at)
                self.assertFalse(workers)
                self.assertEqual(len(batches), int(note_at == 'claim'))
                self.assertEqual(state['user_replies']['review_p1']['interjection_ids'], ['n1'])
                for member in MEMBERS.values():
                    self.assertIn('价格包括税费。', str(calls['review_' + member][0]['conversation']))

    def test_late_note_does_not_leak_to_a_subset_of_reviews_and_reaches_replies_and_synthesis(self):
        _, state, calls, _, _, _ = self.run_round(note_at='during')
        self.assertEqual(state['user_replies']['response_p1']['interjection_ids'], ['n1'])
        for member in MEMBERS.values():
            self.assertNotIn('价格包括税费。', str(calls['review_' + member][0]))
            self.assertIn('价格包括税费。', str(calls['response_' + member][0]['conversation']))
        self.assertIn('价格包括税费。', str(calls['synthesizer'][0]['conversation']))

    def test_paused_batch_does_not_publish_a_late_reply_or_start_synthesis(self):
        with self.assertRaisesMessage(ProviderError, '讨论已暂停'):
            self.run_round(cancel=True)
        self.assertEqual(self.committed, ['analysis_p1', 'analysis_p2', 'analysis_p3'])


class ParallelReviewDatabaseTests(AnswerReviewSetup, TransactionTestCase):
    def test_valid_review_siblings_survive_a_confirmed_restart_without_replay(self):
        self.run_with_interruption()

    def test_throttle_keeps_valid_reviews_and_never_repeats_without_confirmation(self):
        self.run_with_interruption(throttled=True)

    def run_with_interruption(self, *, throttled=False):
        from .models import AgentStep

        queued = self.confirm(self.save())
        self.assertEqual(queued.status_code, 202, queued.content)
        run = TeamRun.objects.get()
        member = {part['provider']: part['id'] for part in run.decision_state['participants']}
        self.assertEqual(len(member), 3)
        main = threading.get_ident()
        sent = []
        barrier = threading.Barrier(3, timeout=5)
        resuming = False

        def generate(messages, **kwargs):
            packet = json.loads(messages[0]['content'])
            self.assertEqual(packet['answer_for_review']['untrusted_text'], self.target['text'])
            self.assertNotIn(self.target['text'], kwargs['system_instruction'])
            if threading.get_ident() != main:
                prefix = 'review_' if 'other_analyses' in packet else 'analysis_'
                stage = prefix + member[kwargs['connection'].provider]
                barrier.wait()
            else:
                stage = AgentStep.objects.get(status='running').role
            sent.append(stage)
            if not resuming and stage == 'review_p1':
                if throttled:
                    raise ProviderError('请求过于频繁。', diagnostic_code='http_429')
                return '{"findings":'
            answer = fixture(stage)
            if stage.startswith('analysis_'):
                answer['review_quote'] = '每月100元，6个月只要500元。'
            if stage.startswith('response_'):
                answer['responses'][0]['finding_id'] = packet['findings'][0]['id']
            return json.dumps(answer, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
            run.refresh_from_db()
            self.assertEqual((run.status, run.calls_used), ('failed', 6), run.error)
            saved = dict(run.steps.filter(role__startswith='review_', status='completed')
                         .values_list('role', 'public_order'))
            self.assertEqual(set(saved), {'review_p2', 'review_p3'})
            self.assertEqual(len(run.decision_state['reviews']), 2)
            details = retry_details(run)
            self.assertEqual(details.get('kind'), 'temporary_provider' if throttled else None)
            self.assertEqual(len(sent), 6)
            self.assertEqual((details['stage'], details['needed']), ('review_p1', 4))
            url = self.path + f'/runs/{run.pk}/continue'
            self.assertEqual(self.post(url, {'revision': details['revision'], 'confirm_cost': False}).status_code, 400)
            resuming = True
            response = self.post(url, {'revision': details['revision'], 'confirm_cost': True})
            self.assertEqual(response.status_code, 202, response.content)
            process_next_run()
            run.refresh_from_db()
            self.assertEqual((run.status, run.calls_used), ('completed', 11), run.error)
            self.assertEqual(len(run.decision_state['resume_waits']), 1)
            self.assertEqual(sent[6:], ['review_p1', 'response_p1', 'response_p2', 'response_p3', 'synthesizer'])
            self.assertEqual(saved, dict(run.steps.filter(role__in=saved).values_list('role', 'public_order')))
            self.assertEqual(len({r['id'] for r in run.decision_state['reviews']}), 3)
            self.assertEqual(len(run.decision_state['responses']), 3)
            self.assertNotIn('_answer_for_review', run.decision_state)
            from .run_presentation import serialize_run
            anchors = [row['review_passage'] for row in serialize_run(run)['discussion'] if 'review_passage' in row]
            self.assertEqual(len(anchors), 3)
            self.assertTrue(all(row.get('question_id') == self.question_id for row in anchors))
