import pytest

from framework.auth import Auth
from osf.utils import permissions
from osf_tests.factories import AuthUserFactory, NodeFactory, ProjectFactory, UserFactory
from tests.base import OsfTestCase
from tests.utils import capture_notifications


@pytest.mark.enable_bookmark_creation
class TestProjectContributorViews(OsfTestCase):

    def setUp(self):
        super().setUp()
        self.user1 = AuthUserFactory()
        self.user1.save()
        self.consolidate_auth1 = Auth(user=self.user1)
        self.auth = self.user1.auth
        self.user2 = AuthUserFactory()
        self.curator = AuthUserFactory()
        self.auth2 = self.user2.auth
        # A project has 2 contributors
        self.project = ProjectFactory(
            title='Ham',
            description='Honey-baked',
            creator=self.user1
        )
        self.project.add_contributor(self.user2, auth=Auth(self.user1))
        self.project.add_contributor(
            self.curator,
            auth=Auth(self.curator),
            permissions='write',
            visible=False,
            make_curator=True
        )
        self.project.save()

        self.project2 = ProjectFactory(
            title='Tofu',
            description='Glazed',
            creator=self.user1
        )
        self.project2.add_contributor(self.user2, auth=Auth(self.user1))

        self.project2.save()

    def test_remove_only_visible_contributor_return_false(self):
        user1_contrib = self.project.contributor_set.get(user=self.user1)
        user1_contrib.visible = False
        user1_contrib.save()
        ret = self.project.remove_contributor(contributor=self.user2, auth=self.consolidate_auth1)
        assert not ret
        assert self.project.is_contributor(self.user2)

    def test_can_view_nested_project_as_admin(self):
        self.parent_project = NodeFactory(
            title='parent project',
            category='project',
            parent=self.project,
            is_public=False
        )
        self.parent_project.save()
        self.child_project = NodeFactory(
            title='child project',
            category='project',
            parent=self.parent_project,
            is_public=False
        )
        self.child_project.save()
        url = self.child_project.web_url_for('view_project')
        res = self.app.get(url, auth=self.auth)
        assert 'Private Project' not in res.text
        assert 'parent project' in res.text

    def test_project_api_url(self):
        res = self.app.get(
            self.project.api_url,
            auth=self.auth
        )
        data = res.json
        assert data['node']['category'] == 'Project'
        assert data['node']['node_type'] == 'project'

        assert data['node']['title'] == self.project.title
        assert data['node']['is_public'] == self.project.is_public
        assert data['node']['is_registration'] == False
        assert data['node']['id'] == self.project._primary_key
        assert data['user']['is_contributor']
        assert data['node']['description'] == self.project.description
        assert data['node']['url'] == self.project.url
        assert data['node']['tags'] == list(self.project.tags.values_list('name', flat=True))
        assert 'forked_date' in data['node']
        assert 'registered_from_url' in data['node']
        # TODO: Test "parent" and "user" output

    def test_get_contributors_abbrev(self):
        # create a project with 3 registered contributors
        project = ProjectFactory(creator=self.user1, is_public=True)
        reg_user1, reg_user2 = UserFactory(), UserFactory()
        with capture_notifications():
            project.add_contributors(
                [
                    {
                        'user': reg_user1,
                        'permissions': permissions.ADMIN,
                        'visible': True
                    },
                    {
                        'user': reg_user2,
                        'permissions': permissions.ADMIN,
                        'visible': True
                    },
                ],
                notification_type=None,
            )

        # add an unregistered contributor
        project.add_unregistered_contributor(
            fullname='Jalen Hurts',
            email='gobirds@eagle.fly',
            auth=self.consolidate_auth1,
        )

        res = self.app.get(
            project.api_url_for('get_node_contributors_abbrev'),
            auth=self.auth
        )
        assert len(project.contributors) == 4
        assert len(res.json['contributors']) == 3
        assert len(res.json['others_count']) == 1
        assert res.json['contributors'][0]['separator'] == ','
        assert res.json['contributors'][1]['separator'] == ','
        assert res.json['contributors'][2]['separator'] == ' &'
