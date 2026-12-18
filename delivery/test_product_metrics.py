"""Aggregate-only reporting, including right-censored retention windows."""
import json
import uuid
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from workspace.models import AnswerFeedback, Conversation, DecisionNote, Task
from .management.commands.product_metrics import product_metrics
from .models import TeamInterjection, TeamRun


class ProductMetricsTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.user, self.task = self.customer(12, 'new')

    def customer(self, age, tag, **fields):
        user = get_user_model().objects.create_user(email=f'{tag}@example.test',
                    date_joined=self.now - timedelta(days=age), **fields)
        chat = Conversation.objects.create(owner=user, title='SECRET chat')
        task = Task.objects.create(owner=user, conversation=chat, goal='SECRET goal', status='completed')
        return user, task

    def run_at(self, task, age, status='completed', duration=18, mode='roundtable', calls=6):
        time = self.now - timedelta(days=age)
        record = TeamRun.objects.create(task=task, execution_id=uuid.uuid4(), team_revision='SECRET revision',
                 status=status, calls_used=calls, workflow='decision_v1',
                 decision_state={'discussion_mode':mode, 'summary':{'recommendation':'SECRET answer'}},
                 input_context=[{'role':'user', 'content':'SECRET question'}],
                 finished_at=time + timedelta(seconds=duration) if duration is not None else None)
        TeamRun.objects.filter(pk=record.pk).update(created_at=time)
        return record

    @patch('delivery.provider._request', side_effect=AssertionError('reporting called a provider'))
    def test_cohorts_right_censoring_call_and_time_distributions_and_no_identifiers(self, request):
        self.run_at(self.task, 11)
        self.run_at(self.task, 9.75, 'failed', duration=140, calls=2)
        later = self.run_at(self.task, 3.5, mode='quick', calls=1, duration=2)
        TeamInterjection.objects.create(run=later, client_request_id=uuid.uuid4(), content='SECRET correction')
        _, recent = self.customer(1, 'recent')
        self.run_at(recent, .5, 'running', duration=None, calls=3)
        _, old = self.customer(60, 'old')
        self.run_at(old, 59)
        self.run_at(old, 20, mode='SECRET unexpected', duration=70)
        _, staff = self.customer(1, 'staff', is_staff=True)
        self.run_at(staff, .5)
        self.customer(3, 'no-use')
        answer = self.task.conversation.messages.create(role='assistant', content='SECRET response')
        note = DecisionNote.objects.create(owner=self.user, message=answer, title='SECRET note', outcome='SECRET outcome')
        feedback = AnswerFeedback.objects.create(owner=self.user, message=answer, kind='evidence')
        # The end of the observation window is exclusive. The clock can
        # still show the timestamp of the last write on Windows.
        self.now = max(note.created_at, feedback.created_at) + timedelta(microseconds=1)
        data = product_metrics(30, now=self.now)
        self.assertEqual((data['registrations'], data['registered_and_started']), (3, 2))
        self.assertEqual((data['active_accounts'], data['accounts_with_completion']), (3, 2))
        self.assertEqual((data['first_time_accounts'], data['first_time_with_completion']), (2, 1))
        self.assertEqual(data['retention'], {f'day_{n}':{'eligible':1, 'returned':1} for n in (1,7)})
        self.assertEqual(data['all']['rounds'], 5)
        self.assertEqual(data['all']['calls'], 18)
        self.assertEqual(data['all']['timed_completions'], 3)
        self.assertEqual(data['all']['status']['failed'], 1)
        self.assertEqual(data['all']['median_elapsed_seconds'], 18)
        self.assertEqual(data['all']['p90_elapsed_seconds'], 70)
        self.assertEqual(data['by_mode']['quick']['median_calls'], 1)
        self.assertEqual(data['by_mode']['other']['rounds'], 1)
        self.assertEqual(data['rounds_with_user_interjections'], 1)
        self.assertEqual(data['feedback']['evidence'], 1)
        self.assertEqual((data['notes_saved'], data['notes_with_outcome']), (1,1))
        self.assertNotIn('SECRET', json.dumps(data))
        self.assertNotIn(str(note.id), json.dumps(data))
        self.assertNotIn('@example.test', json.dumps(data))
        note.delete()
        feedback.delete()
        again = product_metrics(30)
        self.assertEqual((again['feedback']['evidence'], again['notes_saved']), (0, 0))
        request.assert_not_called()

    def test_empty_population_has_no_fabricated_duration_or_retention(self):
        stream = StringIO()
        call_command('product_metrics', '--days', '7', stdout=stream)
        data = json.loads(stream.getvalue())
        self.assertIsNone(data['all']['median_elapsed_seconds'])
        self.assertEqual(data['retention']['day_7']['eligible'], 0)
        self.assertNotIn(self.user.email, stream.getvalue())
        with self.assertRaises(CommandError):
            call_command('product_metrics', '--days', '0', stdout=StringIO())
