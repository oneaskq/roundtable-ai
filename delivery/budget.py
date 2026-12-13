"""Atomic per-user and global server-key hourly request budgeting."""
from django.conf import settings
from django.db.models import F
from django.utils import timezone

from .models import GlobalRequestBudget, RequestBudget


class BudgetExceeded(Exception):
    def __init__(self, message, *, global_limit=False):
        super().__init__(message)
        self.global_limit = global_limit


def global_hourly_limit():
    limit = getattr(settings, 'GLOBAL_HOURLY_REQUEST_LIMIT', None)
    if type(limit) is int and limit > 0:
        return limit
    return None


def budget_snapshot(user, *, uses_server_key=True):
    if settings.UNLIMITED_HOURLY:
        return {'remaining': None, 'resets_at': None, 'unlimited': True}
    now = timezone.now()
    period = RequestBudget.objects.filter(user=user).values('attempts', 'period_started_at').first()
    user_end = period['period_started_at'] + timezone.timedelta(hours=1) if period else None
    if not user_end or user_end <= now:
        user_remaining, user_resets = RequestBudget.HOURLY_LIMIT, None
    else:
        user_remaining = max(0, RequestBudget.HOURLY_LIMIT - period['attempts'])
        user_resets = user_end.isoformat()

    limit = global_hourly_limit() if uses_server_key else None
    if limit is None:
        return {'remaining': user_remaining, 'resets_at': user_resets}

    g_period = GlobalRequestBudget.objects.filter(
        key=GlobalRequestBudget.SERVER_DEFAULT_KEY
    ).values('attempts', 'period_started_at').first()
    g_end = g_period['period_started_at'] + timezone.timedelta(hours=1) if g_period else None
    if not g_end or g_end <= now:
        global_remaining, global_resets = limit, None
    else:
        global_remaining = max(0, limit - g_period['attempts'])
        global_resets = g_end.isoformat()

    if global_remaining < user_remaining:
        return {'remaining': global_remaining, 'resets_at': global_resets or user_resets,
                'global_limited': global_remaining == 0}
    return {'remaining': user_remaining, 'resets_at': user_resets}


def has_hourly_capacity(snapshot, count=1):
    return snapshot.get('unlimited') is True or snapshot['remaining'] >= count


def _record_attempts(row, count, cutoff, now, limit):
    records = type(row).objects.filter(pk=row.pk)
    records.filter(period_started_at__lte=cutoff).update(attempts=0, period_started_at=now)
    if limit is not None:
        records = records.filter(attempts__lte=limit - count)
    return records.update(attempts=F('attempts') + count)


def consume_budget(user, count=1, *, uses_server_key=True):
    """Atomically reserve `count` calls inside the caller's transaction.atomic()."""
    if type(count) is not int or count < 1:
        raise ValueError('count must be a positive integer')
    now = timezone.now()
    cutoff = now - timezone.timedelta(hours=1)

    budget, _ = RequestBudget.objects.get_or_create(user=user)
    user_limit = None if settings.UNLIMITED_HOURLY else RequestBudget.HOURLY_LIMIT
    if not _record_attempts(budget, count, cutoff, now, user_limit):
        raise BudgetExceeded(
            f'已达到内测每小时 {RequestBudget.HOURLY_LIMIT} 次模型调用尝试上限，后续步骤已停止。',
            global_limit=False,
        )

    limit = global_hourly_limit() if uses_server_key else None
    if limit is not None:
        global_budget, _ = GlobalRequestBudget.objects.get_or_create(
            key=GlobalRequestBudget.SERVER_DEFAULT_KEY)
        if not _record_attempts(global_budget, count, cutoff, now, None if settings.UNLIMITED_HOURLY else limit):
            raise BudgetExceeded(
                '服务端本小时共享模型调用额度已达上限，请稍后再试。',
                global_limit=True,
            )
