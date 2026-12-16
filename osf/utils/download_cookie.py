"""Short-lived signed cookie that marks downloads started from our own front end.

The front end asks for it when it loads (``/_/download_cookie/``), the browser then sends it
with every file and zip download, and WaterButler passes it on to ``/files/auth/`` along with
the rest of the visitor's cookies. That lets anonymous downloads from the site be told apart
from scripts that never load it.
"""
import secrets

import itsdangerous

from website import settings


def _signer():
    # The salt keeps these signatures from passing anywhere else SECRET_KEY signs things, and the reverse
    return itsdangerous.TimestampSigner(settings.SECRET_KEY, salt=settings.DOWNLOAD_COOKIE_SALT)


def make_download_cookie_value():
    """A freshly signed value. The random part gives every page load a cookie of its own."""
    return _signer().sign(secrets.token_urlsafe(16)).decode()


def is_valid_download_cookie(value):
    """Whether ``value`` was signed here and is younger than ``DOWNLOAD_COOKIE_MAX_AGE``."""
    if not value:
        return False
    try:
        _signer().unsign(value, max_age=settings.DOWNLOAD_COOKIE_MAX_AGE)
    except itsdangerous.BadSignature:  # SignatureExpired is a BadSignature too
        return False
    return True


def set_download_cookie(response):
    """Add a fresh download cookie to ``response``."""
    response.set_cookie(
        settings.DOWNLOAD_COOKIE_NAME,
        value=make_download_cookie_value(),
        max_age=settings.DOWNLOAD_COOKIE_MAX_AGE,
        domain=settings.OSF_COOKIE_DOMAIN,
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=True,
        samesite=settings.DOWNLOAD_COOKIE_SAMESITE,
    )
    return response
