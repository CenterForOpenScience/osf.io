import pytest

from api.base.settings.defaults import API_BASE
from api_tests.providers.mixins import ProviderSubmissionListViewTestBaseMixin

from osf_tests.factories import (
    AuthUserFactory,
    ProjectFactory,
    CollectionProviderFactory,
)

class TestSubmissionList(ProviderSubmissionListViewTestBaseMixin):
    provider_class = CollectionProviderFactory
    submission_class = ProjectFactory

    @pytest.fixture()
    def url(self, submission_provider):
        return f'/{API_BASE}providers/collections/{submission_provider._id}/submissions/'

    def test_private_collection_submissions_are_not_listed_to_outsiders(self, app, primary_collection, user_one, url):
        primary_collection.is_public = False
        primary_collection.save()

        assert app.get(url, expect_errors=True).status_code == 401
        assert app.get(url, auth=AuthUserFactory().auth, expect_errors=True).status_code == 403
        assert app.get(url, auth=user_one.auth).status_code == 200
