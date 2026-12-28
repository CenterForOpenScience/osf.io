from unittest import mock
from furl import furl
import pytz
import pytest
import requests
from datetime import datetime, timedelta

from django.test import RequestFactory
from django.urls import reverse
from django.core.exceptions import PermissionDenied
from django.contrib.auth.models import Permission
from django.contrib.messages.storage.fallback import FallbackStorage
from django.utils import timezone

from tests.base import AdminTestCase
from website import settings
from framework.auth import Auth
from osf.models.user import OSFUser
from osf.models import NotableDomain
from osf.models.spam import SpamStatus
from osf_tests.factories import (
    UserFactory,
    AuthUserFactory,
    DraftRegistrationFactory,
    ProjectFactory,
    PreprintFactory,
    RegistrationFactory,
    UnconfirmedUserFactory
)
from admin_tests.utilities import setup_view, setup_log_view, setup_form_view

from admin.users import views
from admin.users.forms import UserSearchForm, MergeUserForm
from api_tests.share._utils import mock_update_share
from osf.models.admin_log_entry import AdminLogEntry, USER_EMAIL_ADDED
from tests.utils import assert_notification, capture_notifications
from osf.models.notification_type import NotificationTypeEnum

pytestmark = pytest.mark.django_db


def patch_messages(request):
    # django.contrib.messages has a bug which effects unittests
    # more info here -> https://code.djangoproject.com/ticket/17971
    setattr(request, 'session', 'session')
    messages = FallbackStorage(request)
    setattr(request, '_messages', messages)


class TestUserView(AdminTestCase):

    def test_no_user_permissions_raises_error(self):
        user = UserFactory()
        guid = user._id
        request = RequestFactory().get(reverse('users:user', kwargs={'guid': guid}))
        request.user = user

        with self.assertRaises(PermissionDenied):
            views.UserView.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = UserFactory()
        guid = user._id

        view_permission = Permission.objects.get(codename='view_osfuser')
        user.user_permissions.add(view_permission)
        user.save()

        request = RequestFactory().get(reverse('users:user', kwargs={'guid': guid}))
        request.user = user

        response = views.UserView.as_view()(request, guid=guid)
        self.assertEqual(response.status_code, 200)


class TestResetPasswordView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserFactory()
        self.request = RequestFactory().get('/fake_path')
        self.request.POST = {'emails': self.user.emails.all()}
        self.request.user = self.user

        self.plain_view = views.ResetPasswordView
        self.view = setup_view(self.plain_view(), self.request, guid=self.user._id)

    def test_no_user_permissions_raises_error(self):
        user = UserFactory()

        guid = user._id
        request = RequestFactory().post(reverse('users:reset-password', kwargs={'guid': guid}))
        request.POST = {'emails': user.emails.all()}

        request.user = user

        with self.assertRaises(PermissionDenied):
            views.ResetPasswordView.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = UserFactory()
        guid = user._id

        change_permission = Permission.objects.get(codename='change_osfuser')
        user.user_permissions.add(change_permission)
        user.save()

        request = RequestFactory().post(reverse('users:reset-password', kwargs={'guid': guid}))
        request.POST = {'emails': ', '.join(user.emails.all().values_list('address', flat=True))}
        request.user = user

        with capture_notifications() as notifications:
            response = views.ResetPasswordView.as_view()(request, guid=guid)

        assert len(notifications['emits']) == 1
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_FORGOT_PASSWORD
        self.assertEqual(response.status_code, 302)


class TestGDPRDeleteUser(AdminTestCase):
    def setUp(self):
        self.user = UserFactory()
        self.user.external_identity = {'ORCID': {'fake-orcid-id': 'VERIFIED'}}
        self.user.external_identity_tokens = {
            'ORCID': {'fake-orcid-id': {'access_token': 'fake-orcid-token'}},
        }
        self.user.save()
        post_patcher = mock.patch('osf.models.user.requests.post', return_value=mock.Mock(status_code=200))
        self.mock_post = post_patcher.start()
        self.addCleanup(post_patcher.stop)
        self.request = RequestFactory().post('/fake_path')
        self.view = views.UserGDPRDeleteView
        self.view = setup_log_view(self.view, self.request, guid=self.user._id)

    def test_gdpr_delete_user(self):
        patch_messages(self.request)

        count = AdminLogEntry.objects.count()
        self.view().post(self.request)
        self.user.reload()
        assert self.user.deleted
        assert AdminLogEntry.objects.count() == count + 1

    def test_no_user_permissions_raises_error(self):
        user = UserFactory()
        guid = user._id
        request = RequestFactory().get(reverse('users:GDPR-delete', kwargs={'guid': guid}))
        request.user = user

        with self.assertRaises(PermissionDenied):
            self.view.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = UserFactory()
        change_permission = Permission.objects.get(codename='change_osfuser')
        user.user_permissions.add(change_permission)
        user.save()

        request = RequestFactory().post(reverse('users:GDPR-delete', kwargs={'guid': user._id}))
        patch_messages(request)
        request.user = user

        response = self.view.as_view()(request, guid=user._id)
        self.assertEqual(response.status_code, 302)

    def test_user_with_deleted_node_is_deleted(self):
        patch_messages(self.request)

        project = ProjectFactory(creator=self.user, is_deleted=True)
        assert self.user.nodes.filter(id=project.id, is_deleted=True).count()

        self.view().post(self.request)
        self.user.reload()
        assert self.user.deleted

    def test_gdpr_delete_blocked_by_resource_without_alternate_admin_does_not_report_success(self):
        patch_messages(self.request)

        preprint = PreprintFactory(creator=self.user)
        other_contrib = UserFactory()
        preprint.add_contributor(other_contrib, auth=Auth(self.user), save=True)

        count = AdminLogEntry.objects.count()
        self.view().post(self.request)

        self.user.reload()
        assert not self.user.deleted
        assert AdminLogEntry.objects.count() == count


class TestUserExternalIdentitiesPanel(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserFactory()
        self.user.external_identity = {'ORCID': {'0000-0000-0000-0001': 'VERIFIED'}}
        self.user.external_identity_tokens = {
            'ORCID': {'0000-0000-0000-0001': {'access_token': 'fake-token'}},
        }
        self.user.save()

        view_permission = Permission.objects.get(codename='view_osfuser')
        self.user.user_permissions.add(view_permission)
        self.user.save()

    def test_panel_lists_connected_identity(self):
        request = RequestFactory().get(reverse('users:user', kwargs={'guid': self.user._id}))
        request.user = self.user

        response = views.UserView.as_view()(request, guid=self.user._id)

        identities = response.context_data['external_identities']
        assert len(identities) == 1
        assert identities[0]['provider'] == 'ORCID'
        assert identities[0]['external_id'] == '0000-0000-0000-0001'
        assert identities[0]['profile_url'] == 'https://orcid.org/0000-0000-0000-0001'
        assert identities[0]['has_access_token'] is True
        assert identities[0]['has_refresh_token'] is False

    def test_panel_shows_unknown_for_legacy_identity_with_no_recorded_date(self):
        # Identities linked before this feature shipped have no `connected_at` recorded.
        request = RequestFactory().get(reverse('users:user', kwargs={'guid': self.user._id}))
        request.user = self.user

        response = views.UserView.as_view()(request, guid=self.user._id)

        identities = response.context_data['external_identities']
        assert identities[0]['connected_at'] is None

    def test_panel_flags_only_login_method(self):
        self.user.set_unusable_password()
        self.user.save()

        request = RequestFactory().get(reverse('users:user', kwargs={'guid': self.user._id}))
        request.user = self.user

        response = views.UserView.as_view()(request, guid=self.user._id)

        identities = response.context_data['external_identities']
        assert identities[0]['only_login_method'] is True

    def test_panel_shows_pending_status_for_unverified_identity(self):
        self.user.external_identity['ORCID']['0000-0000-0000-0002'] = 'CREATE'
        self.user.save()

        request = RequestFactory().get(reverse('users:user', kwargs={'guid': self.user._id}))
        request.user = self.user

        response = views.UserView.as_view()(request, guid=self.user._id)

        identities = {identity['external_id']: identity for identity in response.context_data['external_identities']}
        assert identities['0000-0000-0000-0002']['status'] == 'CREATE'


class TestRemoveExternalIdentity(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserFactory()
        self.user.external_identity = {'ORCID': {'0000-0000-0000-0001': 'VERIFIED'}}
        self.user.external_identity_tokens = {
            'ORCID': {'0000-0000-0000-0001': {'access_token': 'fake-token'}},
        }
        self.user.save()
        session_patcher = mock.patch('osf.models.user.requests_retry_session')
        self.mock_post = session_patcher.start().return_value.post
        self.mock_post.return_value = mock.Mock(status_code=200)
        self.addCleanup(session_patcher.stop)

        self.request = RequestFactory().post('/fake_path')
        self.view = views.UserRemoveExternalIdentityView
        self.setup_view = setup_log_view(
            self.view(), self.request, guid=self.user._id, provider='ORCID', external_id='0000-0000-0000-0001'
        )

        self.url = reverse(
            'users:remove-external-identity',
            kwargs={'guid': self.user._id, 'provider': 'ORCID', 'external_id': '0000-0000-0000-0001'},
        )

    def test_removes_identity_and_revokes_token(self):
        patch_messages(self.request)
        count = AdminLogEntry.objects.count()

        self.setup_view.post(self.request)

        self.user.reload()
        assert self.user.external_identity == {}
        assert self.user.external_identity_tokens == {}
        self.mock_post.assert_called_once()
        assert AdminLogEntry.objects.count() == count + 1

    def test_revoke_failure_aborts_removal(self):
        patch_messages(self.request)
        self.mock_post.side_effect = requests.exceptions.ConnectionError('boom')
        count = AdminLogEntry.objects.count()

        self.setup_view.post(self.request)

        self.user.reload()
        assert self.user.external_identity == {'ORCID': {'0000-0000-0000-0001': 'VERIFIED'}}
        assert self.user.external_identity_tokens == {
            'ORCID': {'0000-0000-0000-0001': {'access_token': 'fake-token'}},
        }
        assert AdminLogEntry.objects.count() == count

    def test_missing_token_aborts_removal(self):
        patch_messages(self.request)
        self.user.external_identity_tokens = {}
        self.user.save()
        count = AdminLogEntry.objects.count()

        self.setup_view.post(self.request)

        self.user.reload()
        assert self.user.external_identity == {'ORCID': {'0000-0000-0000-0001': 'VERIFIED'}}
        self.mock_post.assert_not_called()
        assert AdminLogEntry.objects.count() == count

    def test_unknown_identity_is_a_no_op(self):
        patch_messages(self.request)
        setup_view = setup_log_view(
            self.view(), self.request, guid=self.user._id, provider='ORCID', external_id='not-a-real-id'
        )
        count = AdminLogEntry.objects.count()

        setup_view.post(self.request)

        self.user.reload()
        assert self.user.external_identity == {'ORCID': {'0000-0000-0000-0001': 'VERIFIED'}}
        assert AdminLogEntry.objects.count() == count

    def test_no_user_permissions_raises_error(self):
        request = RequestFactory().post(self.url)
        request.user = self.user

        with self.assertRaises(PermissionDenied):
            self.view.as_view()(request, guid=self.user._id, provider='ORCID', external_id='0000-0000-0000-0001')

    def test_correct_view_permissions(self):
        change_permission = Permission.objects.get(codename='change_osfuser')
        self.user.user_permissions.add(change_permission)
        self.user.save()

        request = RequestFactory().post(self.url)
        patch_messages(request)
        request.user = self.user

        response = self.view.as_view()(request, guid=self.user._id, provider='ORCID', external_id='0000-0000-0000-0001')
        self.assertEqual(response.status_code, 302)


class TestDisableUser(AdminTestCase):
    def setUp(self):
        self.user = UserFactory()
        self.request = RequestFactory().post('/fake_path')
        self.view = views.UserDisableView
        self.view = setup_log_view(self.view, self.request, guid=self.user._id)

    def test_disable_user(self):
        settings.ENABLE_EMAIL_SUBSCRIPTIONS = False
        count = AdminLogEntry.objects.count()
        with assert_notification(type=NotificationTypeEnum.USER_REQUEST_DEACTIVATION_COMPLETE, user=self.user):
            self.view().post(self.request)
        self.user.reload()
        assert self.user.is_disabled
        assert AdminLogEntry.objects.count() == count + 1

    def test_reactivate_user(self):
        settings.ENABLE_EMAIL_SUBSCRIPTIONS = False
        with assert_notification(type=NotificationTypeEnum.USER_REQUEST_DEACTIVATION_COMPLETE, user=self.user):
            self.view().post(self.request)
        count = AdminLogEntry.objects.count()
        self.view().post(self.request)
        self.user.reload()
        assert not self.user.is_disabled
        assert not self.user.requested_deactivation
        assert AdminLogEntry.objects.count() == count + 1

    def test_no_user(self):
        view = setup_view(views.UserDisableView(), self.request, guid='meh')
        with pytest.raises(OSFUser.DoesNotExist):
            view.post(self.request)

    def test_no_user_permissions_raises_error(self):
        user = UserFactory()
        guid = user._id
        request = RequestFactory().get(reverse('users:disable', kwargs={'guid': guid}))
        request.user = user

        with self.assertRaises(PermissionDenied):
            self.view.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = UserFactory()
        guid = user._id

        change_permission = Permission.objects.get(codename='change_osfuser')
        user.user_permissions.add(change_permission)
        user.save()
        with assert_notification(type=NotificationTypeEnum.USER_REQUEST_DEACTIVATION_COMPLETE, user=user):
            request = RequestFactory().post(reverse('users:disable', kwargs={'guid': guid}))
            request.user = user

            response = self.view.as_view()(request, guid=guid)
        self.assertEqual(response.status_code, 302)


class TestHamUserRestore(AdminTestCase):
    def setUp(self):
        self.user = UserFactory()
        self.request = RequestFactory().post('/fake_path')
        patch_messages(self.request)
        self.view = views.UserConfirmHamView
        self.view = setup_log_view(self.view, self.request, guid=self.user._id)

    @mock.patch('api.users.tasks.confirm_user_ham.delay')
    def test_enable_user(self, mock_confirm_user_ham_delay):
        self.user.is_disabled = True
        self.user.save()
        assert self.user.is_disabled
        self.view().post(self.request)
        self.user.reload()

        mock_confirm_user_ham_delay.assert_called_with(
            self.user._id,
            initiator_guid=mock.ANY,
        )


class TestDisableSpamUser(AdminTestCase):
    def setUp(self):
        self.user = UserFactory()
        self.public_node = ProjectFactory(creator=self.user, is_public=True)
        self.private_node = ProjectFactory(creator=self.user, is_public=False)
        self.request = RequestFactory().post('/fake_path')
        self.view = views.UserConfirmSpamView
        self.view = setup_log_view(self.view, self.request, guid=self.user._id)

    def test_disable_spam_user(self):
        settings.ENABLE_EMAIL_SUBSCRIPTIONS = False
        with assert_notification(type=NotificationTypeEnum.USER_SPAM_BANNED, user=self.user):
            self.view().post(self.request)
        self.user.reload()
        self.public_node.reload()
        assert self.user.is_disabled
        assert self.user.spam_status == SpamStatus.SPAM
        assert not self.public_node.is_public
        assert AdminLogEntry.objects.exists()

    def test_no_user(self):
        view = setup_view(self.view(), self.request, guid='meh')
        with pytest.raises(OSFUser.DoesNotExist):
            view.post(self.request)

    def test_no_user_permissions_raises_error(self):
        user = UserFactory()
        guid = user._id
        request = RequestFactory().post(reverse('users:confirm-spam', kwargs={'guid': guid}))
        request.user = user

        with self.assertRaises(PermissionDenied):
            self.view.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = UserFactory()
        guid = user._id

        change_permission = Permission.objects.get(codename='change_osfuser')
        user.user_permissions.add(change_permission)
        user.save()

        request = RequestFactory().post(reverse('users:confirm-spam', kwargs={'guid': guid}))
        request.user = user

        response = self.view.as_view()(request, guid=guid)
        self.assertEqual(response.status_code, 302)


class SpamUserListMixin:
    def setUp(self):

        self.flagged_user = UserFactory()
        self.flagged_user.spam_status = SpamStatus.FLAGGED
        self.flagged_user.save()

        self.spam_user = UserFactory()
        self.spam_user.spam_status = SpamStatus.SPAM
        self.spam_user.save()

        self.ham_user = UserFactory()
        self.ham_user.spam_status = SpamStatus.HAM
        self.ham_user.save()

        self.request = RequestFactory().post('/fake_path')

    def test_no_user_permissions_raises_error(self):
        user = UserFactory()
        guid = user._id
        request = RequestFactory().get(self.url)
        request.user = user

        with self.assertRaises(PermissionDenied):
            self.plain_view.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = UserFactory()
        guid = user._id

        view_permission = Permission.objects.get(codename='view_osfuser')
        spam_permission = Permission.objects.get(codename='view_spam')
        user.user_permissions.add(view_permission)
        user.user_permissions.add(spam_permission)
        user.save()

        request = RequestFactory().get(self.url)
        request.user = user

        response = self.plain_view.as_view()(request, guid=guid)
        self.assertEqual(response.status_code, 200)


class TestFlaggedSpamUserList(SpamUserListMixin, AdminTestCase):
    def setUp(self):
        super().setUp()
        self.plain_view = views.UserFlaggedSpamList
        self.view = setup_log_view(self.plain_view(), self.request)
        self.url = reverse('users:flagged-spam')

    def test_get_queryset(self):
        qs = self.view.get_queryset()
        assert qs.count() == 1
        assert qs[0]._id == self.flagged_user._id


class TestConfirmedSpamUserList(SpamUserListMixin, AdminTestCase):
    def setUp(self):
        super().setUp()
        self.plain_view = views.UserKnownSpamList
        self.view = setup_log_view(self.plain_view(), self.request)

        self.url = reverse('users:known-spam')

    def test_get_queryset(self):
        qs = self.view.get_queryset()
        assert qs.count() == 1
        assert qs[0]._id == self.spam_user._id


class TestConfirmedHamUserList(SpamUserListMixin, AdminTestCase):
    def setUp(self):
        super().setUp()
        self.plain_view = views.UserKnownHamList
        self.view = setup_log_view(self.plain_view(), self.request)

        self.url = reverse('users:known-ham')

    def test_get_queryset(self):
        qs = self.view.get_queryset()
        assert qs.count() == 1
        assert qs[0]._id == self.ham_user._id


class TestRemove2Factor(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.request = RequestFactory().post('/fake_path')
        self.view = views.User2FactorDeleteView
        self.setup_view = setup_log_view(self.view(), self.request, guid=self.user._id)

        self.url = reverse('users:remove2factor', kwargs={'guid': self.user._id})

    def test_integration_delete_two_factor(self):
        user_addon = self.user.get_or_add_addon('twofactor')
        assert user_addon is not None
        user_settings = self.user.get_addon('twofactor')
        assert user_settings is not None
        count = AdminLogEntry.objects.count()
        self.setup_view.post(self.request)
        post_addon = self.user.get_addon('twofactor')
        assert post_addon is None
        assert AdminLogEntry.objects.count() == count + 1

    def test_no_user_permissions_raises_error(self):
        guid = self.user._id
        request = RequestFactory().post(self.url)
        request.user = self.user

        with self.assertRaises(PermissionDenied):
            self.view.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        guid = self.user._id

        change_permission = Permission.objects.get(codename='change_osfuser')
        self.user.user_permissions.add(change_permission)
        self.user.save()

        request = RequestFactory().post(self.url)
        request.user = self.user

        response = self.view.as_view()(request, guid=guid)
        self.assertEqual(response.status_code, 302)


class TestUserSearchView(AdminTestCase):

    def setUp(self):
        self.user_1 = AuthUserFactory(
            fullname='Broken Matt Hardy',
            external_identity={
                settings.EXTERNAL_IDENTITY_PROFILE.get('OrcidProfile'): {
                    '1234-5678': 'VERIFIED'
                }
            }
        )
        self.user_2 = AuthUserFactory(fullname='Jeff Hardy')
        self.user_3 = AuthUserFactory(fullname='Reby Sky')
        self.user_4 = AuthUserFactory(fullname='King Maxel Hardy')

        self.user_2_alternate_email = 'brothernero@delapidatedboat.com'
        self.user_2.emails.create(address=self.user_2_alternate_email)
        self.user_2.save()

        self.request = RequestFactory().get('/fake_path')
        self.view = views.UserSearchView()
        self.view = setup_form_view(self.view, self.request, form=UserSearchForm())

    def test_search_user_by_guid(self):
        form_data = {
            'guid': self.user_1.guids.first()._id
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 302
        assert response.headers['location'] == f'/users/{self.user_1.guids.first()._id}/'

        form_data = {
            'guid': 'wrong'
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 404

    def test_search_user_by_name(self):
        form_data = {
            'name': 'Hardy'
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 302
        assert response.headers['location'] == '/users/search/Hardy/'

    def test_search_user_by_name_with_punctuation(self):
        form_data = {
            'name': 'Dr. Sportello-Fay, PI @, #, $, %, ^, &, *, (, ), ~'
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 302
        assert response.headers['location'] == '/users/search/Dr.%20Sportello-Fay,%20PI%20@,%20%23,%20$,%20%25,%20%5E,%20&,%20*,%20(,%20),%20~/'

    def test_search_user_by_username(self):
        form_data = {
            'email': self.user_1.username
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 302
        assert response.headers['location'] == f'/users/{self.user_1.guids.first()._id}/'

        form_data = {
            'email': 'wrong@email.com'
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 404

    def test_search_user_by_alternate_email(self):
        form_data = {
            'email': self.user_2_alternate_email
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 302
        assert response.headers['location'] == f'/users/{self.user_2.guids.first()._id}/'

    def test_search_user_list(self):
        view = views.UserSearchList()
        view = setup_view(view, self.request)
        view.kwargs = {'name': 'Hardy'}

        results = view.get_queryset()

        assert len(results) == 3
        for user in results:
            assert 'Hardy' in user.fullname

    def test_search_user_list_case_insensitive(self):
        view = views.UserSearchList()
        view = setup_view(view, self.request)
        view.kwargs = {'name': 'hardy'}

        results = view.get_queryset()

        assert len(results) == 3
        for user in results:
            assert 'Hardy' in user.fullname

    def test_search_user_by_orcid(self):
        form_data = {
            'orcid': '1234-5678'
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 302
        assert response.headers['location'] == f'/users/{self.user_1.guids.first()._id}/'

        form_data = {
            'orcid': '1234-5678-90'
        }
        form = UserSearchForm(data=form_data)
        assert form.is_valid()
        response = self.view.form_valid(form)
        assert response.status_code == 404


class TestGetLinkView(AdminTestCase):

    def test_get_user_confirmation_link(self):
        user = UnconfirmedUserFactory()
        request = RequestFactory().get('/fake_path')
        view = views.GetUserConfirmationLink()
        view = setup_view(view, request, guid=user._id)

        link = view.get_link(user)

        user.refresh_from_db()

        user_token = list(user.email_verifications.keys())[0]

        ideal_link_path = f'/confirm/{user._id}/{user_token}/'

        link_path = str(furl(link).path).rstrip('/') + '/'

        assert link_path == ideal_link_path

    def test_get_user_confirmation_link_with_expired_token(self):
        user = UnconfirmedUserFactory()
        request = RequestFactory().get('/fake_path')
        view = views.GetUserConfirmationLink()
        view = setup_view(view, request, guid=user._id)

        old_user_token = list(user.email_verifications.keys())[0]
        user.email_verifications[old_user_token]['expiration'] = datetime.utcnow().replace(tzinfo=pytz.utc) - timedelta(hours=24)
        user.save()

        link = view.get_link(user)
        new_user_token = list(user.email_verifications.keys())[0]

        link_path = str(furl(link).path)
        ideal_link_path = f'/confirm/{user._id}/{new_user_token}/'

        assert link_path == ideal_link_path

    def test_get_user_confirmation_link_generates_new_token_if_expired(self):
        user = UnconfirmedUserFactory()
        request = RequestFactory().get('/fake_path')
        view = views.GetUserConfirmationLink()
        view = setup_view(view, request, guid=user._id)

        old_user_token = list(user.email_verifications.keys())[0]
        user.email_verifications[old_user_token]['expiration'] = datetime.utcnow().replace(tzinfo=pytz.utc) - timedelta(hours=24)
        user.save()

        link = view.get_link(user)
        user.refresh_from_db()

        new_user_token = list(user.email_verifications.keys())[0]

        assert new_user_token != old_user_token

        link_path = str(furl(link).path)
        ideal_link_path = f'/confirm/{user._id}/{new_user_token}/'
        assert link_path == ideal_link_path

    def test_get_user_confirmation_link_does_not_change_unexpired_token(self):
        user = UnconfirmedUserFactory()
        request = RequestFactory().get('/fake_path')
        view = views.GetUserConfirmationLink()
        view = setup_view(view, request, guid=user._id)

        user_token_before = list(user.email_verifications.keys())[0]

        user.email_verifications[user_token_before]['expiration'] = datetime.utcnow().replace(tzinfo=pytz.utc) + timedelta(hours=24)
        user.save()

        with mock.patch('osf.models.user.OSFUser.get_or_create_confirmation_url') as mock_method:
            mock_method.return_value = user.get_confirmation_url(user.username, force=False, renew=False)

        user_token_after = list(user.email_verifications.keys())[0]

        assert user_token_before == user_token_after

    def test_get_password_reset_link(self):
        user = UnconfirmedUserFactory()
        request = RequestFactory().get('/fake_path')
        view = views.GetPasswordResetLink()
        view = setup_view(view, request, guid=user._id)

        link = view.get_link(user)

        user_token = user.verification_key_v2.get('token')
        assert user_token is not None

        ideal_link_path = f'/resetpassword/{user._id}/{user_token}'
        link_path = str(furl(link).path)

        assert link_path == ideal_link_path

    def test_get_unclaimed_node_links(self):
        project = ProjectFactory()
        unregistered_contributor = project.add_unregistered_contributor(fullname='Brother Nero', email='matt@hardyboyz.biz', auth=Auth(project.creator))
        project.save()

        request = RequestFactory().get('/fake_path')
        view = views.GetUserClaimLinks()
        view = setup_view(view, request, guid=unregistered_contributor._id)

        links = view.get_claim_links(unregistered_contributor)
        unclaimed_records = unregistered_contributor.unclaimed_records

        assert len(links) == 1
        assert len(links) == len(unclaimed_records.keys())
        link = links[0]

        assert project._id in link
        assert unregistered_contributor.unclaimed_records[project._id]['token'] in link

    def test_get_unclaimed_draft_registration_links(self):
        project = ProjectFactory()
        draft_registration = DraftRegistrationFactory(branched_from=project, initiator=project.creator)
        unregistered_contributor = draft_registration.add_unregistered_contributor(fullname='Brother Nero', email='matt@hardyboyz.biz', auth=Auth(project.creator))

        request = RequestFactory().get('/fake_path')
        view = views.GetUserClaimLinks()
        view = setup_view(view, request, guid=unregistered_contributor._id)

        links = view.get_claim_links(unregistered_contributor)

        assert len(links) == 1
        assert f'draft registration {draft_registration._id}' in links[0]
        assert unregistered_contributor.unclaimed_records[draft_registration._id]['token'] in links[0]

    def test_get_unclaimed_links_skips_registered_and_deleted_draft_registrations(self):
        project = ProjectFactory()
        registered_draft = DraftRegistrationFactory(branched_from=project, initiator=project.creator)
        unregistered_contributor = registered_draft.add_unregistered_contributor(fullname='Brother Nero', email='matt@hardyboyz.biz', auth=Auth(project.creator))
        registered_draft.registered_node = RegistrationFactory(project=project)
        registered_draft.save()
        deleted_draft = DraftRegistrationFactory(branched_from=project, initiator=project.creator)
        deleted_draft.add_unregistered_contributor(fullname='Brother Nero', email='matt@hardyboyz.biz', auth=Auth(project.creator), existing_user=unregistered_contributor)
        deleted_draft.deleted = timezone.now()
        deleted_draft.save()

        request = RequestFactory().get('/fake_path')
        view = views.GetUserClaimLinks()
        view = setup_view(view, request, guid=unregistered_contributor._id)

        assert len(unregistered_contributor.unclaimed_records) == 2
        assert view.get_claim_links(unregistered_contributor) == ['User currently has no active unclaimed records for any nodes.']


class TestUserReindex(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.request = RequestFactory().post('/fake_path')
        patch_messages(self.request)

        self.user = AuthUserFactory()

    @mock.patch('website.search.search.update_user')
    def test_reindex_user_elastic(self, mock_reindex_elastic):
        count = AdminLogEntry.objects.count()
        view = views.UserReindexElastic()
        view = setup_log_view(view, self.request, guid=self.user._id)
        view.post(self.request)

        assert mock_reindex_elastic.called
        assert AdminLogEntry.objects.count() == count + 1

    def test_reindex_user_share_sends_only_user_record(self):
        ProjectFactory(creator=self.user, is_public=True)
        PreprintFactory(creator=self.user)
        count = AdminLogEntry.objects.count()
        view = views.UserShareReindex()
        view = setup_log_view(view, self.request, guid=self.user._id)
        with mock_update_share() as _shmock:
            view.post(self.request)
            _shmock.assert_called_once_with(self.user)
        assert AdminLogEntry.objects.count() == count + 1

    def test_reindex_user_share_content(self):
        project = ProjectFactory(creator=self.user)
        preprint = PreprintFactory(creator=self.user)
        count = AdminLogEntry.objects.count()
        view = views.UserShareReindexContent()
        view = setup_log_view(view, self.request, guid=self.user._id)
        with mock_update_share() as _shmock:
            view.post(self.request)
        reindexed = [_call.args[0] for _call in _shmock.call_args_list]
        assert project in reindexed
        assert preprint in reindexed
        assert self.user not in reindexed
        assert AdminLogEntry.objects.count() == count + 1


class TestUserUpdateShareIndexing(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()

    def post_allow_indexing(self, value):
        request = RequestFactory().post('/fake_path', {'allow_indexing': value})
        patch_messages(request)
        view = views.UserUpdateShareIndexing()
        view = setup_log_view(view, request, guid=self.user._id)
        with mock_update_share() as _shmock:
            view.post(request)
        self.user.refresh_from_db()
        return _shmock

    def test_opt_out(self):
        count = AdminLogEntry.objects.count()
        _shmock = self.post_allow_indexing('false')
        assert self.user.allow_indexing is False
        _shmock.assert_called_once_with(self.user)
        assert AdminLogEntry.objects.count() == count + 1

    def test_opt_in(self):
        self.user.allow_indexing = False
        self.user.save()
        count = AdminLogEntry.objects.count()
        _shmock = self.post_allow_indexing('true')
        assert self.user.allow_indexing is True
        _shmock.assert_called_once_with(self.user)
        assert AdminLogEntry.objects.count() == count + 1

    def test_invalid_value(self):
        count = AdminLogEntry.objects.count()
        _shmock = self.post_allow_indexing('maybe')
        assert self.user.allow_indexing is None
        _shmock.assert_not_called()
        assert AdminLogEntry.objects.count() == count


class TestUserMerge(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.request = RequestFactory().post('/fake_path')
        patch_messages(self.request)

    @mock.patch('api.users.tasks.merge_users.delay')
    def test_merge_user(self, mock_merge_users_delay):
        user = UserFactory()
        user_merged = UserFactory()

        view = views.UserMergeAccounts()
        view = setup_log_view(view, self.request, guid=user._id)

        invalid_form = MergeUserForm(data={'user_guid_to_be_merged': 'Not a valid Guid'})
        valid_form = MergeUserForm(data={'user_guid_to_be_merged': user_merged._id})

        assert not invalid_form.is_valid()
        assert valid_form.is_valid()

        view.form_valid(valid_form)
        mock_merge_users_delay.assert_called_with(user._id, user_merged._id, initiator_guid=view.request.user._id)


class TestAdminSpamOverridesProtection(AdminTestCase):
    def setUp(self):
        NotableDomain.objects.create(domain='trusted.edu', note=NotableDomain.Note.ASSUME_HAM_UNTIL_REPORTED)
        self.assumed_ham = UserFactory()
        self.assumed_ham.emails.create(address='x@trusted.edu')
        self.ham = UserFactory()
        self.ham.confirm_ham(save=True)

    def _post(self, user):
        request = RequestFactory().post('/fake_path')
        view = setup_log_view(views.UserConfirmSpamView, request, guid=user._id)
        view().post(request)
        user.refresh_from_db()

    def test_admin_can_mark_assumed_ham_user_spam(self):
        self._post(self.assumed_ham)
        assert self.assumed_ham.is_spam

    def test_admin_can_mark_ham_user_spam(self):
        self._post(self.ham)
        assert self.ham.is_spam


class TestUserAddEmail(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserFactory()
        self.staff = UserFactory()
        self.staff.user_permissions.add(Permission.objects.get(codename='change_osfuser'))

    def post(self, email, staff=None):
        request = RequestFactory().post(
            reverse('users:add-email', kwargs={'guid': self.user._id}),
            data={'new_email': email},
        )
        request.user = staff or self.staff
        patch_messages(request)
        response = views.UserAddEmailView.as_view()(request, guid=self.user._id)
        self.user.refresh_from_db()
        return response, [str(message) for message in request._messages]

    def assert_rejected(self, email, expected_message):
        with capture_notifications(expect_none=True):
            response, sent_messages = self.post(email)
        assert response.status_code == 302
        assert expected_message in sent_messages[0]
        assert self.user.unconfirmed_emails == []

    def test_no_user_permissions_raises_error(self):
        with self.assertRaises(PermissionDenied):
            self.post('new@mysite.org', staff=UserFactory())

    def test_sends_confirmation_and_keeps_email_unconfirmed(self):
        with capture_notifications() as notifications:
            response, _ = self.post('New@MySite.org')

        assert response.status_code == 302
        assert self.user.unconfirmed_emails == ['new@mysite.org']
        assert not self.user.emails.filter(address='new@mysite.org').exists()
        assert len(notifications['emits']) == 1
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_CONFIRM_EMAIL
        assert notifications['emits'][0]['kwargs']['destination_address'] == 'new@mysite.org'
        assert AdminLogEntry.objects.filter(action_flag=USER_EMAIL_ADDED).count() == 1

    def test_resubmit_replaces_token(self):
        with capture_notifications():
            self.post('new@mysite.org')
        first_tokens = set(self.user.email_verifications)
        with capture_notifications():
            self.post('new@mysite.org')

        assert self.user.unconfirmed_emails == ['new@mysite.org']
        assert set(self.user.email_verifications) != first_tokens

    def test_invalid_email(self):
        self.assert_rejected('not-an-email', 'valid email')

    def test_blocked_domain(self):
        NotableDomain.objects.create(domain='blocked.com', note=NotableDomain.Note.EXCLUDE_FROM_ACCOUNT_CREATION_AND_CONTENT)
        self.assert_rejected('new@blocked.com', 'is blocked')

    def test_email_already_on_account(self):
        self.assert_rejected(self.user.username, 'already on this account')

    def test_email_on_another_account(self):
        other = UserFactory()
        self.assert_rejected(other.username, other._id)

    def test_inactive_user(self):
        self.user.deactivate_account()
        self.user.save()
        self.assert_rejected('new@mysite.org', 'not active')

    def test_pending_email_statuses(self):
        for address in ('waiting@mysite.org', 'clicked@mysite.org', 'expired@mysite.org'):
            self.user.add_unconfirmed_email(address)
        for verification in self.user.email_verifications.values():
            if verification['email'] == 'clicked@mysite.org':
                verification['confirmed'] = True
            if verification['email'] == 'expired@mysite.org':
                verification['expiration'] = timezone.now() - timedelta(days=1)
        self.user.save()
        self.user.refresh_from_db()

        pending = views.UserView().get_pending_emails(self.user)

        assert {item['address']: item['status'] for item in pending} == {
            'waiting@mysite.org': 'Awaiting link click',
            'clicked@mysite.org': 'Link clicked, awaiting approval in OSF',
            'expired@mysite.org': 'Expired',
        }
        assert all(set(item) == {'address', 'status'} for item in pending)
