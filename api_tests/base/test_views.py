import importlib

import pytest
from rest_framework import status as http_status

from unittest import mock

from tests.base import ApiTestCase
from osf_tests import factories
from osf.utils.permissions import READ, WRITE
from framework.auth.oauth_scopes import CoreScopes

from api.base.settings.defaults import API_BASE
from api.crossref.views import ParseCrossRefConfirmation
from api.metrics.views import (
    RawMetricsView,
    RegistriesModerationMetricsView,
    CountedAuthUsageView,
    MetricsOpenapiView,
    SSRMetricsView,
)
from api.users.views import (
    ClaimUser,
    ConfirmClaimUser,
    ResetPassword,
    ExternalLoginConfirmEmailView,
    ExternalLogin,
    ConfirmEmailView,
    SanctionResponseView,
    ResendConfirmation
)
from api.registrations.views import RegistrationCallbackView
from api.wb.views import MoveFileMetadataView, CopyFileMetadataView
from api.sendgrid.views import SendGridEventWebhook
from rest_framework.permissions import IsAuthenticatedOrReadOnly, IsAuthenticated
from api.base.permissions import TokenHasScope, Public, Special
from api.base.permission_audit import (
    APPROVED_PERMISSION_CLASSES,
    IGNORED_VIEW_MODULES,
    classify_view,
    get_unaudited_routes,
    get_view_classes,
    is_known_uncovered,
    view_path,
)
from api.base.known_uncovered_views import KNOWN_UNCOVERED_VIEWS
from api.base.views import root, status_check
from api.providers.views import RegistrationBulkCreate
from api.ia.views import IACallbackView
from website.settings import DEBUG_MODE
from website import maintenance

VIEW_CLASSES = get_view_classes()

# Plain DRF views rather than JSONAPIBaseView subclasses: no scopes, embeds or serializer_class.
NON_JSONAPI_VIEWS = [root.view_class, status_check.view_class, RegistrationBulkCreate, IACallbackView]


class TestApiBaseViews(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.EXCLUDED_VIEWS = [
            ConfirmClaimUser,
            ClaimUser,
            CopyFileMetadataView,
            CountedAuthUsageView,
            SSRMetricsView,
            MoveFileMetadataView,
            ParseCrossRefConfirmation,
            RawMetricsView,
            RegistriesModerationMetricsView,
            MetricsOpenapiView,
            ResetPassword,
            ExternalLoginConfirmEmailView,
            ConfirmEmailView,
            ExternalLogin,
            RegistrationCallbackView,
            SanctionResponseView,
            SendGridEventWebhook,
            ResendConfirmation,
            *NON_JSONAPI_VIEWS,
        ]

    def test_root_returns_200(self):
        res = self.app.get(f'/{API_BASE}')
        assert res.status_code == 200

    def test_does_not_exist_returns_404(self):
        res = self.app.get(
            '/{}{}'.format(API_BASE, 'notapage'),
            expect_errors=True
        )
        assert res.status_code == 404

    def test_does_not_exist_formatting(self):
        if DEBUG_MODE:
            self.skipTest('Skipped because debug mode')
        else:
            url = '/{}{}/'.format(API_BASE, 'notapage')
            res = self.app.get(url, expect_errors=True)
            errors = res.json['errors']
            assert isinstance(errors, list)
            assert errors[0] == {'detail': 'Not found.'}

    def test_view_classes_have_minimal_set_of_permissions_classes(self):
        base_permissions = [
            TokenHasScope,
            (IsAuthenticated, IsAuthenticatedOrReadOnly)
        ]
        for view in VIEW_CLASSES:
            if view in self.EXCLUDED_VIEWS:
                continue
            for cls in base_permissions:
                if isinstance(cls, tuple):
                    has_cls = any([c in view.permission_classes for c in cls])
                    assert has_cls, f'{view} lacks the appropriate permission classes'
                else:
                    assert cls in view.permission_classes, f'{view} lacks the appropriate permission classes'
            for key in [READ, WRITE]:
                scopes = getattr(view, f'required_{key}_scopes', None)
                assert bool(scopes)
                for scope in scopes:
                    assert scope is not None
                if key == WRITE:
                    assert CoreScopes.ALWAYS_PUBLIC not in scopes

    def test_view_discovery_is_not_vacuous(self):
        assert len(VIEW_CLASSES) > 100
        assert len(VIEW_CLASSES) == len(set(VIEW_CLASSES))
        from api.nodes.views import NodeList
        from api.metrics.views import RawMetricsView as _RawMetricsView
        assert NodeList in VIEW_CLASSES
        assert _RawMetricsView in VIEW_CLASSES
        # Views outside an ``api.<name>.urls`` module must be discovered too.
        from api.custom_metadata.views import CustomFileMetadataDetail, CustomItemMetadataDetail
        for view in (CustomFileMetadataDetail, CustomItemMetadataDetail, *NON_JSONAPI_VIEWS):
            assert view in VIEW_CLASSES

    def test_every_routed_view_is_discovered(self):
        # Reads the source, so views behind a condition (DEV_MODE, DEBUG) are caught too.
        import ast
        import importlib
        import pathlib
        import api
        root = pathlib.Path(api.__file__).parent
        routed = set()
        for urls in root.rglob('*urls.py'):
            if 'test' in urls.parts:
                continue
            module = importlib.import_module('.'.join(('api', *urls.relative_to(root).with_suffix('').parts)))
            for node in ast.walk(ast.parse(urls.read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, 'attr', None) == 'as_view':
                    view = eval(compile(ast.Expression(node.func.value), str(urls), 'eval'), vars(module))
                    if view.__module__.startswith('api.') and not view.__module__.startswith(IGNORED_VIEW_MODULES):
                        routed.add(view)
        missing = {view_path(view) for view in routed - set(VIEW_CLASSES)}
        assert not missing, f'Routed views the permission audit does not see: {missing}'

    def test_routes_without_permission_classes_are_known(self):
        assert [name for name, _ in get_unaudited_routes()] == ['waffle.views.waffle_json', 'waffle.views.wafflejs']

    def test_view_classes_have_approved_authorization_permission_class(self):
        uncovered = [view for view in VIEW_CLASSES if not classify_view(view)]
        unlisted = [
            f'{view_path(view)}: {[p.__name__ for p in view.permission_classes]}'
            for view in uncovered
            if not is_known_uncovered(view)
        ]
        assert not unlisted, (
            'Every API view must declare one of {} (use Public for intentionally open views, '
            'Special for views with bespoke access rules). Missing on:\n{}'.format(
                ', '.join(APPROVED_PERMISSION_CLASSES), '\n'.join(unlisted)
            )
        )

    def test_known_uncovered_views_list_only_shrinks(self):
        still_uncovered = {view_path(view) for view in VIEW_CLASSES if not classify_view(view)}
        stale = sorted(KNOWN_UNCOVERED_VIEWS - still_uncovered)
        assert not stale, (
            'These views are now covered (or no longer exist); remove them from '
            f'api/base/known_uncovered_views.py: {stale}'
        )

    def test_special_views_are_registered_with_tests(self):
        from api_tests.base.special_views import SPECIAL_VIEW_TESTS
        special_views = {v for v in VIEW_CLASSES if 'Special' in classify_view(v)}
        missing = special_views - set(SPECIAL_VIEW_TESTS)
        assert not missing, f'Special views need dedicated tests registered in SPECIAL_VIEW_TESTS: {missing}'
        stale = set(SPECIAL_VIEW_TESTS) - special_views
        assert not stale, f'SPECIAL_VIEW_TESTS lists views that are no longer Special: {stale}'
        for view, module in SPECIAL_VIEW_TESTS.items():
            importlib.import_module(module)  # the registered test module must exist

    def test_view_classes_support_embeds(self):
        for view in VIEW_CLASSES:
            if view in self.EXCLUDED_VIEWS:
                continue
            assert hasattr(view, '_get_embed_partial'), f'{view} lacks embed support'

    def test_view_classes_define_or_override_serializer_class(self):
        for view in VIEW_CLASSES:
            if view in NON_JSONAPI_VIEWS:
                continue
            has_serializer_class = getattr(view, 'serializer_class', None) or getattr(view, 'get_serializer_class', None)
            assert has_serializer_class, f'{view} should include serializer class or override get_serializer_class()'

    @mock.patch(
        'osf.models.OSFUser.is_confirmed',
        mock.PropertyMock(return_value=False)
    )
    def test_unconfirmed_user_gets_error(self):

        user = factories.AuthUserFactory()

        res = self.app.get(
            f'/{API_BASE}nodes/',
            auth=user.auth,
            expect_errors=True
        )
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST

    @mock.patch(
        'osf.models.OSFUser.is_disabled',
        mock.PropertyMock(return_value=True)
    )
    def test_disabled_user_gets_error(self):

        user = factories.AuthUserFactory()

        res = self.app.get(
            f'/{API_BASE}nodes/',
            auth=user.auth,
            expect_errors=True
        )
        assert res.status_code == http_status.HTTP_400_BAD_REQUEST


class TestStatusView(ApiTestCase):

    def test_status_view(self):
        url = f'/{API_BASE}status/'
        res = self.app.get(url)
        assert res.status_code == 200
        assert 'maintenance' in res.json
        assert res.json['maintenance'] is None

    def test_status_view_with_maintenance(self):
        maintenance.set_maintenance(message='test')
        url = f'/{API_BASE}status/'
        res = self.app.get(url)
        m = maintenance.get_maintenance()
        assert res.status_code == 200
        assert res.json['maintenance']['level'] == 1
        assert res.json['maintenance']['start'] == m['start']
        assert res.json['maintenance']['end'] == m['end']
        assert res.json['maintenance']['message'] == 'test'


class TestJSONAPIBaseView(ApiTestCase):

    def setUp(self):
        super().setUp()

        self.user = factories.AuthUserFactory()
        self.node = factories.ProjectFactory(creator=self.user)
        self.url = f'/{API_BASE}nodes/{self.node._id}/'
        for i in range(5):
            factories.ProjectFactory(parent=self.node, creator=self.user)
        for i in range(5):
            factories.ProjectFactory(parent=self.node)

    @mock.patch(
        'api.base.serializers.JSONAPISerializer.to_representation',
        autospec=True
    )
    def test_request_added_to_serializer_context(self, mock_to_representation):
        self.app.get(self.url, auth=self.user.auth)
        assert 'request' in mock_to_representation.call_args[0][0].context

    def test_reverse_sort_possible(self):
        response = self.app.get(
            'http://localhost:8000/v2/users/me/nodes/?sort=-title',
            auth=self.user.auth
        )
        assert response.status_code == 200


class TestSwaggerDocs(ApiTestCase):

    def test_swagger_docs_redirect_to_root(self):
        res = self.app.get('/v2/docs/')
        assert res.status_code == 302
        assert res.location == '/v2/'


class TestMarkerPermissions:

    @pytest.mark.parametrize('perm_class', [Public, Special])
    @pytest.mark.parametrize('method', ['get', 'post', 'put', 'patch', 'delete', 'options'])
    def test_never_blocks(self, perm_class, method):
        from django.contrib.auth.models import AnonymousUser
        from rest_framework.test import APIRequestFactory
        request = getattr(APIRequestFactory(), method)('/')
        for user in (AnonymousUser(), object()):
            request.user = user
            perm = perm_class()
            assert perm.has_permission(request, None) is True
            assert perm.has_object_permission(request, None, object()) is True

    def test_special_is_not_public(self):
        assert not issubclass(Special, Public)
        assert not issubclass(Public, Special)
