import csv
import io
from dataclasses import dataclass, field
from typing import Optional, List

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import transaction

from osf.models.admin_log_entry import UPDATE_GUID_REDIRECT_URL, update_admin_log
from osf.models.notification_type import NotificationTypeEnum


MAX_GUID_REDIRECT_BATCH_SIZE = 2000
CSV_COLUMNS = ('guid', 'redirect_url', 'redirect_automatically', 'justification')
_TRUE_VALUE = 'true'
_FALSE_VALUE = 'false'


@dataclass(frozen=True)
class GuidRedirectRow:
    guid: str
    redirect_url: Optional[str] = None
    redirect_automatically: bool = False
    justification: str = ''
    # Set by the CSV parser when the row itself is malformed. Such a row is reported as failed.
    parse_error: str = ''


@dataclass
class GuidRedirectResult:
    guid: str
    succeeded: bool
    reason: str = ''
    previous_redirect_url: Optional[str] = None
    new_redirect_url: Optional[str] = None
    redirect_automatically: bool = False


@dataclass
class GuidRedirectBatchReport:
    results: List[GuidRedirectResult] = field(default_factory=list)
    batch_error: str = ''

    @property
    def succeeded(self):
        return [result for result in self.results if result.succeeded]

    @property
    def failed(self):
        return [result for result in self.results if not result.succeeded]


def update_guid_redirects(rows, requesting_user) -> GuidRedirectBatchReport:
    rows = list(rows)
    if not requesting_user.has_perm('osf.change_guid_redirect'):
        return GuidRedirectBatchReport(
            batch_error='You do not have permission to change guid redirect links. No guids were changed.',
        )
    if len(rows) > MAX_GUID_REDIRECT_BATCH_SIZE:
        return GuidRedirectBatchReport(
            batch_error=(
                f'The batch has {len(rows)} rows; the maximum is {MAX_GUID_REDIRECT_BATCH_SIZE}. '
                'No guids were changed.'
            ),
        )

    report = GuidRedirectBatchReport()
    seen_guids = set()
    for row in rows:
        report.results.append(_update_one_guid(row, requesting_user, seen_guids))
    return report


def parse_guid_redirect_csv(source):
    if isinstance(source, bytes):
        try:
            text = source.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise ValueError('The file must be UTF-8 encoded.')
    else:
        text = source

    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError('The file is empty.')
    except csv.Error as error:
        raise ValueError(f'The file is not valid CSV: {error}')

    names = [name.strip().lower() for name in header]
    missing = [column_name for column_name in CSV_COLUMNS if column_name not in names]
    if missing:
        raise ValueError(f'Missing column(s): {", ".join(missing)}.')
    positions = {column: names.index(column) for column in CSV_COLUMNS}

    rows = []
    try:
        for cells in reader:
            if any(cell.strip() for cell in cells):
                rows.append(_row_from_cells(cells, positions))
    except csv.Error as error:
        raise ValueError(f'The file is not valid CSV: {error}')

    if not rows:
        raise ValueError('The file has no data rows.')
    return rows


def _row_from_cells(cells, positions):
    def cell(column):
        position = positions[column]
        return cells[position].strip() if position < len(cells) else ''

    guid = cell('guid')
    redirect_url = cell('redirect_url') or None
    justification = cell('justification')
    redirect_automatically_raw = cell('redirect_automatically').lower()

    parse_error = ''
    if max(positions.values()) >= len(cells):
        parse_error = 'row is missing columns'
    elif redirect_automatically_raw not in (_TRUE_VALUE, _FALSE_VALUE, ''):  # a blank cell means false
        parse_error = f'redirect_automatically must be "true" or "false", not "{redirect_automatically_raw}"'
    # A malformed row is never applied, so it is stored as False rather than whatever the cell said.
    redirect_automatically = redirect_automatically_raw == _TRUE_VALUE and not parse_error

    return GuidRedirectRow(
        guid=guid,
        redirect_url=redirect_url,
        redirect_automatically=redirect_automatically,
        justification=justification,
        parse_error=parse_error,
    )


def _update_one_guid(row, requesting_user, seen_guids):
    guid_str = (row.guid or '').strip().lower()
    result = GuidRedirectResult(guid=guid_str, succeeded=False)
    if row.parse_error:
        result.reason = row.parse_error
        return result

    if not guid_str:
        result.reason = 'guid is required'
        return result
    if guid_str in seen_guids:
        result.reason = 'duplicate guid in batch'
        return result
    seen_guids.add(guid_str)

    justification = (row.justification or '').strip()
    if not justification:
        result.reason = 'justification required'
        return result

    new_url = (row.redirect_url or '').strip() or None
    if new_url:
        try:
            URLValidator()(new_url)
        except ValidationError:
            result.reason = f'invalid redirect URL: {new_url}'
            return result

    try:
        with transaction.atomic():
            _apply_redirect_change(
                result, guid_str, new_url, row.redirect_automatically, justification, requesting_user,
            )
    except ValueError as error:
        result.reason = str(error)
    except ValidationError as error:
        result.reason = '; '.join(error.messages)

    return result


def _apply_redirect_change(result, guid_str, new_url, redirect_automatically, justification, requesting_user):
    from osf.models import Guid, Preprint

    guid_obj = Guid.objects.select_for_update().filter(_id=guid_str).first()
    if guid_obj is None:
        raise ValueError('guid does not exist')

    is_preprint = isinstance(guid_obj.referent, Preprint)
    automatically = bool(new_url) and (redirect_automatically or is_preprint)

    old_url = guid_obj.redirect_url
    guid_obj.redirect_url = new_url
    guid_obj.redirect_automatically = automatically
    guid_obj.save()

    update_admin_log(
        user_id=requesting_user.id,
        object_id=guid_obj._id,
        object_repr='Guid',
        message=f'{justification} (old redirect_url={old_url}, new redirect_url={new_url})',
        action_flag=UPDATE_GUID_REDIRECT_URL,
    )

    result.succeeded = True
    result.previous_redirect_url = old_url
    result.new_redirect_url = new_url
    result.redirect_automatically = automatically


def send_guid_redirect_report(requesting_user, report: GuidRedirectBatchReport):
    """Email the batch result to the admin who ran it.

    The email lists every succeeded guid with its new URL, and every failed guid with its reason.
    """
    event_context = {
        'batch_error': report.batch_error,
        'succeeded_count': len(report.succeeded),
        'failed_count': len(report.failed),
        'succeeded': [
            {
                'guid': result.guid,
                'new_redirect_url': result.new_redirect_url,
                'redirect_automatically': result.redirect_automatically,
            }
            for result in report.succeeded
        ],
        'failed': [{'guid': result.guid, 'reason': result.reason} for result in report.failed],
    }
    NotificationTypeEnum.DESK_GUID_REDIRECT_UPDATE_REPORT.instance.emit(
        destination_address=requesting_user.username,
        event_context=event_context,
    )
