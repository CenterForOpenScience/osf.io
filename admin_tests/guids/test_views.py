import contextlib
from unittest import mock

import pytest
from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.test import RequestFactory, override_settings
from django.urls import reverse

from admin.guids.views import (
    GuidDetailView,
    GuidReassignView,
    GuidSearchView,
    GuidListView,
    GuidRedirectUrlView,
)
from osf.migrations import update_admin_permissions
from osf.models import AdminLogEntry, Guid
from osf.models.admin_log_entry import REMOVE_GUID, UPDATE_GUID_REDIRECT_URL
from osf_tests.factories import AuthUserFactory, NodeFactory
from tests.base import AdminTestCase


def patch_messages(request):
    from django.contrib.messages.storage.fallback import FallbackStorage
    setattr(request, 'session', 'session')
    setattr(request, '_messages', FallbackStorage(request))


def user_in_group(name):
    update_admin_permissions()
    user = AuthUserFactory()
    user.groups.add(Group.objects.get(name=name))
    return user


class TestGuidSearchView(AdminTestCase):
    def test_search_redirects_to_detail(self):
        request = RequestFactory().post(reverse('guids:search'), {'guid': 'ABCDE'})
        request.user = user_in_group('remove_guid')
        response = GuidSearchView.as_view()(request)
        assert response.status_code == 302
        assert response.url == reverse('guids:detail', kwargs={'guid': 'abcde'})

    def test_search_rejects_malformed_guid(self):
        request = RequestFactory().post(reverse('guids:search'), {'guid': 'abc-de'})
        request.user = user_in_group('remove_guid')
        response = GuidSearchView.as_view()(request)
        assert response.status_code == 200
        assert 'is not a valid guid' in response.context_data['form'].errors['guid'][0]

    def test_search_requires_view_guid(self):
        request = RequestFactory().get(reverse('guids:search'))
        request.user = user_in_group('osf_admin')
        with pytest.raises(PermissionDenied):
            GuidSearchView.as_view()(request)


@pytest.mark.usefixtures('no_gv_addons')
class TestGuidDetailView(AdminTestCase):
    def test_unknown_guid_is_404(self):
        request = RequestFactory().get('/fake')
        request.user = user_in_group('remove_guid')
        with pytest.raises(Http404):
            GuidDetailView.as_view()(request, guid='zzzzz')

    def test_shows_referent_and_link(self):
        node = NodeFactory()
        request = RequestFactory().get('/fake')
        request.user = user_in_group('remove_guid')
        response = GuidDetailView.as_view()(request, guid=node._id)
        assert response.status_code == 200
        assert response.context_data['referent'] == node
        assert response.context_data['referent_url'] == reverse('nodes:node', kwargs={'guid': node._id})


@pytest.mark.usefixtures('no_gv_addons')
class TestGuidDetailViewReferents(AdminTestCase):
    def _get(self, guid):
        request = RequestFactory().get('/fake')
        request.user = user_in_group('remove_guid')
        return GuidDetailView.as_view()(request, guid=guid)

    def test_preprint_is_found_but_not_reassignable(self):
        from osf_tests.factories import PreprintFactory
        preprint = PreprintFactory()
        response = self._get(preprint.get_guid()._id)
        assert response.context_data['referent_url'] == reverse('preprints:preprint', kwargs={'guid': preprint._id})
        assert response.context_data['can_reassign'] is False
        assert response.context_data['reassign_blocker']

    def test_registration_is_found_but_not_reassignable(self):
        from osf_tests.factories import RegistrationFactory
        registration = RegistrationFactory()
        response = self._get(registration._id)
        assert response.context_data['referent_url'] == reverse('nodes:node', kwargs={'guid': registration._id})
        assert response.context_data['can_reassign'] is False

    def test_file_links_to_target_and_is_reassignable(self):
        node = NodeFactory()
        file = node.get_addon('osfstorage').get_root().append_file('f.txt')
        guid = file.get_guid(create=True)._id
        response = self._get(guid)
        assert response.context_data['referent_url'] == reverse('nodes:node', kwargs={'guid': node._id})
        assert response.context_data['can_reassign'] is True

    def test_node_is_reassignable(self):
        response = self._get(NodeFactory()._id)
        assert response.context_data['can_reassign'] is True


@override_settings(GUID_REASSIGN_ENABLED=True)
@pytest.mark.usefixtures('no_gv_addons')
class TestGuidReassignView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.node = NodeFactory()
        self.url = reverse('guids:reassign', kwargs={'guid': self.node._id})

    def _post(self, user, data):
        request = RequestFactory().post(self.url, data)
        patch_messages(request)
        request.user = user
        return GuidReassignView.as_view()(request, guid=self.node._id)

    def test_requires_remove_guid_permission(self):
        for group in ('osf_admin', 'read_only'):
            with pytest.raises(PermissionDenied):
                self._post(user_in_group(group), {'justification': 'because'})
        assert Guid.objects.filter(_id=self.node._id).exists()

    def test_justification_is_required(self):
        old_id = self.node._id
        response = self._post(user_in_group('remove_guid'), {'justification': '  '})
        assert response.status_code == 302
        assert Guid.objects.filter(_id=old_id).exists()
        assert not AdminLogEntry.objects.filter(action_flag=REMOVE_GUID).exists()

    def test_reassign_writes_admin_log(self):
        old_id = self.node._id
        user = user_in_group('remove_guid')
        response = self._post(user, {'justification': 'Preprint recovery, ticket 1'})

        node = type(self.node).objects.get(pk=self.node.pk)
        assert node._id != old_id
        assert response.url == reverse('guids:detail', kwargs={'guid': node._id})
        assert not Guid.objects.filter(_id=old_id).exists()
        entry = AdminLogEntry.objects.get(action_flag=REMOVE_GUID)
        assert entry.object_id == old_id
        assert entry.user_id == user.id
        assert 'Preprint recovery, ticket 1' in entry.change_message
        assert node._id in entry.change_message

    def test_reassign_logs_warning_with_details(self):
        old_id = self.node._id
        user = user_in_group('remove_guid')
        with self.assertLogs('admin.guids.views', level='WARNING') as logs:
            self._post(user, {'justification': 'Preprint recovery, ticket 1'})

        node = type(self.node).objects.get(pk=self.node.pk)
        message = '\n'.join(logs.output)
        assert f'old_guid={old_id}' in message
        assert f'new_guid={node._id}' in message
        assert f'referent_pk={node.pk}' in message
        assert 'Preprint recovery, ticket 1' in message

    def test_preprint_guid_is_refused(self):
        from osf_tests.factories import PreprintFactory
        preprint = PreprintFactory()
        guid = preprint.get_guid()._id
        request = RequestFactory().post('/fake', {'justification': 'x'})
        patch_messages(request)
        request.user = user_in_group('remove_guid')
        response = GuidReassignView.as_view()(request, guid=guid)
        assert response.status_code == 302
        assert Guid.objects.filter(_id=guid).exists()
        assert not AdminLogEntry.objects.filter(action_flag=REMOVE_GUID).exists()


def _post_reassign(guid):
    request = RequestFactory().post('/fake', {'justification': 'because'})
    patch_messages(request)
    request.user = user_in_group('remove_guid')
    response = GuidReassignView.as_view()(request, guid=guid)
    return response, [(message.level, str(message)) for message in request._messages]


@pytest.mark.usefixtures('no_gv_addons')
@override_settings(GUID_REASSIGN_ENABLED=True)
class TestGuidReassignUnexpectedError(AdminTestCase):
    def test_admin_is_told_that_nothing_changed(self):
        node = NodeFactory()
        guid = node._id
        with mock.patch('osf.utils.guid_reference_rewrite.rewrite_stored_references', side_effect=RuntimeError):
            response, notices = _post_reassign(guid)

        assert response.url == reverse('guids:detail', kwargs={'guid': guid})
        assert len(notices) == 1
        level, text = notices[0]
        assert level == messages.ERROR
        assert 'Nothing was changed' in text
        assert Guid.objects.filter(_id=guid).exists()
        assert not AdminLogEntry.objects.filter(action_flag=REMOVE_GUID).exists()

    def test_admin_is_told_when_a_step_after_commit_fails(self):
        node = NodeFactory()
        old_id = node._id
        real_atomic = transaction.atomic

        @contextlib.contextmanager
        def atomic_with_failing_on_commit():
            with real_atomic():
                yield
            raise RuntimeError('on_commit callback failed')

        with mock.patch('admin.guids.views.transaction', mock.Mock(atomic=atomic_with_failing_on_commit)):
            response, notices = _post_reassign(old_id)

        new_id = type(node).objects.get(pk=node.pk)._id
        assert new_id != old_id
        assert response.url == reverse('guids:detail', kwargs={'guid': new_id})
        assert [level for level, _ in notices] == [messages.WARNING]
        assert 'follow-up step failed' in notices[0][1]
        assert AdminLogEntry.objects.filter(action_flag=REMOVE_GUID).exists()

    def test_view_is_not_wrapped_in_the_request_transaction(self):
        assert 'default' in GuidReassignView.as_view()._non_atomic_requests


@override_settings(GUID_REASSIGN_ENABLED=True)
class TestGuidWithAddons(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.node = NodeFactory()
        patcher = mock.patch(
            'osf.external.gravy_valet.request_helpers.resource_has_configured_addons', return_value=True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_detail_page_shows_blocker(self):
        request = RequestFactory().get('/fake')
        request.user = user_in_group('remove_guid')

        response = GuidDetailView.as_view()(request, guid=self.node._id)

        assert response.context_data['can_reassign'] is False
        assert 'connected addons' in response.context_data['reassign_blocker']

    def test_reassign_is_refused(self):
        request = RequestFactory().post('/fake', {'justification': 'because'})
        patch_messages(request)
        request.user = user_in_group('remove_guid')

        response = GuidReassignView.as_view()(request, guid=self.node._id)

        assert response.status_code == 302
        assert Guid.objects.filter(_id=self.node._id).exists()
        assert not AdminLogEntry.objects.filter(action_flag=REMOVE_GUID).exists()


class TestRemoveGuidGroup(AdminTestCase):
    def test_group_is_separate_from_osf_admin(self):
        update_admin_permissions()
        codenames = set(Group.objects.get(name='remove_guid').permissions.values_list('codename', flat=True))
        assert codenames == {'view_guid', 'remove_guid'}
        admin_codenames = set(Group.objects.get(name='osf_admin').permissions.values_list('codename', flat=True))
        assert 'remove_guid' not in admin_codenames
        assert 'view_guid' not in admin_codenames


@override_settings(GUID_REASSIGN_ENABLED=False)
@pytest.mark.usefixtures('no_gv_addons')
class TestGuidReassignDisabled(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.node = NodeFactory()

    def test_reassign_is_refused_and_nothing_changes(self):
        url = reverse('guids:reassign', kwargs={'guid': self.node._id})
        request = RequestFactory().post(url, {'justification': 'because'})
        patch_messages(request)
        request.user = user_in_group('remove_guid')

        response = GuidReassignView.as_view()(request, guid=self.node._id)

        assert response.status_code == 302
        assert Guid.objects.filter(_id=self.node._id).exists()
        assert not AdminLogEntry.objects.filter(action_flag=REMOVE_GUID).exists()

    def test_detail_page_reports_reassign_as_disabled(self):
        request = RequestFactory().get(reverse('guids:detail', kwargs={'guid': self.node._id}))
        request.user = user_in_group('remove_guid')

        response = GuidDetailView.as_view()(request, guid=self.node._id)

        assert response.context_data['reassign_enabled'] is False


class TestGuidRedirectUrlView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.node = NodeFactory()
        self.guid = Guid.objects.get(_id=self.node._id)
        self.url = reverse('guids:redirect_url', kwargs={'guid': self.node._id})

    def _post(self, user, data):
        request = RequestFactory().post(self.url, data)
        patch_messages(request)
        request.user = user
        return GuidRedirectUrlView.as_view()(request, guid=self.node._id)

    def test_requires_permission(self):
        with pytest.raises(PermissionDenied):
            self._post(user_in_group('osf_admin'), {'redirect_url': 'https://example.com/', 'justification': 'x'})

    def test_justification_required_when_changing(self):
        self._post(user_in_group('change_guid_redirect'), {'redirect_url': 'https://example.com/', 'justification': '  '})
        self.guid.refresh_from_db()
        assert self.guid.redirect_url is None
        assert not AdminLogEntry.objects.filter(action_flag=UPDATE_GUID_REDIRECT_URL).exists()

    def test_update_with_justification_is_logged(self):
        self._post(user_in_group('change_guid_redirect'), {'redirect_url': 'https://example.com/', 'justification': 'moved'})
        self.guid.refresh_from_db()
        assert self.guid.redirect_url == 'https://example.com/'
        entry = AdminLogEntry.objects.get(action_flag=UPDATE_GUID_REDIRECT_URL)
        assert 'moved' in entry.change_message

    def test_clear_redirect_url(self):
        Guid.objects.filter(pk=self.guid.pk).update(redirect_url='https://example.com/')
        self._post(user_in_group('change_guid_redirect'), {'redirect_url': '', 'justification': 'cleanup'})
        self.guid.refresh_from_db()
        assert self.guid.redirect_url is None

    def test_not_available_for_users(self):
        user = AuthUserFactory()
        guid = Guid.objects.get(_id=user._id)
        request = RequestFactory().post('/fake', {'redirect_url': 'https://example.com/', 'justification': 'x'})
        patch_messages(request)
        request.user = user_in_group('change_guid_redirect')
        GuidRedirectUrlView.as_view()(request, guid=user._id)
        guid.refresh_from_db()
        assert guid.redirect_url is None
        assert not AdminLogEntry.objects.filter(action_flag=UPDATE_GUID_REDIRECT_URL).exists()

    def test_invalid_url_rejected(self):
        self._post(user_in_group('change_guid_redirect'), {'redirect_url': 'not a url', 'justification': 'x'})
        self.guid.refresh_from_db()
        assert self.guid.redirect_url is None


class TestGuidListView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('guids:guids_list')
        self.with_redirect = self._make_guid('https://example.com/moved', automatic=True)
        # a guid with a null redirect url, which the list must leave out
        self.no_redirect = Guid.objects.get(_id=NodeFactory()._id)

    def _make_guid(self, redirect_url, automatic=False):
        guid = Guid.objects.get(_id=NodeFactory()._id)
        guid.redirect_url = redirect_url
        guid.redirect_automatically = automatic
        guid.save()
        return guid

    def _get(self, user, query=None):
        request = RequestFactory().get(self.url, query or {})
        request.user = user
        return GuidListView.as_view()(request)

    def _listed_ids(self, response):
        return [guid._id for guid in response.context_data['guids']]

    def test_requires_view_guid(self):
        request = RequestFactory().get(self.url)
        request.user = user_in_group('osf_admin')
        with pytest.raises(PermissionDenied):
            GuidListView.as_view()(request)

    def test_lists_only_guids_with_redirect_url(self):
        self._make_guid('')
        response = self._get(user_in_group('remove_guid'))
        assert self._listed_ids(response) == [self.with_redirect._id]

    def test_permitted_user_gets_200(self):
        response = self._get(user_in_group('remove_guid'))
        assert response.status_code == 200

    def test_lists_guids_with_automatic_redirect_off(self):
        manual = self._make_guid('https://example.com/manual')
        response = self._get(user_in_group('remove_guid'))
        guids = {guid._id: guid for guid in response.context_data['guids']}
        assert set(guids) == {self.with_redirect._id, manual._id}
        assert guids[self.with_redirect._id].redirect_automatically is True
        assert guids[manual._id].redirect_automatically is False

    def test_search_matches_redirect_url_and_guid(self):
        user = user_in_group('remove_guid')
        assert self._listed_ids(self._get(user, {'q': 'example.com/moved'})) == [self.with_redirect._id]
        assert self._listed_ids(self._get(user, {'q': self.with_redirect._id.upper()})) == [self.with_redirect._id]
        assert self._listed_ids(self._get(user, {'q': 'no-such-thing'})) == []
