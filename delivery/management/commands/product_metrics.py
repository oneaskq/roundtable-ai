"""Aggregate product measures from existing rows. No prompts, replies or API keys."""
import json
import math
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import median

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, F, Min
from django.utils import timezone

from delivery.models import TeamInterjection, TeamRun
from workspace.models import AnswerFeedback, DecisionNote

MODES = ('quick', 'roundtable', 'deep', 'other')
STATES = ('completed', 'failed', 'needs_review', 'paused', 'queued', 'running', 'awaiting_input', 'other')


def _summary(rows):
    counts = Counter()
    elapsed = []
    calls = []
    for status, used, created, finished in rows:
        counts[status if status in STATES else 'other'] += 1
        calls.append(used)
        if status == 'completed' and finished and finished >= created:
            elapsed.append((finished - created).total_seconds())
    elapsed.sort()
    return {
        'rounds': len(rows), 'status': {key: counts[key] for key in STATES},
        'calls': sum(calls), 'median_calls': median(calls) if calls else None,
        'timed_completions': len(elapsed),
        'median_elapsed_seconds': round(median(elapsed), 2) if elapsed else None,
        'p90_elapsed_seconds': round(elapsed[math.ceil(len(elapsed) * .9) - 1], 2) if elapsed else None,
    }


def product_metrics(days, *, now=None):
    """Use a rolling window over retained records; never emit per-user data."""
    now = now or timezone.now()
    start = now - timedelta(days=days)
    customers = get_user_model().objects.filter(is_staff=False, is_superuser=False)
    all_runs = TeamRun.objects.filter(task__owner__in=customers, task__conversation__owner=F('task__owner'),
                                      created_at__lt=now).order_by()
    runs = all_runs.filter(created_at__gte=start)
    registrations = customers.filter(date_joined__gte=start, date_joined__lt=now)
    first = dict(all_runs.values('task__owner_id').annotate(initial=Min('created_at'))
                 .filter(initial__gte=start).values_list('task__owner_id', 'initial'))
    modes = defaultdict(list)
    active, completed = set(), set()
    returns = {offset: set() for offset in (1, 7)}
    for owner, mode, status, used, created, finished in runs.values_list(
            'task__owner_id', 'decision_state__discussion_mode', 'status', 'calls_used',
            'created_at', 'finished_at').iterator(chunk_size=1000):
        active.add(owner)
        if status == 'completed':
            completed.add(owner)
        modes[mode if mode in MODES else 'other'].append((status, used, created, finished))
        if owner in first:
            age = (created - first[owner]).days
            if age in returns:
                returns[age].add(owner)
    retention = {}
    for offset, returned in returns.items():
        # Wait for the entire 24-hour observation period for each new user.
        eligible = {owner for owner, initial in first.items() if now - initial >= timedelta(days=offset + 1)}
        retention[f'day_{offset}'] = {'eligible': len(eligible), 'returned': len(eligible & returned)}
    related = dict(owner__in=customers, message__conversation__owner=F('owner'),
                   created_at__gte=start, created_at__lt=now)
    feedback = AnswerFeedback.objects.filter(**related).order_by()
    totals = dict(feedback.values('kind').annotate(n=Count('id')).values_list('kind', 'n'))
    notes = DecisionNote.objects.filter(**related)
    return {
        'window_days': days, 'end_exclusive_utc': now.isoformat(),
        'registrations': registrations.count(),
        'registered_and_started': registrations.filter(pk__in=runs.values('task__owner_id')).count(),
        'active_accounts': len(active), 'accounts_with_completion': len(completed),
        'first_time_accounts': len(first), 'first_time_with_completion': len(completed.intersection(first)),
        'retention': retention,
        'all': _summary([row for rows in modes.values() for row in rows]),
        'by_mode': {name: _summary(modes[name]) for name in MODES},
        'rounds_with_user_interjections': TeamInterjection.objects.filter(
            run__in=runs).order_by().values('run_id').distinct().count(),
        'feedback': {key: totals.get(key, 0) for key in AnswerFeedback.Kind.values},
        'notes_saved': notes.count(), 'notes_with_outcome': notes.exclude(outcome='').count(),
    }


class Command(BaseCommand):
    help = '输出现存记录中的产品使用汇总，排除工作人员和管理员。不会发出模型请求。'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=30)

    def handle(self, *args, **options):
        days = options['days']
        if not 1 <= days <= 365:
            raise CommandError('请指定 1 到 365 天。')
        self.stdout.write(json.dumps(product_metrics(days), ensure_ascii=False, indent=2))
