"""Email-bound, one-time trial codes. The operator supplies the delivery channel."""
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import TrialInvitation, User


def _recipient(email):
    value = email.strip().casefold()
    validate_email(value)
    if len(value) > 254:
        raise ValidationError('邮箱地址过长。')
    return value, salted_hmac('roundtable.trial.recipient', value, algorithm='sha256').hexdigest()


def _digest(recipient, code):
    return salted_hmac('roundtable.trial.token', recipient + ':' + code, algorithm='sha256').hexdigest()


@transaction.atomic
def issue(email, hours):
    if not settings.INVITED_TRIAL or settings.REGISTRATION_MODE != 'invite':
        raise ValidationError('请先启用受邀试用和邀请注册。')
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValidationError('邀请码有效期须为 1 至 168 小时。')
    email, recipient = _recipient(email)
    now, code = timezone.now(), secrets.token_urlsafe(24)
    TrialInvitation.objects.update_or_create(recipient_hash=recipient, defaults={
        'token_hash': _digest(recipient, code), 'issued_at': now, 'expires_at': now + timedelta(hours=hours),
        'redeemed_at': None, 'revoked_at': None,
    })
    if User.objects.filter(email=email).exists():
        raise ValidationError('该邮箱已有账号，请使用登录或找回密码。')
    return code


def revoke(email):
    _, recipient = _recipient(email)
    return TrialInvitation.objects.filter(
        recipient_hash=recipient, redeemed_at=None, revoked_at=None,
    ).update(revoked_at=timezone.now(), token_hash='')


def redeem(email, code):
    """Called inside the user creation transaction. One conditional write wins a race."""
    if not isinstance(code, str) or len(code) > 128 or not code.isascii():
        return False
    _, recipient = _recipient(email)
    now = timezone.now()
    return TrialInvitation.objects.filter(
        recipient_hash=recipient, token_hash=_digest(recipient, code.strip()), expires_at__gt=now,
        revoked_at=None, redeemed_at=None,
    ).update(redeemed_at=now, token_hash='') == 1
