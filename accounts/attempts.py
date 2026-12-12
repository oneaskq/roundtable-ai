"""Shared throttles for account, workspace and model operations."""
import hashlib
from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from .models import LoginAttempt


WINDOW = timedelta(minutes=15)


def attempt_key(scope, value):
    return scope + ":" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def blocked(key, limit=5):
    return LoginAttempt.objects.filter(key=key, started_at__gt=timezone.now() - WINDOW, count__gte=limit).exists()


def count_attempt(key):
    now = timezone.now()
    LoginAttempt.objects.filter(key=key, started_at__lte=now - WINDOW).delete()
    obj, _ = LoginAttempt.objects.get_or_create(key=key, defaults={"started_at": now, "count": 0})
    LoginAttempt.objects.filter(pk=obj.pk).update(count=F("count") + 1)


def clear_attempt(key):
    LoginAttempt.objects.filter(key=key).delete()


def clear_account_attempts(user, *, using=None):
    """Apply the same account deletion policy to the live database and restored snapshots."""
    scopes = ("account-deletion", "password-change", "mfa", "mfa-setup", "mfa-enable", "mfa-recovery-rotate")
    keys = [attempt_key(scope, str(user.pk)) for scope in scopes]
    keys.append(attempt_key("login-email", user.email))
    LoginAttempt.objects.using(using).filter(key__in=keys).delete()
