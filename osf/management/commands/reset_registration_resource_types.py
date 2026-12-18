"""Remove the resource types stored for registrations.

A registration's resource type is fixed (see `Registration.resource_type_general`), but registrations
used to copy it from their project, and users could change it. Registrations whose shown type changes
get their metadata sent to SHARE and DataCite again.

Usage:
    python3 manage.py reset_registration_resource_types --dry-run
    python3 manage.py reset_registration_resource_types
"""
import logging

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand

from osf.models import Guid, GuidMetadataRecord, Registration

logger = logging.getLogger(__name__)


def registration_records_with_resource_type():
    # registrations have the same content type as projects, so match their ids too
    registration_guids = Guid.objects.filter(
        content_type=ContentType.objects.get_for_model(Registration),
        object_id__in=Registration.objects.values('id'),
    )
    return GuidMetadataRecord.objects.filter(guid__in=registration_guids).exclude(resource_type_general='')


class Command(BaseCommand):
    help = 'Remove the resource types stored for registrations and resend the metadata of those whose type changes.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Count the registrations without changing anything.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        cleared = resent = errors = 0
        for record in registration_records_with_resource_type().select_related('guid').iterator():
            registration = record.guid.referent
            resend = (
                record.resource_type_general != registration.resource_type_general
                and registration.is_public
                and not registration.deleted
            )
            if dry_run:
                cleared += 1
                resent += resend
                continue
            try:
                if resend:
                    # the metadata already uses the registration's type, so resend it before clearing:
                    # a registration that fails keeps its stored type and is retried on the next run
                    registration.update_search()
                    registration.request_identifier_update('doi')
                    resent += 1
                GuidMetadataRecord.objects.filter(pk=record.pk).update(resource_type_general='')
                cleared += 1
            except Exception:
                errors += 1
                logger.exception(f'Failed to reset the resource type of registration {registration._id}')

        if dry_run:
            self.stdout.write(f'[DRY RUN] Registrations with a stored resource type: {cleared}, to resend to SHARE and DataCite: {resent}.')
        else:
            self.stdout.write(f'Registrations cleared: {cleared}, resent to SHARE and DataCite: {resent}, failed: {errors}.')
