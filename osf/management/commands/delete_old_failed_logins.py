import datetime
import logging

from django.core.management.base import BaseCommand
from django.utils import timezone

from framework.celery_tasks import app as celery_app
from osf.models import FailedLogin

logger = logging.getLogger(__name__)

# how long failed logins are kept, which bounds the table and how long the login input in it is stored
DEFAULT_RETENTION_WINDOW_DAYS = 30


@celery_app.task(name='osf.management.commands.delete_old_failed_logins', ignore_result=False)
def delete_old_failed_logins(days=DEFAULT_RETENTION_WINDOW_DAYS, dry_run=False):
    """Delete the failed logins recorded more than ``days`` days ago"""
    cutoff = timezone.now() - datetime.timedelta(days=days)
    old_failed_logins = FailedLogin.objects.filter(created__lt=cutoff)
    if dry_run:
        logger.warning(f'Dry run: would delete {old_failed_logins.count()} failed logins recorded before {cutoff}')
        return
    deleted, _ = old_failed_logins.delete()
    logger.info(f'Deleted {deleted} failed logins recorded before {cutoff}')


class Command(BaseCommand):
    """Delete the failed logins recorded more than a number of days ago, 30 by default"""

    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument(
            '--days',
            type=int,
            default=DEFAULT_RETENTION_WINDOW_DAYS,
            help=f'Delete failed logins recorded more than this many days ago (default {DEFAULT_RETENTION_WINDOW_DAYS})',
        )
        parser.add_argument(
            '--dry',
            action='store_true',
            dest='dry_run',
            help='Count the failed logins that would be deleted without actually deleting them',
        )

    def handle(self, *args, **options):
        delete_old_failed_logins(days=options['days'], dry_run=options['dry_run'])
