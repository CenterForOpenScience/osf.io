"""Rate limiting of failed password logins.

Create a redis entry, keyed on the email, on the initial failed login attempt to keep a counter of failed logins per email.
A login is refused while the counter is at the limit. Each email has its own counter.
Increments the counter on subsequent login failures. Counter is automatically removed when the key expires at the end of rate limit window.
A successful login should not clear the counter.
Once the rate limit for an email is reached, a notification is sent to ``LOGIN_RATE_LIMIT_NOTIFY_EMAIL``.
Every failed login is also recorded as a ``FailedLogin`` row.
"""
import hashlib
import logging

from django.core.cache import caches

from admin.base import settings
from osf.models import FailedLogin
from osf.models.notification_type import NotificationTypeEnum
from osf.utils.download_telemetry import get_client_ip

logger = logging.getLogger(__name__)

KEY_PREFIX = 'login_failures:v1'


def _cache():
    return caches[settings.LOGIN_RATE_LIMIT_CACHE]


def normalize_email(email):
    return (email or '').strip().lower()


def counter_key(email):
    return f'{KEY_PREFIX}:email:{hashlib.sha256(normalize_email(email).encode()).hexdigest()}'


def is_limited(email):
    """Check whether the counter of ``email`` is at the limit in its current window."""
    failures = _cache().get(counter_key(email), 0)
    if failures >= settings.LOGIN_RATE_LIMIT:
        logger.warning(
            'Login refused by rate limit: %s failed logins for email=%s in the current window',
            failures, normalize_email(email),
        )
        return True
    return False


def record_failure(request, email, view, method):
    """Record and count a failed login"""
    ip = get_client_ip(request.META.get('REMOTE_ADDR'), request.META.get('HTTP_X_FORWARDED_FOR', ''))
    FailedLogin.objects.create(
        method=method,
        view=view,
        ip=ip,
        email=normalize_email(email),
    )

    key = counter_key(email)
    # add() starts the window only if the counter doesn't exist yet,
    _cache().add(key, 0, timeout=settings.LOGIN_RATE_LIMIT_WINDOW)
    if _cache().incr(key) == settings.LOGIN_RATE_LIMIT:
        _notify_locked(ip, normalize_email(email), view, settings.LOGIN_RATE_LIMIT)


def _notify_locked(ip, email, view, failures):
    logger.warning(
        'Login locked by rate limit for email=%s after %s failed logins, the last at the %s login from ip=%s',
        email, failures, view.label, ip,
    )

    address = settings.LOGIN_RATE_LIMIT_NOTIFY_EMAIL
    if not address:
        return
    try:
        NotificationTypeEnum.DESK_LOGIN_RATE_LIMITED.instance.emit(
            destination_address=address,
            event_context={
                'failed_login_counts': failures,
                'window_minutes': settings.LOGIN_RATE_LIMIT_WINDOW // 60,
                'ip': ip,
                'email': email,
                'login_view': view.label,
            },
        )
    except Exception:
        logger.exception('Failed to email the login rate limit notice to %s', address)
