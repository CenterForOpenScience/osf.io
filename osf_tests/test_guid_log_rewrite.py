import json
import re
from unittest import mock

import pytest

from addons.wiki.models import WikiPage
from framework.auth import Auth
from osf.models import NodeLog, PreprintLog, DraftRegistrationLog, GuidMetadataRecord
from osf.models.base import reassign_guid
from osf.utils import permissions
from osf.utils.guid_log_rewrite import (
    LOG_MODEL_NAMES,
    rewrite_params,
    snapshot_log_ids,
    sweep_chunk,
    task__rewrite_log_guid_references,
)
from osf_tests.factories import (
    AuthUserFactory,
    CommentFactory,
    NodeFactory,
    ProjectFactory,
    RegistrationFactory,
)
from website.project import new_private_link

OLD = 'uw7m8'
NEW = 'q4bfm'


class TestRewriteParams:

    @pytest.mark.parametrize('params, expected', [
        (
            {'node': OLD, 'project': OLD, 'parent_node': OLD, 'parent': OLD, 'registration': OLD, 'fork': OLD},
            {'node': NEW, 'project': NEW, 'parent_node': NEW, 'parent': NEW, 'registration': NEW, 'fork': NEW},
        ),
        ({'node': OLD, 'parent_node': None, 'registration': '357u8'}, {'node': NEW, 'parent_node': None, 'registration': '357u8'}),
        (
            {'pointer': {'id': OLD, 'url': f'/{OLD}/', 'title': 't', 'category': 'project'}},
            {'pointer': {'id': NEW, 'url': f'/{NEW}/', 'title': 't', 'category': 'project'}},
        ),
        (
            {'template_node': {'id': OLD, 'url': f'/{OLD}/', 'title': 't'}},
            {'template_node': {'id': NEW, 'url': f'/{NEW}/', 'title': 't'}},
        ),
        (
            {
                'source': {'nid': OLD, 'resource': OLD, 'url': f'/project/{OLD}/files/osfstorage/abc/', 'node': {'_id': OLD, 'url': f'/{OLD}/', 'title': 't'}},
                'destination': {'nid': 'zzzzz', 'node': {'_id': 'zzzzz', 'url': '/zzzzz/'}},
                'auth': {'id': OLD, 'email': f'{OLD}@osf.io', 'name': 'U'},
            },
            {
                'source': {'nid': NEW, 'resource': NEW, 'url': f'/project/{NEW}/files/osfstorage/abc/', 'node': {'_id': NEW, 'url': f'/{NEW}/', 'title': 't'}},
                'destination': {'nid': 'zzzzz', 'node': {'_id': 'zzzzz', 'url': '/zzzzz/'}},
                'auth': {'id': NEW, 'email': f'{NEW}@osf.io', 'name': 'U'},
            },
        ),
        (
            {
                'source': {'extra': {'checkout': OLD, 'guid': None, 'version': 2}},
                'destination': {'extra': {'checkout': OLD, 'hashes': {'md5': 'x', 'sha256': 'y'}}},
            },
            {
                'source': {'extra': {'checkout': NEW, 'guid': None, 'version': 2}},
                'destination': {'extra': {'checkout': NEW, 'hashes': {'md5': 'x', 'sha256': 'y'}}},
            },
        ),
        (
            {
                'auth': {'id': 'zzzzz', 'callback_url': f'http://web:5000/api/v1/project/{OLD}/waterbutler/logs/'},
                'request_meta': {
                    'method': 'POST',
                    'url': f'http://wb:7777/v1/resources/{OLD}/providers/osfstorage/5a8b/?fields=1',
                    'referrer': f'https://osf.io/{OLD}/files/',
                    'user_agent': 'Mozilla/5.0',
                },
            },
            {
                'auth': {'id': 'zzzzz', 'callback_url': f'http://web:5000/api/v1/project/{NEW}/waterbutler/logs/'},
                'request_meta': {
                    'method': 'POST',
                    'url': f'http://wb:7777/v1/resources/{NEW}/providers/osfstorage/5a8b/?fields=1',
                    'referrer': f'https://osf.io/{NEW}/files/',
                    'user_agent': 'Mozilla/5.0',
                },
            },
        ),
        (
            {'urls': {'view': f'/{OLD}/files/osfstorage/5a8b/', 'download': f'/project/{OLD}/files/osfstorage/5a8b/?action=download'}},
            {'urls': {'view': f'/{NEW}/files/osfstorage/5a8b/', 'download': f'/project/{NEW}/files/osfstorage/5a8b/?action=download'}},
        ),
        ({'file': {'name': 'f', 'url': f'https://osf.io/{OLD}/'}}, {'file': {'name': 'f', 'url': f'https://osf.io/{NEW}/'}}),
        ({'wiki': {'name': 'w', 'url': f'https://osf.io/{OLD}/wiki/w/'}}, {'wiki': {'name': 'w', 'url': f'https://osf.io/{NEW}/wiki/w/'}}),
        ({'contributors': [OLD, 'zzzzz']}, {'contributors': [NEW, 'zzzzz']}),
        ({'contributors': OLD}, {'contributors': NEW}),
        ({'contributors': {OLD: 'write', 'zzzzz': 'read'}}, {'contributors': {NEW: 'write', 'zzzzz': 'read'}}),
        ({'contributors': [{'nr_name': 'a', 'nr_email': 'a@b.c'}, OLD]}, {'contributors': [{'nr_name': 'a', 'nr_email': 'a@b.c'}, NEW]}),
        ({'user': OLD}, {'user': NEW}),
        ({'guid': OLD, 'urls': {'view': f'/{OLD}/'}}, {'guid': NEW, 'urls': {'view': f'/{NEW}/'}}),
        ([{'draft_registration': 'abcde', 'node': OLD}], [{'draft_registration': 'abcde', 'node': NEW}]),
    ])
    def test_rewrites_guid_references(self, params, expected):
        rewritten, changed = rewrite_params(params, OLD, NEW)
        assert rewritten == expected
        assert changed

    @pytest.mark.parametrize('params', [
        {},
        None,
        {'node': 'zzzzz'},
        {'title_new': f'about {OLD}', 'tag': OLD, 'updated_fields': {'x': {'old': OLD, 'new': 'b'}}, 'comment': OLD, 'page_id': OLD},
        {'institution': {'id': OLD, 'name': 'x'}, 'embargo_id': OLD, 'registration_approval_id': OLD},
        {'urls': {'view': f'/{OLD}x/files/', 'download': f'/x{OLD}/'}},
        {'contributors': [f'{OLD}x']},
        {'auth': {'id': 'zzzzz', 'email': f'{OLD}@gmail.com', 'name': OLD}},
        {'auth': {'id': 'zzzzz', 'email': f'{OLD}x@osf.io'}},
        {'auth': {'id': 'zzzzz', 'email': f'x{OLD}@osf.io'}},
        {'auth': {'email': None}},
        {'source': {'extra': {'checkout': None, 'guid': OLD}}, 'destination': {'extra': {'checkout': 'zzzzz'}}},
    ])
    def test_leaves_everything_else_alone(self, params):
        rewritten, changed = rewrite_params(params, OLD, NEW)
        assert rewritten == params
        assert not changed

    def test_is_idempotent_and_does_not_mutate_input(self):
        params = {'node': OLD, 'contributors': [OLD], 'pointer': {'id': OLD, 'url': f'/{OLD}/'}}
        snapshot = json.loads(json.dumps(params))
        once, _ = rewrite_params(params, OLD, NEW)
        assert params == snapshot
        twice, changed = rewrite_params(once, OLD, NEW)
        assert twice == once
        assert not changed


def _no_old_reference(old):
    pattern = re.compile(rf'(?<![A-Za-z0-9]){re.escape(old)}(?![A-Za-z0-9])')
    stale = []
    for model in (NodeLog, PreprintLog, DraftRegistrationLog):
        for log in model.objects.all():
            if pattern.search(json.dumps(log.params, default=str)):
                stale.append((model.__name__, log.action, log.params))
    return stale


def _reassign(guid_str, capture):
    with mock.patch('api.share.utils.update_share_after_guid_reassign'), \
            mock.patch('website.search.search.update_node'), \
            mock.patch('website.search.search.update_user'), \
            mock.patch.object(task__rewrite_log_guid_references, 'apply_async') as sweep, \
            capture(execute=True):
        old, new, referent = reassign_guid(guid_str)
    return old, new, referent, sweep.call_args.kwargs['kwargs']


def _run_sweep(kwargs, chunk_size=3):
    cursor = (0, 0)
    while cursor is not None:
        cursor = sweep_chunk(kwargs['old'], kwargs['new'], kwargs['snapshot'], *cursor, chunk_size=chunk_size)


def _waterbutler_payload(action, source_node, destination_node, user):

    def bundle(owner, name, extra):
        return {
            'kind': 'file', 'name': name, 'path': f'/5a8b{name}', 'provider': 'osfstorage',
            'materialized': name, 'nid': owner._id, 'resource': owner._id, 'addon': 'osfstorage',
            'url': f'/project/{owner._id}/files/osfstorage/5a8b{name}/',
            'node': {'_id': owner._id, 'url': f'/{owner._id}/', 'title': owner.title},
            'extra': extra,
        }
    destination_extra = {
        'guid': None, 'version': 1, 'downloads': 0, 'checkout': user._id, 'latestVersionSeen': None,
        'hashes': {'md5': 'd41d8cd98f00b204e9800998ecf8427e', 'sha256': 'e3b0c44298fc1c149afbf4c8996fb924'},
    }
    return {
        'action': action, 'action_meta': {'bytes_downloaded': 0, 'ip': '127.0.0.1'}, 'errors': [], 'time': 1.0,
        'auth': {
            'id': user._id, 'name': user.fullname, 'email': f'{user._id}@osf.io',
            'callback_url': f'http://web:5000/api/v1/project/{destination_node._id}/waterbutler/logs/',
        },
        'request_meta': {
            'method': 'POST', 'user_agent': 'Mozilla/5.0',
            'url': f'http://wb:7777/v1/resources/{source_node._id}/providers/osfstorage/5a8ba/',
            'referrer': f'https://osf.io/{source_node._id}/files/',
        },
        'source': bundle(source_node, 'a.txt', {}),
        'destination': bundle(destination_node, 'b.txt', destination_extra),
    }


@pytest.mark.django_db
@pytest.mark.usefixtures('no_gv_addons')
class TestReassignNodeRewritesLogs:

    @pytest.fixture
    def user(self):
        return AuthUserFactory()

    @pytest.fixture
    def graph(self, user):
        auth = Auth(user)
        parent = ProjectFactory(creator=user)
        node = NodeFactory(parent=parent, creator=user)
        child = NodeFactory(parent=node, creator=user)
        other = AuthUserFactory()
        node.add_contributor(other, auth=auth, save=True)
        node.update_contributor(other, permissions.WRITE, True, auth, save=True)
        node.remove_contributor(other, auth)
        unregistered = node.add_unregistered_contributor('Jane Doe', 'jane.doe@cos.io', auth=auth, save=True)
        node.set_title('A new title', auth, save=True)
        CommentFactory(node=node, user=user)
        registration = RegistrationFactory(project=node, creator=user)
        fork = node.fork_node(auth)
        linker = ProjectFactory(creator=user)
        linker.add_pointer(node, auth)
        template = node.use_as_template(auth)
        return {
            'node': node, 'parent': parent, 'child': child, 'registration': registration, 'fork': fork,
            'linker': linker, 'template': template, 'unregistered': unregistered,
        }

    def test_logs_of_node_and_relatives_are_rewritten_in_the_transaction(self, graph, django_capture_on_commit_callbacks):
        node = graph['node']
        old_id = node._id
        assert any(log.params.get('node') == old_id for log in node.logs.all())  # the test is meaningful

        old, new, _, _ = _reassign(old_id, django_capture_on_commit_callbacks)

        for name in ('node', 'parent', 'child', 'registration', 'fork', 'linker', 'template'):
            for log in graph[name].logs.all():
                assert not re.search(rf'\b{old}\b', json.dumps(log.params, default=str)), (name, log.action, log.params)
        assert all(log.params['node'] == new for log in node.logs.all())

    def test_nothing_refers_to_the_old_guid_once_the_sweep_has_run(self, graph, django_capture_on_commit_callbacks):
        old, new, _, sweep_kwargs = _reassign(graph['node']._id, django_capture_on_commit_callbacks)

        _run_sweep(sweep_kwargs)

        assert _no_old_reference(old) == []

    def test_unclaimed_records_are_rekeyed(self, graph, django_capture_on_commit_callbacks):
        unregistered = graph['unregistered']
        old_id = graph['node']._id
        assert old_id in unregistered.unclaimed_records

        old, new, _, _ = _reassign(old_id, django_capture_on_commit_callbacks)

        unregistered.refresh_from_db()
        assert old not in unregistered.unclaimed_records
        assert unregistered.unclaimed_records[new]['name'] == 'Jane Doe'

    def test_logs_that_mention_the_guid_on_unrelated_nodes_are_rewritten_by_the_sweep(
            self, graph, django_capture_on_commit_callbacks):
        node = graph['node']
        unrelated = ProjectFactory()
        log = unrelated.add_log(
            'addon_file_moved',
            params={'source': {'nid': node._id, 'node': {'_id': node._id, 'url': f'/{node._id}/'}},
                    'destination': {'nid': unrelated._id, 'node': {'_id': unrelated._id}}},
            auth=Auth(unrelated.creator),
            save=True,
        )

        old, new, _, sweep_kwargs = _reassign(node._id, django_capture_on_commit_callbacks)
        log.refresh_from_db()
        assert log.params['source']['nid'] == old  # not reachable through a foreign key

        _run_sweep(sweep_kwargs)
        log.refresh_from_db()
        assert log.params['source']['nid'] == new
        assert log.params['source']['node'] == {'_id': new, 'url': f'/{new}/'}
        assert log.params['destination']['nid'] == unrelated._id

    def test_sweep_does_not_touch_logs_written_after_the_reassignment(self, graph, django_capture_on_commit_callbacks):
        old, new, _, sweep_kwargs = _reassign(graph['node']._id, django_capture_on_commit_callbacks)
        reused = NodeLog.objects.create(action='project_created', params={'node': old}, node=graph['parent'])

        _run_sweep(sweep_kwargs)

        reused.refresh_from_db()
        assert reused.params == {'node': old}

    def test_sweep_task_enqueues_after_commit_and_reschedules_itself(self, graph, django_capture_on_commit_callbacks):
        _, _, _, sweep_kwargs = _reassign(graph['node']._id, django_capture_on_commit_callbacks)
        assert set(sweep_kwargs) == {'old', 'new', 'snapshot'}
        assert set(sweep_kwargs['snapshot']) == set(LOG_MODEL_NAMES)

        with mock.patch.object(task__rewrite_log_guid_references, 'apply_async') as reschedule:
            task__rewrite_log_guid_references(**sweep_kwargs, chunk_size=1)
        assert reschedule.call_args.kwargs['kwargs']['table_index'] == 0
        assert reschedule.call_args.kwargs['kwargs']['start_id'] == 1


@pytest.mark.django_db
@pytest.mark.usefixtures('no_gv_addons')
class TestEveryKindOfLogIsRewritten:
    """Drive the real code paths that write logs (rather than hand-written params) so that a log kind whose
    payload carries a guid in a shape ``GUID_PARAMS_SPEC`` does not know about fails here."""

    @pytest.fixture
    def user(self):
        return AuthUserFactory()

    @pytest.fixture
    def node(self, user):
        auth = Auth(user)
        node = ProjectFactory(creator=user)
        other = AuthUserFactory()
        node.add_contributor(other, auth=auth, save=True)
        node.update_contributor(other, permissions.WRITE, True, auth, save=True)
        node.move_contributor(other, auth, 0, save=True)
        node.set_visible(other, False, auth=auth, save=True)
        node.set_visible(other, True, auth=auth, save=True)
        node.remove_contributor(other, auth)
        node.add_unregistered_contributor('Jane Doe', 'jane.doe@cos.io', auth=auth, save=True)
        node.set_title('A new title', auth, save=True)
        node.set_description('A new description', auth, save=True)
        node.set_category('data', auth, save=True)
        node.add_tag('a-tag', auth, save=True)
        node.remove_tag('a-tag', auth, save=True)
        node.set_privacy('public', auth)
        node.set_privacy('private', auth=None)  # with an auth it checks storage usage, which needs WaterButler
        node.delete_addon('wiki', auth)
        node.add_addon('wiki', auth)
        node.update({'title': 'Updated through update()'}, auth=auth)
        WikiPage.objects.create_for_node(node, 'home', 'some content', auth).update(user, 'more content')
        CommentFactory(node=node, user=user)
        new_private_link('link', user, [node], anonymous=False)
        child = NodeFactory(parent=node, creator=user)
        linked = ProjectFactory(creator=user)
        node.add_pointer(linked, auth)
        node.add_pointer(ProjectFactory(creator=user, is_public=True), auth)
        node.rm_pointer(node.node_relations.filter(is_node_link=True).first(), auth)
        child.remove_node(auth)
        return node

    @pytest.fixture
    def file_node(self, node, user):
        file_node = node.get_addon('osfstorage').get_root().append_file('report.txt')
        file_node.add_tag('a-file-tag', Auth(user))
        return file_node

    def test_node_logs_of_every_kind(self, node, user, django_capture_on_commit_callbacks):
        other = ProjectFactory(creator=user)
        for action in (NodeLog.FILE_MOVED, NodeLog.FILE_COPIED, NodeLog.FILE_RENAMED):
            node.add_log(action, params=_waterbutler_payload('move', node, node, user), auth=Auth(user), save=True)
            other.add_log(action, params=_waterbutler_payload('move', node, other, user), auth=Auth(user), save=True)
        old_id = node._id
        kinds = {log.action for log in NodeLog.objects.filter(original_node=node)}
        assert len(kinds) > 20  # the fixture really exercised many kinds of logs
        assert [log.action for log in NodeLog.objects.all() if old_id in json.dumps(log.params)]

        old, new, _, sweep_kwargs = _reassign(old_id, django_capture_on_commit_callbacks)
        _run_sweep(sweep_kwargs)

        assert _no_old_reference(old) == []
        assert NodeLog.objects.filter(original_node=node).count() > 20
        assert all(log.params['node'] == new for log in node.logs.all() if log.original_node_id == node.pk)

    def test_file_guid_logs(self, file_node, node, user, django_capture_on_commit_callbacks):
        guid = file_node.get_guid(create=True)
        GuidMetadataRecord.objects.for_guid(guid._id).update({'title': 'File title'}, Auth(user))
        assert any(guid._id in json.dumps(log.params) for log in node.logs.all())

        old, new, _, sweep_kwargs = _reassign(guid._id, django_capture_on_commit_callbacks)
        _run_sweep(sweep_kwargs)

        assert _no_old_reference(old) == []
        assert any(new in json.dumps(log.params) for log in node.logs.all())


@pytest.mark.django_db
@pytest.mark.usefixtures('no_gv_addons')
class TestReassignUserRewritesLogs:

    def test_logs_that_initiated_by_or_only_mention_the_user_are_rewritten(self, django_capture_on_commit_callbacks):
        creator = AuthUserFactory()
        auth = Auth(creator)
        user = AuthUserFactory()
        node = ProjectFactory(creator=creator)
        node.add_contributor(user, auth=auth, save=True)
        node.update_contributor(user, permissions.WRITE, True, auth, save=True)
        node.set_visible(user, False, auth=auth, save=True)
        node.remove_contributor(user, auth)
        node.add_contributor(user, auth=Auth(creator), save=True)
        node.add_log('node_access_requests_enabled', params={'project': None, 'node': node._id, 'user': user._id},
                     auth=Auth(user), save=True)
        CommentFactory(node=node, user=user)
        old_id = user._id
        assert any(old_id in json.dumps(log.params) for log in node.logs.all())

        old, new, _, sweep_kwargs = _reassign(old_id, django_capture_on_commit_callbacks)
        _run_sweep(sweep_kwargs)

        assert _no_old_reference(old) == []
        mentions = [log for log in node.logs.filter(action=NodeLog.CONTRIB_ADDED)]
        assert any(new in log.params['contributors'] for log in mentions)
        assert node.logs.filter(user=user).exists()  # logs the user initiated are still attached to them

    def test_waterbutler_move_logs_of_the_user_are_rewritten(self, django_capture_on_commit_callbacks):
        user = AuthUserFactory()
        node = ProjectFactory(creator=user)
        other = ProjectFactory(creator=user)
        log = other.add_log(NodeLog.FILE_MOVED, params=_waterbutler_payload('move', node, other, user), auth=Auth(user), save=True)
        old_id = user._id
        assert log.params['auth']['email'] == f'{old_id}@osf.io'
        assert log.params['destination']['extra']['checkout'] == old_id

        old, new, _, sweep_kwargs = _reassign(old_id, django_capture_on_commit_callbacks)
        _run_sweep(sweep_kwargs)

        log.refresh_from_db()
        assert log.params['auth']['id'] == new
        assert log.params['auth']['email'] == f'{new}@osf.io'
        assert log.params['destination']['extra']['checkout'] == new
        assert log.params['destination']['extra']['guid'] is None  # nothing but the guid was touched
        assert _no_old_reference(old) == []


def test_sweep_task_is_registered_with_the_celery_worker():
    from website import settings

    assert 'osf.utils.guid_log_rewrite' in settings.CeleryConfig.imports
    assert task__rewrite_log_guid_references.name == 'osf.utils.guid_log_rewrite.task__rewrite_log_guid_references'


@pytest.mark.django_db
def test_snapshot_log_ids_covers_every_log_table():
    ProjectFactory()
    snapshot = snapshot_log_ids()
    assert set(snapshot) == set(LOG_MODEL_NAMES)
    assert snapshot['NodeLog'] == NodeLog.objects.latest('id').id
