"""Rate limiting of failed admin app password logins.

Create a redis entry, keyed on the username email, on initial failed login attempts to keep a counter of failed logins.
Increments the counter on subsequent login failures. Counter is automatically removed when the key expires at the end of rate limit window.

A successful login should not clear the counter.

Once the rate limit for a user is reached, an email is sent to ``ADMIN_LOGIN_RATE_LIMIT_NOTIFY_EMAIL``.
"""
import datetime
import hashlib
import logging

from django.core.cache import caches
from django.utils import timezone

from admin.base import settings
from osf.models.notification_type import NotificationTypeEnum
from osf.utils.download_telemetry import get_client_ip

logger = logging.getLogger(__name__)

# bump the version to change the key scheme without old counters getting in the way
KEY_PREFIX = 'admin-login:v1:failures'


def _cache():
    return caches[settings.ADMIN_LOGIN_RATE_LIMIT_CACHE]


def normalize_email(email):
    return (email or '').strip().lower()


def counter_key_per_email(email):
    return f'{KEY_PREFIX}:{hashlib.sha256(normalize_email(email).encode()).hexdigest()}'


def is_limited(email):
    """Whether the failed password steps of ``email`` in its current window are at the limit.
    Logs the refusal if so."""
    failures = _cache().get(counter_key_per_email(email), 0)
    if failures >= settings.ADMIN_LOGIN_RATE_LIMIT:
        logger.warning(
            'Admin login refused by rate limit: %s failed logins for email=%s in the current window',
            failures, normalize_email(email),
        )
        return True
    return False


def record_failure(request, email):
    """Count a failed password step of ``email``. Emails a notice if this failure locks the email."""
    key = counter_key_per_email(email)
    window = settings.ADMIN_LOGIN_RATE_LIMIT_WINDOW
    # add() starts the window only if the counter doesn't exist yet,
    if _cache().add(key, 0, timeout=window):
        # the counter can't tell when its window ends, so keep that for the notice sent when the email gets locked
        window_end = timezone.now().astimezone(datetime.timezone.utc) + datetime.timedelta(seconds=window)
        _cache().set(f'{key}:window-end', window_end.strftime('%Y-%m-%d %H:%M:%S UTC'), timeout=window)
    failures = _cache().incr(key)
    if failures == settings.ADMIN_LOGIN_RATE_LIMIT:
        _notify_locked(request, normalize_email(email), failures, _cache().get(f'{key}:window-end'))


def _notify_locked(request, email, failures, locked_until):
    ip = get_client_ip(request.META.get('REMOTE_ADDR'), request.META.get('HTTP_X_FORWARDED_FOR', ''))
    logger.warning('Admin login locked by rate limit for email=%s after %s failed logins, the last from ip=%s', email, failures, ip)

    address = settings.ADMIN_LOGIN_RATE_LIMIT_NOTIFY_EMAIL
    if not address:
        return
    try:
        NotificationTypeEnum.DESK_ADMIN_LOGIN_RATE_LIMITED.instance.emit(
            destination_address=address,
            event_context={
                'failed_login_counts': failures,
                'window_minutes': settings.ADMIN_LOGIN_RATE_LIMIT_WINDOW // 60,
                'ip': ip,
                'email': email,
                'locked_until': locked_until,
            },
        )
    except Exception:
        # the email is locked either way: failing to send the notice must not fail the request
        logger.exception('Failed to email the admin login rate limit notice to %s', address)
