"""API permission audit, shared by the unit tests and ``generate_api_permissions_report``."""
import importlib

from rest_framework.permissions import BasePermission

from api.base.known_uncovered_views import KNOWN_UNCOVERED_VIEWS

# Matched by full path through the MRO, so subclasses count and same-named classes do not.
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

# Their has_object_permission always returns True, so there is nothing to enforce.
NOOP_OBJECT_HOOKS = (
    'api.base.permissions.TokenHasScope',
    'api.base.permissions.Public',
    'api.base.permissions.Special',
)

# Routed only when DEV_MODE is on; listed so the audit is the same in every environment.
DEV_ONLY_ROUTES = {
    'api.registrations.views.RegistrationRegistrationsList': '/v2/registrations/(?P<node_id>\\w+)/registrations/',
}

# Routed views from these modules are redirects or tooling and are not audited.
IGNORED_VIEW_MODULES = ('django.views.generic', 'silk.', 'debug_toolbar.', 'api.test.')

_FILTERED_LIST = 'List: visibility is enforced by the queryset, there is no single object'
_PIGEON = 'has_permission runs the same pigeon token check'
_REFUSED = 'The view always answers 405'
_CREATE = 'Creates a new resource, there is no existing object'
_NO_NODE = 'Aggregate over all traffic with no object: MustBePublic restricts nothing here'

# (view path, method) pairs for which has_object_permission is not expected to run, with the reason.
NO_OBJECT_CHECK = {
    ('api.actions.views.ReviewActionListCreate', 'get'): _FILTERED_LIST,
    ('api.applications.views.ApplicationList', 'get'): _FILTERED_LIST,
    ('api.collections.views.CollectionList', 'get'): _FILTERED_LIST,
    ('api.draft_registrations.views.DraftRegistrationList', 'get'): _FILTERED_LIST,
    ('api.meetings.views.MeetingSubmissionList', 'get'): _FILTERED_LIST,
    ('api.preprint_providers.views.DeprecatedPreprintProviderPreprintList', 'get'): _FILTERED_LIST,
    ('api.preprints.views.PreprintList', 'get'): _FILTERED_LIST,
    ('api.preprints.views.PreprintVersionsList', 'get'): _FILTERED_LIST,
    ('api.providers.views.PreprintProviderPreprintList', 'get'): _FILTERED_LIST,
    ('api.schema_responses.views.SchemaResponseList', 'get'): _FILTERED_LIST,
    ('api.scopes.views.ScopeList', 'get'): _FILTERED_LIST,
    ('api.tokens.views.TokenList', 'get'): _FILTERED_LIST,
    ('api.users.views.UserList', 'get'): _FILTERED_LIST,
    ('api.applications.views.ApplicationList', 'post'): _CREATE,
    ('api.collections.views.CollectionList', 'post'): _CREATE,
    ('api.preprints.views.PreprintList', 'post'): _CREATE,
    ('api.tokens.views.TokenList', 'post'): _CREATE,
    ('api.metrics.views.UniqueUserVisitsQuery', 'get'): _NO_NODE,
    ('api.metrics.views.UserVisitsQuery', 'get'): _NO_NODE,
    ('api.preprints.views.PreprintIdentifierList', 'post'): 'Always errors before any check (read-only view)',
    ('api.sparse.views.SparseNodeChildrenList', 'post'): _REFUSED,
    ('api.registrations.views.RegistrationRegistrationsList', 'post'): 'Cannot succeed: a registration has no drafts',
    ('api.chronos.views.ChronosSubmissionList', 'get'): 'has_permission checks the preprint itself',
    ('api.ia.views.IACallbackView', 'post'): _PIGEON,
    ('api.identifiers.views.IdentifierList', 'get'): 'Base class route that always errors (get_object is not implemented)',
    ('api.identifiers.views.IdentifierList', 'post'): 'Base class route that always errors (no serializer class)',
    ('api.preprints.views.PreprintBibliographicContributorsList', 'post'): _REFUSED,
    ('api.preprints.views.PreprintInstitutionsRelationship', 'patch'): _REFUSED,
}

VIEW_LEVEL = 'view'
OBJECT_LEVEL = 'object'
HYBRID = 'hybrid'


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


def _iter_routes():
    return _iter_url_patterns(importlib.import_module(ROOT_URLCONF).urlpatterns)


def get_view_entries():
    entries = {}
    for path, patt in _iter_routes():
        view_class = getattr(getattr(patt, 'callback', None), 'view_class', None)
        module = getattr(view_class, '__module__', '')
        if not module.startswith('api.') or module.startswith(IGNORED_VIEW_MODULES):
            continue
        paths = entries.setdefault(view_class, [])
        if path not in paths:
            paths.append(path)
    for dotted, path in DEV_ONLY_ROUTES.items():
        module, name = dotted.rsplit('.', 1)
        entries.setdefault(getattr(importlib.import_module(module), name), [path])
    return [(paths, view) for view, paths in entries.items()]


def get_unaudited_routes():
    """Routes that are not ``api.*`` class-based views, so have no permission classes to audit."""
    routes = []
    for path, patt in _iter_routes():
        callback = getattr(patt, 'callback', None)
        target = getattr(callback, 'view_class', callback)
        module = getattr(target, '__module__', '')
        if module.startswith(IGNORED_VIEW_MODULES):
            continue
        if not hasattr(callback, 'view_class') or not module.startswith('api.'):
            routes.append((f'{module}.{target.__name__}', path))
    return sorted(routes)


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


def permission_type(perm):
    """Which hooks a permission class implements: view-level, object-level or hybrid."""
    has_view_hook = has_object_hook = False
    for klass in perm.__mro__:
        if klass in (BasePermission, object):
            break
        has_view_hook = has_view_hook or 'has_permission' in vars(klass)
        has_object_hook = has_object_hook or 'has_object_permission' in vars(klass)
    if not has_object_hook:
        return VIEW_LEVEL
    return HYBRID if has_view_hook else OBJECT_LEVEL


def is_noop_object_hook(perm):
    return _class_path(perm) in NOOP_OBJECT_HOOKS


def permission_label(perm):
    # PermissionWithGetter builds classes that are all named ``Perm``.
    if perm.__qualname__.endswith('.Perm'):
        return f'PermissionWithGetter({perm.__mro__[1].__name__})'
    return perm.__name__


def permission_type_labels(view):
    labels = []
    for perm in getattr(view, 'permission_classes', ()):
        noop = ' (no-op)' if is_noop_object_hook(perm) else ''
        labels.append(f'{permission_label(perm)}:{permission_type(perm)}{noop}')
    return labels


def object_permission_classes(view):
    """The view's permission classes whose has_object_permission must run."""
    return [
        perm for perm in getattr(view, 'permission_classes', ())
        if permission_type(perm) != VIEW_LEVEL and not is_noop_object_hook(perm)
    ]


def checked_methods(view):
    return [m for m in view.http_method_names if m not in ('options', 'head') and hasattr(view, m)]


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
