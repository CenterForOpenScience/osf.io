"""Prove that has_object_permission runs, and is obeyed, in every view that relies on it."""
import json
from contextlib import ExitStack
from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from api.base.generic_bulk_views import ListBulkCreateJSONAPIView
from api.base.permission_audit import (
    NO_OBJECT_CHECK,
    checked_methods,
    get_view_entries,
    object_permission_classes,
    view_path,
)
from api_tests.base.permission_scenarios import World, build_url, request_body



def build_cases():
    for paths, view in get_view_entries():
        if not object_permission_classes(view):
            continue
        for index, pattern in enumerate(paths):
            for method in checked_methods(view):
                name = f'{view_path(view)}-{method}' + (f'-url{index + 1}' if index else '')
                yield pytest.param(pattern, view, method, False, id=name)
                # Other bulk methods only accept a list, which is what their single case already sends
                if method == 'post' and issubclass(view, ListBulkCreateJSONAPIView):
                    yield pytest.param(pattern, view, method, True, id=f'{name}-bulk')


CASES = list(build_cases())
WRITES = ('INSERT', 'UPDATE', 'DELETE')

# Writes that may happen before the object check, per view. Each one only touches the requester's own data.
BACKFILL = 'INSERT INTO "osf_notificationsubscription_v2"'  # creates the requester's missing subscription
WRITES_BEFORE_CHECK = {
    f'api.subscriptions.views.{name}': BACKFILL
    for name in (
        'SubscriptionDetail',
        'CollectionProviderSubscriptionDetail',
        'PreprintProviderSubscriptionDetail',
        'RegistrationProviderSubscriptionDetail',
    )
}


def prepare(app, world, view, method, url, bulk):
    """Create everything the request needs now, and return a callable that only sends it."""
    kwargs = {'auth': world.user.auth, 'expect_errors': True}
    if method == 'get':
        return lambda: app.get(url, **kwargs)
    body = request_body(world, view.__name__, method, url)
    if bulk and not isinstance(body['data'], list):
        body = {'data': [body['data']]}
    ext = '; ext=bulk' if isinstance(body['data'], list) and '/relationships/' not in url else ''
    kwargs['headers'] = {'Content-Type': f'application/vnd.api+json{ext}'}
    return lambda: getattr(app, method)(url, params=json.dumps(body), **kwargs)


def spy_on(view, verdict):
    """Replace has_object_permission on the view's classes, recording which of them ran for ``view``."""
    called = set()
    patches = ExitStack()
    for perm in object_permission_classes(view):
        def hook(self, request, view_instance, obj, _perm=perm):
            if type(view_instance) is view:
                called.add(_perm)
            return verdict
        patches.enter_context(mock.patch.object(perm, 'has_object_permission', hook))
    return patches, called


@pytest.mark.django_db
@pytest.mark.parametrize('pattern, view, method, bulk', CASES)
class TestObjectPermissionsRun:

    def test_hook_runs(self, app, pattern, view, method, bulk):
        world = World()
        url = build_url(world, view.__name__, pattern)
        request = prepare(app, world, view, method, url, bulk)
        patches, called = spy_on(view, True)
        res = error = None
        with patches:
            try:
                res = request()
            except Exception as e:  # e.g. an external service that runs after the object check
                error = e

        if (view_path(view), method) in NO_OBJECT_CHECK:
            assert not called, 'The object check runs now; remove this entry from NO_OBJECT_CHECK'
            return
        missing = set(object_permission_classes(view)) - called
        outcome = repr(error) if error else f'{res.status_code} {res.text[:300]}'
        assert not missing, (
            f'{method.upper()} {url} never ran has_object_permission of '
            f'{sorted(p.__name__ for p in missing)} -> {outcome}'
        )

    def test_denial_is_obeyed(self, app, pattern, view, method, bulk):
        if (view_path(view), method) in NO_OBJECT_CHECK:
            pytest.skip(NO_OBJECT_CHECK[view_path(view), method])
        world = World()
        url = build_url(world, view.__name__, pattern)
        request = prepare(app, world, view, method, url, bulk)
        patches, called = spy_on(view, False)
        with patches, CaptureQueriesContext(connection) as queries:
            res = request()

        assert called, f'{method.upper()} {url} -> {res.status_code} never ran has_object_permission'
        assert res.status_code in (401, 403), f'{method.upper()} {url} -> {res.status_code}: {res.text[:300]}'
        allowed = WRITES_BEFORE_CHECK.get(view_path(view))
        writes = [
            q['sql'][:200] for q in queries.captured_queries
            # silk is the request profiler, which records every request it sees
            if q['sql'].lstrip().startswith(WRITES) and '"silk_' not in q['sql'][:40]
            and not (allowed and q['sql'].startswith(allowed))
        ]
        assert not writes, f'{method.upper()} {url} wrote to the database before denying: {writes}'


def test_no_object_check_entries_are_current():
    known = {(view_path(view), method) for _, view in get_view_entries() for method in checked_methods(view)}
    assert set(NO_OBJECT_CHECK) <= known
