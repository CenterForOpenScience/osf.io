import logging
from datetime import datetime
from enum import Enum

import pytz
from django.db import transaction
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import F, Case, When, IntegerField, Prefetch
from django.http import HttpResponse
from django.shortcuts import redirect, reverse, get_object_or_404
from django.urls import NoReverseMatch
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.generic import (
    View,
    FormView,
    ListView,
    TemplateView
)
from django.core.paginator import Paginator, InvalidPage

from admin.base.forms import GuidForm
from admin.base.utils import change_embargo_date
from admin.base.views import GuidView
from admin.nodes.forms import AddSystemTagForm, RegistrationDateForm
from admin.notifications.views import delete_selected_notifications
from addons.osfstorage.models import OsfStorageFolder
from api.caching.tasks import update_storage_usage_cache
from api.share.utils import update_share
from framework import status
from osf.exceptions import NodeStateError, RegistrationStuckError
from osf.management.commands.change_node_region import _update_schema_meta
from osf.models import (
    Guid,
    OSFUser,
    NodeLog,
    AbstractNode,
    Registration,
    RegistrationProvider,
    RegistrationApproval,
    Retraction,
    SpamStatus,
    TrashedFile
)
from osf.models.sanctions import Embargo
from osf.models.admin_log_entry import (
    update_admin_log,
    NODE_REMOVED,
    NODE_RESTORED,
    CONTRIBUTOR_REMOVED,
    CONFIRM_SPAM,
    CONFIRM_HAM,
    UNFLAG_SPAM,
    REINDEX_SHARE,
    REINDEX_ELASTIC,
    REGISTRATION_WITHDRAWN,
    REGISTRATION_UNWITHDRAWN,
)
from osf.models.files import File
from osf.utils.permissions import ADMIN, API_CONTRIBUTOR_PERMISSIONS
from osf.utils.workflows import RegistrationModerationStates
from scripts.approve_registrations import approve_past_pendings
from website import settings, search
from website.archiver.tasks import force_archive

logger = logging.getLogger(__name__)


class NodeMixin(PermissionRequiredMixin):

    def get_object(self):
        return AbstractNode.objects.filter(
            guids___id=self.kwargs['guid']
        ).annotate(
            guid=F('guids___id'),
            public_cap=Case(
                When(
                    custom_storage_usage_limit_public=None,
                    then=settings.STORAGE_LIMIT_PUBLIC,
                ),
                When(
                    custom_storage_usage_limit_public__gt=0,
                    then=F('custom_storage_usage_limit_public'),
                ),
                output_field=IntegerField()
            ),
            private_cap=Case(
                When(
                    custom_storage_usage_limit_private=None,
                    then=settings.STORAGE_LIMIT_PRIVATE,
                ),
                When(
                    custom_storage_usage_limit_private__gt=0,
                    then=F('custom_storage_usage_limit_private'),
                ),
                output_field=IntegerField()
            )
        ).get()

    def get_success_url(self):
        return reverse('nodes:node', kwargs={'guid': self.kwargs['guid']})


class RegistrationUpdateDateView(NodeMixin, View):
    permission_required = 'osf.change_node'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        form = RegistrationDateForm(request.POST)
        if form.is_valid():
            last_date = node.registered_date
            new_date = form.cleaned_data['registered_date']
            node.registered_date = new_date
            node.created = new_date
            node.save()

            params = dict(node.log_params)
            params.update({
                'last_date': str(last_date),
                'new_date': str(new_date),
            })
            node.add_log(
                action=NodeLog.REGISTRATION_DATE_UPDATED,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=params,
                log_date=timezone.now(),
                should_hide=False,
            )
            messages.success(request, 'Registration date updated successfully.')
        else:
            messages.error(request, 'Please enter a valid date.')
        return redirect(self.get_success_url())


class NodeView(NodeMixin, GuidView):
    """ Allows authorized users to view node info.
    """
    template_name = 'nodes/node.html'
    permission_required = 'osf.view_node'
    raise_exception = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        node = self.get_object()

        if isinstance(node, Registration):
            context['registration_date_form'] = RegistrationDateForm(initial={'registered_date': node.registered_date})

        children = node.get_nodes(is_node_link=False)
        # Annotate guid because django templates prohibit accessing attributes that start with underscores
        children = AbstractNode.objects.filter(
            id__in=[child.id for child in children]
        ).prefetch_related('guids').annotate(guid=F('guids___id'))
        node_files = node.files.filter(deleted__isnull=True).prefetch_related('guids').annotate(
            guid=F('guids___id')).order_by('name')[:200]
        context.update({
            'SPAM_STATUS': SpamStatus,
            'STORAGE_LIMITS': settings.StorageLimits,
            'node': node,
            # to edit contributors we should have guid as django prohibits _id usage as it starts with an underscore
            'annotated_contributors': node.contributor_set.prefetch_related('user__guids').annotate(
                guid=F('user__guids___id')),
            'children': children,
            'node_files': node_files,
            'permissions': API_CONTRIBUTOR_PERMISSIONS,
            'has_update_permission': self.request.user.has_perm('osf.change_node'),
        })

        return context


class NodeRemoveNotificationView(PermissionRequiredMixin, View):
    permission_required = 'osf.delete_notificationsubscription'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        selected_ids = request.POST.getlist('selected_notifications')
        if selected_ids:
            delete_selected_notifications(selected_ids)
            messages.success(request, 'Selected notifications were successfully deleted.')
        else:
            messages.error(request, 'No notifications selected for deletion.')

        return redirect('nodes:node', guid=kwargs.get('guid'))


class NodeUpdateModerationStateView(NodeMixin, View):
    permission_required = 'osf.change_node'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        guid = kwargs.get('guid')
        node = AbstractNode.load(guid)
        node.update_moderation_state()
        messages.success(request, 'Moderation state successfully updated.')

        return redirect('nodes:node', guid=kwargs.get('guid'))


class NodeSearchView(PermissionRequiredMixin, FormView):
    """ Allows authorized users to search for a node by it's guid.
    """
    template_name = 'nodes/search.html'
    permission_required = 'osf.view_node'
    raise_exception = True
    form_class = GuidForm
    success_url = reverse_lazy('nodes:search')

    def form_valid(self, form):
        guid = form.cleaned_data['guid']
        if guid:
            try:
                return redirect(reverse('nodes:node', kwargs={'guid': guid}))
            except NoReverseMatch as e:
                messages.error(self.request, str(e))

        return super().form_valid(form)


class NodeRemoveContributorView(NodeMixin, View):
    """ Allows authorized users to remove contributors from nodes.
    """
    permission_required = ('osf.view_node', 'osf.change_node')
    raise_exception = True

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        user = OSFUser.objects.get(id=self.kwargs.get('user_id'))
        if node.has_permission(user, ADMIN) and not node._get_admin_contributors_query(node._contributors.all(),
                                                                                       require_active=False).exclude(
                user=user).exists():
            messages.error(self.request, 'Must be at least one admin on this node.')
            return redirect(self.get_success_url())

        if node.remove_contributor(user, None, log=False, _force=True):
            update_admin_log(
                user_id=self.request.user.id,
                object_id=node.pk,
                object_repr='Contributor',
                message=f'User {user.pk} removed from {node.__class__.__name__.lower()} {node.pk}.',
                action_flag=CONTRIBUTOR_REMOVED
            )
            params = dict(node.log_params)
            params['contributors'] = [user._id]
            node.add_log(
                action=NodeLog.CONTRIB_REMOVED,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=params,
                log_date=timezone.now(),
                should_hide=False,
            )

        return redirect(self.get_success_url())


class NodeUpdatePermissionsView(NodeMixin, View):
    permission_required = ('osf.view_node', 'osf.change_node')
    raise_exception = True
    redirect_view = NodeRemoveContributorView

    def post(self, request, *args, **kwargs):
        data = dict(request.POST)
        contributor_id_to_remove = data.get('remove-user')
        resource = self.get_object()

        if contributor_id_to_remove:
            contributor_id = contributor_id_to_remove[0]
            # html renders form into form incorrectly,
            # so this view handles contributors deletion and permissions update
            return self.redirect_view(
                request=request,
                kwargs={'guid': resource.guid, 'user_id': contributor_id}
            ).post(request, user_id=contributor_id)

        new_emails_to_add = data.get('new-emails', [])
        new_permissions_to_add = data.get('new-permissions', [])

        new_permission_indexes_to_remove = []
        added_contributor_ids = []
        for email, permission in zip(new_emails_to_add, new_permissions_to_add):
            contributor_user = OSFUser.objects.filter(emails__address=email.lower()).first()
            if not contributor_user:
                new_permission_indexes_to_remove.append(new_emails_to_add.index(email))
                messages.error(self.request, f'Email {email} is not registered in OSF.')
                continue
            elif resource.is_contributor(contributor_user):
                new_permission_indexes_to_remove.append(new_emails_to_add.index(email))
                messages.error(self.request, f'User with email {email} is already a contributor.')
                continue

            resource.add_contributor_registered_or_not(
                auth=request,
                user_id=contributor_user._id,
                permissions=permission,
                notification_type=None,
                log=False,
            )
            added_contributor_ids.append(contributor_user._id)
            messages.success(self.request, f'User with email {email} was successfully added.')

        # should remove permissions of invalid emails because
        # admin can make all existing contributors non admins
        # and enter an invalid email with the only admin permission
        for permission_index in new_permission_indexes_to_remove:
            new_permissions_to_add.pop(permission_index)

        # Log support-added contributors, if any
        if added_contributor_ids:
            params = resource.log_params
            params['contributors'] = added_contributor_ids
            resource.add_log(
                action=NodeLog.CONTRIB_ADDED,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=params,
                log_date=timezone.now(),
                should_hide=False,
            )

        updated_permissions = data.get('updated-permissions', [])
        all_permissions = updated_permissions + new_permissions_to_add
        has_admin = list(filter(lambda permission: ADMIN in permission, all_permissions))
        if not has_admin:
            messages.error(self.request, 'Must be at least one admin on this node.')
            return redirect(self.get_success_url())

        permissions_changed = {}
        for contributor_permission in updated_permissions:
            guid, permission = contributor_permission.split('-')
            user = OSFUser.load(guid)
            resource.update_contributor(
                user,
                permission,
                resource.get_visible(user),
                request,
                save=True,
                skip_permission=True,
                log=False,
            )
            permissions_changed[user._id] = permission

        if permissions_changed:
            params = resource.log_params
            params['contributors'] = permissions_changed
            resource.add_log(
                action=NodeLog.PERMISSIONS_UPDATED,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=params,
                log_date=timezone.now(),
                should_hide=False,
            )

        return redirect(self.get_success_url())


class NodeDeleteView(NodeMixin, View):
    """ Allows authorized users to mark nodes as deleted.
    """
    permission_required = ('osf.view_node', 'osf.delete_node')
    raise_exception = True

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        if node.is_deleted:
            node.is_deleted = False
            node.deleted_date = None
            node.deleted = None
            update_admin_log(
                user_id=self.request.user.id,
                object_id=node.pk,
                object_repr='Node',
                message=f'Node {node.pk} restored.',
                action_flag=NODE_RESTORED
            )
            node.add_log(
                action=NodeLog.NODE_CREATED,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=dict(node.log_params),
                log_date=timezone.now(),
                should_hide=False,
            )
        else:
            node.is_deleted = True
            node.deleted = timezone.now()
            node.deleted_date = node.deleted
            update_admin_log(
                user_id=self.request.user.id,
                object_id=node.pk,
                object_repr='Node',
                message=f'Node {node.pk} removed.',
                action_flag=NODE_REMOVED
            )
            node.add_log(
                action=NodeLog.NODE_REMOVED,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=dict(node.log_params),
                log_date=timezone.now(),
                should_hide=False,
            )
        node.save()

        return redirect(self.get_success_url())


class AdminNodeLogView(NodeMixin, ListView):
    """ Allows authorized users to view node logs.
    """
    template_name = 'nodes/node_logs.html'
    paginate_by = 10
    paginate_orphans = 1
    ordering = 'date'
    permission_required = 'osf.view_node'
    raise_exception = True

    def get_queryset(self):
        return self.get_object().logs.order_by('created')

    def get_context_data(self, **kwargs):
        query_set = self.get_queryset()
        page_size = self.get_paginate_by(query_set)
        paginator, page, query_set, is_paginated = self.paginate_queryset(
            query_set, page_size)

        return {
            'logs': query_set,
            'page': page,
        }


class AdminNodeSchemaResponseView(NodeMixin, ListView):
    """ Allows authorized users to view schema response info.
    """
    template_name = 'schema_response/schema_response_list.html'
    paginate_by = 10
    paginate_orphans = 1
    ordering = 'date'
    permission_required = 'osf.view_schema_response'
    raise_exception = True

    def get_queryset(self):
        return self.get_object().schema_responses.all()

    def get_context_data(self, **kwargs):
        return {'schema_responses': self.get_queryset()}


class RegistrationListView(PermissionRequiredMixin, ListView):
    """ Allow authorized users to view the list of registrations of a node.
    """
    template_name = 'nodes/registration_list.html'
    paginate_by = 10
    paginate_orphans = 1
    ordering = 'created'
    permission_required = 'osf.view_registration'
    raise_exception = True

    def get_queryset(self):
        # Django template does not like attributes with underscores for some reason, so we annotate.
        return Registration.objects.all().annotate(guid=F('guids___id')).order_by(self.ordering)

    def get_context_data(self, **kwargs):
        query_set = self.get_queryset()
        page_size = self.get_paginate_by(query_set)
        paginator, page, query_set, is_paginated = self.paginate_queryset(query_set, page_size)
        return {
            'nodes': query_set,
            'page': page,
        }


class StuckRegistrationListView(RegistrationListView):
    """ Allows authorized users to view a list of registrations that have been archiving files for more than 24 hours.
    """

    def get_queryset(self):
        # Django template does not like attributes with underscores for some reason, so we annotate.
        return Registration.find_failed_registrations().annotate(guid=F('guids___id'))


class RegistrationBacklogListView(RegistrationListView):
    """ List view that filters by registrations the haven't been archived at archive.org/
    """

    def get_queryset(self):
        # Django template does not like attributes with underscores for some reason, so we annotate.
        return Registration.find_ia_backlog().annotate(guid=F('guids___id'))


class DoiBacklogListView(RegistrationListView):
    """ Allows authorized users to view a list of registrations that have not yet been assigned a doi.
    """

    def get_queryset(self):
        # Django template does not like attributes with underscores for some reason, so we annotate.
        return Registration.find_doi_backlog().annotate(guid=F('guids___id'))


class ApprovalBacklogListView(RegistrationListView):
    """ Allows authorized users to view a list of registrations that have not yet been approved.
    """
    template_name = 'nodes/registration_approval_list.html'
    permission_required = 'osf.view_registrationapproval'

    def get_queryset(self):
        # Django template does not like attributes with underscores for some reason, so we annotate.
        return RegistrationApproval.find_approval_backlog()

    def get_context_data(self, **kwargs):
        queryset = self.get_queryset()
        page_size = self.get_paginate_by(queryset)
        paginator, page, queryset, is_paginated = self.paginate_queryset(queryset, page_size)
        return {
            'queryset': queryset,
            'page': page,
        }


class EmbargoReportView(PermissionRequiredMixin, TemplateView):
    """Report view for inspecting current and overdue embargoed registrations.

    Shows:
    - pending embargoes that should have been activated
    - active embargoes that are past their end date
    - upcoming active embargoes
    - embargoes marked completed whose registration never actually went public
    """

    template_name = 'nodes/embargo_report.html'
    permission_required = 'osf.view_registration'
    raise_exception = True

    def _embargo_report_queryset(self, queryset):
        return queryset.select_related('initiated_by').prefetch_related(
            Prefetch(
                'registrations',
                queryset=Registration.objects.filter(is_deleted=False).prefetch_related(
                    'guids',
                ).only('id', 'title', 'is_public', 'embargo_id'),
            ),
        )

    def paginate_embargo_report(self, request, queryset, page_param):
        paginator = Paginator(queryset, settings.EMBARGO_REPORT_PAGE_SIZE)
        page_number = request.GET.get(page_param) or 1
        try:
            return paginator.page(page_number)
        except InvalidPage:
            return paginator.page(1)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        request = self.request

        context.update({
            'now': timezone.now(),
            'upcoming_page': self.paginate_embargo_report(
                request,
                self._embargo_report_queryset(Embargo.objects.active_upcoming()),
                'upcoming_page',
            ),
            'pending_page': self.paginate_embargo_report(
                request,
                self._embargo_report_queryset(Embargo.objects.pending_past_activation_window()),
                'pending_page',
            ),
            'overdue_page': self.paginate_embargo_report(
                request,
                self._embargo_report_queryset(Embargo.objects.active_past_end_date()),
                'overdue_page',
            ),
            'stuck_completed_page': self.paginate_embargo_report(
                request,
                self._embargo_report_queryset(Embargo.objects.stuck_completed()),
                'stuck_completed_page',
            ),
        })
        return context


class ConfirmApproveBacklogView(RegistrationListView):
    template_name = 'nodes/registration_approval_list.html'
    permission_required = 'osf.view_registrationapproval'

    def get_success_url(self):
        return reverse('nodes:approval-backlog-list')

    def post(self, request, *args, **kwargs):
        data = dict(request.POST)
        data.pop('csrfmiddlewaretoken', None)
        approvals = RegistrationApproval.objects.filter(_id__in=list(data.keys()))
        approve_past_pendings(approvals, dry_run=False)
        return redirect(self.get_success_url())


class RegistrationUpdateEmbargoView(NodeMixin, View):
    """ Allows authorized users to update the embargo of a registration.
    """
    permission_required = ('osf.change_node')
    raise_exception = True

    def post(self, request, *args, **kwargs):
        end_date = request.POST.get('date')
        user = request.user
        registration = self.get_object()

        try:
            end_date = pytz.utc.localize(datetime.strptime(end_date, '%m/%d/%Y'))
            change_embargo_date(registration, user, end_date)
        except ValueError:
            return HttpResponse('Please enter a valid date.', status=400)
        except ValidationError as e:
            return HttpResponse(e, status=400)
        except PermissionDenied as e:
            return HttpResponse(e, status=403)

        return redirect(self.get_success_url())


class RegistrationChangeProviderView(NodeMixin, View):
    """ Allows authorized users to update provider of a registration.
    """
    permission_required = ('osf.change_node')

    def post(self, request, *args, **kwargs):
        provider_id = int(request.POST.get('provider_id'))
        provider = get_object_or_404(RegistrationProvider, pk=provider_id)
        registration = self.get_object()

        try:
            provider.validate_schema(registration.registration_schema)
            registration.provider = provider
            registration.save()
        except ValidationError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Provider successfully changed.')

        return redirect(self.get_success_url())


class NodeSpamList(PermissionRequiredMixin, ListView):
    """ Allows authorized users to view a list of nodes that have a particular spam status.
    """
    SPAM_STATE = SpamStatus.UNKNOWN

    paginate_by = 25
    paginate_orphans = 1
    ordering = 'created'
    permission_required = 'osf.view_spam'
    raise_exception = True

    def get_queryset(self):
        return AbstractNode.objects.filter(
            spam_status=self.SPAM_STATE
        ).order_by(
            self.ordering
        ).annotate(guid=F('guids___id'))

    def get_context_data(self, **kwargs):
        query_set = self.get_queryset()
        page_size = self.get_paginate_by(query_set)
        paginator, page, query_set, is_paginated = self.paginate_queryset(query_set, page_size)
        return {'nodes': query_set, 'page': page}


class NodeFlaggedSpamList(NodeSpamList, View):
    """ Allows authorized users to mark users flagged as spam as either spam or ham, or they can simply remove the flag.
    """
    template_name = 'nodes/flagged_spam_list.html'
    SPAM_STATE = SpamStatus.FLAGGED

    def post(self, request, *args, **kwargs):
        if not request.user.has_perm('osf.mark_spam'):
            raise PermissionDenied("You don't have permission to update this user's spam status.")

        data = dict(request.POST)
        action = data.pop('action')[0]
        data.pop('csrfmiddlewaretoken', None)
        nodes = AbstractNode.objects.filter(id__in=list(data.keys()))

        if action == 'spam':
            for node in nodes:
                try:
                    node.confirm_spam(save=True)
                    update_admin_log(
                        user_id=self.request.user.id,
                        object_id=node.id,
                        object_repr='Node',
                        message=f'Confirmed SPAM: {node._id}',
                        action_flag=CONFIRM_SPAM
                    )
                except NodeStateError as e:
                    messages.error(self.request, e)

        if action == 'ham':
            for node in nodes:
                node.confirm_ham(save=True)
                update_admin_log(
                    user_id=self.request.user.id,
                    object_id=node.id,
                    object_repr='User',
                    message=f'Confirmed HAM: {node._id}',
                    action_flag=CONFIRM_HAM
                )

        if action == 'unflag':
            for node in nodes:
                node.spam_status = None
                node.save()
                update_admin_log(
                    user_id=self.request.user.id,
                    object_id=node._id,
                    object_repr='Node',
                    message=f'Confirmed Unflagged: {node._id}',
                    action_flag=UNFLAG_SPAM
                )

        for node in nodes:
            if node.get_identifier_value('doi'):
                node.request_identifier_update(category='doi')

        return redirect('nodes:flagged-spam')


class NodeKnownSpamList(NodeSpamList):
    """ Allows authorized users to view a list of users that have a spam status of being spam.
    """
    template_name = 'nodes/known_spam_list.html'

    SPAM_STATE = SpamStatus.SPAM


class NodeKnownHamList(NodeSpamList):
    """ Allows authorized users to view a list of users that have a spam status of being ham (non-spam).
    """
    template_name = 'nodes/known_spam_list.html'
    SPAM_STATE = SpamStatus.HAM


class NodeConfirmSpamView(NodeMixin, View):
    """ Allows authorized users to mark a particular node as spam.
    """
    permission_required = 'osf.mark_spam'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        node.confirm_spam(save=True)

        if node.get_identifier_value('doi'):
            node.request_identifier_update(category='doi')

        update_admin_log(
            user_id=self.request.user.id,
            object_id=node._id,
            object_repr='Node',
            message=f'Confirmed SPAM: {node._id}',
            action_flag=CONFIRM_SPAM
        )
        return redirect(self.get_success_url())


class NodeConfirmHamView(NodeMixin, View):
    """ Allows authorized users to mark a particular node as ham.
    """
    permission_required = 'osf.mark_spam'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        node.confirm_ham(save=True)

        if node.get_identifier_value('doi'):
            node.request_identifier_update(category='doi')

        update_admin_log(
            user_id=self.request.user.id,
            object_id=node._id,
            object_repr='Node',
            message=f'Confirmed HAM: {node._id}',
            action_flag=CONFIRM_HAM
        )
        return redirect(self.get_success_url())


class NodeConfirmUnflagView(NodeMixin, View):
    """ Allows authorized users to remove the spam flag from a node.
    """
    permission_required = 'osf.mark_spam'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        node.spam_status = None
        node.save()
        update_admin_log(
            user_id=self.request.user.id,
            object_id=node._id,
            object_repr='Node',
            message=f'Confirmed Unflagged: {node._id}',
            action_flag=UNFLAG_SPAM
        )
        return redirect(self.get_success_url())


class NodeReindexShare(NodeMixin, View):
    """ Allows an authorized user to reindex a node in SHARE.
    """
    permission_required = 'osf.mark_spam'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        update_share(node)
        messages.success(
            request,
            'Reindex request has been sent to SHARE. '
            'Changes typically appear in OSF Search within about 5 minutes, '
            'subject to background queue load and SHARE availability.'
        )
        update_admin_log(
            user_id=self.request.user.id,
            object_id=node._id,
            object_repr='Node',
            message=f'Node Reindexed (SHARE): {node._id}',
            action_flag=REINDEX_SHARE
        )
        return redirect(self.get_success_url())


class NodeReindexElastic(NodeMixin, View):
    """ Allows an authorized user to reindex a node in ElasticSearch.
    """
    permission_required = 'osf.mark_spam'

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        search.search.update_node(node, bulk=False, async_update=False)

        update_admin_log(
            user_id=self.request.user.id,
            object_id=node._id,
            object_repr='Node',
            message=f'Node Reindexed (Elastic): {node._id}',
            action_flag=REINDEX_ELASTIC
        )
        return redirect(self.get_success_url())


class NodeModifyStorageUsage(NodeMixin, View):
    """ Allows an authorized user to view a node's storage usage info and set their public/private storage cap.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        new_private_cap = request.POST.get('private-cap-input')
        new_public_cap = request.POST.get('public-cap-input')

        node_private_cap = node.custom_storage_usage_limit_private or settings.STORAGE_LIMIT_PRIVATE
        node_public_cap = node.custom_storage_usage_limit_public or settings.STORAGE_LIMIT_PUBLIC

        if float(new_private_cap) != node_private_cap:
            node.custom_storage_usage_limit_private = new_private_cap

        if float(new_public_cap) != node_public_cap:
            node.custom_storage_usage_limit_public = new_public_cap

        node.save()
        return redirect(self.get_success_url())


class NodeRecalculateStorage(NodeMixin, View):
    """ Allows an authorized user to manually set a node's storage cache by recalculating the value.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        update_storage_usage_cache(node.id, node._id)
        return redirect(self.get_success_url())


class NodeMakePrivate(NodeMixin, View):
    """ Allows an authorized user to manually make a public node private.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        node = self.get_object()

        node.is_public = False

        # After set permissions callback
        for addon in node.get_addons():
            message = addon.after_set_privacy(node, 'private')
            if message:
                status.push_status_message(message, kind='info', trust=False)

        if node.get_identifier_value('doi'):
            node.request_identifier_update(category='doi')

        node.save()

        node.add_log(
            action=NodeLog.MADE_PRIVATE,
            auth=None,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
            params=dict(node.log_params),
            log_date=timezone.now(),
            should_hide=False,
        )

        return redirect(self.get_success_url())


class NodeMakePublic(NodeMixin, View):
    """ Allows an authorized user to manually make a public node private.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        node = self.get_object()
        try:
            node.set_privacy('public', auth=None, log=False)
        except NodeStateError as e:
            messages.error(request, str(e))
        else:
            node.add_log(
                action=NodeLog.MADE_PUBLIC,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=dict(node.log_params),
                log_date=timezone.now(),
                should_hide=False,
            )
        return redirect(self.get_success_url())


class NodeRemoveFileView(NodeMixin, View):
    """ Allows an authorized user to remove file from node.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        def _remove_file_from_schema_response_blocks(registration, removed_file_id):
            file_input_keys = registration.registration_schema.schema_blocks.filter(
                block_type='file-input'
            ).values_list('registration_response_key', flat=True)
            for schema_response in registration.schema_responses.all():
                for block in schema_response.response_blocks.filter(schema_key__in=file_input_keys):
                    if not block.response:
                        continue
                    block.response = [entry for entry in block.response if entry.get('file_id') not in removed_file_id]
                    block.save()

        node = self.get_object()
        guid_id = request.POST.get('remove-file-guid', '').strip()
        guid = Guid.load(guid_id)

        # delete file from registration and metadata and keep it for original project
        if guid and (file := guid.referent) and (file.target == node) and not isinstance(file, TrashedFile):
            file_id = file._id
            file_path = getattr(file, 'materialized_path', None) or getattr(file, 'path', None) or ''
            copied_from_id = getattr(file, 'copied_from_id', None) or getattr(getattr(file, 'copied_from', None), '_id', None)
            with transaction.atomic():
                file.delete()
                _update_schema_meta(file.target)
                _remove_file_from_schema_response_blocks(node, [file_id, copied_from_id])
            params = dict(node.log_params)
            params.update({
                'pathType': 'file',
                'path': file_path,
            })
            node.add_log(
                action=NodeLog.FILE_REMOVED,
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                params=params,
                log_date=timezone.now(),
                should_hide=False,
            )
        return redirect(self.get_success_url())


class NodeAddOsfStorageFileView(NodeMixin, View):
    """ Allows an authorized user to add a file to osfstorage of an archived node.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        registration = self.get_object()
        guid_id = request.POST.get('file-guid', '').strip()
        guid = Guid.load(guid_id)
        if not guid:
            messages.error(request, 'No file found with the provided guid.')
            return redirect(self.get_success_url())

        file = guid.referent
        if not isinstance(file, File):
            messages.error(request, 'The guid provided does not correspond to a file.')
            return redirect(self.get_success_url())

        parent_node = registration.registered_from
        if not parent_node:
            messages.error(request, 'The registration does not have the parent node.')
            return redirect(self.get_success_url())

        if not parent_node.files.filter(id=file.id).exists():
            messages.error(request, 'The file with the provided guid is not part of the parent node.')
            return redirect(self.get_success_url())

        osfstorage = registration.get_addon('osfstorage')
        # copy file to Archive of OSF Storage folder
        archive_folder = OsfStorageFolder.objects.filter(
            parent=osfstorage.get_root(),
            name=osfstorage.archive_folder_name
        ).first()
        copied = file.copy_under(archive_folder)
        copied_path = getattr(copied, 'materialized_path', None) or getattr(copied, 'path', None) or ''
        params = dict(registration.log_params)
        params['path'] = copied_path
        registration.add_log(
            action=NodeLog.FILE_ADDED,
            auth=None,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
            params=params,
            log_date=timezone.now(),
            should_hide=False,
        )
        messages.success(request, 'The file was successfully added.')
        return redirect(self.get_success_url())


class NodeRemoveOsfStorageFileView(NodeMixin, View):
    """ Allows an authorized user to remove a file from osfstorage of an archived node.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        registration = self.get_object()
        guid_id = request.POST.get('file-guid', '').strip()
        guid = Guid.load(guid_id)
        if not guid:
            messages.error(request, 'No file found with the provided guid.')
            return redirect(self.get_success_url())

        file = guid.referent
        if not isinstance(file, File):
            messages.error(request, 'The guid provided does not correspond to a file.')
            return redirect(self.get_success_url())

        registration_file = registration.files.filter(id=file.id)
        if not registration_file.exists():
            messages.error(request, 'The file with the provided guid is not part of the registration.')
            return redirect(self.get_success_url())
        file_path = getattr(file, 'materialized_path', None) or getattr(file, 'path', None) or ''
        registration_file.delete()
        params = dict(registration.log_params)
        params.update({
            'pathType': 'file',
            'path': file_path,
        })
        registration.add_log(
            action=NodeLog.FILE_REMOVED,
            auth=None,
            foreign_user=NodeLog.SUPPORT_USER_LABEL,
            params=params,
            log_date=timezone.now(),
            should_hide=False,
        )
        messages.success(request, 'The file was successfully removed.')
        return redirect(self.get_success_url())


class RemoveStuckRegistrationsView(NodeMixin, View):
    """ Allows an authorized user to remove a registrations if it's stuck in the archiving process.
    """
    permission_required = ('osf.view_node', 'osf.change_node')

    def post(self, request, *args, **kwargs):
        stuck_reg = self.get_object()
        if Registration.find_failed_registrations().filter(id=stuck_reg.id).exists():
            stuck_reg.delete_registration_tree(save=True)
            messages.success(request, 'The registration has been deleted')
        else:
            messages.error(request, 'This registration may not technically be stuck,'
                                    ' if the problem persists get a developer to fix it.')

        return redirect(self.get_success_url())


class CheckArchiveStatusRegistrationsView(NodeMixin, View):
    """Allows an authorized user to check a registration archive status.
    """
    permission_required = ('osf.view_node', 'osf.change_node')

    def get(self, request, *args, **kwargs):
        # Prevents circular imports that cause admin app to hang at startup
        from osf.management.commands.force_archive import check, DEFAULT_PERMISSIBLE_ADDONS

        registration = self.get_object()

        if registration.archived:
            messages.success(request, f"Registration {registration._id} is archived.")
            return redirect(self.get_success_url())

        addons = set(DEFAULT_PERMISSIBLE_ADDONS)
        for reg in registration.node_and_primary_descendants():
            addons.update(reg.registered_from.get_addon_names())

        try:
            archive_status = check(registration, permissible_addons=addons, verify_addons=False)
            messages.success(request, archive_status)
        except RegistrationStuckError as exc:
            messages.error(request, str(exc))

        return redirect(self.get_success_url())


class CollisionMode(Enum):
    NONE: str = 'none'
    SKIP: str = 'skip'
    DELETE: str = 'delete'


class ForceArchiveRegistrationsView(NodeMixin, View):
    """Allows an authorized user to force archive registration.
    """
    permission_required = ('osf.view_node', 'osf.change_node')

    def post(self, request, *args, **kwargs):
        # Prevents circular imports that cause admin app to hang at startup
        from osf.management.commands.force_archive import verify, DEFAULT_PERMISSIBLE_ADDONS
        from osf.models.admin_log_entry import update_admin_log, MANUAL_ARCHIVE_RESTART

        registration = self.get_object()
        force_archive_params = request.POST

        collision_mode = force_archive_params.get('collision_mode', CollisionMode.NONE.value)
        delete_collision = CollisionMode.DELETE.value == collision_mode
        skip_collision = CollisionMode.SKIP.value == collision_mode

        allow_unconfigured = force_archive_params.get('allow_unconfigured', False)

        addons = set(DEFAULT_PERMISSIBLE_ADDONS)
        for reg in registration.node_and_primary_descendants():
            addons.update(reg.registered_from.get_addon_names())

        # No need to verify addons during force archive,
        # because we fetched all permissible addons above
        verify_addons = False

        if force_archive_params.get('dry_mode', False):
            # For dry mode, verify synchronously to provide immediate feedback
            try:
                verify(registration, permissible_addons=addons, verify_addons=verify_addons, raise_error=True)
                messages.success(request, f"Registration {registration._id} can be archived.")
            except ValidationError as exc:
                messages.error(request, str(exc))
                return redirect(self.get_success_url())
        else:
            try:
                update_admin_log(
                    user_id=request.user.id,
                    object_id=registration.pk,
                    object_repr=str(registration),
                    message=f'Manual archive restart initiated for registration {registration._id}',
                    action_flag=MANUAL_ARCHIVE_RESTART
                )
                # For actual archiving, skip synchronous verification to avoid 502 timeouts
                # Verification will be performed asynchronously in the task
                force_archive_task = force_archive.delay(
                    str(registration._id),
                    permissible_addons=list(addons),
                    allow_unconfigured=allow_unconfigured,
                    skip_collisions=skip_collision,
                    delete_collisions=delete_collision,
                )
                messages.success(
                    request,
                    f'Registration archive process has started. Task id: {force_archive_task.id}.'
                )
            except Exception as exc:
                messages.error(request,
                               f'This registration cannot be archived due to {exc.__class__.__name__}: {str(exc)}. '
                               f'If the problem persists get a developer to fix it.')

        return redirect(self.get_success_url())


class NodeResyncDataCiteView(NodeMixin, View):
    """ Allows an authorized user to run resync with DataCite for a single registration object.
    """
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        registration = self.get_object()
        try:
            registration.request_identifier_update('doi', create=True)
        except Exception as exc:
            logger.exception(f'Failed to resync {registration._id} with DataCite')
            messages.error(request, f'Resync with DataCite failed due to {exc.__class__.__name__}: {exc}')
            return redirect(self.get_success_url())

        doi = registration.get_identifier_value('doi')
        if doi:
            registration.update_search()
            messages.success(request, f'Resynced with DataCite. DOI: {doi}')
        else:
            messages.error(request, 'No DOI was created. Only public items without the "qatest" tag can get one.')
        return redirect(self.get_success_url())


class NodeRevertToDraft(NodeMixin, View):
    permission_required = 'osf.change_node'

    def post(self, request, *args, **kwargs):
        registration = self.get_object()
        registration.to_draft()
        return redirect(self.get_success_url())


class RegistrationWithdrawView(NodeMixin, View):
    """ Allows authorized users to withdraw an accepted registration without contributor or moderator approval.
    """
    permission_required = 'osf.change_node'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        registration = self.get_object()
        if not registration.is_registration or registration.root_id != registration.id or registration.is_deleted:
            messages.error(request, 'Only active top-level registrations can be withdrawn.')
            return redirect(self.get_success_url())
        if registration.moderation_state != RegistrationModerationStates.ACCEPTED.db_name:
            messages.error(request, f'Only accepted registrations can be withdrawn, this one is {registration.moderation_state}.')
            return redirect(self.get_success_url())

        justification = request.POST.get('justification', '').strip()
        max_length = Retraction._meta.get_field('justification').max_length
        if len(justification) > max_length:
            messages.error(request, f'Justification must be {max_length} characters or less.')
            return redirect(self.get_success_url())

        try:
            with transaction.atomic():
                registration.retraction = Retraction.objects.create(
                    justification=justification or None,
                    state=Retraction.APPROVED,
                    date_retracted=timezone.now(),
                )
                registration.save()
                for node in registration.node_and_primary_descendants():
                    node.set_privacy('public', auth=None, log=False)
                    node.moderation_state = RegistrationModerationStates.WITHDRAWN.db_name
                    node.save()
                registration.registered_from.add_log(
                    action=NodeLog.RETRACTION_APPROVED,
                    params={
                        'node': registration.registered_from._id,
                        'registration': registration._id,
                        'retraction_id': registration.retraction._id,
                    },
                    auth=None,
                    foreign_user=NodeLog.SUPPORT_USER_LABEL,
                    log_date=timezone.now(),
                    should_hide=False,
                )
        except NodeStateError as e:
            messages.error(request, str(e))
            return redirect(self.get_success_url())

        AbstractNode.bulk_update_search(list(registration.node_and_primary_descendants()))
        update_admin_log(
            user_id=request.user.id,
            object_id=registration.pk,
            object_repr='Registration',
            message=f'Registration {registration._id} withdrawn.',
            action_flag=REGISTRATION_WITHDRAWN,
        )
        messages.success(request, 'Registration withdrawn.')
        return redirect(self.get_success_url())


class RegistrationUnwithdrawView(NodeMixin, View):
    """ Allows authorized users to unwithdraw a registration, restoring it to the accepted state.
    """
    permission_required = 'osf.change_node'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        registration = self.get_object()
        if not registration.is_registration or registration.root_id != registration.id or registration.is_deleted:
            messages.error(request, 'Only active top-level registrations can be unwithdrawn.')
            return redirect(self.get_success_url())
        if registration.moderation_state != RegistrationModerationStates.WITHDRAWN.db_name:
            messages.error(request, f'Registration {registration._id} is not withdrawn.')
            return redirect(self.get_success_url())

        retraction = registration.retraction
        with transaction.atomic():
            # without the old retraction attached a new withdrawal can be requested
            registration.retraction = None
            registration.save()
            for node in registration.node_and_primary_descendants():
                node.moderation_state = RegistrationModerationStates.ACCEPTED.db_name
                node.save()
            registration.registered_from.add_log(
                action=NodeLog.RETRACTION_CANCELLED,
                params={
                    'node': registration.registered_from._id,
                    'registration': registration._id,
                    'retraction_id': retraction._id if retraction else None,
                },
                auth=None,
                foreign_user=NodeLog.SUPPORT_USER_LABEL,
                log_date=timezone.now(),
                should_hide=False,
            )

        AbstractNode.bulk_update_search(list(registration.node_and_primary_descendants()))
        update_admin_log(
            user_id=request.user.id,
            object_id=registration.pk,
            object_repr='Registration',
            message=f'Registration {registration._id} unwithdrawn.',
            action_flag=REGISTRATION_UNWITHDRAWN,
        )
        messages.success(request, 'Registration unwithdrawn.')
        return redirect(self.get_success_url())


class NodeAddSystemTag(NodeMixin, FormView):
    """ Allows authorized users to add system tags to a node.
    """
    permission_required = 'osf.change_node'
    raise_exception = True
    form_class = AddSystemTagForm

    def form_valid(self, form):
        resource = self.get_object()
        system_tag_to_add = form.cleaned_data['system_tag_to_add']
        resource.add_system_tag(system_tag_to_add)
        resource.save()

        return super().form_valid(form)


class NodeRemoveSystemTag(NodeMixin, View):
    """ Allows authorized users to remove system tags from a node.
    """
    permission_required = 'osf.change_node'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        resource = self.get_object()
        tag = resource.system_tags_objects.get(id=kwargs['tag_id'])
        resource.remove_tag(tag.name, auth=request.user)
        return redirect(self.get_success_url())
