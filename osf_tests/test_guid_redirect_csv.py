import pytest
from django.contrib.auth.models import Permission

from osf.models import AdminLogEntry, Guid
from osf.models.admin_log_entry import UPDATE_GUID_REDIRECT_URL
from osf.utils.guid_redirect import (
    GuidRedirectRow,
    parse_guid_redirect_csv,
    update_guid_redirects,
)
from osf_tests.factories import AuthUserFactory, ProjectFactory

HEADER = 'guid,redirect_url,redirect_automatically,justification\n'


class TestParseGuidRedirectCsv:

    def test_parses_four_columns(self):
        rows = parse_guid_redirect_csv(
            HEADER + 'abcde,https://example.com/a,true,Moved\n'
        )
        assert rows == [GuidRedirectRow(
            guid='abcde',
            redirect_url='https://example.com/a',
            redirect_automatically=True,
            justification='Moved',
        )]

    def test_header_is_case_insensitive_and_order_can_differ(self):
        rows = parse_guid_redirect_csv(
            'Justification, Guid ,REDIRECT_URL,redirect_automatically\n'
            'Fixed,abcde,https://example.com/a,false\n'
        )
        assert rows[0].guid == 'abcde'
        assert rows[0].justification == 'Fixed'
        assert rows[0].redirect_automatically is False

    def test_extra_columns_are_ignored(self):
        rows = parse_guid_redirect_csv(
            'notes,guid,redirect_url,redirect_automatically,justification\n'
            'ignored,abcde,https://example.com/a,false,Why\n'
        )
        assert rows[0].guid == 'abcde'

    def test_true_value(self):
        rows = parse_guid_redirect_csv(HEADER + 'abcde,https://example.com/a,true,Why\n')
        assert rows[0].redirect_automatically is True
        assert rows[0].parse_error == ''

    def test_false_value(self):
        rows = parse_guid_redirect_csv(HEADER + 'abcde,https://example.com/a,false,Why\n')
        assert rows[0].redirect_automatically is False
        assert rows[0].parse_error == ''

    def test_blank_value_is_false(self):
        rows = parse_guid_redirect_csv(HEADER + 'abcde,,,Why\n')
        assert rows[0].redirect_automatically is False
        assert rows[0].parse_error == ''

    @pytest.mark.parametrize('text, expected', [('true', True), ('True', True), ('TRUE', True), ('false', False), ('False', False), ('FALSE', False)])
    def test_true_and_false_in_any_case(self, text, expected):
        rows = parse_guid_redirect_csv(HEADER + f'abcde,https://example.com/a,{text},Why\n')
        assert rows[0].redirect_automatically is expected
        assert rows[0].parse_error == ''

    @pytest.mark.parametrize('text', ['yes', 'y', '1', 'no', 'n', '0'])
    def test_other_spellings_are_row_errors(self, text):
        rows = parse_guid_redirect_csv(HEADER + f'abcde,https://example.com/a,{text},Why\n')
        assert rows[0].redirect_automatically is False
        assert rows[0].parse_error == f'redirect_automatically must be "true" or "false", not "{text}"'

    def test_blank_redirect_url_is_none(self):
        rows = parse_guid_redirect_csv(HEADER + 'abcde,,false,Removed after review\n')
        assert rows[0].redirect_url is None

    def test_blank_lines_are_skipped(self):
        rows = parse_guid_redirect_csv(HEADER + '\nabcde,,false,Why\n\n')
        assert [row.guid for row in rows] == ['abcde']

    def test_bad_boolean_is_a_row_error_not_a_file_error(self):
        rows = parse_guid_redirect_csv(
            HEADER + 'abcde,https://example.com/a,maybe,Why\nfghij,https://example.com/b,false,Why\n'
        )
        assert rows[0].parse_error == 'redirect_automatically must be "true" or "false", not "maybe"'
        assert rows[1].parse_error == ''

    def test_short_row_is_a_row_error(self):
        rows = parse_guid_redirect_csv(HEADER + 'abcde,https://example.com/a\n')
        assert rows[0].parse_error == 'row is missing columns'

    def test_missing_column_is_a_file_error(self):
        with pytest.raises(ValueError, match='Missing column'):
            parse_guid_redirect_csv('guid,redirect_url,justification\nabcde,,Why\n')

    def test_empty_file_is_a_file_error(self):
        with pytest.raises(ValueError, match='empty'):
            parse_guid_redirect_csv(b'')

    def test_header_only_is_a_file_error(self):
        with pytest.raises(ValueError, match='no data rows'):
            parse_guid_redirect_csv(HEADER)

    def test_non_utf8_is_a_file_error(self):
        with pytest.raises(ValueError, match='UTF-8'):
            parse_guid_redirect_csv(HEADER.encode('utf-8') + b'abcde,,false,\xff\xfe\n')


@pytest.mark.django_db
class TestMalformedRowsInBatch:

    @pytest.fixture
    def admin_user(self):
        user = AuthUserFactory()
        user.user_permissions.add(Permission.objects.get(codename='change_guid_redirect'))
        return user

    def test_malformed_row_is_reported_and_other_rows_are_applied(self, admin_user):
        project = ProjectFactory()
        rows = parse_guid_redirect_csv(
            HEADER
            + f'{project._id},https://example.com/a,maybe,Why\n'
            + f'{project._id},https://example.com/a,false,Why\n'
        )

        report = update_guid_redirects(rows, admin_user)

        assert [result.reason for result in report.failed] == [
            'redirect_automatically must be "true" or "false", not "maybe"',
        ]
        assert Guid.objects.get(_id=project._id).redirect_url == 'https://example.com/a'
        assert AdminLogEntry.objects.filter(user=admin_user, action_flag=UPDATE_GUID_REDIRECT_URL).count() == 1
