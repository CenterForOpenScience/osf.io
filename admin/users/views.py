from furl import furl
from datetime import datetime, timedelta, UTC
from django.db.models import F
from django.views.defaults import page_not_found
from django.views.generic import (
    View,
    FormView,
    ListView,
    TemplateView
)
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.urls import reverse
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.utils import timezone

from osf.exceptions import BlockedEmailError, UserStateError
from osf.models.base import Guid
from osf.models.user import Email
from osf.models.registrations import DraftRegistration
from osf.models.user import OSFUser
from osf.models.spam import SpamStatus
from osf.models.notification_type import NotificationTypeEnum
from framework.auth import get_user
from framework.auth.core import generate_verification_key
from framework.auth.views import send_confirm_email
from osf.models.institution import Institution

from website.search import search
from website.settings import EXTERNAL_IDENTITY_PROFILE

from osf.models.admin_log_entry import (
    AdminLogEntry,
    update_admin_log,
    USER_2_FACTOR,
    USER_EMAILED,
    USER_EMAIL_ADDED,
    USER_REMOVED,
    USER_RESTORED,
    USER_GDPR_DELETED,
    USER_EXTERNAL_IDENTITY_REMOVED,
    EXTERNAL_IDENTITY_CONNECTED,
    external_identity_connected_log_message,
    USER_SHARE_INDEXING_CHANGED,
    CONFIRM_SPAM,
    CONFIRM_HAM,
    UNFLAG_SPAM,
    REINDEX_ELASTIC,
    REINDEX_SHARE,
)

from admin.users.forms import (
    AddEmailForm,
    EmailResetForm,
    UserSearchForm,
    MergeUserForm
)
from admin.nodes.views import NodeAddSystemTag, NodeRemoveSystemTag
from admin.base.views import GuidView
from api.users.services import send_password_reset_email
from api.users.tasks import merge_users, confirm_user_ham
from website.settings import DOMAIN, OSF_SUPPORT_EMAIL
from django.urls import reverse_lazy


class UserMixin(PermissionRequiredMixin):
    raise_exception = True

    def get_object(self):
        user = OSFUser.objects.get(guids___id=self.kwargs['guid'])
        user.guid = user._id
        return user

    def get_success_url(self):
        return reverse('users:user', kwargs={'guid': self.kwargs['guid']})


class UserView(UserMixin, GuidView):
    """ Allows authorized users to view user info.
    """
    template_name = 'users/user.html'
    paginate_by = 10
    permission_required = 'osf.view_osfuser'
    raise_exception = True

    def get_paginated_queryset(self, queryset, resource_type):
        page_num = self.request.GET.get(f'{resource_type}_page', 1)
        paginator = Paginator(queryset, self.paginate_by)
        queryset = paginator.page(page_num)
        return {
            f'{resource_type}s': queryset,
            f'{resource_type}_page': paginator.page(page_num),
            f'current_{resource_type}': f'&{resource_type}_page=' + str(queryset.number)
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.get_object()

        # Django template does not like attributes with underscores for some reason
        preprints = user.preprints.filter(
            deleted=None
        ).annotate(
            guid=F('guids___id')
        ).order_by(
            'title'
        )
        context.update(self.get_paginated_queryset(preprints, 'preprint'))

        nodes = user.contributor_or_group_member_to.annotate(
            guid=F('guids___id')
        ).order_by(
            'title'
        )
        context.update(self.get_paginated_queryset(nodes, 'node'))

        context.update({
            'user': user,
            'twofactor': user.get_addon('twofactor'),
            'external_identities': self.get_external_identities(user),
            'pending_emails': self.get_pending_emails(user),
            'form': EmailResetForm(
                initial={
                    'emails': [(r, r) for r in user.emails.values_list('address', flat=True)],
                }
            )
        })
        return context

    def get_pending_emails(self, user):
        """Unconfirmed emails and their progress. Tokens are deliberately left out."""
        confirmed_addresses = set(user.emails.values_list('address', flat=True))
        pending = []
        for verification in (user.email_verifications or {}).values():
            if verification['email'] in confirmed_addresses:
                continue
            expiration = verification.get('expiration')
            if not expiration or expiration < timezone.now():
                status = 'Expired'
            elif verification.get('confirmed'):
                status = 'Link clicked, awaiting approval in OSF'
            else:
                status = 'Awaiting link click'
            pending.append({'address': verification['email'], 'status': status})
        return pending

    def get_external_identities(self, user):
        connected_at_by_message = dict(
            AdminLogEntry.objects.filter(
                object_id=str(user.pk),
                action_flag=EXTERNAL_IDENTITY_CONNECTED,
            ).order_by('action_time').values_list('change_message', 'action_time')
        )

        identities = []
        for provider, ids in user.external_identity.items():
            tokens_for_provider = user.external_identity_tokens.get(provider, {})
            for external_id, status in ids.items():
                token_entry = tokens_for_provider.get(external_id, {})
                message = external_identity_connected_log_message(provider, external_id)
                identities.append({
                    'provider': provider,
                    'external_id': external_id,
                    'status': status,
                    'connected_at': connected_at_by_message.get(message),
                    'profile_url': f'https://orcid.org/{external_id}' if provider == 'ORCID' else external_id,
                    'has_access_token': bool(token_entry.get('access_token')),
                    'has_refresh_token': bool(token_entry.get('refresh_token')),
                })

        only_login_method = len(identities) == 1 and not user.has_usable_password()
        for identity in identities:
            identity['only_login_method'] = only_login_method

        return identities


class UserSearchView(PermissionRequiredMixin, FormView):
    """ Allows authorized users to search for a user by their guid, email or full name.
    """
    template_name = 'users/search.html'
    permission_required = 'osf.view_osfuser'
    raise_exception = True
    form_class = UserSearchForm
    success_url = reverse_lazy('users:search')

    def form_valid(self, form):
        guid = form.cleaned_data['guid']
        name = form.cleaned_data['name']
        email = form.cleaned_data['email']
        orcid = form.cleaned_data['orcid']
        if name:
            return redirect(reverse('users:search-list', kwargs={'name': name}))

        if email:
            user = get_user(email)
            if not user:
                return page_not_found(
                    self.request,
                    AttributeError(f'resource with id "{email}" not found.')
                )
            return redirect(reverse('users:user', kwargs={'guid': user._id}))

        if guid:
            user = OSFUser.load(guid)
            if not user:
                return page_not_found(
                    self.request,
                    AttributeError(f'resource with id "{guid}" not found.')
                )

            return redirect(reverse('users:user', kwargs={'guid': guid}))

        if orcid:
            external_id_provider = EXTERNAL_IDENTITY_PROFILE.get('OrcidProfile')
            user = get_user(external_id_provider=external_id_provider, external_id=orcid)

            if not user:
                return page_not_found(
                    self.request,
                    AttributeError(f'resource with id "{orcid}" not found.')
                )

            return redirect(reverse('users:user', kwargs={'guid': user._id}))

        return super().form_valid(form)


class UserDisableView(UserMixin, View):
    """ Allows authorized users to deactivate or reactivate user accounts.
    """
    permission_required = 'osf.change_osfuser'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        if user.date_disabled is None:
            user.deactivate_account()
            update_admin_log(
                user_id=self.request.user.id,
                object_id=user.pk,
                object_repr='User',
                message=f'User account {user.pk} disabled',
                action_flag=USER_REMOVED
            )
            NotificationTypeEnum.USER_REQUEST_DEACTIVATION_COMPLETE.instance.emit(
                user=user,
                event_context={
                    'user_fullname': user.fullname,
                    'contact_email': OSF_SUPPORT_EMAIL,
                }
            )
        else:
            user.reactivate_account()
            update_admin_log(
                user_id=self.request.user.id,
                object_id=user.pk,
                object_repr='User',
                message=f'User account {user.pk} reenabled',
                action_flag=USER_RESTORED
            )
        user.save()

        return redirect(self.get_success_url())


class UserGDPRDeleteView(UserMixin, View):
    """ Allows authorized users to totally erase user data in compliance with GDPR guidelines.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        try:
            user.gdpr_delete()
            user.save()
        except UserStateError as e:
            messages.warning(request, str(e))
            return redirect(self.get_success_url())

        messages.success(request, f'User {user._id} was successfully GDPR deleted')

        # Update SHARE for all public resources
        for node in user.nodes.filter(is_public=True, is_deleted=False):
            node.update_search()
        for preprint in user.preprints.filter(is_public=True, deleted__isnull=True):
            preprint.update_search()

        update_admin_log(
            user_id=self.request.user.id,
            object_id=user.pk,
            object_repr='User',
            message=f'User {user._id} was successfully GDPR deleted',
            action_flag=USER_GDPR_DELETED
        )

        return redirect(self.get_success_url())


class UserConfirmSpamView(UserMixin, View):
    """ Allows authorized users to confirm a user as spam and mark all their nodes as private.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        user.confirm_spam(save=True, force=True)
        update_admin_log(
            user_id=request.user.id,
            object_id=user._id,
            object_repr='User',
            message=f'Confirmed SPAM: {user._id} when user {user._id} marked as spam',
            action_flag=CONFIRM_SPAM
        )
        return redirect(self.get_success_url())


class UserConfirmHamView(UserMixin, View):
    """ Allows authorized users to confirm a user as ham and undelete them.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()

        ham_task = confirm_user_ham.delay(user._id, initiator_guid=request.user._id)
        update_admin_log(
            user_id=request.user.id,
            object_id=user._id,
            object_repr='User',
            message=f'Queued Confirm HAM task for user {user._id} (task id: {ham_task.id}).',
            action_flag=CONFIRM_HAM
        )

        messages.success(
            request,
            f'Confirm HAM started in the background for user {user._id}. Task id: {ham_task.id}.'
        )
        return redirect(self.get_success_url())


class UserConfirmUnflagView(UserMixin, View):
    """ Allows authorized users to unflag a user and return them to an Spam Status of Unknown.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        user.spam_status = None
        user.save()
        update_admin_log(
            user_id=self.request.user.id,
            object_id=user.id,
            object_repr='User',
            message=f'Confirmed unflagged: {user._id}',
            action_flag=UNFLAG_SPAM
        )
        return redirect(self.get_success_url())


class UserSpamList(PermissionRequiredMixin, ListView):
    SPAM_STATUS = SpamStatus.UNKNOWN

    paginate_by = 25
    paginate_orphans = 1
    ordering = ('date_disabled')
    permission_required = ('osf.view_spam', 'osf.view_osfuser')
    raise_exception = True

    def get_queryset(self):
        return OSFUser.objects.filter(
            spam_status=self.SPAM_STATUS
        ).order_by(
            self.ordering
        ).annotate(guid=F('guids___id'))

    def get_context_data(self, **kwargs):
        query_set = kwargs.pop('object_list', self.object_list)
        page_size = self.get_paginate_by(query_set)
        paginator, page, query_set, is_paginated = self.paginate_queryset(
            query_set, page_size)
        return {
            'users': query_set,
            'page': page,
            'SPAM_STATUS': SpamStatus,
        }


class UserFlaggedSpamList(UserSpamList, View):
    SPAM_STATUS = SpamStatus.FLAGGED
    template_name = 'users/flagged_spam_list.html'

    def post(self, request, *args, **kwargs):
        if not request.user.has_perm('osf.mark_spam'):
            raise PermissionDenied("You don't have permission to update this user's spam status.")

        data = dict(request.POST)

        action = data.pop('action')[0]
        data.pop('csrfmiddlewaretoken', None)
        users = OSFUser.objects.filter(id__in=list(data.keys()))

        if action == 'spam':
            for user in users:
                user.confirm_spam(save=True, force=True)
                update_admin_log(
                    user_id=self.request.user.id,
                    object_id=user.id,
                    object_repr='User',
                    message=f'Confirmed SPAM: {user._id}',
                    action_flag=CONFIRM_SPAM
                )

        if action == 'ham':
            for user in users:
                user.confirm_ham(save=True)
                update_admin_log(
                    user_id=self.request.user.id,
                    object_id=user.id,
                    object_repr='User',
                    message=f'Confirmed HAM: {user._id}',
                    action_flag=CONFIRM_HAM
                )

        if action == 'unflag':
            for user in users:
                user.spam_status = None
                user.save()
                update_admin_log(
                    user_id=self.request.user.id,
                    object_id=user.id,
                    object_repr='User',
                    message=f'Confirmed unflagged: {user._id}',
                    action_flag=UNFLAG_SPAM
                )

        return redirect('users:flagged-spam')


class UserKnownSpamList(UserSpamList):
    SPAM_STATUS = SpamStatus.SPAM
    template_name = 'users/known_spam_list.html'


class UserKnownHamList(UserSpamList):
    SPAM_STATUS = SpamStatus.HAM
    template_name = 'users/known_spam_list.html'


class User2FactorDeleteView(UserMixin, View):
    """ Allows authorized users to remove a user's 2 factor authentication.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        user.delete_addon('twofactor')
        update_admin_log(
            user_id=self.request.user.id,
            object_id=user.pk,
            object_repr='User',
            message=f'Removed 2 factor auth for user {user.pk}',
            action_flag=USER_2_FACTOR
        )
        return redirect(self.get_success_url())


class UserRemoveExternalIdentityView(UserMixin, View):
    """ Allows authorized users to unlink an external identity (e.g. ORCID) from a user.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        provider = self.kwargs['provider']
        external_id = self.kwargs['external_id']

        if external_id not in user.external_identity.get(provider, {}):
            messages.warning(
                request,
                f'External identity "{provider}#{external_id}" is not connected to this user "{user._id}".'
            )
            return redirect(self.get_success_url())

        try:
            user.remove_one_external_identity(provider, external_id)
        except UserStateError as e:
            messages.error(
                request,
                f'Failed to remove external identity "{provider}#{external_id}" for user "{user._id}": "{e}".'
            )
            return redirect(self.get_success_url())
        user.save()

        update_admin_log(
            user_id=self.request.user.id,
            object_id=user.pk,
            object_repr='User',
            message=f'Removed {provider} identity {external_id} from user {user.pk}',
            action_flag=USER_EXTERNAL_IDENTITY_REMOVED
        )
        messages.success(request, f'{provider} identity {external_id} was removed from user {user._id}')

        return redirect(self.get_success_url())


class UserAddSystemTag(UserMixin, NodeAddSystemTag):
    """ Allows authorized users to add system tags to a user.
    """
    permission_required = 'osf.change_osfuser'


class UserRemoveSystemTag(UserMixin, NodeRemoveSystemTag):
    """ Allows authorized users to remove system tags from a user.
    """
    permission_required = 'osf.change_osfuser'


class UserMergeAccounts(UserMixin, FormView):
    """ Allows authorized users to merge a user's accounts using their guid.
    """
    permission_required = 'osf.view_osfuser'
    raise_exception = True
    form_class = MergeUserForm

    def form_valid(self, form):
        user = self.get_object()
        guid_to_be_merged = form.cleaned_data['user_guid_to_be_merged']

        user_to_be_merged = OSFUser.objects.get(guids___id=guid_to_be_merged, guids___id__isnull=False)
        merge_users.delay(user._id, user_to_be_merged._id, initiator_guid=self.request.user._id)
        messages.success(
            self.request,
            f'Merge of user {user_to_be_merged._id} into {user._id} has been queued and will run in the background.',
        )

        return super().form_valid(form)


class UserSearchList(PermissionRequiredMixin, ListView):
    template_name = 'users/list.html'
    permission_required = 'osf.view_osfuser'
    raise_exception = True
    form_class = UserSearchForm
    paginate_by = 25

    def get_queryset(self):
        return OSFUser.objects.filter(
            fullname__icontains=self.kwargs['name']
        ).annotate(
            guid=F('guids___id')
        )

    def get_context_data(self, **kwargs):
        users = self.get_queryset()
        page_size = self.get_paginate_by(users)
        paginator, page, query_set, is_paginated = self.paginate_queryset(users, page_size)
        return super().get_context_data(
            **kwargs,
            **{
                'page': page,
                'users': query_set
            }
        )


class GetUserLink(UserMixin, TemplateView):
    permission_required = 'osf.change_osfuser'
    template_name = 'users/get_link.html'
    raise_exception = True

    def get_link(self, user):
        raise NotImplementedError()

    def get_link_type(self):
        # Used in the title of the link modal
        raise NotImplementedError()

    def get_claim_links(self, user):
        return None

    def get_context_data(self, **kwargs):
        user = self.get_object()
        return super().get_context_data(**{
            'user': user,
            'user_link': self.get_link(user),
            'title': self.get_link_type(),
            'node_claim_links': self.get_claim_links(user),
        }, **kwargs)


class GetUserConfirmationLink(GetUserLink):
    def get_link(self, user):
        if user.deleted or user.is_merged:
            return f'User {user._id} is deleted or merged'

        try:
            confirmation_link = user.get_or_create_confirmation_url(user.username, force=True, renew=True)
            return confirmation_link
        except ValidationError:
            return f'Invalid email for user {user._id}'
        except KeyError:
            return 'Could not generate or refresh confirmation link'

    def get_link_type(self):
        return 'User Confirmation'


class GetPasswordResetLink(GetUserLink):
    def get_link(self, user):
        if not user.verification_key_v2 or (user.verification_key_v2['expires'] - datetime.now(UTC) < timedelta(minutes=10)):
            user.verification_key_v2 = generate_verification_key(verification_type='password_admin')
            user.save()

        return furl(DOMAIN).add(path=f'resetpassword/{user._id}/{user.verification_key_v2["token"]}')

    def get_link_type(self):
        return 'Password Reset'


class GetUserClaimLinks(GetUserLink):
    def get_claim_links(self, user):
        links = []

        for guid, value in user.unclaimed_records.items():
            obj = Guid.load(guid)
            if obj:
                claimed_on = f'{obj.content_type.model} {obj._id}'
            else:
                # Draft registrations have no guid; completed or deleted drafts can't be claimed
                draft = DraftRegistration.load_active(guid)
                if not draft:
                    continue
                claimed_on = f'draft registration {draft._id}'
            url = f'{DOMAIN}legacy/user/{user._id}/{guid}/claim/?token={value["token"]}'
            links.append(f'Claim URL for {claimed_on}: {url}')

        return links or ['User currently has no active unclaimed records for any nodes.']

    def get_link(self, user):
        return None

    def get_link_type(self):
        return 'Claim User'


class ResetPasswordView(UserMixin, View):
    """ Allows authorized users reset a user's password.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        email = self.request.POST['emails']
        user = get_user(email)

        send_password_reset_email(user, email, institutional=False, verification_type='password_admin')

        update_admin_log(
            user_id=self.request.user.id,
            object_id=user.pk,
            object_repr='User',
            message=f'Emailed user {user.pk} a reset link.',
            action_flag=USER_EMAILED
        )

        return redirect(self.get_success_url())


class UserAddEmailView(UserMixin, View):
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        form = AddEmailForm(request.POST)
        if not form.is_valid():
            messages.error(request, 'Enter a valid email address.')
            return redirect(self.get_success_url())

        email = form.cleaned_data['new_email'].lower().strip()
        error = self.get_rejection_reason(user, email)
        if error:
            messages.error(request, error)
            return redirect(self.get_success_url())

        try:
            user.add_unconfirmed_email(email)
        except BlockedEmailError:
            messages.error(request, f'The domain of {email} is blocked.')
            return redirect(self.get_success_url())
        except ValidationError:
            messages.error(request, 'Enter a valid email address.')
            return redirect(self.get_success_url())
        user.save()
        send_confirm_email(user, email)

        update_admin_log(
            user_id=self.request.user.id,
            object_id=user.pk,
            object_repr='User',
            message=f'Sent confirmation to add email {email} to user {user._id}',
            action_flag=USER_EMAIL_ADDED
        )
        messages.success(request, f'Confirmation email sent to {email}. It will be added once the user confirms it.')
        return redirect(self.get_success_url())

    def get_rejection_reason(self, user, email):
        if not user.is_active:
            return f'Cannot add an email: account {user._id} is not active.'
        if user.emails.filter(address=email).exists():
            return f'{email} is already on this account.'

        email_record = Email.objects.filter(address=email).first()
        other_user = email_record.user if email_record else OSFUser.objects.filter(
            username=email, is_registered=True
        ).exclude(pk=user.pk).first()
        if other_user:
            return f'{email} belongs to account {other_user._id}. Use Merge Account to combine the two.'
        return None


class UserReindexElastic(UserMixin, View):
    """ Allows authorized users to reindex a user in elasticsearch.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        search.update_user(user, async_update=False)
        update_admin_log(
            user_id=self.request.user.id,
            object_id=user._id,
            object_repr='User',
            message=f'User Reindexed (Elastic): {user._id}',
            action_flag=REINDEX_ELASTIC
        )
        return redirect(self.get_success_url())


class UserShareReindex(UserMixin, View):
    """ Allows authorized users to reindex a user record (without projects and preprints) in SHARE.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        from api.share.utils import update_share
        user = self.get_object()
        update_share(user)
        messages.success(
            request,
            'Reindex request has been sent to SHARE. '
            'Changes typically appear in OSF Search within about 5 minutes, '
            'subject to background queue load and SHARE availability.'
        )
        update_admin_log(
            user_id=self.request.user.id,
            object_id=user._id,
            object_repr='User',
            message=f'User Reindexed (SHARE): {user._id}',
            action_flag=REINDEX_SHARE
        )
        return redirect(self.get_success_url())


class UserShareReindexContent(UserMixin, View):
    """ Allows authorized users to reindex all projects and preprints of a user in SHARE.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        from api.share.utils import update_share
        user = self.get_object()

        nodes_count = user.contributed.count()
        preprints_count = user.preprints.filter(deleted=None).count()

        for node in user.contributed:
            try:
                update_share(node)
            except Exception as e:
                messages.error(request, f'Failed to SHARE reindex node {node._id}: {e}')

        for preprint in user.preprints.filter(deleted=None):
            try:
                update_share(preprint)
            except Exception as e:
                messages.error(request, f'Failed to SHARE reindex preprint {preprint._id}: {e}')

        messages.success(
            request,
            f'Triggered SHARE reindexing for {nodes_count} nodes and {preprints_count} preprints'
        )

        update_admin_log(
            user_id=self.request.user.id,
            object_id=user._id,
            object_repr='User',
            message=f'SHARE reindexed all content for user {user._id}',
            action_flag=REINDEX_SHARE
        )

        return redirect(self.get_success_url())


class UserUpdateShareIndexing(UserMixin, View):
    """ Allows authorized users to opt a user in to or out of SHARE indexing on the user's request.
    """
    permission_required = 'osf.change_osfuser'

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        allow_indexing = request.POST.get('allow_indexing')
        if allow_indexing not in ('true', 'false'):
            messages.error(request, 'Invalid SHARE indexing preference.')
            return redirect(self.get_success_url())

        user.allow_indexing = allow_indexing == 'true'
        user.save()

        status = 'opted in to' if user.allow_indexing else 'opted out of'
        messages.success(request, f'User has been {status} SHARE indexing.')
        update_admin_log(
            user_id=self.request.user.id,
            object_id=user._id,
            object_repr='User',
            message=f'User {user._id} {status} SHARE indexing',
            action_flag=USER_SHARE_INDEXING_CHANGED
        )
        return redirect(self.get_success_url())


class UserDraftRegistrationsList(UserMixin, ListView):
    template_name = 'users/draft-registrations.html'
    permission_required = 'osf.view_draftregistration'
    raise_exception = True
    ordering = ('-created')
    paginate_by = 25

    def get_queryset(self):
        # Django template does not like attributes with underscores for some reason, so we annotate.
        return self.get_object().draft_registrations_active.annotate(
            guid=F('_id')
        ).order_by(self.ordering)

    def get_context_data(self, **kwargs):
        draft_registrations = self.get_queryset()
        page_size = self.get_paginate_by(draft_registrations)
        paginator, page, query_set, is_paginated = self.paginate_queryset(draft_registrations, page_size)
        return super().get_context_data(
            **kwargs,
            **{
                'page': page,
                'draft_registrations': query_set
            }
        )


class UserAffiliationBaseView(UserMixin, ListView):
    permission_required = 'osf.change_institution'
    template_name = 'users/affiliated_institutions.html'
    raise_exception = True

    def get_queryset(self):
        # Django template does not like attributes with underscores for some reason, so we annotate.
        return self.get_object().get_affiliated_institutions().annotate(
            guid=F('_id')
        )

    def get_context_data(self, **kwargs):
        institutions = self.get_queryset()
        context = super().get_context_data(**kwargs)
        context['institutions'] = institutions
        context['user'] = self.get_object()
        return context


class UserRemoveAffiliations(UserAffiliationBaseView):

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        data = dict(request.POST)

        to_be_removed = list(data.keys())
        removed_affiliations = [institution.replace('institution-', '') for institution in to_be_removed if 'institution-' in institution]
        institutions_qs = Institution.objects.filter(id__in=removed_affiliations)
        for institution in institutions_qs:
            user.remove_affiliated_institution(institution._id)

        if institutions_qs:
            institutions_names = ' ,'.join(institutions_qs.values_list('name', flat=True))
            messages.success(request, f'The following users were successfully removed: {institutions_names}')

        return redirect('users:affiliations', guid=user.guid)


class UserListAndAddAffiliations(UserAffiliationBaseView):

    def post(self, request, *args, **kwargs):
        user = self.get_object()
        data = dict(request.POST)
        del data['csrfmiddlewaretoken']  # just to remove the key from the form dict

        institution = Institution.load(data['add-affiliation-form'][0])
        if institution is None:
            messages.error(request, f'Institution for guid: {data["add-affiliation-form"][0]} could not be found')
            return redirect('users:affiliations', guid=user.guid)

        user.add_or_update_affiliated_institution(institution)

        messages.success(request, f'The following institution was successfully added: {institution.name}')

        return redirect('users:affiliations', guid=user.guid)
