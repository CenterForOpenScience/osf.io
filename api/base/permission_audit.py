"""Audit of which permission classes protect each API view.

Single source of truth shared by the unit test in ``api_tests/base/test_views.py`` and the
``generate_api_permissions_report`` management command, so the two can never drift apart.
"""
import importlib

from api.base.known_uncovered_views import KNOWN_UNCOVERED_VIEWS

# The permission classes that count as "an appropriate authorization class". Full paths, so that an
# unrelated class that merely shares a name does not count. Subclasses of these do count.
APPROVED_PERMISSION_CLASSES = (
    'api.base.permissions.Public',
    'api.base.permissions.Special',
    'api.nodes.permissions.AdminOrPublic',
    'api.preprints.permissions.AdminOrPublic',
    'api.nodes.permissions.ContributorOrPublic',
    'api.wikis.permissions.ContributorOrPublic',
    'api.registrations.permissions.ContributorOrModeratorOrPublic',
    'api.registrations.permissions.ContributorOrModerator',
    'api.metrics.permissions.IsInstitutionalMetricsUser',
    'api.metrics.permissions.IsRawMetricsUser',
    'api.metrics.permissions.IsRegistriesModerationMetricsUser',
    'api.institutions.permissions.UserIsAffiliated',
)

ROOT_URLCONF = 'api.base.urls'


def _clean_pattern(pattern):
    return str(pattern).lstrip('^').rstrip('$').replace('(?P<version>(v2))', 'v2')


def _iter_url_patterns(patterns, prefix='/'):
    for patt in patterns:
        path = prefix + _clean_pattern(patt.pattern)
        nested = getattr(patt, 'url_patterns', None)
        if nested is not None:
            yield from _iter_url_patterns(nested, path)
        else:
            yield path, patt


def get_view_entries():
    entries = {}
    for path, patt in _iter_url_patterns(importlib.import_module(ROOT_URLCONF).urlpatterns):
        view_class = getattr(getattr(patt, 'callback', None), 'view_class', None)
        # Skip third-party views (waffle, silk, ...) and the test-only ``api.test`` app.
        module = getattr(view_class, '__module__', '')
        if not module.startswith('api.') or module.startswith('api.test.'):
            continue
        paths = entries.setdefault(view_class, [])
        if path not in paths:
            paths.append(path)
    return [(paths, view) for view, paths in entries.items()]


def get_view_classes():
    return [view for _, view in get_view_entries()]


def _class_path(klass):
    return f'{klass.__module__}.{klass.__qualname__}'


def classify_view(view):
    matched = []
    for perm in getattr(view, 'permission_classes', ()):
        for klass in getattr(perm, '__mro__', ()):
            if _class_path(klass) in APPROVED_PERMISSION_CLASSES and klass.__name__ not in matched:
                matched.append(klass.__name__)
    return matched


def view_path(view):
    return f'{view.__module__}.{view.__name__}'


def is_known_uncovered(view):
    return view_path(view) in KNOWN_UNCOVERED_VIEWS


def permission_class_paths(view):
    return [f'{p.__module__}.{p.__qualname__}' for p in getattr(view, 'permission_classes', ())]


def view_scopes(view):
    def _names(scopes):
        return sorted(str(getattr(s, 'name', s)) for s in (scopes or ()))
    return _names(getattr(view, 'required_read_scopes', None)), _names(getattr(view, 'required_write_scopes', None))
