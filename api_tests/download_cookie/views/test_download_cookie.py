from http.cookies import SimpleCookie
from unittest import mock

import pytest

from osf.utils.download_cookie import is_valid_download_cookie
from osf_tests.factories import AuthUserFactory
from website import settings


def get_download_cookie(res):
    for header in res.headers.getall('Set-Cookie'):
        cookie = SimpleCookie(header)
        if settings.DOWNLOAD_COOKIE_NAME in cookie:
            return cookie[settings.DOWNLOAD_COOKIE_NAME]
    return None


@pytest.mark.django_db
class TestDownloadCookie:

    @pytest.fixture()
    def url(self):
        return '/_/download_cookie/'

    def test_anonymous_visitor_gets_signed_cookie(self, app, url):
        res = app.get(url)
        assert res.status_code == 200
        cookie = get_download_cookie(res)
        assert is_valid_download_cookie(cookie.value)
        assert cookie['max-age'] == str(settings.DOWNLOAD_COOKIE_MAX_AGE)
        assert cookie['path'] == '/'
        assert cookie['httponly']
        assert cookie['samesite'] == settings.DOWNLOAD_COOKIE_SAMESITE

    def test_logged_in_user_gets_no_cookie(self, app, url):
        res = app.get(url, auth=AuthUserFactory().auth)
        assert res.status_code == 200
        assert res.json['meta']['expires_in'] == settings.DOWNLOAD_COOKIE_MAX_AGE
        assert get_download_cookie(res) is None

    def test_every_request_gets_a_new_cookie(self, app, url):
        first = get_download_cookie(app.get(url)).value
        second = get_download_cookie(app.get(url)).value
        assert first != second

    def test_body_says_how_long_the_cookie_lasts(self, app, url):
        res = app.get(url)
        assert res.json['meta']['expires_in'] == settings.DOWNLOAD_COOKIE_MAX_AGE

    def test_response_is_not_cached(self, app, url):
        res = app.get(url)
        assert 'no-store' in res.headers['Cache-Control']

    def test_domain_and_secure_follow_session_cookie_settings(self, app, url):
        with mock.patch.object(settings, 'OSF_COOKIE_DOMAIN', '.osf.io'), \
                mock.patch.object(settings, 'SESSION_COOKIE_SECURE', True):
            res = app.get(url)
        cookie = get_download_cookie(res)
        assert cookie['domain'] == '.osf.io'
        assert cookie['secure']
