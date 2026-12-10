import pytest
from django.contrib.auth.models import Permission

from osf.models import AdminLogEntry, Guid
from osf.models.admin_log_entry import UPDATE_GUID_REDIRECT_URL
from osf.utils.guid_redirect import (
    MAX_GUID_REDIRECT_BATCH_SIZE,
    GuidRedirectRow,
    update_guid_redirects,
)
from osf_tests.factories import AuthUserFactory, PreprintFactory, ProjectFactory

pytestmark = pytest.mark.django_db

GOOD_URL = 'https://example.com/new-home'
OLD_URL = 'https://example.com/old-home'


@pytest.fixture
def admin_user():
    user = AuthUserFactory()
    user.user_permissions.add(Permission.objects.get(codename='change_guid_redirect'))
    return user


@pytest.fixture
def project():
    return ProjectFactory()


def _guid(guid_str):
    return Guid.objects.get(_id=guid_str)


def _log_entries(user):
    return AdminLogEntry.objects.filter(user=user, action_flag=UPDATE_GUID_REDIRECT_URL)


class TestUpdateGuidRedirects:

    def test_success_updates_guid_and_writes_one_log_entry_per_guid(self, admin_user, project):
        row = GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='Moved to new site')

        report = update_guid_redirects([row], admin_user)
        assert report.batch_error == ''
        assert len(report.succeeded) == 1
        guid = _guid(project._id)

        assert guid.redirect_url == GOOD_URL
        assert guid.redirect_automatically is False

        entries = _log_entries(admin_user)
        assert entries.count() == 1
        entry = entries.get()
        assert entry.object_id == project._id
        assert 'Moved to new site' in entry.change_message
        assert f'new redirect_url={GOOD_URL}' in entry.change_message
        assert 'old redirect_url=None' in entry.change_message

    def test_log_entry_records_previous_and_new_url(self, admin_user, project):
        guid = _guid(project._id)
        guid.redirect_url = OLD_URL
        guid.save()

        update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='Correcting link')],
            admin_user,
        )

        message = _log_entries(admin_user).get().change_message
        assert f'old redirect_url={OLD_URL}' in message
        assert f'new redirect_url={GOOD_URL}' in message
        assert 'Correcting link' in message

    def test_missing_justification_fails_and_writes_nothing(self, admin_user, project):
        report = update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='   ')],
            admin_user,
        )

        assert [result.reason for result in report.failed] == ['justification required']
        assert _guid(project._id).redirect_url is None
        assert not _log_entries(admin_user).exists()

    def test_no_url_without_justification_fails(self, admin_user, project):
        guid = _guid(project._id)
        guid.redirect_url = OLD_URL
        guid.save()

        report = update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=None, justification='')],
            admin_user,
        )

        assert [result.reason for result in report.failed] == ['justification required']
        assert _guid(project._id).redirect_url == OLD_URL

    def test_invalid_url_fails_and_writes_nothing(self, admin_user, project):
        report = update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url='not a url', justification='Fix')],
            admin_user,
        )

        assert len(report.failed) == 1
        assert report.failed[0].reason.startswith('invalid redirect URL')
        assert _guid(project._id).redirect_url is None
        assert not _log_entries(admin_user).exists()

    def test_unknown_guid_fails(self, admin_user):
        report = update_guid_redirects(
            [GuidRedirectRow(guid='rand1', redirect_url=GOOD_URL, justification='Fix')],
            admin_user,
        )

        assert [result.reason for result in report.failed] == ['guid does not exist']
        assert not _log_entries(admin_user).exists()

    def test_blank_guid_fails(self, admin_user):
        report = update_guid_redirects(
            [GuidRedirectRow(guid='  ', redirect_url=GOOD_URL, justification='Fix')],
            admin_user,
        )

        assert [result.reason for result in report.failed] == ['guid is required']

    def test_duplicate_guid_in_batch_last_row_wins(self, admin_user, project):
        rows = [
            GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='First'),
            GuidRedirectRow(guid=project._id, redirect_url='https://example.com/other', justification='Second'),
        ]

        report = update_guid_redirects(rows, admin_user)

        assert [result.succeeded for result in report.results] == [True, True]
        assert _guid(project._id).redirect_url == 'https://example.com/other'
        assert _log_entries(admin_user).count() == 2

    def test_duplicate_guid_in_batch_last_row_wins_when_clearing_url(self, admin_user, project):
        rows = [
            GuidRedirectRow(guid=project._id.upper(), redirect_url=GOOD_URL, justification='First'),
            GuidRedirectRow(guid=f'  {project._id}  ', redirect_url=None, justification='Second'),
        ]

        report = update_guid_redirects(rows, admin_user)

        assert [result.succeeded for result in report.results] == [True, True]
        assert _guid(project._id).redirect_url is None

    def test_blank_guids_are_not_treated_as_duplicates(self, admin_user):
        rows = [
            GuidRedirectRow(guid='', redirect_url=GOOD_URL, justification='Fix'),
            GuidRedirectRow(guid='  ', redirect_url=GOOD_URL, justification='Fix'),
        ]

        report = update_guid_redirects(rows, admin_user)

        assert [result.reason for result in report.failed] == ['guid is required', 'guid is required']

    def test_clearing_url_clears_redirect_automatically(self, admin_user, project):
        guid = _guid(project._id)
        guid.redirect_url = OLD_URL
        guid.redirect_automatically = True
        guid.save()

        report = update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=None, redirect_automatically=True, justification='Remove')],
            admin_user,
        )

        assert report.succeeded
        guid = _guid(project._id)
        assert guid.redirect_url is None
        assert guid.redirect_automatically is False
        assert 'new redirect_url=None' in _log_entries(admin_user).get().change_message

    def test_non_preprint_keeps_flag_passed_in(self, admin_user, project):
        update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, redirect_automatically=False, justification='x')],
            admin_user,
        )
        assert _guid(project._id).redirect_automatically is False

        update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, redirect_automatically=True, justification='y')],
            admin_user,
        )
        assert _guid(project._id).redirect_automatically is True

    def test_preprint_guid_with_url_redirects_automatically(self, admin_user):
        preprint = PreprintFactory()

        report = update_guid_redirects(
            [GuidRedirectRow(guid=preprint.guids.first()._id, redirect_url=GOOD_URL, redirect_automatically=False, justification='Moved')],
            admin_user,
        )
        assert report.succeeded[0].redirect_automatically is True
        guid = _guid(preprint.guids.first()._id)
        assert guid.redirect_url == GOOD_URL
        assert guid.redirect_automatically is True

    def test_one_bad_row_does_not_block_good_rows(self, admin_user, project):
        rows = [
            GuidRedirectRow(guid='rand2', redirect_url=GOOD_URL, justification='Bad'),
            GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='Good'),
        ]

        report = update_guid_redirects(rows, admin_user)

        assert [result.succeeded for result in report.results] == [False, True]
        assert _guid(project._id).redirect_url == GOOD_URL
        assert _log_entries(admin_user).count() == 1

    def test_results_keep_input_order_and_report_previous_url(self, admin_user, project):
        guid = _guid(project._id)
        guid.redirect_url = OLD_URL
        guid.save()

        report = update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='Move')],
            admin_user,
        )

        result = report.results[0]
        assert result.guid == project._id
        assert result.previous_redirect_url == OLD_URL
        assert result.new_redirect_url == GOOD_URL

    def test_user_without_permission_changes_nothing(self, project):
        user = AuthUserFactory()

        report = update_guid_redirects(
            [GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='Fix')],
            user,
        )

        assert report.results == []
        assert 'permission' in report.batch_error
        assert _guid(project._id).redirect_url is None
        assert not _log_entries(user).exists()

    def test_batch_over_cap_is_rejected_before_any_row_is_processed(self, admin_user, project):
        rows = [GuidRedirectRow(guid=project._id, redirect_url=GOOD_URL, justification='Fix')] * (
            MAX_GUID_REDIRECT_BATCH_SIZE + 1
        )

        report = update_guid_redirects(rows, admin_user)

        assert report.results == []
        assert str(MAX_GUID_REDIRECT_BATCH_SIZE) in report.batch_error
        assert _guid(project._id).redirect_url is None
