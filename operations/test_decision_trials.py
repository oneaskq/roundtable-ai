"""Only offline CLI tests with fictional material and a disconnected transport."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from . import decision_comparison as comparison
from . import decision_trials as trials
from . import roundtable_acceptance as trial


class DecisionTrialTests(unittest.TestCase):
    def test_paired_modes_use_fixed_inputs_and_separate_cost_confirmation(self):
        rows = trials.cases('updates')
        self.assertEqual(list(rows), ['shiftmix', 'airtime', 'archivegift'])
        self.assertFalse(rows.keys() & (trials.cases().keys() | trials.cases('holdout').keys()))
        row = rows['airtime']
        a, b = (trials.protocol(row, 'team', 'same', update_mode=m) for m in trials.UPDATE_MODES)
        self.assertEqual({**a['case'], 'explicit_mode': 'deep'}, b['case'])
        self.assertNotIn('explicit_mode', row)
        self.assertNotEqual(a['token'], b['token'])
        self.assertEqual(a['models'], {**trials.MODELS, 'qwen': 'qwen3.7-plus'})
        self.assertEqual(b['models'], a['models'])
        self.assertEqual(a['cap'], 14)
        options = ['--bank', 'updates', '--series', 'same']
        with patch.object(trial, 'configure_trial', side_effect=AssertionError), redirect_stderr(StringIO()):
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(trials.main(options + ['--mode', 'deep']), 0)
            self.assertIn(b['token'], out.getvalue())
            self.assertEqual(out.getvalue().count('qwen3.7-plus'), 3)
            for bad in [options, ['--mode', 'deep'], options + ['--mode', 'roundtable', '--arm', 'kimi']]:
                with self.assertRaises(SystemExit):
                    trials.main(bad)
            with self.assertRaises(trial.TrialError):
                trials.main(options + ['--mode', 'deep', '--case', 'airtime', '--arm', 'team',
                                       '--live', '--confirm-cost', a['token']])

    def test_all_groups_are_opt_in_and_bound_to_frozen_cases(self):
        rows = trials.cases()
        self.assertEqual(len(rows), 20)
        self.assertEqual(sum(bool(r['updates']) for r in rows.values()), 6)
        specs = [trials.protocol(r, a, 'before') for r in rows.values() for a in trials.ARMS]
        self.assertEqual(len({s['token'] for s in specs}), 60)
        self.assertEqual(sum(s['cap'] for s in specs), 332)
        with patch.object(trial, 'configure_trial', side_effect=AssertionError), redirect_stdout(StringIO()):
            self.assertEqual(trials.main([]), 0)
            for series in ('before', '../trial', 'before/sub'):
                with self.assertRaises(trial.TrialError):
                    trials.main(['--case', 'deadline', '--arm', 'team', '--series', series,
                                 '--live', '--confirm-cost', specs[0]['token']])

    def test_second_bank_has_separate_identifiers_and_frozen_explicit_modes(self):
        bank = trials.cases('holdout')
        self.assertEqual(len(bank), 12)
        self.assertFalse(bank.keys() & trials.cases().keys())
        self.assertEqual({row['explicit_mode'] for row in bank.values()}, {'deep', 'roundtable'})
        self.assertGreaterEqual(sum(bool(row['updates']) for row in bank.values()), 4)
        item = bank['funnel']
        self.assertNotEqual(trials.protocol(item, 'team', 'trial')['token'],
                            trials.protocol({**item, 'explicit_mode': 'roundtable'}, 'team', 'trial')['token'])

    def test_comparison_uses_public_answer_and_excludes_missing_results(self):
        d = {'summary': {'recommendation': '先确认截止。'}, 'sendable_text': '请问几点截止？'}
        result = {'valid': True, 'turns': [{'decision': d, 'final': '完整报告'}]}
        self.assertEqual(comparison.answer(result), '先确认截止。\n请问几点截止？')
        d.clear()
        result['turns'][0]['final'] = 'Kimi：选乙。'
        self.assertEqual(comparison.answer(result), '选乙。')
        result['valid'] = False
        self.assertIsNone(comparison.answer(result))

    def test_scoring_keeps_incomplete_cases_in_the_denominator_and_checks_for_edits(self):
        row = trials.cases()['deadline']

        def reply(_row, series, arm):
            return dict(series=series, arm=arm, calls=2, seconds=15, text=None if series == 'before' and arm == 'team' else arm)

        with patch.object(comparison, 'collect', side_effect=reply):
            questions, key = comparison.comparison([row], 'before', 'after')

            def score(packet, labels=key):
                return comparison.scorecard([row], 'before', 'after', packet, labels)

            answers = questions[0]['answers']
            with self.assertRaises(trial.TrialError):
                score(questions)
            for answer in answers.values():
                answer['scores'] = [int(answer['text'] is not None)] * 3
            scores = score(questions)
            self.assertEqual(scores[('before', 'team')], dict(points=0, full=0, completed=0, calls=2, median_seconds=15))
            self.assertEqual(scores[('after', 'team')]['points'], 3)
            page = comparison.report_html(questions, key, scores)
            self.assertNotIn('<!--SCORED_CASES-->', page)
            self.assertIn('新版圆桌', page)
            self.assertNotIn('digest', page)
            malicious = deepcopy(questions)
            malicious[0]['answers']['A']['text'] = '</script><img src=x onerror=alert(1)>'
            unsafe = comparison.report_html(malicious, key, scores)
            self.assertNotIn('</script><img', unsafe)
            self.assertIn(r'\u003c/script>', unsafe)
            blank = next(label for label, answer in answers.items() if answer['text'] is None)
            for edit in ({'scores': [True, 0, 0]}, {'scores': [1, 0, 0]}, {'scores': [0]}, {'text': '擅改回答'}):
                bad = deepcopy(questions)
                bad[0]['answers'][blank].update(edit)
                with self.assertRaises(trial.TrialError):
                    score(bad)
            with self.assertRaises(trial.TrialError):
                score([{**questions[0], 'question': '改成另一道题'}])
            labels = deepcopy(key)
            labels['deadline']['A'] = labels['deadline']['B']
            with self.assertRaises(trial.TrialError):
                score(questions, labels)
            with self.assertRaises(trial.TrialError):
                comparison.comparison([row], 'before', 'before')

    def test_offline_live_path_and_comparison(self):
        proc = subprocess.run([sys.executable, '-m', 'operations.test_decision_trials'], cwd=trial.ROOT,
                              capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode('utf-8', errors='replace'))


def smoke():
    from ._acceptance_smoke import synthetic_reply, synthetic_source
    os.environ['ROUNDTABLE_ENV'] = 'development'
    with patch.object(socket.socket, 'connect', trial.refuse), tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        synthetic_source(root, models=trials.UPDATE_MODELS)
        scratch = root / 'tmp'
        scratch.mkdir()
        with patch.object(trial, 'ROOT', root), patch.object(trials, 'OUTPUT', root / 'out'):
            trial.configure_trial(scratch)
            from django.db import connections
            from delivery import provider
            row = trials.cases()['deadline']
            try:
                for arm in trials.ARMS:
                    spec = trials.protocol(row, arm, 'smoke')
                    # Each live group starts in a fresh process. Reset only the
                    # temporary testing DB in this single-process simulation.
                    from django.core.management import call_command
                    if arm != trials.ARMS[0]:
                        call_command('flush', verbosity=0, interactive=False)
                    with patch.object(provider, '_request', synthetic_reply):
                        assert trials.run_case(spec, trials.OUTPUT / 'smoke') == 0
                    folder = trials.OUTPUT / 'smoke' / ('deadline-' + arm)
                    packet = json.loads((folder / 'result.json').read_text('utf-8'))
                    assert len(packet['turns']) == (1 if arm == 'team' else 2)
                    assert packet['turns'][-1]['posted'] == (row['updates'] if arm == 'team' else [])
                    for path in folder.glob('*.request.json'):
                        data = path.read_text('utf-8')
                        assert 'test-only' not in data and not any(point in data for point in row['rubric'])
                questions, key = comparison.comparison([row], 'smoke')
                assert len(questions[0]['answers']) == 3 and len(key[row['id']]) == 3
                assert 'smoke' not in json.dumps(questions)
                try:
                    comparison.comparison([{**row, 'updates': []}], 'smoke')
                except trial.TrialError:
                    pass
                else:
                    raise AssertionError('Changed questions must not be scored with archived answers.')
                update = trials.cases('updates')['airtime']
                for mode in trials.UPDATE_MODES:
                    call_command('flush', verbosity=0, interactive=False)
                    spec = trials.protocol(update, 'team', mode, update_mode=mode)
                    with patch.object(provider, '_request', synthetic_reply):
                        assert trials.run_case(spec, trials.OUTPUT / mode) == 0
                    folder = trials.OUTPUT / mode / 'airtime-team'
                    result = json.loads((folder / 'result.json').read_text('utf-8'))
                    assert result['valid'] and 0 < result['calls'] <= 14 and len(result['turns']) == 1
                    turn = result['turns'][0]
                    assert turn['posted'] == update['updates']
                    assert turn['decision']['discussion_mode'] == mode
                    assert len(turn['decision']['reassessments']) == 3
                    assert {m['provider'] for m in turn['decision']['participants']} == set(trials.UPDATE_MODELS)
                    for path in folder.glob('*.request.json'):
                        data = path.read_text('utf-8')
                        assert 'test-only' not in data and not any(point in data for point in update['rubric'])
            finally:
                connections.close_all()


if __name__ == '__main__':
    smoke()
