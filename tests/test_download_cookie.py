import time
from unittest import mock

import itsdangerous
import pytest

from osf.utils.download_cookie import is_valid_download_cookie, make_download_cookie_value
from website import settings


class TestDownloadCookieValue:

    def test_fresh_value_is_valid(self):
        assert is_valid_download_cookie(make_download_cookie_value())

    def test_every_value_is_different(self):
        assert make_download_cookie_value() != make_download_cookie_value()

    def test_expired_value_is_invalid(self):
        signed_at = int(time.time()) - settings.DOWNLOAD_COOKIE_MAX_AGE - 1
        with mock.patch.object(itsdangerous.TimestampSigner, 'get_timestamp', return_value=signed_at):
            value = make_download_cookie_value()
        assert not is_valid_download_cookie(value)

    def test_changed_value_is_invalid(self):
        value = make_download_cookie_value()
        changed = ('B' if value[0] == 'A' else 'A') + value[1:]
        assert not is_valid_download_cookie(changed)

    def test_value_signed_with_another_secret_is_invalid(self):
        with mock.patch.object(settings, 'SECRET_KEY', 'some-other-secret'):
            value = make_download_cookie_value()
        assert not is_valid_download_cookie(value)

    def test_value_signed_with_another_salt_is_invalid(self):
        with mock.patch.object(settings, 'DOWNLOAD_COOKIE_SALT', 'some-other-salt'):
            value = make_download_cookie_value()
        assert not is_valid_download_cookie(value)

    def test_other_values_signed_with_secret_key_are_invalid(self):
        # e.g. the osf session cookie, which is signed with SECRET_KEY and no salt
        session_cookie = itsdangerous.Signer(settings.SECRET_KEY).sign('session-key').decode()
        timed_value = itsdangerous.TimestampSigner(settings.SECRET_KEY).sign('token').decode()
        assert not is_valid_download_cookie(session_cookie)
        assert not is_valid_download_cookie(timed_value)

    @pytest.mark.parametrize('value', [None, '', 'garbage', 'a.b.c', '...'])
    def test_garbage_is_invalid(self, value):
        assert not is_valid_download_cookie(value)
