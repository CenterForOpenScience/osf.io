from unittest import mock

import pytest

from api.share import utils
from osf.metadata.osf_gathering import OsfmapPartition
from osf.models import NodeRelation
from osf_tests.factories import AuthUserFactory, NodeFactory, PreprintFactory, ProjectFactory, RegistrationFactory


@pytest.mark.django_db
class TestDeleteShareRecordsForOldGuid:
    def test_deletes_every_partition_under_old_id(self):
        node = NodeFactory()
        ok = mock.Mock(status_code=200, raise_for_status=mock.Mock())
        with mock.patch('api.share.utils.requests.delete', return_value=ok) as mock_delete:
            utils.task__delete_share_records_for_old_guid('oldid', node._id)
        identifiers = [c.kwargs['params']['record_identifier'] for c in mock_delete.call_args_list]
        assert identifiers == [
            'oldid' if not p.is_supplementary else f'oldid/{p.name}' for p in OsfmapPartition
        ]

    def test_deletes_cedar_records_under_old_id(self):
        node = NodeFactory()
        ok = mock.Mock(status_code=200, raise_for_status=mock.Mock())
        with mock.patch('api.share.utils.requests.delete', return_value=ok) as mock_delete:
            utils.task__delete_share_records_for_old_guid('oldid', node._id, ['tmpl1'])
        assert mock_delete.call_args_list[-1].kwargs['params']['record_identifier'] == 'oldid/CedarMetadataRecord:tmpl1'

    def test_noop_when_share_disabled(self):
        node = NodeFactory()
        with mock.patch.object(utils.settings, 'SHARE_ENABLED', False), \
                mock.patch('api.share.utils.enqueue_task') as mock_enqueue:
            utils.update_share_after_guid_reassign(node, 'oldid')
        mock_enqueue.assert_not_called()

    def test_enqueues_update_and_delete(self):
        node = NodeFactory()
        with mock.patch.object(utils.settings, 'SHARE_ENABLED', True), \
                mock.patch('api.share.utils.enqueue_task') as mock_enqueue:
            utils.update_share_after_guid_reassign(node, 'oldid')
        assert mock_enqueue.call_count == 3
        assert mock_enqueue.call_args_list[-1].args[0] == \
            utils.task__update_share_for_related_after_guid_reassign.s(node._id)


def _related(resource):
    return [set(qs) for qs in utils.get_related_querysets_after_guid_reassign(resource)]


@pytest.mark.django_db
class TestRelatedAfterGuidReassign:
    def test_user_related_is_public_visible_contributions(self):
        user = AuthUserFactory()
        public_project = ProjectFactory(creator=user, is_public=True)
        ProjectFactory(creator=user, is_public=False)
        ProjectFactory(is_public=True)  # someone else's
        hidden = ProjectFactory(is_public=True)
        hidden.add_contributor(user, visible=False, save=True)
        preprint = PreprintFactory(creator=user)
        nodes, preprints = _related(user)
        assert nodes == {public_project}
        assert preprints == {preprint}

    def test_node_related(self):
        user = AuthUserFactory()
        parent = ProjectFactory(creator=user, is_public=True)
        node = NodeFactory(creator=user, parent=parent, is_public=True)
        child = NodeFactory(creator=user, parent=node, is_public=True)
        NodeFactory(creator=user, parent=node, is_public=False)
        linker = ProjectFactory(creator=user, is_public=True)
        NodeRelation.objects.create(parent=linker, child=node, is_node_link=True)
        registration = RegistrationFactory(project=node, creator=user, is_public=True)
        file_with_guid = node.get_addon('osfstorage').get_root().append_file('a.txt')
        file_with_guid.get_guid(create=True)
        node.get_addon('osfstorage').get_root().append_file('no-guid.txt')
        nodes, preprints, files = _related(node)
        assert {n.pk for n in nodes} == {parent.pk, child.pk, linker.pk, registration.pk}
        assert preprints == set()
        assert {f.pk for f in files} == {file_with_guid.pk}

    def test_root_node_related_includes_all_descendants(self):
        user = AuthUserFactory()
        root = ProjectFactory(creator=user, is_public=True)
        child = NodeFactory(creator=user, parent=root, is_public=True)
        grandchild = NodeFactory(creator=user, parent=child, is_public=True)
        nodes, _, _ = _related(root)
        assert {n.pk for n in nodes} == {child.pk, grandchild.pk}

    def test_private_node_has_no_related(self):
        node = ProjectFactory(is_public=False)
        NodeFactory(creator=node.creator, parent=node, is_public=True)
        assert _related(node) == []

    def test_file_related_is_its_public_target(self):
        node = ProjectFactory(is_public=True)
        file = node.get_addon('osfstorage').get_root().append_file('a.txt')
        assert _related(file) == [{node}]

    def test_task_queues_one_chunk_then_reschedules_itself(self):
        user = AuthUserFactory()
        projects = sorted((ProjectFactory(creator=user, is_public=True) for _ in range(3)), key=lambda p: p.pk)
        task = utils.task__update_share_for_related_after_guid_reassign
        with mock.patch.object(utils.task__update_share, 'apply_async') as mock_update, \
                mock.patch.object(task, 'apply_async') as mock_next:
            task(user._id, chunk_size=2)
        assert [c.kwargs['kwargs']['guid'] for c in mock_update.call_args_list] == [p._id for p in projects[:2]]
        assert mock_next.call_args.kwargs['kwargs'] == {
            'new_osfid': user._id, 'queryset_index': 0, 'start_id': projects[1].pk + 1, 'chunk_size': 2,
        }
        assert mock_next.call_args.kwargs['countdown'] == utils.GUID_REASSIGN_RELATED_CHUNK_DELAY

    def test_task_finishes_when_nothing_is_left(self):
        user = AuthUserFactory()
        project = ProjectFactory(creator=user, is_public=True)
        task = utils.task__update_share_for_related_after_guid_reassign
        with mock.patch.object(utils.task__update_share, 'apply_async') as mock_update, \
                mock.patch.object(task, 'apply_async') as mock_next:
            task(user._id, queryset_index=0, start_id=project.pk + 1)
        mock_update.assert_not_called()
        mock_next.assert_not_called()
