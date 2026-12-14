"""Reproduce the synthetic latency comparison; does not contact any model."""
import json
import os
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.test_settings'
import django
django.setup()

from delivery.decision_team_engine import _call, _parallel_analyses, make_state, run_decision
from delivery.test_decision_team import connections, fixture


def simulated_provider(*args, **kwargs):
    time.sleep(0.2)
    return '{}'


def confirmed_round(team, parallel_review, delay=0.2):
    """Measure only a confirmed round. Both paths already overlap independent analyses."""
    state = make_state(team, [])
    goal = '比较两种方案，优先考虑费用。'
    state.update(phase='confirmed', discussion_mode='deep',
                 brief={'goal': goal, 'unknowns': '', 'assumptions': ''})
    roles, calls = {}, []

    def authorize(stage, label, connection):
        roles[connection.provider] = stage
        calls.append(stage)

    def batch(items):
        for item in items:
            authorize(*item)

    def generate(messages, **options):
        stage = roles[options['connection'].provider]
        time.sleep(delay)
        return json.dumps(fixture(stage), ensure_ascii=False)

    with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
        start = time.monotonic()
        run_decision([{'role': 'user', 'content': goal}], team, state, authorize,
                     lambda *_: None, lambda _: None, before_batch=batch, parallel_analysis=True,
                     parallel_review=parallel_review, has_pending_interjections=lambda: False)
        seconds = time.monotonic() - start
    if state['phase'] != 'completed':
        raise AssertionError('Synthetic round did not finish')
    return seconds, calls, state['summary']


def main():
    team = connections()
    parts = make_state(team, [])['participants']
    noop = lambda *_: None
    serial, parallel = [], []
    with patch('delivery.decision_team_engine.generate_reply', side_effect=simulated_provider):
        for _ in range(3):
            started = time.monotonic()
            for part in parts:
                _call('analysis_' + part['id'], part['label'], team[part['role']], {}, '分析', noop, noop)
            serial.append(time.monotonic() - started)
            started = time.monotonic()
            _parallel_analyses(parts, team, {}, '分析', noop, noop, lambda: 3)
            parallel.append(time.monotonic() - started)
    a, b = statistics.median(serial), statistics.median(parallel)
    print(f'3 synthetic providers at 200 ms each, 3 runs: serial {a:.3f}s, parallel {b:.3f}s; speedup {a / b:.2f}x')

    pairs = [(confirmed_round(team, False), confirmed_round(team, True)) for _ in range(3)]
    if any(left[1:] != right[1:] for left, right in pairs):
        raise AssertionError('The review strategy changed the scheduled calls or the resulting summary')
    a = statistics.median(left[0] for left, _ in pairs)
    b = statistics.median(right[0] for _, right in pairs)
    print(f'Confirmed Max round, {len(pairs[0][0][1])} calls, 200 ms each, 3 runs. '
          f'Serial reviews {a:.3f}s, parallel reviews {b:.3f}s, reduction {100 * (a - b) / a:.1f}%.')


if __name__ == '__main__':
    main()
