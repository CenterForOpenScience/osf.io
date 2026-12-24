"""Download counts in Redis for the excessive-downloads limits.

Every download that ``/files/auth/`` lets through is added to a few sorted sets, one per
bucket in :data:`BUCKETS`, for the time window it falls in. A bucket holds how many downloads
or bytes each user, IP, user agent, resource or file had in that window, so the top entries
and anyone over a threshold are one Redis call away. Old windows expire on their own.
"""
import ipaddress
import time

from django_redis import get_redis_connection

from osf.utils.download_telemetry import never_breaks_downloads
from website import settings

KEY_PREFIX = 'download_usage'

# The django-redis cache the sessions use, so this needs no Redis of its own
REDIS_CACHE_ALIAS = 'redis'

# The user agent comes from the client and can be any length
MAX_USER_AGENT_LENGTH = 256

REQUESTS = 'requests'
BYTES = 'bytes'

# (bucket, what it is keyed by, what it adds up). Logged-in downloads are counted by user and
# anonymous ones by IP and user agent, so that people sharing one address don't add up.
BUCKETS = (
    ('requests_by_user', 'user_guid', REQUESTS),
    ('bytes_by_user', 'user_guid', BYTES),
    ('requests_by_ip', 'ip', REQUESTS),
    ('bytes_by_ip', 'ip', BYTES),
    ('requests_by_user_agent', 'user_agent', REQUESTS),
    ('requests_by_resource', 'resource_guid', REQUESTS),
    ('bytes_by_resource', 'resource_guid', BYTES),
    ('bytes_by_file', 'file_id', BYTES),
)


def window_start(timestamp=None):
    """Start of the window ``timestamp`` (now by default) falls in, as a Unix time."""
    timestamp = int(time.time() if timestamp is None else timestamp)
    return timestamp - timestamp % settings.DOWNLOAD_USAGE_WINDOW


def bucket_key(bucket, start):
    return f'{KEY_PREFIX}:{bucket}:{start}'


@never_breaks_downloads
def record_download_usage(resource_guid, file_id=None, size_bytes=None, user_guid=None, ip=None, user_agent=''):
    """Add one download to the current window of every bucket it has a key for.

    ``size_bytes`` is None when the size isn't known before the download (zips, add-on
    storage), and then only the request buckets count it. ``ip`` only counts when it's a
    public address.
    """
    anonymous = not user_guid
    keys = {
        'user_guid': user_guid,
        'ip': _public_ip(ip) if anonymous else None,
        'user_agent': (user_agent or '')[:MAX_USER_AGENT_LENGTH] if anonymous else None,
        'resource_guid': resource_guid,
        'file_id': file_id,
    }
    amounts = {REQUESTS: 1, BYTES: int(size_bytes or 0)}

    start = window_start()
    expire_at = start + settings.DOWNLOAD_USAGE_WINDOW + settings.DOWNLOAD_USAGE_EXPIRY
    pipeline = get_redis_connection(REDIS_CACHE_ALIAS).pipeline(transaction=False)
    for bucket, key_field, measure in BUCKETS:
        member, amount = keys[key_field], amounts[measure]
        if member and amount:
            key = bucket_key(bucket, start)
            pipeline.zincrby(key, amount, member)
            pipeline.expireat(key, expire_at)
    pipeline.execute()


def _public_ip(value):
    """``value`` as a normalized public address, or None.

    A private or other non-public address can't be the client's. It's one of our own hops or
    services, there when the client's address was lost on the way in, and counting it would
    put every anonymous download behind it on one key.
    """
    try:
        ip = ipaddress.ip_address((value or '').strip())
    except ValueError:
        return None
    return str(ip) if ip.is_global else None
