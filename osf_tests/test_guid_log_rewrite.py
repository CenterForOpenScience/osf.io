import json
import re
from unittest import mock

import pytest
from django.core.management import call_command

from framework.auth import Auth
from osf.models import NodeLog, PreprintLog, DraftRegistrationLog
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
                'auth': {'id': OLD},
            },
            {
                'source': {'nid': NEW, 'resource': NEW, 'url': f'/project/{NEW}/files/osfstorage/abc/', 'node': {'_id': NEW, 'url': f'/{NEW}/', 'title': 't'}},
                'destination': {'nid': 'zzzzz', 'node': {'_id': 'zzzzz', 'url': '/zzzzz/'}},
                'auth': {'id': NEW},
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


@pytest.mark.django_db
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


@pytest.mark.django_db
class TestFixReassignedGuidLogsCommand:

    def test_repairs_logs_left_pointing_at_a_vanished_guid(self):
        node = ProjectFactory()
        NodeLog.objects.filter(node=node).update(params={'node': OLD, 'project': None})
        assert NodeLog.objects.filter(node=node).exists()

        call_command('fix_reassigned_guid_logs', old=OLD, new=node._id)

        assert all(log.params['node'] == node._id for log in NodeLog.objects.filter(node=node))

    def test_refuses_when_the_old_guid_is_in_use_again(self):
        node = ProjectFactory()
        other = ProjectFactory()
        with pytest.raises(Exception, match='in use again'):
            call_command('fix_reassigned_guid_logs', old=other._id, new=node._id)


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
