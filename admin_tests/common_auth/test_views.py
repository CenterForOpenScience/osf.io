from unittest import mock
import pytest

from django.contrib.auth import authenticate
from django.contrib.auth.models import Group
from django.core.cache import caches
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.test import RequestFactory
from django.urls import resolve, reverse
from django.http import Http404, HttpResponse
from admin.nodes.views import NodeSearchView
from tests.base import AdminTestCase
from osf_tests.factories import AuthUserFactory, ProjectFactory

from admin_tests.utilities import setup_view, setup_form_view
from tests.utils import capture_notifications

from osf.email import _render_email_html
from osf.management.commands.populate_notification_types import populate_notification_types
from osf.models.notification_type import NotificationType, NotificationTypeEnum
from osf.models.user import OSFUser
from addons.twofactor.models import UserSettings as TwoFactorUserSettings
from admin.base import settings as admin_settings
from admin.common_auth.views import (
    LOGIN_ERROR_MESSAGE,
    RATE_LIMITED_MESSAGE,
    RegisterUser,
    LoginView,
    AdminUserAudit,
    AdminUserStaffChange,
    AdminUserSuperuserRevoke,
)
from admin.common_auth import ratelimit
from osf.models import FailedLogin
from admin.common_auth.forms import UserRegistrationForm
from django.contrib.messages.storage.fallback import FallbackStorage


def patch_messages(request):
    # django.contrib.messages has a bug which effects unittests
    # more info here -> https://code.djangoproject.com/ticket/17971
    setattr(request, 'session', 'session')
    messages = FallbackStorage(request)
    setattr(request, '_messages', messages)


def use_local_rate_limit_cache(testcase):
    """Counts failed admin logins in the in-memory cache, as tests have no Redis, and starts the test
    with no failures counted, as the in-memory cache lasts for the whole test process"""
    patcher = mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT_CACHE', 'default')
    patcher.start()
    testcase.addCleanup(patcher.stop)
    caches['default'].clear()
    testcase.addCleanup(caches['default'].clear)


class TestRegisterUser(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.data = {
            'osf_id': 'abc12',
        }
        self.view = RegisterUser()
        self.request = RequestFactory().post('fake_path')

    def test_osf_id_invalid(self):
        form = UserRegistrationForm(data=self.data)
        assert form.is_valid()
        view = setup_form_view(self.view, self.request, form)
        with pytest.raises(Http404):
            view.form_valid(form)

    @mock.patch('admin.common_auth.views.messages.success')
    def test_add_user(self, mock_save):
        count = OSFUser.objects.count()
        self.data.update(osf_id=self.user._id)
        form = UserRegistrationForm(data=self.data)
        assert form.is_valid()
        view = setup_form_view(self.view, self.request, form)
        view.form_valid(form)
        assert mock_save.called
        assert OSFUser.objects.count() == count + 1

    @mock.patch('admin.common_auth.views.messages.success')
    def test_add_user_to_groups(self, mock_success):
        metrics_only, osf_admin, read_only = (
            Group.objects.get(name=name) for name in ('metrics_only', 'osf_admin', 'read_only')
        )
        self.user.groups.add(metrics_only)
        form = UserRegistrationForm(data={'osf_id': self.user._id, 'group_perms': [osf_admin.id, read_only.id]})
        assert form.is_valid()
        view = setup_form_view(self.view, self.request, form)
        view.form_valid(form)

        self.user.refresh_from_db()
        assert self.user.is_staff
        assert set(self.user.groups.all()) == {metrics_only, osf_admin, read_only}

    def get_register_page(self, user):
        request = RequestFactory().get('/fake_path')
        request.user = user
        return RegisterUser.as_view()(request)

    def test_register_page_requires_admin_user_management_permission(self):
        with pytest.raises(PermissionDenied):
            self.get_register_page(AuthUserFactory(is_staff=True))

        manager = AuthUserFactory(is_staff=True)
        manager.groups.add(Group.objects.get(name='admin_user_management'))
        assert self.get_register_page(manager).status_code == 200


@pytest.fixture()
def manager():
    user = AuthUserFactory(is_staff=True)
    user.groups.add(Group.objects.get(name='admin_user_management'))
    return user


def post_audit_change(view_class, user, guid, data=None):
    request = RequestFactory().post('/fake_path', data or {})
    request.user = user
    patch_messages(request)
    return view_class.as_view()(request, guid=guid)


@pytest.mark.django_db
@pytest.mark.urls('admin.base.urls')
class TestAdminUserAudit:

    def get_audit_page(self, user, **params):
        request = RequestFactory().get('/fake_path', params)
        request.user = user
        return AdminUserAudit.as_view()(request)

    def test_lists_staff_users_and_superusers(self, manager):
        staff = AuthUserFactory(is_staff=True)
        superuser = AuthUserFactory(is_superuser=True)
        regular_user = AuthUserFactory()

        admin_users = list(self.get_audit_page(manager).context_data['admin_users'])

        assert {manager, staff, superuser} <= set(admin_users)
        assert regular_user not in admin_users
        assert admin_users.index(superuser) < admin_users.index(staff)

    def test_lists_admin_app_groups_only(self, manager):
        staff = AuthUserFactory(is_staff=True)
        osf_admin = Group.objects.get(name='osf_admin')
        staff.groups.add(osf_admin)
        ProjectFactory(creator=staff)
        assert staff.groups.filter(name__startswith='node_').exists()

        admin_users = self.get_audit_page(manager).context_data['admin_users']

        listed_staff = next(admin_user for admin_user in admin_users if admin_user == staff)
        assert listed_staff.guid == staff._id
        assert listed_staff.admin_app_groups == [osf_admin]

    def test_page_out_of_range_shows_last_page(self, manager):
        page = self.get_audit_page(manager, page=1000).context_data['page']
        assert page.number == page.paginator.num_pages

    def test_requires_admin_user_management_permission(self):
        with pytest.raises(PermissionDenied):
            self.get_audit_page(AuthUserFactory(is_staff=True))


@pytest.mark.django_db
@pytest.mark.urls('admin.base.urls')
class TestAdminUserStaffChange:

    def test_revoke_staff_status(self, manager):
        staff = AuthUserFactory(is_staff=True)

        response = post_audit_change(AdminUserStaffChange, manager, staff._id, {'is_staff': 'false', 'page': '2'})

        assert response.status_code == 302
        assert response.url == '/account/audit/?page=2'
        staff.refresh_from_db()
        assert not staff.is_staff

    def test_grant_staff_status(self, manager):
        superuser = AuthUserFactory(is_superuser=True)

        response = post_audit_change(AdminUserStaffChange, manager, superuser._id, {'is_staff': 'true'})

        assert response.url == '/account/audit/'
        superuser.refresh_from_db()
        assert superuser.is_staff

    def test_cannot_change_own_staff_status(self, manager):
        post_audit_change(AdminUserStaffChange, manager, manager._id, {'is_staff': 'false'})

        manager.refresh_from_db()
        assert manager.is_staff

    def test_requires_admin_user_management_permission(self):
        staff = AuthUserFactory(is_staff=True)

        with pytest.raises(PermissionDenied):
            post_audit_change(AdminUserStaffChange, AuthUserFactory(is_staff=True), staff._id, {'is_staff': 'false'})

        staff.refresh_from_db()
        assert staff.is_staff


@pytest.mark.django_db
@pytest.mark.urls('admin.base.urls')
class TestAdminUserSuperuserRevoke:

    def test_revoke_superuser_status(self, manager):
        superuser = AuthUserFactory(is_staff=True, is_superuser=True)
        response = post_audit_change(AdminUserSuperuserRevoke, manager, superuser._id, {'page': '1'})

        assert response.url == '/account/audit/?page=1'
        superuser.refresh_from_db()
        assert not superuser.is_superuser
        assert superuser.is_staff

    def test_does_not_grant_superuser_status(self, manager):
        staff = AuthUserFactory(is_staff=True)
        post_audit_change(AdminUserSuperuserRevoke, manager, staff._id)

        staff.refresh_from_db()
        assert not staff.is_superuser

    def test_requires_admin_user_management_permission(self):
        superuser = AuthUserFactory(is_staff=True, is_superuser=True)

        with pytest.raises(PermissionDenied):
            post_audit_change(AdminUserSuperuserRevoke, AuthUserFactory(is_staff=True), superuser._id)

        superuser.refresh_from_db()
        assert superuser.is_superuser


class TestLoginView(AdminTestCase):

    def setUp(self):
        use_local_rate_limit_cache(self)
        self.view = LoginView()
        self.user = AuthUserFactory(is_staff=True, is_superuser=True)
        self.user.set_password('1234')
        self.user.save()

    def enable_two_factor(self, user=None, is_confirmed=True, deleted=None):
        return TwoFactorUserSettings.objects.create(owner=user or self.user, is_confirmed=is_confirmed, deleted=deleted)

    def post_login(self, data, valid_code=True, remote_addr='127.0.0.1', **headers):
        """Post to the login view. Returns the response, the request and the mocks of messages.error and login.
        The mock of authenticate is kept in self.mocked_authenticate"""
        request = RequestFactory().post('/fake_path', data=data, REMOTE_ADDR=remote_addr, **headers)
        request._dont_enforce_csrf_checks = True
        patch_messages(request)

        def custom_login(request, user, *args, **kwargs):
            request.user = user

        view = setup_view(self.view, request)
        with mock.patch('django.contrib.messages.error') as message_error:
            with mock.patch('addons.twofactor.models.UserSettings.verify_code', return_value=valid_code):
                with mock.patch('admin.common_auth.views.authenticate', wraps=authenticate) as mocked_authenticate:
                    with mock.patch('admin.common_auth.views.login', side_effect=custom_login) as mocked_login:
                        response = view.dispatch(request)
        self.mocked_authenticate = mocked_authenticate
        return response, request, message_error, mocked_login

    def assert_login_failed(self, data, valid_code=True):
        response, request, message_error, mocked_login = self.post_login(data, valid_code=valid_code)

        # every failure looks the same, whichever check of whichever step failed
        assert response.status_code == 302
        assert response.headers['Location'] == '/account/login'
        message_error.assert_called_once_with(request, LOGIN_ERROR_MESSAGE)
        mocked_login.assert_not_called()
        assert not hasattr(request, 'user')

    def password_data(self, password='1234'):
        return {'email': self.user.username, 'password': password}

    def two_factor_data(self, **overrides):
        data = {'guid': self.user._id, 'admin_login_id': self.user.admin_login_id, 'code': '123456'}
        data.update(overrides)
        return {key: value for key, value in data.items() if value is not None}

    def test_login_form_displayed_on_initial_get_request(self):
        request = RequestFactory().get('/fake_path')
        view = setup_view(self.view, request)
        response = view.get(request)
        assert response.template_name == ['login.html']
        assert not hasattr(request, 'user')

    def test_login_post_invalid_credentials(self):
        self.enable_two_factor()
        self.assert_login_failed(self.password_data(password='invalid'))

    def test_login_post_correct_credentials_disabled_two_factor_auth(self):
        self.assert_login_failed(self.password_data())

    def test_login_post_deleted_two_factor(self):
        self.enable_two_factor(deleted=timezone.now())
        self.assert_login_failed(self.password_data())

    def test_login_post_unconfirmed_two_factor(self):
        self.enable_two_factor(is_confirmed=False)
        self.assert_login_failed(self.password_data())

    def test_login_post_not_staff(self):
        self.enable_two_factor()
        self.user.is_staff = False
        self.user.is_superuser = True
        self.user.save()
        self.assert_login_failed(self.password_data())

    def test_login_post_correct_credentials_displays_two_factor_form(self):
        self.enable_two_factor()

        with mock.patch('admin.common_auth.views.render', return_value=HttpResponse()) as mock_render:
            _, request, message_error, mocked_login = self.post_login(self.password_data())

        message_error.assert_not_called()
        mocked_login.assert_not_called()
        assert not hasattr(request, 'user')
        assert 'two_factor.html' in mock_render.call_args[0]

        # the two-factor step is a separate request: the hidden guid tells it which user is logging in
        # and the hidden admin_login_id proves that this user has passed the password step
        form = mock_render.call_args[0][2]['form']
        assert form.initial['guid'] == self.user._id
        assert self.user.check_admin_login_id(form.initial['admin_login_id'])
        rendered_form = form.as_p()
        for field in ('guid', 'admin_login_id'):
            assert f'type="hidden" name="{field}" value="{form.initial[field]}"' in rendered_form

    def test_two_factor_post_valid_code(self):
        self.enable_two_factor()

        response, request, message_error, mocked_login = self.post_login(self.two_factor_data())

        message_error.assert_not_called()
        mocked_login.assert_called_once_with(request, self.user)
        assert response.status_code == 302
        assert response.headers['Location'] == reverse('home')

        # the logged-in user can use the admin app
        admin_request = RequestFactory().get('/fake_path')
        admin_request.user = request.user
        assert NodeSearchView.as_view()(admin_request).status_code == 200

    def test_two_factor_post_invalid_code(self):
        self.enable_two_factor()
        self.assert_login_failed(self.two_factor_data(), valid_code=False)

    def test_two_factor_post_without_admin_login_id(self):
        # a guid and a valid code are not enough: the password step can't be skipped
        self.enable_two_factor()
        self.assert_login_failed(self.two_factor_data(admin_login_id=None))

    def test_two_factor_post_without_guid(self):
        self.enable_two_factor()
        self.assert_login_failed(self.two_factor_data(guid=None))

    def test_two_factor_post_unknown_guid(self):
        self.enable_two_factor()
        self.assert_login_failed(self.two_factor_data(guid='abc12'))

    def test_two_factor_post_forged_admin_login_id(self):
        self.enable_two_factor()
        self.assert_login_failed(self.two_factor_data(admin_login_id='forged'))
        self.assert_login_failed(self.two_factor_data(admin_login_id=f'{self.user._id}:{self.user.pk}'))

    def test_two_factor_post_admin_login_id_of_another_user(self):
        self.enable_two_factor()
        other_staff = AuthUserFactory(is_staff=True)
        self.assert_login_failed(self.two_factor_data(admin_login_id=other_staff.admin_login_id))

    def test_two_factor_post_not_staff_anymore(self):
        self.enable_two_factor()
        data = self.two_factor_data()
        self.user.is_staff = False
        self.user.save()
        self.assert_login_failed(data)

    def test_two_factor_post_disabled_user(self):
        self.enable_two_factor()
        data = self.two_factor_data()
        self.user.is_disabled = True
        self.user.save()
        assert not self.user.is_active
        self.assert_login_failed(data)

    def test_two_factor_post_disabled_two_factor_auth(self):
        self.assert_login_failed(self.two_factor_data())

    def test_django_admin_login_uses_login_view(self):
        match = resolve(reverse('admin:login'))
        assert match.func.view_class is LoginView


class TestLoginRateLimit(AdminTestCase):
    """Every failed password step is counted per email from any IP, and the password step with an email is
    refused while that email's counter is at its limit"""

    LIMIT = 3

    def setUp(self):
        use_local_rate_limit_cache(self)
        self.view = LoginView()
        self.user = AuthUserFactory(is_staff=True, is_superuser=True)
        self.user.set_password('1234')
        self.user.save()
        TwoFactorUserSettings.objects.create(owner=self.user, is_confirmed=True)

        patcher = mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT', self.LIMIT)
        patcher.start()
        self.addCleanup(patcher.stop)

    # reuse the request helpers of TestLoginView without running its tests again
    post_login = TestLoginView.post_login
    password_data = TestLoginView.password_data
    two_factor_data = TestLoginView.two_factor_data

    def fail_password_step(self, times, email=None, remote_addr='127.0.0.1'):
        data = self.password_data(password='wrong')
        if email is not None:
            data['email'] = email
        for _ in range(times):
            _, request, message_error, _ = self.post_login(data, remote_addr=remote_addr)
            message_error.assert_called_once_with(request, LOGIN_ERROR_MESSAGE)

    def assert_password_step_passes(self, user=None, remote_addr='127.0.0.1'):
        data = {'email': (user or self.user).username, 'password': '1234'}
        with mock.patch('admin.common_auth.views.render', return_value=HttpResponse()) as mock_render:
            _, _, message_error, _ = self.post_login(data, remote_addr=remote_addr)
        message_error.assert_not_called()
        assert 'two_factor.html' in mock_render.call_args[0]

    def assert_password_step_refused(self, user=None, remote_addr='127.0.0.1'):
        # refused with the right password, before the password is even checked
        data = {'email': (user or self.user).username, 'password': '1234'}
        response, request, message_error, mocked_login = self.post_login(data, remote_addr=remote_addr)
        assert response.status_code == 302
        assert response.headers['Location'] == '/account/login'
        message_error.assert_called_once_with(request, RATE_LIMITED_MESSAGE)
        self.mocked_authenticate.assert_not_called()
        mocked_login.assert_not_called()

    def test_passes_below_limit(self):
        self.fail_password_step(self.LIMIT - 1)
        self.assert_password_step_passes()

    def test_refused_at_limit(self):
        self.fail_password_step(self.LIMIT)
        self.assert_password_step_refused()

    def test_failures_for_one_email_from_any_ip_are_counted_together(self):
        self.fail_password_step(1, remote_addr='203.0.113.1')
        self.fail_password_step(1, remote_addr='198.51.100.1')
        self.fail_password_step(1, remote_addr='2001:db8::1')
        self.assert_password_step_refused(remote_addr='192.0.2.1')

    def test_variants_of_an_email_share_a_counter(self):
        self.fail_password_step(1, email=self.user.username.upper())
        self.fail_password_step(1, email=f'  {self.user.username} ')
        self.fail_password_step(1)
        self.assert_password_step_refused()

    def test_other_emails_are_not_affected(self):
        other_staff = AuthUserFactory(is_staff=True)
        other_staff.set_password('1234')
        other_staff.save()
        TwoFactorUserSettings.objects.create(owner=other_staff, is_confirmed=True)

        self.fail_password_step(self.LIMIT)
        self.assert_password_step_refused()
        # from the same IP too
        self.assert_password_step_passes(user=other_staff)

    def test_emails_without_a_user_are_counted(self):
        self.fail_password_step(self.LIMIT, email='nobody@example.com')
        _, request, message_error, _ = self.post_login({'email': 'nobody@example.com', 'password': 'whatever'})
        message_error.assert_called_once_with(request, RATE_LIMITED_MESSAGE)
        self.assert_password_step_passes()

    def test_each_email_of_an_account_has_its_own_counter(self):
        self.user.emails.create(address='second@example.com')
        self.fail_password_step(self.LIMIT, email='second@example.com')
        _, request, message_error, _ = self.post_login({'email': 'second@example.com', 'password': '1234'})
        message_error.assert_called_once_with(request, RATE_LIMITED_MESSAGE)
        self.assert_password_step_passes()

    def test_success_does_not_clear_counter(self):
        self.fail_password_step(self.LIMIT - 1)
        self.assert_password_step_passes()
        self.fail_password_step(1)
        self.assert_password_step_refused()

    def test_counter_expires_after_window(self):
        window = admin_settings.LOGIN_RATE_LIMIT_WINDOW
        with mock.patch('time.time', return_value=1_000_000):
            self.fail_password_step(self.LIMIT)
            self.assert_password_step_refused()
        with mock.patch('time.time', return_value=1_000_000 + window - 1):
            self.assert_password_step_refused()
        with mock.patch('time.time', return_value=1_000_000 + window + 1):
            self.assert_password_step_passes()

    def test_limit_does_not_affect_two_factor_step(self):
        self.fail_password_step(self.LIMIT)
        self.assert_password_step_refused()
        # someone who passed the password step before the lockout can still finish logging in
        _, request, message_error, mocked_login = self.post_login(self.two_factor_data())
        message_error.assert_not_called()
        mocked_login.assert_called_once_with(request, self.user)

    def fail_two_factor_step(self, times, **overrides):
        for _ in range(times):
            _, request, message_error, _ = self.post_login(self.two_factor_data(**overrides), valid_code=False)
            message_error.assert_called_once_with(request, LOGIN_ERROR_MESSAGE)

    def test_two_factor_failures_are_counted(self):
        # the two-factor form has no email, so its failures count for the user's primary email
        self.fail_two_factor_step(self.LIMIT)
        self.assert_password_step_refused()

    def test_two_factor_and_password_failures_share_a_counter(self):
        self.fail_password_step(1)
        self.fail_two_factor_step(self.LIMIT - 1)
        self.assert_password_step_refused()

    def test_too_long_email_is_refused_without_counting(self):
        email = 'x' * 256
        _, request, message_error, _ = self.post_login({'email': email, 'password': 'wrong'})
        message_error.assert_called_once_with(request, LOGIN_ERROR_MESSAGE)
        self.mocked_authenticate.assert_not_called()
        assert caches['default'].get(ratelimit.counter_key(email)) is None
        assert not FailedLogin.objects.exists()

    def test_password_failure_is_recorded(self):
        self.fail_password_step(1, email=self.user.username.upper(), remote_addr='203.0.113.9')
        failed_login = FailedLogin.objects.get()
        assert (failed_login.method, failed_login.view) == (FailedLogin.Method.PASSWORD, FailedLogin.View.ADMIN)
        assert (failed_login.email, failed_login.ip) == (self.user.username.lower(), '203.0.113.9')

    def test_password_failure_of_email_without_account_is_recorded(self):
        self.fail_password_step(1, email='nobody@example.com')
        assert FailedLogin.objects.get().email == 'nobody@example.com'

    def test_two_factor_failure_is_recorded_for_primary_email(self):
        self.fail_two_factor_step(1)
        failed_login = FailedLogin.objects.get()
        assert (failed_login.method, failed_login.view) == (FailedLogin.Method.TWO_FACTOR, FailedLogin.View.ADMIN)
        assert failed_login.email == self.user.username.lower()

    def test_refused_and_successful_logins_are_not_counted_or_recorded(self):
        self.assert_password_step_passes()
        assert caches['default'].get(ratelimit.counter_key(self.user.username)) is None
        assert not FailedLogin.objects.exists()
        self.fail_password_step(self.LIMIT)
        self.assert_password_step_refused()
        assert caches['default'].get(ratelimit.counter_key(self.user.username)) == self.LIMIT
        assert FailedLogin.objects.count() == self.LIMIT

    def test_two_factor_failures_without_valid_admin_login_id_are_not_counted(self):
        # anyone can post a staff user's guid, so these must not use up that user's counter
        self.fail_two_factor_step(self.LIMIT, admin_login_id='forged')
        self.assert_password_step_passes()
        assert not FailedLogin.objects.exists()


class TestLoginRateLimitNotification(AdminTestCase):
    """The failure that brings the counter to the limit emails LOGIN_RATE_LIMIT_NOTIFY_EMAIL"""

    LIMIT = 3
    NOTIFY_EMAIL = 'security@example.com'

    def setUp(self):
        use_local_rate_limit_cache(self)
        self.view = LoginView()
        self.user = AuthUserFactory(is_staff=True, is_superuser=True)
        self.user.set_password('1234')
        self.user.save()
        TwoFactorUserSettings.objects.create(owner=self.user, is_confirmed=True)
        # populating only creates missing types, so a test database that has an older version keeps it
        populate_notification_types(restore_one=NotificationTypeEnum.DESK_LOGIN_RATE_LIMITED.value)

        for name, value in (('LOGIN_RATE_LIMIT', self.LIMIT), ('LOGIN_RATE_LIMIT_NOTIFY_EMAIL', self.NOTIFY_EMAIL)):
            patcher = mock.patch.object(admin_settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # reuse the helpers of TestLoginRateLimit without running its tests again
    post_login = TestLoginView.post_login
    password_data = TestLoginView.password_data
    two_factor_data = TestLoginView.two_factor_data
    fail_password_step = TestLoginRateLimit.fail_password_step
    fail_two_factor_step = TestLoginRateLimit.fail_two_factor_step
    assert_password_step_refused = TestLoginRateLimit.assert_password_step_refused

    def test_notifies_when_failure_reaches_limit(self):
        self.fail_password_step(self.LIMIT - 1, email='nobody@example.com', remote_addr='198.51.100.1')
        with capture_notifications() as notifications:
            self.fail_password_step(1, email='  Nobody@Example.com', remote_addr='203.0.113.9')

        assert len(notifications['emits']) == 1
        emit = notifications['emits'][0]
        assert emit['type'] == NotificationTypeEnum.DESK_LOGIN_RATE_LIMITED.value
        assert emit['kwargs']['destination_address'] == self.NOTIFY_EMAIL
        # capture_notifications adds the base template's defaults to the context when it renders it
        assert {
            'failed_login_counts': self.LIMIT,
            'window_minutes': admin_settings.LOGIN_RATE_LIMIT_WINDOW // 60,
            'ip': '203.0.113.9',
            'email': 'nobody@example.com',
            'login_view': 'OSF admin',
        }.items() <= emit['kwargs']['event_context'].items()

    def test_email_says_what_happened(self):
        with capture_notifications() as notifications:
            self.fail_password_step(self.LIMIT, email='nobody@example.com', remote_addr='203.0.113.9')

        # from the database rather than .instance, which can be a copy cached by an earlier test
        notification_type = NotificationType.objects.get(name=NotificationTypeEnum.DESK_LOGIN_RATE_LIMITED.value)
        event_context = notifications['emits'][0]['kwargs']['event_context']
        rendered = _render_email_html(notification_type, event_context)
        assert f'{self.LIMIT} failed logins' in rendered
        assert '203.0.113.9' in rendered
        assert 'nobody@example.com' in rendered
        assert f'refused for up to {admin_settings.LOGIN_RATE_LIMIT_WINDOW // 60} minutes from now' in rendered
        assert 'the last of them at the OSF admin login' in rendered
        assert notification_type.subject.format(**event_context) == (
            f'[auto] OSF admin login locked for nobody@example.com after {self.LIMIT} failed logins'
        )

    def test_does_not_notify_below_limit(self):
        with capture_notifications(expect_none=True):
            self.fail_password_step(self.LIMIT - 1)

    def test_notifies_once_per_window(self):
        with capture_notifications():
            self.fail_password_step(self.LIMIT)
        # the refused logins that follow are not counted, so they don't notify again
        with capture_notifications(expect_none=True):
            for _ in range(self.LIMIT):
                self.assert_password_step_refused()

    def test_notifies_for_each_email(self):
        with capture_notifications() as notifications:
            self.fail_password_step(self.LIMIT)
            self.fail_password_step(self.LIMIT, email='nobody@example.com')
        emails = [emit['kwargs']['event_context']['email'] for emit in notifications['emits']]
        assert emails == [self.user.username, 'nobody@example.com']

    def test_notifies_again_in_next_window(self):
        window = admin_settings.LOGIN_RATE_LIMIT_WINDOW
        with capture_notifications() as notifications:
            with mock.patch('time.time', return_value=1_000_000):
                self.fail_password_step(self.LIMIT)
            with mock.patch('time.time', return_value=1_000_000 + window + 1):
                self.fail_password_step(self.LIMIT)
        assert len(notifications['emits']) == 2

    def test_no_notification_without_address(self):
        with mock.patch.object(admin_settings, 'LOGIN_RATE_LIMIT_NOTIFY_EMAIL', ''):
            with capture_notifications(expect_none=True):
                self.fail_password_step(self.LIMIT)
        self.assert_password_step_refused()

    def test_notifies_when_two_factor_failure_reaches_limit(self):
        self.fail_password_step(self.LIMIT - 1)
        with capture_notifications() as notifications:
            self.fail_two_factor_step(1)
        assert len(notifications['emits']) == 1
        assert notifications['emits'][0]['kwargs']['event_context']['email'] == self.user.username.lower()

    def test_failure_to_notify_does_not_fail_login(self):
        with mock.patch('osf.models.notification_type.NotificationType.emit', side_effect=Exception('mail is down')):
            # the failure that reaches the limit still gets the usual error, and the login is locked
            self.fail_password_step(self.LIMIT)
        self.assert_password_step_refused()
