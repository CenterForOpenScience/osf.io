import logging

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from osf.models import AbstractNode, Guid
from osf.utils.guid_log_rewrite import (
    rekey_unclaimed_records,
    rewrite_node_logs,
    snapshot_log_ids,
    sweep_chunk,
)

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        'Repair the log params of an object whose guid was reassigned before the logs were rewritten '
        'automatically: replaces every reference to the old guid with the new one. Safe to re-run.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--old', required=True, help='The guid the object had before it was reassigned')
        parser.add_argument('--new', required=True, help='The guid the object has now')
        parser.add_argument(
            '--skip-sweep',
            action='store_true',
            help='Only fix the logs reachable through the object (fast); skip the scan of every log table',
        )

    def handle(self, *args, **options):
        old, new = options['old'], options['new']
        if old == new:
            raise CommandError('--old and --new must differ')
        guid = Guid.load(new)
        if guid is None or guid.referent is None:
            raise CommandError(f'Guid "{new}" does not exist or has no object attached to it.')
        if Guid.objects.filter(_id=old).exists():
            raise CommandError(
                f'Guid "{old}" is in use again; rewriting its references could corrupt logs that legitimately use it.',
            )

        referent = guid.referent
        with transaction.atomic():
            if isinstance(referent, AbstractNode):
                rewrite_node_logs(referent, old, new)
                rekey_unclaimed_records(referent, old, new)

        if options['skip_sweep']:
            return
        snapshot = snapshot_log_ids()
        cursor = (0, 0)
        while cursor is not None:
            cursor = sweep_chunk(old, new, snapshot, *cursor)
            self.stdout.write(f'sweep cursor: {cursor}')
        self.stdout.write(self.style.SUCCESS(f'Rewrote log references {old} -> {new}'))
