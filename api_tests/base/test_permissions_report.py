import csv
import io

import pytest
from django.core.management import call_command

from api.base.permission_audit import (
    classify_view,
    get_view_classes,
    is_known_uncovered,
    permission_type,
    view_path,
)
from api.base.permissions import Public, Special
from osf.management.commands.generate_api_permissions_report import (
    generate_api_permissions_report_csv,
    generate_api_permissions_report_text,
)


class _Perm:
    pass


def _view(*perms):
    return type('V', (), {'permission_classes': perms})


class TestClassifyView:

    def test_matches_marker_classes(self):
        assert classify_view(_view(Public)) == ['Public']
        assert classify_view(_view(Special)) == ['Special']

    def test_matches_subclass_through_mro(self):
        class Child(Public):
            pass
        assert classify_view(_view(Child)) == ['Public']

    def test_matches_same_name_in_different_modules(self):
        from api.nodes.permissions import ContributorOrPublic as A
        from api.wikis.permissions import ContributorOrPublic as B
        assert classify_view(_view(A)) == classify_view(_view(B)) == ['ContributorOrPublic']

    def test_unapproved_is_empty(self):
        assert classify_view(_view(_Perm)) == []
        assert classify_view(_view()) == []

    def test_same_name_elsewhere_is_not_approved(self):
        assert classify_view(_view(type('Public', (), {}))) == []


class TestPermissionType:

    def test_types(self):
        from rest_framework.permissions import BasePermission

        class ViewLevel(BasePermission):
            def has_permission(self, request, view):
                return True

        class ObjectLevel(BasePermission):
            def has_object_permission(self, request, view, obj):
                return True

        class Hybrid(ViewLevel, ObjectLevel):
            pass

        assert permission_type(ViewLevel) == 'view'
        assert permission_type(ObjectLevel) == 'object'
        assert permission_type(Hybrid) == 'hybrid'
        assert permission_type(type('Child', (ObjectLevel,), {})) == 'object'


@pytest.mark.django_db
class TestPermissionsReport:

    def parse(self):
        rows = list(csv.DictReader(io.StringIO(generate_api_permissions_report_csv().getvalue())))
        return [r for r in rows if r['status'] != 'not_drf']

    def test_every_view_appears_exactly_once(self):
        rows = self.parse()
        expected = sorted(view_path(v) for v in get_view_classes())
        assert sorted(r['view'] for r in rows) == expected

    def test_url_patterns_are_full_paths(self):
        by_view = {r['view']: r['url_patterns'] for r in self.parse()}
        assert all(p.startswith('/') for patterns in by_view.values() for p in patterns.split(';'))
        assert by_view['api.base.views.status_check'] == '/v2/status/'

    def test_status_column(self):
        for row in self.parse():
            if row['approved_permission_classes']:
                assert row['status'] == 'covered'
            else:
                assert row['status'] in ('known_uncovered', 'uncovered')
        assert not [r for r in self.parse() if r['status'] == 'uncovered']

    def test_permission_class_types(self):
        by_view = {r['view']: r for r in self.parse()}
        types = by_view['api.nodes.views.NodeDetail']['permission_class_types'].split(';')
        assert 'ContributorOrPublic:object' in types
        assert 'TokenHasScope:hybrid (no-op)' in types
        assert 'IsAuthenticatedOrReadOnly:view' in types
        files = by_view['api.nodes.views.NodeFileDetail']['permission_class_types']
        assert 'PermissionWithGetter(ContributorOrPublic):object' in files
        assert by_view['api.tokens.views.TokenList']['no_object_check'].startswith('GET: ')

    def test_known_uncovered_matches_helper(self):
        by_view = {view_path(v): v for v in get_view_classes()}
        for row in self.parse():
            if row['status'] == 'known_uncovered':
                assert is_known_uncovered(by_view[row['view']])

    def test_text_report_and_command(self, tmp_path):
        text = generate_api_permissions_report_text()
        assert 'Public (' in text
        assert 'No uncovered views.' in text
        out = tmp_path / 'report.csv'
        call_command('generate_api_permissions_report', output=str(out))
        assert out.read_text().startswith('view,url_patterns,approved_permission_classes,status')
