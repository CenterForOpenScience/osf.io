from django.utils.cache import add_never_cache_headers
from rest_framework import permissions as drf_permissions
from rest_framework.response import Response

from api.base import permissions as base_permissions
from api.base.versioning import PrivateVersioning
from api.base.views import JSONAPIBaseView
from framework.auth.oauth_scopes import CoreScopes
from osf.utils.download_cookie import set_download_cookie
from website import settings


class DownloadCookie(JSONAPIBaseView):
    """Sets a fresh short-lived download cookie.

    The front end calls this when it loads and again once the cookie runs out; the browser then
    sends the cookie with every download. ``meta.expires_in`` is how many seconds it lasts.
    Logged-in visitors get the same response without the cookie.
    """
    permission_classes = (
        base_permissions.TokenHasScope,
        drf_permissions.IsAuthenticatedOrReadOnly,
    )

    required_read_scopes = [CoreScopes.ALWAYS_PUBLIC]
    required_write_scopes = [CoreScopes.NULL]

    # This view goes under the _/ namespace
    versioning_class = PrivateVersioning
    view_category = 'download_cookie'
    view_name = 'download_cookie'

    def get(self, request, *args, **kwargs):
        response = Response({'meta': {'expires_in': settings.DOWNLOAD_COOKIE_MAX_AGE}})
        # Only downloads without auth get checked for the cookie
        if not request.user.is_authenticated:
            set_download_cookie(response)
        # A response that sets a cookie must never come out of a cache
        add_never_cache_headers(response)
        return response
