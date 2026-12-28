import pytest

from api.base.settings.defaults import API_BASE
from osf_tests.factories import (
    ProjectFactory,
    AuthUserFactory
)
from rest_framework import exceptions


@pytest.fixture()
def user():
    return AuthUserFactory()


@pytest.mark.django_db
class TestExceptionFormatting:

    @pytest.fixture()
    def non_contrib(self):
        return AuthUserFactory()

    @pytest.fixture()
    def project_no_title(self):
        return {
            'data': {
                'attributes': {
                    'description': 'A Monument to Reason',
                    'category': 'data',
                    'type': 'nodes',
                }
            }
        }

    @pytest.fixture()
    def private_project(self, user):
        return ProjectFactory(is_public=False, creator=user)

    @pytest.fixture()
    def public_project(self, user):
        return ProjectFactory(is_public=True, creator=user)

    @pytest.fixture()
    def private_url(self, private_project):
        return f'/{API_BASE}nodes/{private_project._id}/'

    def test_exception_formatting(
            self, app, user, non_contrib, public_project,
            private_project, private_url, project_no_title):

        #   test_creates_project_with_no_title_formatting
        url = f'/{API_BASE}nodes/'
        res = app.post_json_api(
            url, project_no_title,
            auth=user.auth, expect_errors=True)
        assert res.status_code == 405

    #   test_node_does_not_exist_formatting
        url = '/{}nodes/{}/'.format(API_BASE, '12345')
        res = app.get(url, auth=user.auth, expect_errors=True)
        assert res.status_code == 404

    #   test_forbidden_formatting
        res = app.get(private_url, auth=non_contrib.auth, expect_errors=True)
        assert res.status_code == 403

    #   test_not_authorized_formatting
        res = app.get(private_url, expect_errors=True)
        errors = res.json['errors']
        assert isinstance(errors, list)
        assert errors[0] == {
            'detail': exceptions.NotAuthenticated.default_detail}

    #   test_update_project_with_no_title_or_category_formatting
        res = app.put_json_api(
            private_url,
            {
                'data': {
                    'type': 'nodes',
                    'id': private_project._id,
                    'attributes': {
                        'description': 'New description'}
                }
            },
            auth=user.auth, expect_errors=True)

        assert res.status_code == 400

        # project editing is allowed unless PROJECT_READ_ONLY is enabled
        res = app.put_json_api(
            private_url,
            {
                'data': {
                    'type': 'nodes',
                    'id': private_project._id,
                    'attributes': {
                        'title': 'title',
                        'description': 'New description',
                        'category': 'project'
                    }
                }
            },
            auth=user.auth, expect_errors=True)

        assert res.status_code == 200

    #   test_create_node_link_no_target_formatting
        url = f'{private_url}node_links/'
        res = app.post_json_api(url, {
            'data': {
                'type': 'node_links',
                'relationships': {
                    'nodes': {
                        'data': {
                            'id': '',
                            'type': 'nodes',
                        }
                    }
                }
            }
        }, auth=user.auth, expect_errors=True)
        assert res.status_code == 400

    #   test_node_link_already_exists
        url = f'{private_url}node_links/'
        res = app.post_json_api(url, {
            'data': {
                'type': 'node_links',
                'relationships': {
                    'nodes': {
                        'data': {
                            'id': public_project._id,
                            'type': 'nodes',
                        }
                    }
                }
            }
        }, auth=user.auth, expect_errors=True)
        assert res.status_code == 201

        res = app.post_json_api(url, {'data': {
            'type': 'node_links',
            'relationships': {
                'nodes': {
                    'data': {
                        'id': public_project._id,
                        'type': 'nodes'
                    }
                }
            }
        }}, auth=user.auth, expect_errors=True)
        assert res.status_code == 400
