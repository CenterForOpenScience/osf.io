import csv
import io
from dataclasses import dataclass
from typing import Optional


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
    redirect_automatically_raw = cell('redirect_automatically')

    parse_error = ''
    if max(positions.values()) >= len(cells):
        parse_error = 'row is missing columns'
    elif redirect_automatically_raw not in (_TRUE_VALUE, _FALSE_VALUE):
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
