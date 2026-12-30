import datetime as dt
import pytest
from unittest import mock
import pytz
import datetime

from django.utils import timezone
from django.test import RequestFactory
from django.urls import reverse
from django.core.exceptions import PermissionDenied, ValidationError
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType

from addons.osfstorage.models import OsfStorageFile
from osf.models import (
    AdminLogEntry,
    NodeLog,
    AbstractNode,
    RegistrationApproval,
    Embargo,
    Sanction,
    SchemaResponse,
    DraftRegistration,

)
from admin.nodes.views import (
    NodeAddOsfStorageFileView,
    NodeConfirmSpamView,
    NodeDeleteView,
    NodeMakePrivate,
    NodeMakePublic,
    NodeRemoveContributorView,
    NodeRemoveOsfStorageFileView,
    NodeResyncDataCiteView,
    NodeUpdatePermissionsView,
    RegistrationUpdateDateView,
    NodeView,
    NodeReindexShare,
    NodeReindexElastic,
    NodeFlaggedSpamList,
    NodeKnownSpamList,
    NodeKnownHamList,
    NodeConfirmHamView,
    AdminNodeLogView,
    RemoveStuckRegistrationsView,
    CheckArchiveStatusRegistrationsView,
    ForceArchiveRegistrationsView,
    ApprovalBacklogListView,
    ConfirmApproveBacklogView,
    EmbargoReportView,
    RegistrationWithdrawView,
    RegistrationUnwithdrawView,
)
from admin_tests.utilities import setup_log_view, setup_view, handle_post_view_request
from api_tests.share._utils import mock_update_share
from osf.models.files import Folder
from osf.models.admin_log_entry import REGISTRATION_WITHDRAWN, REGISTRATION_UNWITHDRAWN
from tests.utils import capture_notifications
from osf.models.notification_type import NotificationTypeEnum
from website import settings
from framework.auth.core import Auth

from tests.base import AdminTestCase
from osf_tests.factories import (
    SubjectFactory,
    UserFactory,
    AuthUserFactory,
    ProjectFactory,
    NodeFactory,
    RegistrationFactory,
    WithdrawnRegistrationFactory,
    RegistrationApprovalFactory,
    RegistrationProviderFactory,
    DraftRegistrationFactory,
    EmbargoFactory,
    get_default_metaschema
)
from osf.utils.workflows import ApprovalStates, RegistrationModerationStates
from osf.utils import permissions
from osf.exceptions import NodeStateError


from website.settings import REGISTRATION_APPROVAL_TIME, EMBARGO_PENDING_TIME


def patch_messages(request):
    from django.contrib.messages.storage.fallback import FallbackStorage
    setattr(request, 'session', 'session')
    messages = FallbackStorage(request)
    setattr(request, '_messages', messages)


def assert_support_attributed_log(log, admin_user=None):
    """Support admin actions attribute logs to the support label, not the staff user."""
    assert log.user is None
    assert log.foreign_user == NodeLog.SUPPORT_USER_LABEL
    if admin_user is not None:
        assert log.user_id is None


class TestNodeView(AdminTestCase):

    def test_get_flagged_spam(self):
        user = AuthUserFactory()
        user.is_superuser = True
        user.save()
        request = RequestFactory().get(reverse('nodes:flagged-spam'))
        request.user = user
        response = NodeFlaggedSpamList.as_view()(request)
        assert response.status_code == 200

    def test_get_known_spam(self):
        user = AuthUserFactory()
        user.is_superuser = True
        user.save()
        request = RequestFactory().get(reverse('nodes:known-spam'))
        request.user = user
        response = NodeKnownSpamList.as_view()(request)
        assert response.status_code == 200

    def test_get_known_ham(self):
        user = AuthUserFactory()
        user.is_superuser = True
        user.save()
        request = RequestFactory().get(reverse('nodes:known-ham'))
        request.user = user
        response = NodeKnownHamList.as_view()(request)
        assert response.status_code == 200

    def test_name_data(self):
        node = ProjectFactory()
        guid = node._id
        request = RequestFactory().get('/fake_path')
        request.user = AuthUserFactory()
        view = NodeView()
        view = setup_view(view, request, guid=guid)
        temp_object = view.get_object()
        view.object = temp_object
        res = view.get_context_data()['node']
        assert res == temp_object

    def test_no_user_permissions_raises_error(self):
        user = AuthUserFactory()
        node = ProjectFactory()
        guid = node._id
        request = RequestFactory().get(reverse('nodes:node', kwargs={'guid': guid}))
        request.user = user

        with pytest.raises(PermissionDenied):
            NodeView.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = AuthUserFactory()
        node = ProjectFactory()
        guid = node._id

        change_permission = Permission.objects.filter(
            codename='view_node',
            content_type_id=ContentType.objects.get_for_model(AbstractNode).id
        ).first()
        user.user_permissions.add(change_permission)
        user.save()

        request = RequestFactory().get(reverse('nodes:node', kwargs={'guid': guid}))
        request.user = user

        response = NodeView.as_view()(request, guid=guid)
        assert response.status_code == 200

    def test_node_spam_ham_workflow_if_node_is_private(self):
        superuser = AuthUserFactory()
        superuser.is_superuser = True
        node = ProjectFactory()
        guid = node._id
        request = RequestFactory().post('/fake_path')
        request.user = superuser
        node = handle_post_view_request(request, NodeConfirmSpamView(), node, guid)
        assert not node.is_public
        node = handle_post_view_request(request, NodeConfirmHamView(), node, guid)
        assert not node.is_public

    def test_node_spam_ham_workflow_if_node_is_public(self):
        superuser = AuthUserFactory()
        superuser.is_superuser = True
        node = ProjectFactory()
        node.set_privacy('public')
        guid = node._id
        request = RequestFactory().post('/fake_path')
        request.user = superuser
        with capture_notifications() as notifications:
            node = handle_post_view_request(request, NodeConfirmSpamView(), node, guid)
        assert not node.is_public
        assert len(notifications['emits']) == 1
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.NODE_CONFIRMED_SPAM
        node = handle_post_view_request(request, NodeConfirmHamView(), node, guid)
        assert node.is_public


class TestNodeDeleteView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.node = ProjectFactory()
        self.admin_user = AuthUserFactory()
        self.request = RequestFactory().post('/fake_path')
        self.request.user = self.admin_user
        self.plain_view = NodeDeleteView
        self.view = setup_log_view(self.plain_view(), self.request, guid=self.node._id)
        self.url = reverse('nodes:remove', kwargs={'guid': self.node._id})

    def test_remove_node(self):
        count = AdminLogEntry.objects.count()
        mock_now = datetime.datetime(2017, 3, 16, 11, 00, tzinfo=pytz.utc)
        with mock.patch.object(timezone, 'now', return_value=mock_now):
            self.view.post(self.request)
        self.node.refresh_from_db()
        assert self.node.is_deleted
        assert AdminLogEntry.objects.count() == count + 1
        assert self.node.deleted == mock_now
        log = self.node.logs.filter(
            action=NodeLog.NODE_REMOVED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)

    def test_restore_node(self):
        self.view.post(self.request)
        self.node.refresh_from_db()
        assert self.node.is_deleted
        assert self.node.deleted is not None
        remove_log = self.node.logs.filter(
            action=NodeLog.NODE_REMOVED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(remove_log, self.admin_user)
        count = AdminLogEntry.objects.count()
        self.view.post(self.request)
        self.node.reload()
        assert not self.node.is_deleted
        assert self.node.deleted is None
        assert AdminLogEntry.objects.count() == count + 1
        restore_log = self.node.logs.filter(
            action=NodeLog.NODE_CREATED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(restore_log, self.admin_user)

    def test_no_user_permissions_raises_error(self):
        user = AuthUserFactory()
        guid = self.node._id
        request = RequestFactory().get(self.url)
        request.user = user

        with pytest.raises(PermissionDenied):
            self.plain_view.as_view()(request, guid=guid)

    def test_correct_view_permissions(self):
        user = AuthUserFactory()
        guid = self.node._id

        change_permission = Permission.objects.get(codename='delete_node')
        view_permission = Permission.objects.filter(
            codename='view_node',
            content_type_id=ContentType.objects.get_for_model(AbstractNode).id
        ).first()
        user.user_permissions.add(change_permission)
        user.user_permissions.add(view_permission)
        user.save()

        request = RequestFactory().post(self.url)
        patch_messages(request)
        request.user = user

        response = self.plain_view.as_view()(request, guid=guid)
        assert response.status_code == 302


class TestRemoveContributor(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.admin_user = AuthUserFactory()
        self.node = ProjectFactory(creator=self.user)
        self.user_2 = AuthUserFactory()
        self.node.add_contributor(self.user_2)
        self.node.save()
        self.view = NodeRemoveContributorView
        self.request = RequestFactory().post('/fake_path')
        self.request.user = self.admin_user
        self.url = reverse('nodes:remove-user', kwargs={'guid': self.node._id, 'user_id': self.user.id})

    def test_remove_contributor(self):
        user_id = self.user_2.id
        node_id = self.node._id
        view = setup_log_view(self.view(), self.request, guid=node_id, user_id=user_id)
        view.post(self.request)
        assert not self.node.contributors.filter(id=user_id)

    def test_integration_remove_contributor(self):
        patch_messages(self.request)
        assert self.user_2 in self.node.contributors
        view = setup_log_view(self.view(), self.request, guid=self.node._id, user_id=self.user_2.id)
        count = AdminLogEntry.objects.count()
        view.post(self.request)
        assert self.user_2 not in self.node.contributors
        assert AdminLogEntry.objects.count() == count + 1

    def test_do_not_remove_last_admin(self):
        patch_messages(self.request)
        assert len(list(self.node.get_admin_contributors(self.node.contributors))) == 1
        view = setup_log_view(self.view(), self.request, guid=self.node._id, user_id=self.user.id)
        count = AdminLogEntry.objects.count()
        view.post(self.request)
        self.node.reload()  # Reloads instance to show that nothing was removed
        assert len(list(self.node.contributors)) == 2
        assert len(list(self.node.get_admin_contributors(self.node.contributors))) == 1
        assert AdminLogEntry.objects.count() == count

    def test_log(self):
        assert not self.node.logs.filter(action=NodeLog.CONTRIB_REMOVED).exists()
        view = setup_log_view(self.view(), self.request, guid=self.node._id, user_id=self.user_2.id)
        view.post(self.request)
        log = self.node.logs.filter(
            action=NodeLog.CONTRIB_REMOVED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)
        assert self.user_2._id in log.params['contributors']

    def test_no_user_permissions_raises_error(self):
        guid = self.node._id
        request = RequestFactory().get(self.url)
        request.user = self.user

        with pytest.raises(PermissionDenied):
            self.view.as_view()(request, guid=guid, user_id=self.user)

    def test_correct_view_permissions(self):
        change_permission = Permission.objects.get(codename='change_node')
        view_permission = Permission.objects.filter(
            codename='view_node',
            content_type_id=ContentType.objects.get_for_model(AbstractNode).id
        ).first()
        self.user.user_permissions.add(change_permission)
        self.user.user_permissions.add(view_permission)
        self.user.save()

        request = RequestFactory().post(self.url)
        patch_messages(request)
        request.user = self.user

        response = self.view.as_view()(request, guid=self.node._id, user_id=self.user.id)
        assert response.status_code == 302


@pytest.mark.enable_search
@pytest.mark.enable_enqueue_task
@pytest.mark.enable_implicit_clean
class TestNodeReindex(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.request = RequestFactory().post('/fake_path')
        patch_messages(self.request)

        self.user = AuthUserFactory()
        self.node = ProjectFactory(creator=self.user)
        self.registration = RegistrationFactory(project=self.node, creator=self.user)

    def test_reindex_node_share(self):
        count = AdminLogEntry.objects.count()
        view = NodeReindexShare()
        view = setup_log_view(view, self.request, guid=self.node._id)
        with mock_update_share() as _shmock:
            view.post(self.request)
            _shmock.assert_called_once_with(self.node)
        assert AdminLogEntry.objects.count() == count + 1

    def test_reindex_registration_share(self):
        count = AdminLogEntry.objects.count()
        view = NodeReindexShare()
        view = setup_log_view(view, self.request, guid=self.registration._id)
        with mock_update_share() as _shmock:
            view.post(self.request)
            _shmock.assert_called_once_with(self.registration)
        assert AdminLogEntry.objects.count() == count + 1

    @mock.patch('website.search.search.update_node')
    def test_reindex_node_elastic(self, mock_update_node):
        count = AdminLogEntry.objects.count()
        view = NodeReindexElastic()
        view = setup_log_view(view, self.request, guid=self.node._id)
        view.post(self.request)

        assert mock_update_node.called
        assert AdminLogEntry.objects.count() == count + 1

    @mock.patch('website.search.search.update_node')
    def test_reindex_registration_elastic(self, mock_update_node):
        count = AdminLogEntry.objects.count()
        view = NodeReindexElastic()
        view = setup_log_view(view, self.request, guid=self.registration._id)
        view.post(self.request)

        assert mock_update_node.called
        assert AdminLogEntry.objects.count() == count + 1

class TestNodeConfirmHamView(AdminTestCase):
    def setUp(self):
        super().setUp()

        self.request = RequestFactory().post('/fake_path')
        self.user = AuthUserFactory()

        self.node = ProjectFactory(creator=self.user)
        self.registration = RegistrationFactory(creator=self.user)

    def test_confirm_node_as_ham(self):
        view = NodeConfirmHamView()
        view = setup_log_view(view, self.request, guid=self.node._id)
        view.post(self.request)

        self.node.refresh_from_db()
        assert self.node.spam_status == 4

    def test_confirm_registration_as_ham(self):
        view = NodeConfirmHamView()
        view = setup_log_view(view, self.request, guid=self.registration._id)
        resp = view.post(self.request)

        assert resp.status_code == 302

        self.registration.refresh_from_db()
        assert not self.registration.is_public
        assert self.registration.spam_status == 4


class TestAdminNodeLogView(AdminTestCase):

    def setUp(self):
        super().setUp()

        self.request = RequestFactory().post('/fake_path')
        self.user = AuthUserFactory()
        self.auth = Auth(self.user)
        self.node = ProjectFactory(creator=self.user)

    def test_get_queryset(self):

        self.node.set_title('New Title', auth=self.auth, save=True)

        view = AdminNodeLogView()
        view = setup_log_view(view, self.request, guid=self.node._id)

        logs = view.get_queryset()

        log_entry = logs.last()
        assert log_entry.action == 'edit_title'
        assert log_entry.params['title_new'] == 'New Title'


class TestCheckArchiveStatusRegistrationsView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.view = CheckArchiveStatusRegistrationsView
        self.request = RequestFactory().post('/fake_path')

    def test_check_archive_status(self):
        from django.contrib.messages.storage.fallback import FallbackStorage

        registration = RegistrationFactory(creator=self.user, archive=True)
        view = setup_log_view(self.view(), self.request, guid=registration._id)

        # django.contrib.messages has a bug which effects unittests
        # more info here -> https://code.djangoproject.com/ticket/17971
        setattr(self.request, 'session', 'session')
        messages = FallbackStorage(self.request)
        setattr(self.request, '_messages', messages)

        view.get(self.request)

        assert not registration.archived
        assert f'Registration {registration._id} is not stuck in archiving' in [m.message for m in messages]


class TestForceArchiveRegistrationsView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.registration = RegistrationFactory(creator=self.user, archive=True)
        self.registration.save()
        self.view = ForceArchiveRegistrationsView
        self.request = RequestFactory().post('/fake_path')

    def test_get_object(self):
        view = setup_log_view(self.view(), self.request, guid=self.registration._id)

        assert self.registration == view.get_object()

    def test_force_archive_registration(self):
        # Prevents circular import that prevents admin app from starting up
        from django.contrib.messages.storage.fallback import FallbackStorage

        view = setup_log_view(self.view(), self.request, guid=self.registration._id)

        # django.contrib.messages has a bug which effects unittests
        # more info here -> https://code.djangoproject.com/ticket/17971
        setattr(self.request, 'session', 'session')
        messages = FallbackStorage(self.request)
        setattr(self.request, '_messages', messages)

        view.post(self.request)

        assert self.registration.archive_job.status == 'SUCCESS'

    def test_force_archive_registration_dry_mode(self):
        # Prevents circular import that prevents admin app from starting up
        from django.contrib.messages.storage.fallback import FallbackStorage

        request = RequestFactory().post('/fake_path', data={'dry_mode': 'true'})
        view = setup_log_view(self.view(), request, guid=self.registration._id)
        assert self.registration.archive_job.status == 'INITIATED'

        # django.contrib.messages has a bug which effects unittests
        # more info here -> https://code.djangoproject.com/ticket/17971
        setattr(request, 'session', 'session')
        messages = FallbackStorage(request)
        setattr(request, '_messages', messages)

        view.post(request)

        assert self.registration.archive_job.status == 'INITIATED'


class TestRemoveStuckRegistrationsView(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserFactory()
        self.registration = RegistrationFactory(creator=self.user, archive=True)
        # Make the registration "stuck"
        archive_job = self.registration.archive_job
        archive_job.datetime_initiated = (
            timezone.now() - settings.ARCHIVE_TIMEOUT_TIMEDELTA - dt.timedelta(hours=1)
        )
        archive_job.save()
        self.registration.save()
        self.view = RemoveStuckRegistrationsView
        self.request = RequestFactory().post('/fake_path')

    def test_get_object(self):
        view = RemoveStuckRegistrationsView()
        view = setup_log_view(view, self.request, guid=self.registration._id)

        assert self.registration == view.get_object()

    def test_remove_stuck_registration(self):
        # Prevents circular import that prevents admin app from starting up
        from django.contrib.messages.storage.fallback import FallbackStorage
        view = RemoveStuckRegistrationsView()
        view = setup_log_view(view, self.request, guid=self.registration._id)

        # django.contrib.messages has a bug which effects unittests
        # more info here -> https://code.djangoproject.com/ticket/17971
        setattr(self.request, 'session', 'session')
        messages = FallbackStorage(self.request)
        setattr(self.request, '_messages', messages)

        view.post(self.request)

        self.registration.refresh_from_db()
        assert self.registration.is_deleted
        assert self.registration.deleted is not None

    def test_remove_stuck_registration_with_an_addon(self):
        # Prevents circular import that prevents admin app from starting up
        from django.contrib.messages.storage.fallback import FallbackStorage
        self.registration.add_addon('github', auth=Auth(self.user))
        view = RemoveStuckRegistrationsView()
        view = setup_log_view(view, self.request, guid=self.registration._id)
        setattr(self.request, 'session', 'session')
        messages = FallbackStorage(self.request)
        setattr(self.request, '_messages', messages)
        view.post(self.request)
        self.registration.refresh_from_db()
        assert self.registration.is_deleted
        assert self.registration.deleted is not None


class TestApprovalBacklogListView(AdminTestCase):

    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.node = ProjectFactory(creator=self.user)
        self.request = RequestFactory().post('/fake_path')
        self.view = setup_log_view(ApprovalBacklogListView(), self.request)

    def request_approval(self, timedelta, should_display=False):
        now = timezone.now()
        RegistrationApprovalFactory(
            initiation_date=now + timedelta,
            end_date=now + timedelta + REGISTRATION_APPROVAL_TIME
        )
        res = self.view.get(self.request)
        is_displayed_in_queryset = res.context_data['queryset'].exists()
        assert is_displayed_in_queryset is should_display

    def test_not_expired_approvals_are_shown(self):
        # we show all approvals in admin if now <= end_date (approval did not expire)
        # as end_date = initiation_date + REGISTRATION_APPROVAL_TIME
        self.request_approval(timezone.timedelta(days=-3), should_display=False)
        self.request_approval(timezone.timedelta(days=-2), should_display=False)
        self.request_approval(timezone.timedelta(days=-1, hours=-23, minutes=-59), should_display=True)
        self.request_approval(timezone.timedelta(days=-1, hours=-23, minutes=-59, seconds=59), should_display=True)
        self.request_approval(timezone.timedelta(days=-1), should_display=True)
        self.request_approval(timezone.timedelta(minutes=-15), should_display=True)
        self.request_approval(timezone.timedelta(minutes=15), should_display=True)
        self.request_approval(timezone.timedelta(days=1), should_display=True)
        self.request_approval(timezone.timedelta(days=1, hours=23, minutes=59), should_display=True)
        self.request_approval(timezone.timedelta(days=2), should_display=True)
        self.request_approval(timezone.timedelta(days=3), should_display=True)


class TestConfirmApproveBacklogView(AdminTestCase):

    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.node = ProjectFactory(creator=self.user)

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_request_approval_is_approved(self):
        now = timezone.now()
        self.approval = RegistrationApprovalFactory(
            initiation_date=now - timezone.timedelta(days=1),
            end_date=now + timezone.timedelta(days=1)
        )
        assert RegistrationApproval.objects.first().state == RegistrationApproval.UNAPPROVED
        request = RequestFactory().post('/fake_path', data={f'{self.approval._id}': '[on]'})
        view = setup_log_view(ConfirmApproveBacklogView(), request)
        view.post(request)
        assert RegistrationApproval.objects.first().state == RegistrationApproval.APPROVED


class TestRegistrationRevertToDraft(AdminTestCase):

    def _add_contributor(self, registration, permission, contributor):
        registration.add_contributor(
            contributor,
            permissions=permission,
            auth=self.auth,
            save=True
        )

    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.auth = Auth(self.user)
        self.node = ProjectFactory(creator=self.user)

        self.contr1 = UserFactory()
        self.contr2 = UserFactory()
        self.contr3 = UserFactory()

        pre_moderation_draft = DraftRegistrationFactory(
            title='pre-moderation-registration',
            description='some description',
            registration_schema=get_default_metaschema(),
            provider=RegistrationProviderFactory(reviews_workflow='pre-moderation'),
            creator=self.user
        )
        pre_moderation_draft.subjects.add(SubjectFactory())
        self._add_contributor(pre_moderation_draft, permissions.ADMIN, self.contr1)
        self._add_contributor(pre_moderation_draft, permissions.ADMIN, self.contr2)
        self._add_contributor(pre_moderation_draft, permissions.ADMIN, self.contr3)
        pre_moderation_draft.register(auth=self.auth, save=True)
        self.pre_moderation_registration = pre_moderation_draft.registered_node

        post_moderation_draft = DraftRegistrationFactory(
            title='post-moderation-registration',
            description='some description',
            registration_schema=get_default_metaschema(),
            provider=RegistrationProviderFactory(reviews_workflow='post-moderation'),
            creator=self.user
        )
        post_moderation_draft.subjects.add(SubjectFactory())
        self._add_contributor(post_moderation_draft, permissions.ADMIN, self.contr1)
        self._add_contributor(post_moderation_draft, permissions.ADMIN, self.contr2)
        self._add_contributor(post_moderation_draft, permissions.ADMIN, self.contr3)
        post_moderation_draft.register(auth=self.auth, save=True)
        self.post_moderation_registration = post_moderation_draft.registered_node

        self.no_moderation_draft = DraftRegistrationFactory(
            title='no-moderation-registration',
            description='some description',
            registration_schema=get_default_metaschema(),
            creator=self.user
        )
        self.no_moderation_draft.subjects.add(SubjectFactory())
        self._add_contributor(self.no_moderation_draft, permissions.ADMIN, self.contr1)
        self._add_contributor(self.no_moderation_draft, permissions.ADMIN, self.contr2)
        self._add_contributor(self.no_moderation_draft, permissions.ADMIN, self.contr3)
        self.no_moderation_draft.add_tag('tag1', auth=self.auth, save=True)
        self.no_moderation_draft.add_tag('tag2', auth=self.auth, save=True)
        self.no_moderation_draft.register(auth=self.auth, save=True)
        self.registration = self.no_moderation_draft.registered_node

    def get_current_version(self, registration):
        return registration.schema_responses.order_by('-created').first()

    def create_new_version(self, registration, justification=None):
        SchemaResponse.create_from_previous_response(
            initiator=registration.creator,
            previous_response=self.get_current_version(registration),
            justification=justification or 'new update'
        )

    def approve_version(self, version):
        version.approvals_state_machine.set_state(ApprovalStates.APPROVED)
        version.save()

    def test_cannot_revert_updated_and_approved_registration_new_version(self):
        self.approve_version(self.get_current_version(self.registration))
        with capture_notifications():
            self.create_new_version(self.registration)
        self.approve_version(self.get_current_version(self.registration))

        # registration has a few versions including the root
        assert self.registration.schema_responses.count() == 2
        with self.assertRaisesMessage(NodeStateError, 'Registration has an approved update thus cannot be reverted to draft'):
            self.registration.to_draft()

    def test_cannot_revert_approved_by_moderator_registration_in_pre_moderation(self):
        self.pre_moderation_registration.moderation_state = RegistrationModerationStates.ACCEPTED.db_name
        self.pre_moderation_registration.save()

        with self.assertRaisesMessage(NodeStateError, 'Registration was approved by moderator thus cannot be reverted to draft'):
            self.pre_moderation_registration.to_draft()

    def test_cannot_revert_approved_by_moderator_registration_in_post_moderation(self):
        self.post_moderation_registration.moderation_state = RegistrationModerationStates.ACCEPTED.db_name
        self.post_moderation_registration.save()

        with self.assertRaisesMessage(NodeStateError, 'Registration was approved by moderator thus cannot be reverted to draft'):
            self.post_moderation_registration.to_draft()

    def test_cannot_revert_registration_with_minted_doi(self):
        self.registration.set_identifier_value('doi', value='some_doi')
        with self.assertRaisesMessage(ValidationError, 'Registration with minted DOI cannot be reverted to draft state'):
            self.registration.to_draft()

    def test_cannot_revert_registration_after_some_updates_but_allow_updates_is_false(self):
        # registration provider has allow_updates attribute that either allows users update registration or not
        # so if user created a new version while allow_updates=True and this attribute was updated to False
        # we still consider this registration as updated

        self.registration.provider.allow_updates = True
        self.registration.provider.save()

        assert self.registration.provider.allow_updates

        self.approve_version(self.get_current_version(self.registration))
        with capture_notifications():
            self.create_new_version(self.registration)
        self.approve_version(self.get_current_version(self.registration))

        self.registration.provider.allow_updates = False
        self.registration.provider.save()

        with self.assertRaisesMessage(NodeStateError, 'Registration has an approved update thus cannot be reverted to draft'):
            self.registration.to_draft()

    def test_cannot_revert_previous_registration_without_draft(self):
        self.approve_version(self.get_current_version(self.registration))

        # revert the initial registration
        self.registration.to_draft()

        # re-register draft so that it's another registration
        self.no_moderation_draft.register(auth=self.auth, save=True)

        assert self.registration.draft is None

        # revert the initial registration again without draft
        with self.assertRaisesMessage(ValueError, 'This registration has not draft'):
            self.registration.to_draft()

    def test_can_revert_registration_without_updates_to_draft(self):
        self.approve_version(self.get_current_version(self.registration))
        from_draft = self.registration.draft
        assert from_draft.deleted is None
        assert from_draft.registered_node == self.registration

        self.registration.to_draft()
        from_draft.reload()

        # draft instance isn't linked to the registered version
        assert from_draft.registered_node is None
        assert from_draft.deleted is None
        # registration is deleted
        assert self.registration.deleted is not None

    def test_can_revert_registration_with_unapproved_update_to_draft(self):
        self.approve_version(self.get_current_version(self.registration))
        with capture_notifications():
            self.create_new_version(self.registration)
        from_draft = self.registration.draft

        latest_version = self.registration.schema_responses.first()
        assert latest_version.reviews_state == ApprovalStates.IN_PROGRESS.db_name

        self.registration.to_draft()
        from_draft.reload()

        assert from_draft.deleted is None
        assert from_draft.registered_node is None

    def test_all_previous_data_is_restored_after_reversion(self):
        self.approve_version(self.get_current_version(self.registration))

        draft = DraftRegistration.objects.get(registered_node=self.registration)

        assert draft.title == 'no-moderation-registration'
        assert draft.description == 'some description'
        assert draft.registration_schema == get_default_metaschema()
        assert draft.creator == self.user
        # 3 contributors + creator by default
        assert draft.contributors.count() == 4
        assert draft.tags.count() == 2

        self.registration.to_draft()
        draft.reload()
        self.registration.reload()

        assert draft.registered_node is None
        assert self.registration.deleted is not None
        assert draft.title == 'no-moderation-registration'
        assert draft.description == 'some description'
        assert draft.registration_schema == get_default_metaschema()
        assert draft.creator == self.user
        assert draft.contributors.count() == 4
        assert draft.tags.count() == 2

    def test_contributors_approvals_are_reset_after_reversion(self):
        contributors = self.pre_moderation_registration.contributors.all()
        for contributor in contributors:
            self.pre_moderation_registration.require_approval(contributor)

        assert self.pre_moderation_registration.sanction.approval_stage is ApprovalStates.UNAPPROVED
        with capture_notifications():
            for contributor in contributors:
                self.pre_moderation_registration.sanction.approve(
                    user=contributor,
                    token=self.pre_moderation_registration.sanction.approval_state[contributor._id]['approval_token']
                )
                assert self.pre_moderation_registration.sanction.approval_state[contributor._id]['has_approved'] is True

        self.approve_version(self.get_current_version(self.pre_moderation_registration))

        assert self.pre_moderation_registration.draft
        assert self.pre_moderation_registration.sanction.approval_stage is ApprovalStates.PENDING_MODERATION

        draft = self.pre_moderation_registration.draft
        self.pre_moderation_registration.to_draft()
        draft.reload()

        # the original has no changes but deleted
        assert self.pre_moderation_registration.sanction.approval_stage is ApprovalStates.PENDING_MODERATION
        assert self.pre_moderation_registration.deleted is not None

        # it's unattached from its draft
        assert draft.registered_node is None

        # draft version is shown and registered again
        draft.register(auth=self.auth, save=True)
        recreated_registration = draft.registered_node

        # ask approvals as it's pre-moderation
        contributors = recreated_registration.contributors.all()
        for contributor in contributors:
            recreated_registration.require_approval(contributor)

        # the new version should have reset approvals and unapproved state
        recreated_registration.sanction.approval_stage is ApprovalStates.UNAPPROVED

        for contributor in contributors:
            recreated_registration.sanction.approval_state[contributor._id]['has_approved'] is False

    def test_revert_node_based_registration(self):
        project = ProjectFactory(
            title='node',
            description='description',
            creator=self.user
        )
        pre_moderation_draft = DraftRegistrationFactory(branched_from=project)
        self._add_contributor(pre_moderation_draft, permissions.ADMIN, self.contr1)
        self._add_contributor(pre_moderation_draft, permissions.ADMIN, self.contr2)
        self._add_contributor(pre_moderation_draft, permissions.ADMIN, self.contr3)
        pre_moderation_draft.subjects.add(SubjectFactory())
        pre_moderation_draft.register(auth=self.auth, save=True)
        pre_moderation_registration = pre_moderation_draft.registered_node

        assert pre_moderation_registration.branched_from_node
        assert pre_moderation_draft.registered_node is not None

        pre_moderation_registration.to_draft()
        pre_moderation_draft.reload()

        assert pre_moderation_draft.registered_node is None
        assert pre_moderation_draft.title == 'node'
        assert pre_moderation_draft.description == 'description'

    def test_can_revert_embargo_registration_to_draft(self):
        self.no_moderation_draft = DraftRegistrationFactory(
            title='embargo-registration',
            description='some description',
            registration_schema=get_default_metaschema(),
            creator=self.user
        )
        self.no_moderation_draft.subjects.add(SubjectFactory())
        self.no_moderation_draft.register(auth=self.auth, save=True)
        self.registration = self.no_moderation_draft.registered_node

        # embargo is created when draft registration is registered, so it's possible to do that for
        # registration only
        self.registration._initiate_embargo(
            user=self.user,
            end_date=timezone.now() + datetime.timedelta(days=3)
        )

        assert isinstance(self.registration.sanction, Embargo)

        self.registration.to_draft()
        self.registration.reload()

        # re-register draft, thus no embargo should be present
        self.no_moderation_draft.register(auth=self.auth, save=True)
        self.registration = self.no_moderation_draft.registered_node

        assert self.registration.sanction is None

    def test_embargo_is_reset_after_reversion(self):
        self.no_moderation_draft = DraftRegistrationFactory(
            title='embargo-registration',
            description='some description',
            registration_schema=get_default_metaschema(),
            creator=self.user
        )
        self.no_moderation_draft.subjects.add(SubjectFactory())
        self.no_moderation_draft.register(auth=self.auth, save=True)
        self.registration = self.no_moderation_draft.registered_node

        self.registration._initiate_embargo(
            user=self.user,
            end_date=timezone.now() + datetime.timedelta(days=3)
        )

        assert isinstance(self.registration.sanction, Embargo)

        self.registration.sanction.approvals_machine.set_state(ApprovalStates.COMPLETED)
        assert self.registration.sanction.approvals_machine.get_current_state()._name == ApprovalStates.COMPLETED

        self.registration.to_draft()
        self.registration.reload()

        # re-register draft, thus no embargo should be present
        self.no_moderation_draft.register(auth=self.auth, save=True)
        self.registration = self.no_moderation_draft.registered_node

        assert self.registration.sanction is None


class TestOsfStorageRegistrationFileAdd(AdminTestCase):

    def _create_file(self, instance, filename):
        return OsfStorageFile.create(
            target_object_id=instance.id,
            target_content_type=ContentType.objects.get_for_model(instance),
            path=f'/{filename}',
            name=filename,
            materialized_path=f'/{filename}'
        )

    @property
    def _view(self):
        return NodeAddOsfStorageFileView()

    def check_message(self, expected_message):
        assert expected_message == self.request._messages._queued_messages[0].message

    def setUp(self):
        super().setUp()
        self.project = ProjectFactory()
        self.project2 = ProjectFactory()
        self.registration_registered_from = RegistrationFactory(project=self.project)
        self.registration_without_registered_from = RegistrationFactory()
        self.registration_without_registered_from.registered_from = None
        self.registration_without_registered_from.save()

        self.admin_user = AuthUserFactory()
        self.request = RequestFactory().get('/fake_path')
        self.request.user = self.admin_user
        patch_messages(self.request)

    def test_no_guid_found(self):
        self.request.POST = {'file-guid': '1234'}
        view = setup_log_view(self._view, self.request, guid=self.registration_registered_from._id)
        view.post(self.request)
        self.check_message('No file found with the provided guid.')

    def test_guid_is_not_file(self):
        project = ProjectFactory()
        self.request.POST = {'file-guid': project._id}
        view = setup_log_view(self._view, self.request, guid=self.registration_registered_from._id)
        view.post(self.request)
        self.check_message('The guid provided does not correspond to a file.')

    def test_no_parent_registration(self):
        file = self._create_file(self.project, 'file.txt')
        file.save()
        file_guid = file.get_guid(create=True)
        self.request.POST = {'file-guid': file_guid._id}
        view = setup_log_view(self._view, self.request, guid=self.registration_without_registered_from._id)
        view.post(self.request)
        self.check_message('The registration does not have the parent node.')

    def test_file_is_not_attached_to_parent(self):
        file = self._create_file(self.project2, 'file.txt')
        file.save()
        file_guid = file.get_guid(create=True)
        self.request.POST = {'file-guid': file_guid._id}
        view = setup_log_view(self._view, self.request, guid=self.registration_registered_from._id)
        view.post(self.request)
        self.check_message('The file with the provided guid is not part of the parent node.')

    def test_file_is_added_to_registration_osfstorage(self):
        file = self._create_file(self.project, 'file.txt')
        file.save()
        file_guid = file.get_guid(create=True)
        self.request.POST = {'file-guid': file_guid._id}
        registration_osfstorage = self.registration_registered_from.get_addon('osfstorage')
        # create archive folder for a registration
        registration_osfstorage.get_root()._create_child(name=registration_osfstorage.archive_folder_name, kind=Folder)
        view = setup_log_view(self._view, self.request, guid=self.registration_registered_from._id)
        view.post(self.request)

        # check that file is added to registration osfstorage under archive folder
        assert registration_osfstorage.get_root().children.get(
            name=registration_osfstorage.archive_folder_name
        ).children.filter(name=file.name).exists()
        log = self.registration_registered_from.logs.filter(
            action=NodeLog.FILE_ADDED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)


class TestOsfStorageRegistrationFileRemove(AdminTestCase):

    def _create_file(self, instance, filename):
        return OsfStorageFile.create(
            target_object_id=instance.id,
            target_content_type=ContentType.objects.get_for_model(instance),
            path=f'/{filename}',
            name=filename,
            materialized_path=f'/{filename}'
        )

    @property
    def _view(self):
        return NodeRemoveOsfStorageFileView()

    def check_message(self, expected_message):
        assert expected_message == self.request._messages._queued_messages[0].message

    def setUp(self):
        super().setUp()
        self.project = ProjectFactory()
        self.registration_registered_from = RegistrationFactory(project=self.project)

        self.admin_user = AuthUserFactory()
        self.request = RequestFactory().get('/fake_path')
        self.request.user = self.admin_user
        patch_messages(self.request)

    def test_no_guid_found(self):
        self.request.POST = {'file-guid': '1234'}
        view = setup_log_view(self._view, self.request, guid=self.registration_registered_from._id)
        view.post(self.request)
        self.check_message('No file found with the provided guid.')

    def test_guid_is_not_file(self):
        project = ProjectFactory()
        self.request.POST = {'file-guid': project._id}
        view = setup_log_view(self._view, self.request, guid=self.registration_registered_from._id)
        view.post(self.request)
        self.check_message('The guid provided does not correspond to a file.')

    def test_file_not_attached_to_registration(self):
        file = self._create_file(self.project, 'file2.txt')
        file.save()
        file_guid = file.get_guid(create=True)

        self.request.POST = {'file-guid': file_guid._id}
        view = setup_log_view(self._view, self.request, guid=self.registration_registered_from._id)
        view.post(self.request)
        self.check_message('The file with the provided guid is not part of the registration.')

    def test_file_is_removed_from_registration_osfstorage(self):
        file = self._create_file(self.project, 'file2.txt')
        file.save()
        file_guid = file.get_guid(create=True)

        # create archive folder for a registration
        registration_osfstorage = self.registration_registered_from.get_addon('osfstorage')
        registration_osfstorage.get_root()._create_child(name=registration_osfstorage.archive_folder_name, kind=Folder)

        # add file to osfstorage
        self.request.POST = {'file-guid': file_guid._id}
        view = setup_log_view(NodeAddOsfStorageFileView(), self.request, guid=self.registration_registered_from._id)
        view.post(self.request)

        # file exists in archive folder
        assert registration_osfstorage.get_root().children.get(
            name=registration_osfstorage.archive_folder_name
        ).children.filter(name=file.name).exists()
        # file exists but with different guid
        registration_file = self.registration_registered_from.files.get(name=file.name)
        registration_file.get_guid(create=True)

        # delete this file with different guid
        self.request.POST = {'file-guid': registration_file.guids.first()._id}
        view = setup_log_view(NodeRemoveOsfStorageFileView(), self.request, guid=self.registration_registered_from._id)
        view.post(self.request)
        # check that file is removed from registration osfstorage
        assert not registration_osfstorage.get_root().children.get(
            name=registration_osfstorage.archive_folder_name
        ).children.exists()
        assert not self.registration_registered_from.files.exists()
        remove_log = self.registration_registered_from.logs.filter(
            action=NodeLog.FILE_REMOVED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(remove_log, self.admin_user)


class TestNodeMakePrivate(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = AuthUserFactory()
        self.node = ProjectFactory(is_public=True)
        self.request = RequestFactory().post('/fake_path')
        self.request.user = self.admin_user

    def test_make_private(self):
        view = setup_log_view(NodeMakePrivate(), self.request, guid=self.node._id)
        view.post(self.request)
        self.node.refresh_from_db()
        assert self.node.is_public is False
        log = self.node.logs.filter(
            action=NodeLog.MADE_PRIVATE,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)


class TestNodeMakePublic(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = AuthUserFactory()
        self.node = ProjectFactory(is_public=False)
        self.request = RequestFactory().post('/fake_path')
        self.request.user = self.admin_user

    def test_make_public(self):
        view = setup_log_view(NodeMakePublic(), self.request, guid=self.node._id)
        view.post(self.request)
        self.node.refresh_from_db()
        assert self.node.is_public is True
        log = self.node.logs.filter(
            action=NodeLog.MADE_PUBLIC,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)


class TestNodeResyncDataCite(AdminTestCase):

    def setUp(self):
        super().setUp()
        registration = RegistrationFactory(is_public=True)
        self.component = RegistrationFactory(
            parent=registration,
            project=ProjectFactory(parent=registration.registered_from),
            is_public=True,
        )
        self.doi = settings.DOI_FORMAT.format(prefix=settings.DATACITE_PREFIX, guid=self.component._id)

    def resync(self, **client_attrs):
        """Press the button with a fake DataCite client. Returns the client and the shown message."""
        client = mock.Mock(**client_attrs)
        request = RequestFactory().post('/fake_path')
        request.user = AuthUserFactory()
        patch_messages(request)
        view = setup_view(NodeResyncDataCiteView(), request, guid=self.component._id)
        with mock.patch('osf.models.AbstractNode.get_doi_client', return_value=client):
            response = view.post(request)
        assert response.status_code == 302
        message, = request._messages._queued_messages
        return client, message

    def test_saves_created_doi(self):
        assert not self.component.identifiers.exists()

        client, message = self.resync(**{'create_identifier.return_value': {'doi': self.doi}})

        client.create_identifier.assert_called_once_with(self.component, 'doi')
        assert self.component.identifiers.get().value == self.doi
        assert message.level_tag == 'success'
        assert self.doi in message.message

    def test_fills_embargo_placeholder(self):
        self.component.set_identifier_value('doi')
        placeholder = self.component.identifiers.get()
        assert placeholder.value == ''

        self.resync(**{'create_identifier.return_value': {'doi': self.doi}})

        assert self.component.identifiers.get() == placeholder
        assert self.component.get_identifier_value('doi') == self.doi

    def test_updates_existing_doi(self):
        self.component.set_identifier_value('doi', '10.1234/existing')

        client, message = self.resync()

        client.update_identifier.assert_called_once_with(self.component, 'doi')
        client.create_identifier.assert_not_called()
        assert self.component.identifiers.get().value == '10.1234/existing'
        assert message.level_tag == 'success'

    def test_datacite_error_is_shown(self):
        _, message = self.resync(**{'create_identifier.side_effect': ConnectionError('DataCite unavailable')})

        assert not self.component.identifiers.exists()
        assert message.level_tag == 'error'
        assert 'DataCite unavailable' in message.message

    def test_private_registration_gets_no_doi(self):
        self.component.is_public = False
        self.component.save()

        client, message = self.resync()

        assert not client.mock_calls
        assert not self.component.identifiers.exists()
        assert message.level_tag == 'error'


class TestNodeUpdatePermissions(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = AuthUserFactory()
        self.node = ProjectFactory(creator=self.admin_user)
        self.other_admin = AuthUserFactory()
        self.node.add_contributor(self.other_admin, permissions=permissions.ADMIN)
        self.node.save()
        self.request = RequestFactory().post('/fake_path')
        patch_messages(self.request)
        self.request.user = self.admin_user

    def test_update_permissions(self):
        # Form must include at least one admin permission or the view rejects the POST.
        self.request.POST = {
            'updated-permissions': [
                f'{self.admin_user._id}-{permissions.ADMIN}',
                f'{self.other_admin._id}-{permissions.READ}',
            ],
        }
        view = setup_log_view(NodeUpdatePermissionsView(), self.request, guid=self.node._id)
        view.post(self.request)
        log = self.node.logs.filter(
            action=NodeLog.PERMISSIONS_UPDATED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)
        assert log.params['contributors'] == {
            self.admin_user._id: permissions.ADMIN,
            self.other_admin._id: permissions.READ,
        }

    def test_add_contributor(self):
        new_user = AuthUserFactory()
        self.request.POST = {
            'updated-permissions': [f'{self.admin_user._id}-{permissions.ADMIN}'],
            'new-emails': [new_user.emails.first().address],
            'new-permissions': [permissions.READ],
        }
        view = setup_log_view(NodeUpdatePermissionsView(), self.request, guid=self.node._id)
        view.post(self.request)
        log = self.node.logs.filter(
            action=NodeLog.CONTRIB_ADDED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)
        assert log.params['contributors'] == [new_user._id]


class TestRegistrationUpdateDate(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = AuthUserFactory()
        self.registration = RegistrationFactory()
        self.request = RequestFactory().post('/fake_path')
        patch_messages(self.request)
        self.request.user = self.admin_user

    def test_update_registration_date(self):
        new_date = (timezone.now() - datetime.timedelta(days=30)).replace(microsecond=0)
        self.request.POST = {'registered_date': new_date.strftime('%Y-%m-%d %H:%M:%S')}
        view = setup_log_view(RegistrationUpdateDateView(), self.request, guid=self.registration._id)
        view.post(self.request)
        self.registration.refresh_from_db()
        assert self.registration.registered_date == new_date
        log = self.registration.logs.filter(
            action=NodeLog.REGISTRATION_DATE_UPDATED,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
        ).latest('date')
        assert_support_attributed_log(log, self.admin_user)


class TestEmbargoReportView(AdminTestCase):

    def setUp(self):
        super().setUp()
        self.request = RequestFactory().get('/nodes/embargo_report/')
        self.view = setup_log_view(EmbargoReportView(), self.request)

    def test_pending_past_activation_window_in_report(self):
        embargo = EmbargoFactory(approve=False)
        embargo.initiation_date = timezone.now() - EMBARGO_PENDING_TIME - timezone.timedelta(days=1)
        embargo.save()

        context = self.view.get_context_data()
        assert embargo in context['pending_page']

    def test_recent_pending_embargo_excluded(self):
        embargo = EmbargoFactory(approve=False)
        embargo.initiation_date = timezone.now()
        embargo.save()

        context = self.view.get_context_data()
        assert embargo not in context['pending_page']

    def test_active_past_end_date_in_report(self):
        embargo = EmbargoFactory(
            approve=True,
            end_date=timezone.now() - timezone.timedelta(days=1),
        )
        embargo.state = Sanction.APPROVED
        embargo.save()

        context = self.view.get_context_data()
        assert embargo in context['overdue_page']

    def test_active_upcoming_in_report(self):
        embargo = EmbargoFactory(
            approve=True,
            end_date=timezone.now() + timezone.timedelta(days=30),
        )
        embargo.state = Sanction.APPROVED
        embargo.save()

        context = self.view.get_context_data()
        assert embargo in context['upcoming_page']

    def test_deleted_registration_embargo_excluded(self):
        embargo = EmbargoFactory(
            approve=True,
            end_date=timezone.now() - timezone.timedelta(days=1),
        )
        embargo.state = Sanction.APPROVED
        embargo.save()
        registration = embargo.registrations.first()
        registration.is_deleted = True
        registration.save()

        context = self.view.get_context_data()
        assert embargo not in context['overdue_page']

    def test_stuck_completed_in_report(self):
        embargo = EmbargoFactory(
            approve=True,
            end_date=timezone.now() - timezone.timedelta(days=1),
        )
        embargo.state = Sanction.COMPLETED
        embargo.save()
        registration = embargo.registrations.first()
        registration.is_public = False
        registration.save()

        context = self.view.get_context_data()
        assert embargo in context['stuck_completed_page']
        assert embargo not in context['overdue_page']

    def test_public_completed_embargo_excluded_from_stuck_completed(self):
        embargo = EmbargoFactory(
            approve=True,
            end_date=timezone.now() - timezone.timedelta(days=1),
        )
        embargo.state = Sanction.COMPLETED
        embargo.save()
        registration = embargo.registrations.first()
        registration.is_public = True
        registration.save()

        context = self.view.get_context_data()
        assert embargo not in context['stuck_completed_page']


def post_to_registration_view(view_class, registration, user, data=None):
    request = RequestFactory().post('/fake_path', data or {})
    patch_messages(request)
    request.user = user
    view = setup_log_view(view_class(), request, guid=registration._id)
    view.post(request)
    registration.refresh_from_db()


def create_registration_with_component():
    project = ProjectFactory(is_public=True)
    NodeFactory(parent=project, is_public=True)
    registration = RegistrationFactory(project=project, is_public=True)
    component = registration._nodes.first()
    component.is_public = True
    component.save()
    registration.update_moderation_state()
    component.refresh_from_db()
    return registration, component


class TestRegistrationWithdraw(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = AuthUserFactory()
        self.registration = RegistrationFactory(is_public=True)
        self.registration.update_moderation_state()

    def test_withdraw_accepted_registration(self):
        post_to_registration_view(
            RegistrationWithdrawView, self.registration, self.admin_user, {'justification': 'Does not meet the standards.'},
        )
        assert self.registration.moderation_state == RegistrationModerationStates.WITHDRAWN.db_name
        assert self.registration.is_retracted
        assert self.registration.is_public
        retraction = self.registration.retraction
        assert retraction.is_approved
        assert retraction.justification == 'Does not meet the standards.'
        assert retraction.initiated_by is None
        assert retraction.date_retracted is not None
        log = self.registration.registered_from.logs.filter(action=NodeLog.RETRACTION_APPROVED).latest('date')
        assert_support_attributed_log(log, self.admin_user)
        assert log.params['retraction_id'] == retraction._id
        assert AdminLogEntry.objects.filter(object_id=self.registration.pk, action_flag=REGISTRATION_WITHDRAWN).exists()

    def test_withdraw_without_justification(self):
        post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user)
        assert self.registration.moderation_state == RegistrationModerationStates.WITHDRAWN.db_name
        assert self.registration.retraction.justification is None

    def test_withdraw_does_not_send_notifications(self):
        with capture_notifications(expect_none=True):
            post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user)
        assert self.registration.moderation_state == RegistrationModerationStates.WITHDRAWN.db_name

    def test_withdraw_includes_components(self):
        registration, component = create_registration_with_component()
        post_to_registration_view(RegistrationWithdrawView, registration, self.admin_user)
        component.refresh_from_db()
        assert component.moderation_state == RegistrationModerationStates.WITHDRAWN.db_name
        assert component.is_retracted

    def test_cannot_withdraw_registration_that_is_not_accepted(self):
        self.registration.moderation_state = RegistrationModerationStates.EMBARGO.db_name
        self.registration.save()
        post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user)
        assert self.registration.moderation_state == RegistrationModerationStates.EMBARGO.db_name
        assert self.registration.retraction is None

    def test_cannot_withdraw_component(self):
        registration, component = create_registration_with_component()
        post_to_registration_view(RegistrationWithdrawView, component, self.admin_user)
        registration.refresh_from_db()
        assert component.moderation_state == RegistrationModerationStates.ACCEPTED.db_name
        assert registration.retraction is None

    def test_cannot_withdraw_with_too_long_justification(self):
        post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user, {'justification': 'a' * 2049})
        assert self.registration.moderation_state == RegistrationModerationStates.ACCEPTED.db_name
        assert self.registration.retraction is None

    def test_withdraw_requires_permission(self):
        request = RequestFactory().post('/fake_path')
        request.user = AuthUserFactory()
        with pytest.raises(PermissionDenied):
            RegistrationWithdrawView.as_view()(request, guid=self.registration._id)


class TestRegistrationUnwithdraw(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = AuthUserFactory()
        self.registration = RegistrationFactory(is_public=True)
        self.registration.update_moderation_state()

    def test_unwithdraw_registration_withdrawn_in_admin(self):
        post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user)
        retraction = self.registration.retraction
        post_to_registration_view(RegistrationUnwithdrawView, self.registration, self.admin_user)
        assert self.registration.moderation_state == RegistrationModerationStates.ACCEPTED.db_name
        assert self.registration.retraction is None
        assert not self.registration.is_retracted
        assert self.registration.is_public
        log = self.registration.registered_from.logs.filter(action=NodeLog.RETRACTION_CANCELLED).latest('date')
        assert_support_attributed_log(log, self.admin_user)
        assert log.params['retraction_id'] == retraction._id
        assert AdminLogEntry.objects.filter(object_id=self.registration.pk, action_flag=REGISTRATION_UNWITHDRAWN).exists()

    def test_unwithdraw_registration_withdrawn_by_contributors(self):
        WithdrawnRegistrationFactory(registration=self.registration, justification='Withdrawn by mistake')
        self.registration.refresh_from_db()
        assert self.registration.moderation_state == RegistrationModerationStates.WITHDRAWN.db_name
        post_to_registration_view(RegistrationUnwithdrawView, self.registration, self.admin_user)
        assert self.registration.moderation_state == RegistrationModerationStates.ACCEPTED.db_name
        assert not self.registration.is_retracted
        assert self.registration.withdrawal_justification is None

    def test_unwithdraw_includes_components(self):
        registration, component = create_registration_with_component()
        post_to_registration_view(RegistrationWithdrawView, registration, self.admin_user)
        post_to_registration_view(RegistrationUnwithdrawView, registration, self.admin_user)
        component.refresh_from_db()
        assert component.moderation_state == RegistrationModerationStates.ACCEPTED.db_name
        assert not component.is_retracted

    def test_cannot_unwithdraw_registration_that_is_not_withdrawn(self):
        post_to_registration_view(RegistrationUnwithdrawView, self.registration, self.admin_user)
        assert self.registration.moderation_state == RegistrationModerationStates.ACCEPTED.db_name
        assert not AdminLogEntry.objects.filter(object_id=self.registration.pk, action_flag=REGISTRATION_UNWITHDRAWN).exists()

    def test_can_withdraw_again_after_unwithdraw(self):
        post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user)
        first_retraction = self.registration.retraction
        post_to_registration_view(RegistrationUnwithdrawView, self.registration, self.admin_user)
        post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user, {'justification': 'Requested again'})
        assert self.registration.moderation_state == RegistrationModerationStates.WITHDRAWN.db_name
        assert self.registration.retraction != first_retraction
        assert self.registration.retraction.is_approved

    def test_contributor_can_request_withdrawal_after_unwithdraw(self):
        post_to_registration_view(RegistrationWithdrawView, self.registration, self.admin_user)
        post_to_registration_view(RegistrationUnwithdrawView, self.registration, self.admin_user)
        with capture_notifications(allow_none=True):
            self.registration.retract_registration(self.registration.creator, 'Requested again')
        assert self.registration.is_pending_retraction

    def test_unwithdraw_requires_permission(self):
        request = RequestFactory().post('/fake_path')
        request.user = AuthUserFactory()
        with pytest.raises(PermissionDenied):
            RegistrationUnwithdrawView.as_view()(request, guid=self.registration._id)
