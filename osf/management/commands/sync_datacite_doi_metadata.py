#!/usr/bin/env python3
import logging

from django.core.management.base import BaseCommand

from framework.celery_tasks import app
from osf.models import Registration

logger = logging.getLogger(__name__)


@app.task(name='osf.management.commands.sync_datacite_doi_metadata')
def sync_datacite_doi_metadata(batch_size=100, dry_run=True):
    """Create DOIs for public registrations and components that have none."""
    prefix = '[DRY RUN]: ' if dry_run else ''
    # random order, so registrations that keep failing don't block the others
    registrations = Registration.find_doi_backlog().order_by('?')[:batch_size]

    created = failed = 0
    for registration in registrations:
        if dry_run:
            logger.info(f'{prefix}would create a DOI for {registration._id}')
            continue
        try:
            if not registration.request_identifier_update('doi', create=True):
                raise ValueError('DOI creation returned no DOI')
            registration.update_search()
        except Exception:
            failed += 1
            logger.exception(f'Failed to create a DOI for {registration._id}')
        else:
            created += 1
            logger.info(f'Created a DOI for {registration._id}')

    logger.info(
        f'{prefix}{created} DOIs created, {failed} failed, '
        f'{Registration.find_doi_backlog().count()} registrations still have no DOI'
    )


class Command(BaseCommand):
    """Creates the missing DOIs of public registrations and their components"""
    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument(
            '--dry',
            action='store_true',
            dest='dry_run',
        )
        parser.add_argument(
            '--batch_size',
            '-b',
            type=int,
            default=100,
            help='number of dois to create.',
        )

    def handle(self, *args, **options):
        dry_run = options.get('dry_run')
        batch_size = options.get('batch_size')
        sync_datacite_doi_metadata(batch_size, dry_run=dry_run)
