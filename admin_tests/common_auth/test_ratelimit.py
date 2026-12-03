from unittest import mock

import pytest
from django.core.cache import caches
from django.test import RequestFactory

from admin.base import settings as admin_settings
from admin.common_auth import ratelimit
from osf.management.commands.populate_notification_types import populate_notification_types
from osf.models.notification_type import NotificationTypeEnum
from tests.utils import capture_notifications

EMAIL = 'nobody@example.com'


def record_failure(email=EMAIL, view=ratelimit.View.ADMIN, remote_addr='203.0.113.9'):
    ratelimit.record_failure(RequestFactory().post('/fake_path', REMOTE_ADDR=remote_addr), email, view)


@pytest.mark.django_db
class TestRateLimit:

    @pytest.fixture(autouse=True)
    def cache(self):
        """Counts failed admin logins in the in-memory cache, as tests have no Redis, and starts every test
        with no failures counted, as the in-memory cache lasts for the whole test process"""
        cache = caches['default']
        cache.clear()
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT_CACHE', 'default'):
            yield cache
        cache.clear()

    @pytest.fixture(autouse=True)
    def notify_email(self):
        # populating only creates missing types, so a test database that has an older version keeps it
        populate_notification_types(restore_one=NotificationTypeEnum.DESK_LOGIN_RATE_LIMITED.value)
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT_NOTIFY_EMAIL', 'security@example.com'):
            yield

    def test_not_limited_without_failures(self):
        assert not ratelimit.is_limited(EMAIL)

    def test_counts_failures_until_limit(self, cache):
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT', 3):
            for count in range(1, 3):
                record_failure()
                assert cache.get(ratelimit.counter_key(EMAIL)) == count
                assert not ratelimit.is_limited(EMAIL)
            with capture_notifications():
                record_failure()
            assert ratelimit.is_limited(EMAIL)
            assert not ratelimit.is_limited('somebody@example.com')

    def test_key_does_not_contain_email(self):
        key = ratelimit.counter_key('Zqxjv@Example.com')
        assert 'zqxjv' not in key.lower()
        assert 'example' not in key.lower()

    def test_variants_of_an_email_have_the_same_key(self):
        assert ratelimit.counter_key(' Nobody@Example.com ') == ratelimit.counter_key(EMAIL)

    def test_refusal_is_logged(self):
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT', 1):
            with capture_notifications():
                record_failure()
            with mock.patch('admin.common_auth.ratelimit.logger') as mock_logger:
                assert ratelimit.is_limited(EMAIL)
        mock_logger.warning.assert_called_once()

    def test_admin_and_osf_failures_share_a_counter(self):
        # both logins check the same password, so guesses at either count together
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT', 2):
            record_failure(view=ratelimit.View.OSF)
            with capture_notifications():
                record_failure(view=ratelimit.View.ADMIN)
            assert ratelimit.is_limited(EMAIL)

    def test_notice_names_login_of_failure_that_locked_the_email(self):
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT', 2):
            record_failure(view=ratelimit.View.ADMIN)
            with capture_notifications() as notifications:
                record_failure(view=ratelimit.View.OSF)
        assert notifications['emits'][0]['kwargs']['event_context']['login_view'] == 'OSF'

    def test_notice_without_client_ip(self):
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT', 1):
            with capture_notifications() as notifications:
                record_failure(remote_addr='')
        assert notifications['emits'][0]['kwargs']['event_context']['ip'] is None
