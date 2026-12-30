from unittest import mock

import pytest
from django.core.management import call_command

from osf.models import Registration
from osf_tests import factories
from osf_tests.utils import mock_archive


@pytest.mark.django_db
class TestSyncDataciteDoiMetadata:

    @pytest.fixture
    def registration(self):
        project = factories.ProjectFactory()
        for _ in range(3):
            factories.NodeFactory(parent=project, creator=project.creator)
        with mock_archive(project) as registration:
            Registration.objects.filter(root=registration).update(is_public=True, moderation_state='accepted')
            registration.set_identifier_value('doi', '10.1234/root')
            return registration

    @pytest.fixture
    def components(self, registration):
        components = list(registration._nodes.all())
        # a placeholder left by an embargo, and a state that never reached the component
        components[0].set_identifier_value('doi')
        Registration.objects.filter(pk=components[1].pk).update(moderation_state='initial')
        return components

    @pytest.fixture(autouse=True)
    def mock_update_search(self):
        with mock.patch.object(Registration, 'update_search', autospec=True) as mock_update_search:
            yield mock_update_search

    @pytest.fixture(autouse=True)
    def mock_request_identifier(self):
        with mock.patch.object(Registration, 'request_identifier', autospec=True) as mock_request_identifier:
            mock_request_identifier.side_effect = lambda registration, category: {'doi': f'10.1234/{registration._id}'}
            yield mock_request_identifier

    def test_creates_missing_dois(self, registration, components, mock_request_identifier, mock_update_search):
        call_command('sync_datacite_doi_metadata')

        assert mock_request_identifier.call_count == mock_update_search.call_count == 3
        for component in components:
            assert component.identifiers.get().value == f'10.1234/{component._id}'
        assert registration.get_identifier_value('doi') == '10.1234/root'
        assert not Registration.find_doi_backlog().exists()

    @pytest.mark.parametrize('failure', [ConnectionError('DataCite unavailable'), None])
    def test_continues_after_a_failure(self, components, mock_request_identifier, failure):
        create_doi = mock_request_identifier.side_effect

        def fail_for_last(registration, category):
            if registration.pk != components[2].pk:
                return create_doi(registration, category)
            if failure:
                raise failure

        mock_request_identifier.side_effect = fail_for_last
        call_command('sync_datacite_doi_metadata')

        assert components[0].get_identifier_value('doi')
        assert components[1].get_identifier_value('doi')
        assert list(Registration.find_doi_backlog()) == [components[2]]

    def test_dry_run(self, components, mock_request_identifier):
        call_command('sync_datacite_doi_metadata', '--dry')

        mock_request_identifier.assert_not_called()
        assert Registration.find_doi_backlog().count() == 3

    def test_batch_size(self, components):
        call_command('sync_datacite_doi_metadata', '--batch_size=2')

        assert Registration.find_doi_backlog().count() == 1
