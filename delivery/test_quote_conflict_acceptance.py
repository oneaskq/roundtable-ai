"""Offline full-workflow regression. Scripted answers do not measure model quality."""
import hashlib
import json
import uuid
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from workspace.models import Conversation, Message, Task
from workspace.sources import sources_revision
from .background import process_next_run
from .decision_team_engine import report_references
from .models import AgentStep, TeamRun
from .test_decision_team import connections


FIXTURES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'roundtable_acceptance'


class QuoteConflictAcceptanceTests(TestCase):
    def run_case(self, *, corrupt_citation=False):
        case = json.loads((FIXTURES / 'conflict.json').read_text('utf-8'))
        replies = json.loads((FIXTURES / 'conflict_offline_replies.json').read_text('utf-8'))
        if corrupt_citation:
            replies['review_p2']['findings'][0]['evidence'][0]['quote'] = '不存在的签章原文'
        user = get_user_model().objects.create_user(email='offline-quote@example.invalid')
        self.client.force_login(user)
        conversation = Conversation.objects.create(owner=user, title='报价适用范围')
        route = f'/api/conversations/{conversation.pk}'
        for name, content in case['files']:
            response = self.client.post(route + '/sources', {
                'file': SimpleUploadedFile(name, content.encode(), content_type='text/plain')})
            self.assertEqual(response.status_code, 201, response.content)
        Message.objects.create(conversation=conversation, role='user', content=case['question'])
        task = Task.objects.create(owner=user, conversation=conversation, goal=case['question'], status='waiting')
        revision, cap = 'a' * 64, case['cap']['team']
        submit = {
            'background': True, 'client_request_id': str(uuid.uuid4()), 'confirm_cost': True,
            'expected_team': revision, 'workflow': 'decision_v1', 'delivery_mode': 'text',
            'expected_max_calls': cap, 'expected_task': str(task.pk),
            'expected_task_updated_at': task.updated_at.isoformat(), 'participant_count': 2,
            'expected_sources': sources_revision(conversation.sources.all()), 'round_sources_only': True,
        }
        packets = {}

        def playback(messages, **kwargs):
            stage = AgentStep.objects.get(run=run, status='running').role
            self.assertNotIn(stage, packets, 'unexpected duplicate model request')
            packets[stage] = json.loads(messages[0]['content'])
            return json.dumps(replies[stage], ensure_ascii=False)

        with (patch('delivery.team_config.resolve_team', return_value=connections()),
              patch('delivery.team_config.team_summary', return_value={'readiness': 'available', 'revision': revision}),
              patch('delivery.decision_team_engine.lookup_public_sources', side_effect=AssertionError) as search,
              patch('delivery.provider._request', side_effect=AssertionError) as transport,
              patch('delivery.decision_team_engine.generate_reply', side_effect=playback)):
            result = self.client.post(route + '/collaborate', submit, content_type='application/json')
            self.assertEqual(result.status_code, 202, result.content)
            run = TeamRun.objects.get(task=task)
            self.assertEqual(process_next_run(), run.pk)
            run.refresh_from_db()
            self.assertEqual(run.status, 'awaiting_input', run.error)
            confirm = {'run_id': str(run.pk), 'answer': case['confirmation'], 'confirm_continue': True,
                       'expected_max_calls': cap, 'auto_public_search': False, 'public_search_consent': False}
            result = self.client.post(route + '/confirm-decision', confirm, content_type='application/json')
            self.assertEqual(result.status_code, 202, result.content)
            self.assertEqual(process_next_run(), run.pk)
            run.refresh_from_db()
            self.assertEqual(run.status, 'completed', run.error)
            self.assertIsNone(process_next_run())
            search.assert_not_called()
            transport.assert_not_called()
        self.assertEqual(set(packets), set(replies))
        self.assertEqual(run.calls_used, len(replies))
        self.assertNotIn('analyses', packets['analysis_p1'])
        for stage in ('analysis_p1', 'analysis_p2'):
            self.assertEqual([s['content'] for s in packets[stage]['sources'] if s['reference'].startswith('S')],
                             [content for _, content in case['files']])
        report = Message.objects.get(conversation=conversation, role='assistant').content
        return case, run.decision_state, report

    def test_peer_review_reverses_first_choice_and_report_cites_both_documents(self):
        case, state, report = self.run_case()
        gold = case['gold']
        first = next(a for a in state['analyses'] if a['participant'] == 'p1')
        self.assertIn('选A', first['recommendation'])
        correction = next(f for f in state['reviews'] if f['claim_id'] == first['claims'][0]['id'])
        self.assertEqual((correction['reviewer'], correction['verdict']), ('p2', 'refuted'))
        answer = next(r for r in state['responses'] if r['finding_id'] == correction['id'])
        self.assertEqual((answer['author'], answer['decision'], answer['changed'], answer['change_basis']),
                         ('p1', 'accept', True, 'corrected_reasoning'))
        opinion = next(o for o in state['final_opinions'] if o['participant'] == 'p1')
        self.assertEqual((opinion['stance'], opinion['subject']), ('support', gold['recommended']))
        advice = state['summary']['recommendation']
        self.assertIn('选' + gold['recommended'], advice)
        for k in ('total_a', 'total_b', 'a_over_budget', 'b_under_budget', 'b_savings'):
            self.assertIn(str(gold[k]) + '元', advice)
        self.assertIn(advice, report)
        basis = {b['claim_id']: b for b in state['summary']['basis']}
        refs = report_references(state)
        for q, claim_id, verdict in zip(gold['quotes'], ('P2C1', 'P1C1'), ('supported', 'refuted'), strict=True):
            ev = next(e for e in state['evidence'] if (e['source'], e['excerpt']) == (q['source'], q['quote']))
            name, original = case['files'][int(q['source'][1:]) - 1]
            self.assertIn(ev['excerpt'], original)
            self.assertEqual(ev['source_sha256'], hashlib.sha256(original.encode()).hexdigest())
            self.assertEqual(basis[claim_id]['status'], verdict)
            self.assertIn(ev['id'], basis[claim_id]['evidence_ids'])
            self.assertTrue(any(ev['id'] in r['ids'] and r['line'] in report for r in refs))
            self.assertEqual(ev['name'], name)
            self.assertIn(q['quote'], report)

    def test_unmatched_quote_cannot_verify_the_reversal(self):
        # Same scripted votes and answer; a fabricated quotation must lose its evidentiary status.
        _, state, _ = self.run_case(corrupt_citation=True)
        correction = next(f for f in state['reviews'] if f['claim_id'] == 'P1C1')
        self.assertEqual((correction['verdict'], correction['evidence_ids']), ('unverified', []))
        self.assertFalse(any(b['status'] == 'refuted' for b in state['summary']['basis']))
