import logging
from urllib.parse import urlencode

from django.contrib import messages
from django.conf import settings
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.urls import NoReverseMatch, reverse
from django.utils.decorators import method_decorator
from django.views.generic import FormView, TemplateView, View, ListView

from admin.base.forms import GuidForm
from admin.guids.forms import GuidRedirectUrlForm, ReassignGuidForm, GuidRedirectCsvUploadForm
from admin.guids.tasks import bulk_update_guid_redirect_link
from osf.models import AbstractNode, BaseFileNode, Collection, Guid, OSFUser, Preprint, Registration
from osf.models.admin_log_entry import REMOVE_GUID, UPDATE_GUID_REDIRECT_URL, update_admin_log
from osf.models.base import GuidReassignError, guid_reassign_blocker, reassign_guid


logger = logging.getLogger(__name__)

# Downloadable starting point for the bulk redirect update. The guids are placeholders: a guid that does not
# exist is reported as failed, so an unedited template changes nothing. Each example row shows one case.
GUID_REDIRECT_CSV_TEMPLATE = (
    'guid,redirect_url,redirect_automatically,justification\n'
    'abcde,https://example.com/new-home,true,Site moved to a new address; send visitors there automatically\n'
    'fghij,https://example.org/study-materials,false,"Materials moved to a new host, old link retired"\n'
    'klmno,,false,Redirect removed after review\n'
    'pqrst,https://example.net/archive/2024,false,Page archived; link visitors to the archived copy\n'
)


def get_referent_admin_url(referent):
    """Admin page of the object a guid points to, or None if it has no admin page."""
    if isinstance(referent, OSFUser):
        return reverse('users:user', kwargs={'guid': referent._id})
    if isinstance(referent, AbstractNode):  # nodes and registrations share one admin page
        return reverse('nodes:node', kwargs={'guid': referent._id})
    if isinstance(referent, Preprint):
        return reverse('preprints:preprint', kwargs={'guid': referent._id})
    if isinstance(referent, BaseFileNode) and referent.target is not None:
        return get_referent_admin_url(referent.target)  # files have no admin page of their own
    return None


def describe_referent(referent):
    if isinstance(referent, Collection) and referent.is_bookmark_collection:
        return f'Bookmark collection (owner: {referent.creator._id})'
    if isinstance(referent, BaseFileNode):
        target = referent.target
        target_id = getattr(target, '_id', None)
        return f'File {referent.materialized_path or referent.name} ({referent.provider}) of {type(target).__name__} {target_id}'
    if isinstance(referent, Preprint):
        return f'Preprint {referent._id} "{referent.title}"'
    if isinstance(referent, Registration):
        return f'Registration "{referent.title}"'
    if isinstance(referent, AbstractNode):
        return f'Node "{referent.title}"'
    return f'{type(referent).__name__} {referent.pk}'


def can_edit_redirect_url(referent):
    """Redirect urls may only be set on guids of nodes, registrations, preprints and files."""
    return isinstance(referent, (AbstractNode, Preprint, BaseFileNode))


def version_guid_error(guid_str):
    base_guid_str, version = Guid.split_guid(guid_str)
    if version is None:
        return None
    return (
        f'"{guid_str}" is a preprint guid. Version guids cannot be reassigned'
    )


class GuidSearchView(PermissionRequiredMixin, FormView):
    """Look up a guid to see what it points to."""
    template_name = 'guids/search.html'
    permission_required = 'osf.view_guid'
    raise_exception = True
    form_class = GuidForm

    def form_valid(self, form):
        guid_str = form.cleaned_data['guid'].strip().lower()
        error = version_guid_error(guid_str)
        if error is None:
            try:
                return redirect(reverse('guids:detail', kwargs={'guid': guid_str}))
            except NoReverseMatch:
                error = f'"{guid_str}" is not a valid guid.'
        form.add_error('guid', error)
        return self.form_invalid(form)


class GuidDetailView(PermissionRequiredMixin, TemplateView):
    template_name = 'guids/detail.html'
    permission_required = 'osf.view_guid'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        error = version_guid_error(self.kwargs['guid'])
        if error:
            messages.error(request, error)
            return redirect(reverse('guids:search'))
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        guid = Guid.load(self.kwargs['guid'])
        if guid is None:
            raise Http404(f'Guid not found: {self.kwargs["guid"]}')
        referent = guid.referent
        reassign_blocker = guid_reassign_blocker(referent) if referent is not None else None
        kwargs.update({
            'guid': guid,
            'guid_id': guid._id,
            'referent': referent,
            'referent_description': describe_referent(referent) if referent is not None else None,
            'referent_url': get_referent_admin_url(referent) if referent is not None else None,
            'reassign_blocker': reassign_blocker,
            'can_reassign': referent is not None and reassign_blocker is None,
            'reassign_enabled': getattr(settings, 'GUID_REASSIGN_ENABLED', False),
            'form': ReassignGuidForm(),
            'redirect_url': guid.redirect_url,
            'can_edit_redirect_url': can_edit_redirect_url(referent),
            'redirect_form': GuidRedirectUrlForm(
                initial={'redirect_url': guid.redirect_url}, current_redirect_url=guid.redirect_url,
            ),
            'content_type': guid.content_type,
            'creator': guid.referent.creator if hasattr(guid.referent, 'creator') else None,
        })
        return super().get_context_data(**kwargs)


# not wrapped in the request transaction, so that failures at commit time can be reported
@method_decorator(transaction.non_atomic_requests, name='dispatch')
class GuidReassignView(PermissionRequiredMixin, View):
    """Remove a guid from its object and give the object a new one, freeing the old id."""
    permission_required = 'osf.remove_guid'
    raise_exception = True
    http_method_names = ['post']

    def post(self, request, *args, **kwargs):
        guid_str = self.kwargs['guid']
        detail_url = reverse('guids:detail', kwargs={'guid': guid_str})
        if not getattr(settings, 'GUID_REASSIGN_ENABLED', False):
            messages.error(request, 'Guid reassignment is temporarily disabled.')
            return redirect(detail_url)
        form = ReassignGuidForm(request.POST)
        if not form.is_valid():
            messages.error(request, 'A justification is required.')
            return redirect(detail_url)
        old_id = new_id = None
        follow_up_failed = False
        try:
            with transaction.atomic():
                old_id, new_id, referent = reassign_guid(guid_str)
                referent_description = describe_referent(referent)
                update_admin_log(
                    user_id=request.user.id,
                    object_id=old_id,
                    object_repr=type(referent).__name__,
                    message=f'{form.cleaned_data["justification"]} (old={old_id}, new={new_id}, referent={referent_description})',
                    action_flag=REMOVE_GUID,
                )
        except GuidReassignError as exc:
            messages.error(request, str(exc))
            return redirect(detail_url)
        except Exception:
            logger.exception('Admin guid reassignment failed: guid=%s admin_user_pk=%s', guid_str, request.user.id)
            if Guid.objects.filter(_id=guid_str).exists():
                messages.error(
                    request,
                    f'Guid {guid_str} could not be reassigned because of an unexpected error. Nothing was changed.',
                )
                return redirect(detail_url)
            follow_up_failed = True  # the old guid is gone, so the error came from a step run after the commit
        # Logged after the transaction commits so cloud logs show what happened and the change can be reversed.
        logger.warning(
            'Admin guid reassignment: old_guid=%s new_guid=%s referent_type=%s referent_pk=%s referent=%s '
            'admin_user_pk=%s admin_user_guid=%s justification=%s',
            old_id, new_id, type(referent).__name__, referent.pk, referent_description,
            request.user.id, getattr(request.user, '_id', None), form.cleaned_data['justification'],
        )
        if follow_up_failed:
            messages.warning(
                request,
                f'Guid {old_id} was removed and the object now has guid {new_id}, but a follow-up step failed. '
                'Do not retry; ask a support to check the logs.',
            )
        else:
            messages.success(request, f'Guid {old_id} was removed. The object now has guid {new_id}.')
        return redirect(reverse('guids:detail', kwargs={'guid': new_id}))


class GuidRedirectUrlView(PermissionRequiredMixin, View):
    """Set, change or clear the redirect url of a guid. Changes need a justification and are admin-logged."""
    permission_required = 'osf.change_guid_redirect'
    raise_exception = True
    http_method_names = ['post']

    def post(self, request, *args, **kwargs):
        guid_str = self.kwargs['guid']
        detail_url = reverse('guids:detail', kwargs={'guid': guid_str})
        with transaction.atomic():
            guid = Guid.objects.select_for_update().filter(_id=guid_str).first()
            if guid is None:
                raise Http404(f'Guid not found: {guid_str}')
            if not can_edit_redirect_url(guid.referent):
                messages.error(request, 'Redirect URLs can only be set for nodes, registrations, preprints and files.')
                return redirect(detail_url)
            old_url = guid.redirect_url or None
            form = GuidRedirectUrlForm(request.POST, current_redirect_url=old_url)
            if not form.is_valid():
                for errors in form.errors.values():
                    for error in errors:
                        messages.error(request, error)
                return redirect(detail_url)
            new_url = form.cleaned_data['redirect_url']
            if not form.changed:
                messages.info(request, 'The redirect URL was not changed.')
                return redirect(detail_url)
            justification = form.cleaned_data['justification']
            guid.redirect_url = new_url
            guid.save(update_fields=['redirect_url', 'modified'])
            update_admin_log(
                user_id=request.user.id,
                object_id=guid._id,
                object_repr='Guid',
                message=f'{justification} (old redirect_url={old_url}, new redirect_url={new_url})',
                action_flag=UPDATE_GUID_REDIRECT_URL,
            )
        logger.warning(
            'Admin guid redirect url change: guid=%s old_redirect_url=%s new_redirect_url=%s '
            'admin_user_pk=%s admin_user_guid=%s justification=%s',
            guid._id, old_url, new_url, request.user.id, getattr(request.user, '_id', None), justification,
        )
        messages.success(request, f'Redirect URL of guid {guid._id} was updated.')
        return redirect(detail_url)


class GuidListView(PermissionRequiredMixin, ListView):
    template_name = 'guids/guid_list.html'
    context_object_name = 'guids'
    paginate_by = 25
    permission_required = 'osf.view_guid'
    raise_exception = True
    ordering = '-modified'
    model = Guid

    def get_queryset(self):
        qs = Guid.objects.annotate(guid_str=F('_id')).filter(
            redirect_url__isnull=False
        ).exclude(redirect_url='').order_by(self.ordering)
        q = self.request.GET.get('q', '')
        if q:
            qs = qs.filter(
                Q(redirect_url__icontains=q) |
                Q(_id__icontains=q)
            )
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        q = self.request.GET.get('q', '')
        guids = list(context['page_obj'].object_list)
        for guid in guids:
            referent = guid.referent
            guid.referent_description = describe_referent(referent) if referent is not None else None
            guid.referent_url = get_referent_admin_url(referent) if referent is not None else None
        context.update({
            'guids': guids,
            'q': q,
            'extra_query_params': f'&{urlencode({"q": q})}' if q else '',
        })
        return context


class GuidBulkUpdateRedirectUrl(PermissionRequiredMixin, FormView):
    """Upload a CSV of guid redirect links and queue it as a background Celery task.

    The page does not wait for the update. The admin gets a confirmation message, and the outcome is
    emailed to them when the task finishes.
    """
    permission_required = 'osf.change_guid_redirect'
    raise_exception = True
    template_name = 'guids/guid_bulk_update_redirect_url.html'
    form_class = GuidRedirectCsvUploadForm

    def form_valid(self, form):
        rows_raw = form.cleaned_data['rows']
        url = reverse('guids:guid_bulk_update_redirect_url')
        try:
            rows = [row.__dict__ for row in rows_raw]
            bulk_update_guid_redirect_link.delay(rows, self.request.user.id)
        except Exception:
            logger.exception('Could not queue the guid redirect update for user %s', self.request.user.id)
            messages.error(self.request, 'The update could not be started. Please try again.')
            return redirect(url)
        messages.success(
            self.request,
            f'{len(rows)} row(s) were queued for update. The update runs in the background. When it is done, '
            f'a report listing the updated and not updated guids will be emailed to {self.request.user.username}.',
        )
        return redirect(url)


class GuidBulkUpdateRedirectUrlTemplate(PermissionRequiredMixin, View):
    """Download the CSV template for the bulk redirect update. Same permission as the upload page."""
    permission_required = 'osf.change_guid_redirect'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        response = HttpResponse(GUID_REDIRECT_CSV_TEMPLATE, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="redirect_url_update_template.csv"'
        return response
