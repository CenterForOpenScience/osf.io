from contextlib import contextmanager

from django.db import DEFAULT_DB_ALIAS, connections


@contextmanager
def advisory_lock(name, using=DEFAULT_DB_ALIAS):
    with connections[using].cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(hashtext(%s))', [name])
        acquired = cursor.fetchone()[0]
    try:
        yield acquired
    finally:
        if acquired:
            with connections[using].cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(hashtext(%s))', [name])
