import json
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_decision_recovery as recovery
from . import test_decision_team as decision
from .background import process_next_run
from .budget import consume_budget
from .models import AgentStep, GlobalRequestBudget, RequestBudget


@override_settings(UNLIMITED_HOURLY=True, GLOBAL_HOURLY_REQUEST_LIMIT=2)
class UnlimitedHourlyBudgetTests(TestCase):
    setUp = decision.DecisionWorkflowTests.setUp
    submit = decision.DecisionWorkflowTests.submit
    confirm = decision.DecisionWorkflowTests.confirm
    start_failure = recovery.DecisionRecoveryTests.start_failure
    continue_run = recovery.DecisionRecoveryTests.continue_run

    @patch('delivery.decision_team_engine.generate_reply')
    def test_hourly_ceiling_does_not_block_work_and_original_run_limit_remains(self, generate):
        user_budget = RequestBudget.objects.create(user=self.user, attempts=20)
        shared = GlobalRequestBudget.objects.create(key=GlobalRequestBudget.SERVER_DEFAULT_KEY, attempts=2)
        self.assertEqual(self.client.get('/api/capabilities').json()['hourly_budget'],
                         {'remaining': None, 'unlimited': True, 'resets_at': None})
        run = self.start_failure(generate)
        original_max = run.max_calls
        run.max_calls = run.calls_used
        run.save(update_fields=['max_calls'])
        self.assertEqual(self.continue_run(run).status_code, 429)
        run.max_calls = original_max
        run.save(update_fields=['max_calls'])
        self.assertEqual(self.continue_run(run).status_code, 202)
        generate.side_effect = lambda *args, **kwargs: json.dumps(
            decision.fixture(AgentStep.objects.get(status='running').role))
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed', run.error)
        user_budget.refresh_from_db()
        shared.refresh_from_db()
        self.assertEqual(user_budget.attempts, 20 + run.calls_used)
        self.assertEqual(shared.attempts, 2 + run.calls_used)
        self.assertLessEqual(run.calls_used, original_max)

    def test_personal_calls_do_not_increment_shared_counter(self):
        consume_budget(self.user, count=23, uses_server_key=False)
        self.assertEqual(RequestBudget.objects.get(user=self.user).attempts, 23)
        self.assertFalse(GlobalRequestBudget.objects.exists())
