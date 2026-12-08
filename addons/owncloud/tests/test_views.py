import pytest

from addons.base.tests.views import OAuthAddonAuthViewsTestCaseMixin
from addons.owncloud.tests.utils import OwnCloudBasicAuthAddonTestCase
from tests.base import OsfTestCase

pytestmark = pytest.mark.django_db


class TestAuthViews(OwnCloudBasicAuthAddonTestCase, OAuthAddonAuthViewsTestCaseMixin, OsfTestCase):

    def test_oauth_start(self):
        """Not applicable for non-oauth addons"""
        pass

    def test_oauth_finish(self):
        """Not applicable for non-oauth addons"""
        pass

    def test_oauth_finish_enable_gv(self):
        """Not applicable for non-oauth addons"""
        pass
