import pytest

from api.base.settings.defaults import API_BASE
from osf.models import NodeLog
from osf_tests.factories import AuthUserFactory, ProjectFactory


@pytest.mark.django_db
class TestNodeLogsWithStaleGuidReferences:

    @pytest.fixture()
    def user(self):
        return AuthUserFactory()

    @pytest.fixture()
    def node(self, user):
        return ProjectFactory(creator=user)

    def test_stale_node_project_and_pointer_do_not_break_the_log_list(self, app, user, node):
        NodeLog.objects.filter(node=node).update(
            params={
                'node': 'zzzzz',
                'project': 'yyyyy',
                'pointer': {'id': 'xxxxx', 'url': '/xxxxx/', 'title': 't', 'category': 'project'},
            },
        )
        res = app.get(f'/{API_BASE}nodes/{node._id}/logs/', auth=user.auth)

        assert res.status_code == 200
        params = res.json['data'][0]['attributes']['params']
        assert params['params_node'] is None
        assert params['params_project'] is None
        assert params['pointer'] is None

    def test_file_node_reference_without_a_title_does_not_break_the_log_list(self, app, user, node):
        NodeLog.objects.filter(node=node).update(
            params={
                'node': node._id,
                'destination': {'materialized': '/f', 'url': '/f', 'addon': 'osfstorage',
                                'node': {'_id': node._id, 'url': f'/{node._id}/'}},
            },
        )
        res = app.get(
            f'/{API_BASE}nodes/{node._id}/logs/?embed[]=original_node&embed[]=user&embed[]=linked_node'
            f'&embed[]=linked_registration&embed[]=template_node&page=1&page[size]=5',
            auth=user.auth,
        )

        assert res.status_code == 200
        assert res.json['data'][0]['attributes']['params']['destination']['node_title'] == node.title

    def test_stale_file_node_reference_does_not_break_the_log_list(self, app, user, node):
        NodeLog.objects.filter(node=node).update(
            params={
                'node': node._id,
                'source': {'materialized': '/f', 'url': '/f', 'addon': 'osfstorage',
                           'node': {'_id': 'zzzzz', 'url': '/zzzzz/', 'title': 't'}},
            },
        )
        res = app.get(f'/{API_BASE}nodes/{node._id}/logs/', auth=user.auth)

        assert res.status_code == 200
        assert res.json['data'][0]['attributes']['params']['source']['node_title'] == 'Private Component'
