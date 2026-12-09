import datetime as dt
import importlib
import os
from unittest import mock

import pytest

from admin.base.settings import defaults as admin_defaults
from api.base import settings as api_settings
from api.base.settings import defaults as api_defaults
from website import settings
from website.settings import defaults as website_defaults


@pytest.fixture(autouse=True)
def reload_settings_after_test():
    # The tests below reload website.settings so its module-level normalisation runs against a patched
    # environment, reload it once more afterwards so the rest of the suite sees the original values
    yield
    importlib.reload(settings)


class TestLatestTermsOfServiceUpdate:

    def test_defaults_to_the_gdpr_terms_update(self):
        assert settings.LATEST_TERMS_OF_SERVICE_UPDATE == dt.datetime(2018, 5, 25, tzinfo=dt.timezone.utc)

    def test_iso_date_from_environment_is_parsed_and_read_as_utc(self):
        with mock.patch.dict(os.environ, {'LATEST_TERMS_OF_SERVICE_UPDATE': '2026-10-01'}):
            importlib.reload(settings)
            assert settings.LATEST_TERMS_OF_SERVICE_UPDATE == dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc)

    def test_iso_datetime_with_offset_from_environment_is_parsed(self):
        with mock.patch.dict(os.environ, {'LATEST_TERMS_OF_SERVICE_UPDATE': '2026-10-01T12:30:00+00:00'}):
            importlib.reload(settings)
            assert settings.LATEST_TERMS_OF_SERVICE_UPDATE == dt.datetime(2026, 10, 1, 12, 30, tzinfo=dt.timezone.utc)


class TestSentryDsn:
    # Each pod (web, api, admin, celery) is given its own SENTRY_DSN through the environment

    @pytest.fixture(autouse=True)
    def reload_defaults_after_test(self):
        yield
        for defaults in (website_defaults, api_defaults, admin_defaults):
            importlib.reload(defaults)

    @pytest.mark.parametrize('defaults', [website_defaults, api_defaults, admin_defaults], ids=['website', 'api', 'admin'])
    def test_dsn_is_read_from_the_environment(self, defaults):
        with mock.patch.dict(os.environ, {'SENTRY_DSN': 'https://key@sentry.example/1'}):
            importlib.reload(defaults)
        assert defaults.SENTRY_DSN == 'https://key@sentry.example/1'

    @pytest.mark.parametrize('defaults', [website_defaults, api_defaults, admin_defaults], ids=['website', 'api', 'admin'])
    def test_dsn_is_none_without_the_environment_variable(self, defaults):
        # api.base.middleware reads settings.SENTRY_DSN on import, so it has to exist when local.py doesn't set it
        with mock.patch.dict(os.environ):
            os.environ.pop('SENTRY_DSN', None)
            importlib.reload(defaults)
        assert defaults.SENTRY_DSN is None

    def test_admin_uses_its_own_dsn_rather_than_the_api_one(self):
        with mock.patch.object(api_settings, 'SENTRY_DSN', 'https://key@sentry.example/api', create=True):
            with mock.patch.dict(os.environ, {'SENTRY_DSN': 'https://key@sentry.example/admin'}):
                importlib.reload(admin_defaults)
        assert admin_defaults.SENTRY_DSN == 'https://key@sentry.example/admin'
