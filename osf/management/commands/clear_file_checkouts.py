from django.core.management.base import BaseCommand

from osf.models import BaseFileNode


class Command(BaseCommand):
    help = 'Clear legacy file checkout records after the notification campaign has captured its recipients.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Count checkout records.')

    def handle(self, *args, **options):
        checkouts = BaseFileNode.objects.filter(checkout__isnull=False)
        if options['dry_run']:
            self.stdout.write(f'Checkout records: {checkouts.count()}.')
            return

        cleared = checkouts.update(checkout=None)
        self.stdout.write(f'Cleared {cleared} checkout records.')
