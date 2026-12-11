from io import StringIO
from unittest import mock

import pytest
from django.core.management import call_command

from osf.models import GuidMetadataRecord, Registration
from osf_tests import factories


def stored_resource_type(item):
    return GuidMetadataRecord.objects.get(guid=item.guids.first()).resource_type_general


def store_resource_type(item, resource_type_general):
    # how registrations got their own type: copied from the project, or set by users
    record = GuidMetadataRecord.objects.for_guid(item._id)
    record.resource_type_general = resource_type_general
    record.save()


@pytest.mark.django_db
class TestResetRegistrationResourceTypes:

    @pytest.fixture
    def project(self):
        project = factories.ProjectFactory(is_public=True)
        store_resource_type(project, 'Dataset')
        return project

    @pytest.fixture
    def registrations(self):
        data_archive = factories.RegistrationProviderFactory(_id='dataarchive')
        registrations = {
            'changed': factories.RegistrationFactory(is_public=True, has_doi=True),
            'same': factories.RegistrationFactory(is_public=True),
            'private': factories.RegistrationFactory(is_public=False),
            'archive_same': factories.RegistrationFactory(is_public=True, provider=data_archive),
            'archive_changed': factories.RegistrationFactory(is_public=True, provider=data_archive),
        }
        store_resource_type(registrations['changed'], 'JournalArticle')
        store_resource_type(registrations['same'], 'StudyRegistration')
        store_resource_type(registrations['private'], 'Text')
        store_resource_type(registrations['archive_same'], 'Dataset')
        store_resource_type(registrations['archive_changed'], 'StudyRegistration')
        return registrations

    @pytest.fixture
    def mock_update_search(self):
        with mock.patch.object(Registration, 'update_search', autospec=True) as mock_update_search:
            yield mock_update_search

    @pytest.fixture
    def mock_request_identifier_update(self):
        with mock.patch.object(Registration, 'request_identifier_update', autospec=True) as mock_identifier_update:
            yield mock_identifier_update

    def run_command(self, **options):
        out = StringIO()
        call_command('reset_registration_resource_types', stdout=out, **options)
        return out.getvalue().strip()

    def test_dry_run(self, project, registrations, mock_update_search, mock_request_identifier_update):
        output = self.run_command(dry_run=True)

        assert output == '[DRY RUN] Registrations with a stored resource type: 5, to resend to SHARE and DataCite: 2.'
        assert stored_resource_type(registrations['changed']) == 'JournalArticle'
        assert stored_resource_type(registrations['archive_changed']) == 'StudyRegistration'
        assert not mock_update_search.called
        assert not mock_request_identifier_update.called

    def test_reset(self, project, registrations, mock_update_search, mock_request_identifier_update):
        output = self.run_command()

        assert output == 'Registrations cleared: 5, resent to SHARE and DataCite: 2, failed: 0.'
        for registration in registrations.values():
            assert stored_resource_type(registration) == ''
        assert stored_resource_type(project) == 'Dataset'
        resent = {registrations['changed'].id, registrations['archive_changed'].id}
        assert {call.args[0].id for call in mock_update_search.call_args_list} == resent
        assert {(call.args[0].id, call.args[1]) for call in mock_request_identifier_update.call_args_list} == {
            (registration_id, 'doi') for registration_id in resent
        }
        assert self.run_command() == 'Registrations cleared: 0, resent to SHARE and DataCite: 0, failed: 0.'

    def test_failed_resend_is_retried_on_the_next_run(self, project, registrations, mock_update_search, mock_request_identifier_update):
        changed = registrations['changed']

        def share_down_for_changed(registration):
            if registration.id == changed.id:
                raise ConnectionError('SHARE is down')
        mock_update_search.side_effect = share_down_for_changed

        output = self.run_command()

        assert output == 'Registrations cleared: 4, resent to SHARE and DataCite: 1, failed: 1.'
        assert stored_resource_type(changed) == 'JournalArticle'

        mock_update_search.side_effect = None
        assert self.run_command() == 'Registrations cleared: 1, resent to SHARE and DataCite: 1, failed: 0.'
        assert stored_resource_type(changed) == ''
