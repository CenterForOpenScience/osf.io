import datetime
from io import StringIO

from django.views.generic import TemplateView, View
from django.contrib import messages
from django.http import HttpResponse
from django.utils import timezone
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import ValidationError
from django.core.management import call_command

from osf.management.commands.manage_switch_flags import manage_waffle
from osf.management.commands.update_registration_schemas import update_registration_schemas
from osf.management.commands.fetch_cedar_metadata_templates import ingest_cedar_metadata_templates
from osf.management.commands.sync_doi_metadata import sync_doi_metadata, sync_doi_empty_metadata_dataarchive_registrations
from osf.management.commands.populate_notification_types import populate_notification_types
from osf.management.commands.remove_orcid_from_user_social import remove_orcid_from_user_social
from osf.management.commands.reject_pending_collection_submissions import reject_pending_collection_submissions
from osf.management.commands.reject_pending_node_requests import reject_pending_node_requests
from osf.management.commands.generate_api_permissions_report import generate_api_permissions_report_csv
from scripts.find_spammy_content import manage_spammy_content
from django.urls import reverse
from django.shortcuts import redirect
from osf.metrics.utils import YearMonth
from osf.metrics.reporters import AllMonthlyReporters, AllDailyReporters
from osf.models import Preprint, Node, Registration, StuckRegistrationReportConfig
from osf.models.stuck_registration_report import StuckRegistrationReportCadence


class ManagementCommands(PermissionRequiredMixin, TemplateView):
    '''Basic form to trigger various management commands'''

    template_name = 'management/commands.html'
    object_type = 'management'
    permission_required = 'osf.view_management'
    raise_exception = True

    def get_context_data(self, **kwargs):
        _context = super().get_context_data(**kwargs)
        _context['monthly_reporter_keys'] = [
            _enum.name.lower() for _enum in AllMonthlyReporters
        ]
        _context['daily_reporter_keys'] = [
            _enum.name.lower() for _enum in AllDailyReporters
        ]
        _context['stuck_registration_report'] = StuckRegistrationReportConfig.load()
        _context['stuck_registration_report_cadences'] = StuckRegistrationReportCadence.choices
        return _context


class ManagementCommandPermissionView(PermissionRequiredMixin, View):

    permission_required = 'osf.view_management'
    raise_exception = True

class WaffleFlag(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        preserve_everyone = request.POST.get('preserve_everyone') == 'on'
        manage_waffle(preserve_everyone=preserve_everyone)
        messages.success(
            request,
            'Waffle flags have been successfully updated.',
        )
        return redirect(reverse('management:commands'))


class UpdateRegistrationSchemas(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        update_registration_schemas()
        messages.success(request, 'Registration schemas have been successfully updated.')
        return redirect(reverse('management:commands'))

class GetSpamDataCSV(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        days = int(request.POST.get('days_get', 0))
        models = []
        fast = False
        if request.POST.get('preprint_get', None):
            models.append(Preprint)
        if request.POST.get('node_get', None):
            models.append(Node)
        if request.POST.get('registration_get', None):
            models.append(Registration)
        if request.POST.get('fast_get', None):
            fast = True
        regex = request.POST.get('regex_get', None)
        if not days:
            messages.error(request, 'A number of days over 0 must be specified. Check your inputs and try again')
            return redirect(reverse('management:commands'))
        if not models:
            messages.error(request, 'At least one model must be specified. Check your inputs and try again')
            return redirect(reverse('management:commands'))
        if not regex:
            messages.error(request, 'A regular expression input must be specified. Check your inputs and try again')
            return redirect(reverse('management:commands'))
        response = HttpResponse(content_type='text/csv')
        manage_spammy_content(regex, days, models, response_object=response, fast=fast)
        filename = 'spam_document.csv'
        response['Content-Disposition'] = f'attachment; filename={filename}'
        return response

class BanSpamByRegex(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        days = int(request.POST.get('days_ban', 0))
        models = []
        if request.POST.get('preprint_ban', None):
            models.append(Preprint)
        if request.POST.get('node_ban', None):
            models.append(Node)
        if request.POST.get('registration_ban', None):
            models.append(Registration)
        regex = request.POST.get('regex_ban', None)
        if not days:
            messages.error(request, 'A number of days over 0 must be specified. Check your inputs and try again')
            return redirect(reverse('management:commands'))
        if not models:
            messages.error(request, 'At least one model must be specified. Check your inputs and try again')
            return redirect(reverse('management:commands'))
        if not regex:
            messages.error(request, 'A regular expression input must be specified. Check your inputs and try again')
            return redirect(reverse('management:commands'))
        spam_ban_count = manage_spammy_content(regex, days, models, ban=True)
        messages.success(request, f'{spam_ban_count} users have been banned')
        return redirect(reverse('management:commands'))


class DailyReportersGo(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        report_date = request.POST.get('report_date', None)
        if report_date:
            report_date = datetime.date.fromisoformat(report_date)
        else:
            report_date = None

        call_command(
            'daily_reporters_go',
            date=report_date,
            reporter=request.POST.get('reporter_key', ''),
        )
        messages.success(request, 'Daily reporters going!')
        return redirect(reverse('management:commands'))


class MonthlyReportersGo(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        start_date = request.POST.get('monthly_report_start_date', None)
        end_date = request.POST.get('monthly_report_end_date', None)
        reporter_key = request.POST.get('reporter_key', '')
        _start_ym = (
            YearMonth.from_date(datetime.date.fromisoformat(start_date))
            if start_date
            else YearMonth.from_today().prior()
        )
        _inclusive_end_ym = (
            YearMonth.from_date(datetime.date.fromisoformat(end_date))
            if end_date
            else _start_ym
        )
        _reporter_display = reporter_key or 'all monthly reporters'
        _each_ym = list(YearMonth.range(_start_ym, _inclusive_end_ym.next()))
        if _each_ym:
            for _ym in _each_ym:
                call_command('monthly_reporters_go', yearmonth=str(_ym), reporter=reporter_key)
                messages.success(request, f'Scheduled {_reporter_display} for {_ym}')
        else:
            messages.error(f'nothing doing between {_start_ym} and {_inclusive_end_ym}')
        return redirect(reverse('management:commands'))


class IngestCedarMetadataTemplates(ManagementCommandPermissionView):
    def post(self, request):
        ingest_cedar_metadata_templates()
        messages.success(request, 'Cedar templates have been successfully imported from Cedar Workbench.')
        return redirect(reverse('management:commands'))


class BulkResync(ManagementCommandPermissionView):

    def post(self, request):
        missing_dois_only = request.POST.get('missing_preprint_dois_only', False)
        sync_doi_metadata.apply_async(kwargs={
            'modified_date': timezone.now(),
            'batch_size': None,
            'dry_run': False,
            'missing_preprint_dois_only': missing_dois_only
        })
        messages.success(request, 'Resyncing with CrossRef and DataCite! It will take some time.')
        return redirect(reverse('management:commands'))


class EmptyMetadataDataarchiveRegistrationBulkResync(ManagementCommandPermissionView):

    def post(self, request):
        sync_doi_empty_metadata_dataarchive_registrations.apply_async(kwargs={
            'modified_date': timezone.now(),
            'batch_size': None,
            'dry_run': False
        })
        messages.success(request, 'Resyncing with DataCite! It will take some time.')
        return redirect(reverse('management:commands'))


class SyncNotificationTemplates(ManagementCommandPermissionView):

    def post(self, request):
        run_type = request.POST.get('run_type')
        if run_type == 'restore_one':
            template_name = request.POST.get('template_name')
            if not template_name:
                messages.error(request, 'A template name must be specified when restoring one template. Check your inputs and try again')
                return redirect(reverse('management:commands'))
            populate_notification_types(restore_one=template_name)
        elif run_type == 'restore_all':
            populate_notification_types(restore_all=True)
        else:
            populate_notification_types()
        messages.success(request, 'Notification templates have been successfully synced.')
        return redirect(reverse('management:commands'))


class RemoveOrcidFromUserSocial(ManagementCommandPermissionView):

    def post(self, request):
        remove_orcid_from_user_social()
        messages.success(request, 'Orcid from user social have been successfully removed.')
        return redirect(reverse('management:commands'))


class MigrateFunderNamesToRor(ManagementCommandPermissionView):

    def post(self, request):
        _command_kwargs = {}
        _out_io = StringIO()
        call_command('migrate_funder_names_to_ror', **_command_kwargs, stdout=_out_io)
        messages.success(request, 'ROR funder names have been successfully updated and made consistent.')
        for _line in _out_io.getvalue().split('\n'):
            messages.info(request, _line)
        return redirect(reverse('management:commands'))


class StuckRegistrationReport(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        try:
            emails = StuckRegistrationReportConfig.parse_recipients(request.POST.get('report_emails', ''))
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages) + ' Check your inputs and try again')
            return redirect(reverse('management:commands'))

        cadence = request.POST.get('report_cadence', '')
        if cadence not in StuckRegistrationReportCadence.values:
            messages.error(request, f'"{cadence}" is not a report cadence. Check your inputs and try again')
            return redirect(reverse('management:commands'))

        config = StuckRegistrationReportConfig.load()
        config.emails = emails
        config.cadence = cadence
        config.save()
        if emails:
            messages.success(request, f"The {config.get_cadence_display().lower()} stuck registration report "
                                      f"will be sent to {', '.join(emails)}.")
        else:
            messages.success(request, 'The stuck registration report will not be sent to anyone.')
        return redirect(reverse('management:commands'))


class RejectPendingCollectionSubmissions(ManagementCommandPermissionView):

    def post(self, request):
        user_guid = request.user._id
        comment = request.POST.get('comment', '').strip()
        if not user_guid:
            messages.error(request, 'A user GUID must be provided.')
            return redirect(reverse('management:commands'))
        reject_pending_collection_submissions.apply_async(kwargs={
            'user_guid': user_guid,
            'comment': comment,
        })
        messages.success(request, 'Pending collection submissions have been queued for rejection.')
        return redirect(reverse('management:commands'))


class RejectPendingNodeRequests(ManagementCommandPermissionView):

    def post(self, request):
        user_guid = request.user._id
        comment = request.POST.get('comment', '').strip()
        if not user_guid:
            messages.error(request, 'A user GUID must be provided.')
            return redirect(reverse('management:commands'))
        reject_pending_node_requests.apply_async(kwargs={
            'user_guid': user_guid,
            'comment': comment,
        })
        messages.success(request, 'Pending project access requests have been queued for rejection.')
        return redirect(reverse('management:commands'))


class FixRestoredTrashedFiles(ManagementCommandPermissionView):

    def post(self, request):
        call_command('fix_restored_trashed_files')
        messages.success(request, 'Restored trashed files have been successfully fixed.')
        return redirect(reverse('management:commands'))


class GenerateAPIPermissionsReport(ManagementCommandPermissionView):

    def post(self, request, *args, **kwargs):
        response = HttpResponse(content_type='text/csv')
        generate_api_permissions_report_csv(response)
        response['Content-Disposition'] = 'attachment; filename=api_permissions_report.csv'
        return response
