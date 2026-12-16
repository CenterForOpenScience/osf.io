"""Report which API views fall under which approved permission class.

    python3 manage.py generate_api_permissions_report
    python3 manage.py generate_api_permissions_report --format text
    python3 manage.py generate_api_permissions_report --output /tmp/report.csv

Views with no approved class are listed under UNCOVERED, or KNOWN_UNCOVERED if they are on the reviewed
backlog in ``api/base/known_uncovered_views.py`` (text); in csv see the ``status`` column.
"""
import csv
import io
from collections import defaultdict

from django.core.management.base import BaseCommand

from api.base.permission_audit import (
    classify_view,
    get_view_entries,
    is_known_uncovered,
    permission_class_paths,
    view_path,
    view_scopes,
)

UNCOVERED = 'UNCOVERED'
KNOWN_UNCOVERED = 'KNOWN_UNCOVERED (awaiting review)'
CSV_HEADER = [
    'view',
    'url_patterns',
    'approved_permission_classes',
    'status',
    'all_permission_classes',
    'required_read_scopes',
    'required_write_scopes',
]


def _rows():
    rows = []
    for patterns, view in get_view_entries():
        read, write = view_scopes(view)
        rows.append({
            'view': view_path(view),
            'url_patterns': patterns,
            'approved': classify_view(view),
            'status': 'covered' if classify_view(view) else ('known_uncovered' if is_known_uncovered(view) else UNCOVERED.lower()),
            'all': permission_class_paths(view),
            'read': read,
            'write': write,
        })
    return sorted(rows, key=lambda r: r['view'])


def generate_api_permissions_report_csv(stream=None):
    stream = stream or io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(CSV_HEADER)
    for row in _rows():
        writer.writerow([
            row['view'],
            ';'.join(row['url_patterns']),
            ';'.join(row['approved']),
            row['status'],
            ';'.join(row['all']),
            ';'.join(row['read']),
            ';'.join(row['write']),
        ])
    return stream


def generate_api_permissions_report_text():
    by_class = defaultdict(list)
    for row in _rows():
        for name in row['approved'] or [UNCOVERED if row['status'] == 'uncovered' else KNOWN_UNCOVERED]:
            by_class[name].append(row['view'])

    lines = []
    for name in sorted(by_class, key=lambda n: (n != UNCOVERED, n != KNOWN_UNCOVERED, n)):
        views = by_class[name]
        lines.append(f'{name} ({len(views)})')
        lines.extend(f'    {v}' for v in views)
        lines.append('')
    if not by_class.get(UNCOVERED):
        lines.append('No uncovered views.')
    return '\n'.join(lines)


class Command(BaseCommand):
    help = 'Report which API views fall under which approved permission class.'

    def add_arguments(self, parser):
        parser.add_argument('--format', choices=['csv', 'text'], default='csv')
        parser.add_argument('--output', help='Write to this file instead of stdout.')

    def handle(self, *args, **options):
        if options['format'] == 'csv':
            content = generate_api_permissions_report_csv().getvalue()
        else:
            content = generate_api_permissions_report_text()
        if options['output']:
            with open(options['output'], 'w', newline='') as f:
                f.write(content)
        else:
            self.stdout.write(content)
