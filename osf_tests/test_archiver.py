import datetime
import functools
import random
from contextlib import ExitStack, contextmanager

import responses
from unittest import mock
from django.utils import timezone
from django.db import IntegrityError
import pytest

from framework.auth import Auth
from framework.celery_tasks import handlers
from framework.exceptions import HTTPError

from website.archiver import (
    ARCHIVER_FAILURE,
    ARCHIVER_INITIATED,
    ARCHIVER_NETWORK_ERROR,
    ARCHIVER_SUCCESS,
)
from website.archiver import utils as archiver_utils
from website.app import *  # noqa: F403
from website.archiver import listeners
from website.archiver.tasks import *   # noqa: F403

from osf.models import Guid, RegistrationSchema, Registration, NotificationTypeEnum
from osf.models.schema_response import SchemaResponse
from osf.utils.workflows import ApprovalStates
from osf.models.archive import ArchiveTarget, ArchiveJob
from osf.models.base import generate_object_id
from osf.utils.migrations import map_schema_to_schemablocks
from addons.base.models import BaseStorageAddon
from api.base.utils import waterbutler_api_url_for

from osf.management.commands import force_archive as force_archive_command
from osf_tests import factories
from tests.base import OsfTestCase, fake
from tests import utils as test_utils
from tests.utils import unique as _unique, capture_notifications

pytestmark = pytest.mark.django_db

SILENT_LOGGERS = (
    'framework.celery_tasks.utils',
    'website.app',
    'website.archiver.tasks',
)
for each in SILENT_LOGGERS:
    logging.getLogger(each).setLevel(logging.CRITICAL)

sha256_factory = _unique(fake.sha256)
id_factory = _unique(generate_object_id)

@contextmanager
def nested(*contexts):
    """
    Reimplementation of nested in python 3.
    """
    with ExitStack() as stack:
        for ctx in contexts:
            stack.enter_context(ctx)
        yield contexts

def file_factory(name=None, sha256=None):
    file_id = id_factory()
    # generate_metadata keys responses by file name, so two files must not share one
    fname = name or f'{fake.word()}-{file_id}'
    return {
        'path': '/' + file_id,
        'name': fname,
        'kind': 'file',
        'size': random.randint(4, 4000),
        'extra': {
            'hashes': {
                'sha256': sha256 or sha256_factory()
            }
        }
    }

def folder_factory(depth, num_files, num_folders, path_above):
    new_path = os.path.join(path_above.rstrip('/'), fake.word())
    return {
        'path': new_path,
        'kind': 'folder',
        'children': [
            file_factory()
            for i in range(num_files)
        ] + [
            folder_factory(depth - 1, num_files, num_folders, new_path)
        ] if depth > 0 else []
    }

def file_tree_factory(depth, num_files, num_folders):
    return {
        'path': '/',
        'kind': 'folder',
        'children': [
            file_factory()
            for i in range(num_files)
        ] + [
            folder_factory(depth - 1, num_files, num_folders, '/')
        ] if depth > 0 else []
    }

def select_files_from_tree(file_tree):
    """
    Select a file from every depth of a file_tree. This implementation relies on:
      - every folder has a subtree of equal depth (i.e. any folder selection is
      adequate to select a file from the maximum depth)
    The file_tree_factory fulfills this condition.
    """
    selected = {}
    stack = [file_tree]
    while len(stack):
        file_node = stack.pop(0)
        target_files = [f for f in file_node['children'] if f['kind'] == 'file']
        if target_files:
            target_file = target_files[0]
            selected[target_file['extra']['hashes']['sha256']] = target_file
        target_folders = [f for f in file_node['children'] if f['kind'] == 'folder']
        if target_folders:
            stack.append(target_folders[0])
    return selected

FILE_TREE = {
    'path': '/',
    'name': '',
    'kind': 'folder',
    'size': '100',
    'children': [
        {
            'path': '/1234567',
            'name': 'Afile.file',
            'kind': 'file',
            'size': '128',
        },
        {
            'path': '/qwerty',
            'name': 'A Folder',
            'kind': 'folder',
            'children': [
                {
                    'path': '/qwerty/asdfgh',
                    'name': 'coolphoto.png',
                    'kind': 'file',
                    'size': '256',
                }
            ],
        }
    ],
}

WB_FILE_TREE = {
    'attributes': {
        'path': '/',
        'name': '',
        'kind': 'folder',
        'size': '100',
        'children': [
            {
                'attributes': {
                    'path': '/1234567',
                    'name': 'Afile.file',
                    'kind': 'file',
                    'size': '128',
                }
            },
            {
                'attributes': {
                    'path': '/qwerty',
                    'name': 'A Folder',
                    'kind': 'folder',
                    'children': [
                        {
                            'attributes': {
                                'path': '/qwerty/asdfgh',
                                'name': 'coolphoto.png',
                                'kind': 'file',
                                'size': '256',
                            }
                        }
                    ],
                }
            }
        ],
    }
}


class MockAddon:

    complete = True
    config = mock.MagicMock()

    def __init__(self, **kwargs):
        self._id = fake.md5()

    def _get_file_tree(self, user, version):
        return FILE_TREE

    def after_register(self, *args):
        return None, None

    @property
    def archive_folder_name(self):
        return 'Some Archive'

    def archive_errors(self):
        return False

mock_osfstorage = MockAddon()
mock_osfstorage.config.short_name = 'osfstorage'
mock_dropbox = MockAddon()
mock_dropbox.config.short_name = 'dropbox'

active_addons = {'osfstorage', 'dropbox'}

def _mock_get_addon(name, *args, **kwargs):
    if name not in active_addons:
        return None
    if name == 'dropbox':
        return mock_dropbox
    if name == 'osfstorage':
        return mock_osfstorage

def _mock_delete_addon(name, *args, **kwargs):
    try:
        active_addons.remove(name)
    except ValueError:
        pass

def _mock_get_or_add(name, *args, **kwargs):
    active_addons.add(name)
    return _mock_get_addon(name)

def use_fake_addons(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with nested(
            mock.patch('osf.models.mixins.AddonModelMixin.add_addon', mock.Mock(side_effect=_mock_get_or_add)),
            mock.patch('osf.models.mixins.AddonModelMixin.get_addon', mock.Mock(side_effect=_mock_get_addon)),
            mock.patch('osf.models.mixins.AddonModelMixin.delete_addon', mock.Mock(side_effect=_mock_delete_addon)),
            mock.patch('osf.models.mixins.AddonModelMixin.get_or_add_addon', mock.Mock(side_effect=_mock_get_or_add))
        ):
            ret = func(*args, **kwargs)
            return ret
    return wrapper

def generate_file_tree(nodes):
    file_trees = {
        n._id: file_tree_factory(3, 3, 3)
        for n in nodes
    }

    selected_files = {}
    selected_file_node_index = {}
    for n in nodes:
        file_tree = file_trees[n._id]
        selected = select_files_from_tree(file_tree)
        selected_file_node_index.update({
            sha256: n._id
            for sha256 in selected.keys()
        })
        selected_files.update(selected)  # select files from each Node
    return file_trees, selected_files, selected_file_node_index

def generate_schema_from_data(data):
    def from_property(id, prop):
        if isinstance(prop.get('value'), dict):
            return {
                'id': id,
                'type': 'object',
                'properties': [
                    from_property(pid, sp)
                    for pid, sp in list(prop['value'].items())
                ]
            }
        else:
            return {
                'id': id,
                'type': 'osf-upload' if prop.get('extra') else 'string',
                'format': 'osf-upload-open' if prop.get('extra') else 'text'
            }

    def from_question(qid, question):
        if question.get('extra'):
            return {
                'qid': qid,
                'type': 'osf-upload',
                'format': 'osf-upload-open',
            }
        elif isinstance(question.get('value'), dict):
            return {
                'qid': qid,
                'type': 'object',
                'properties': [
                    from_property(id, value)
                    for id, value in list(question.get('value').items())
                ]
            }
        else:
            return {
                'qid': qid,
                'type': 'string',
                'format': 'text'
            }
    _schema = {
        'name': 'Test',
        'version': 2,
        'config': {
            'hasFiles': True
        },
        'pages': [{
            'id': 'page1',
            'questions': [
                from_question(qid, q)
                for qid, q in data.items()
            ]
        }]
    }
    schema = RegistrationSchema(
        name=_schema['name'],
        schema_version=_schema['version'],
        schema=_schema
    )
    try:
        schema.save()
    except IntegrityError:

        # Unfortunately, we don't have db isolation between test cases for some
        # reason. Update the doc currently in the db rather than saving a new
        # one.

        schema = RegistrationSchema.objects.get(name=_schema['name'], schema_version=_schema['version'])
        schema.schema = _schema
        schema.save()

    map_schema_to_schemablocks(schema)

    return schema

def generate_metadata(file_trees, selected_files, node_index):
    uploader_types = {
        ('q_' + selected_file['name']): {
            'extra': [{
                'sha256': sha256,
                'viewUrl': f"/project/{node_index[sha256]}/files/osfstorage{selected_file['path']}",
                'selectedFileName': selected_file['name'],
                'nodeId': node_index[sha256]
            }]
        }
        for sha256, selected_file in selected_files.items()
    }
    other_questions = {
        f'q{i}': {
            'value': fake.word()
        }
        for i in range(5)
    }
    return dict(**uploader_types, **other_questions)

def generate_file_input_metadata(node, files):
    return {
        ('q_' + file_info['name']): {
            'extra': [{
                'sha256': file_info['extra']['hashes']['sha256'],
                'viewUrl': f"/project/{node._id}/files/osfstorage{file_info['path']}",
                'selectedFileName': file_info['name'],
                'nodeId': node._id
            }]
        }
        for file_info in files
    }

class ArchiverTestCase(OsfTestCase):

    def setUp(self):
        super().setUp()

        handlers.celery_before_request()
        self.user = factories.UserFactory()
        self.auth = Auth(user=self.user)
        self.src = factories.NodeFactory(creator=self.user)
        self.dst = factories.RegistrationFactory(user=self.user, project=self.src, send_signals=False, archive=True)
        archiver_utils.before_archive(self.dst, self.user)
        self.archive_job = self.dst.archive_job

class TestStorageAddonBase(ArchiverTestCase):
    tree_root = WB_FILE_TREE['attributes']['children']
    tree_child = tree_root[0]
    tree_grandchild = tree_root[1]['attributes']['children']
    tree_great_grandchild = tree_grandchild[0]

    URLS = ['/', '/1234567', '/qwerty', '/qwerty/asdfgh']

    def get_resp(self, url):
        if '/qwerty/asdfgh' in url:
            return dict(data=self.tree_great_grandchild)
        if '/qwerty' in url:
            return dict(data=self.tree_grandchild)
        if '/1234567' in url:
            return dict(data=self.tree_child)
        return dict(data=self.tree_root)

    @responses.activate
    def _test__get_file_tree(self, addon_short_name):
        cookie = self.user.get_or_create_cookie().decode()
        for path in self.URLS:
            url = waterbutler_api_url_for(
                self.src._id,
                addon_short_name,
                path=path,
                user=self.user,
                view_only=True,
                _internal=True,
                cookie=cookie,
                base_url=self.src.osfstorage_region.waterbutler_url
            )
            responses.add(
                responses.Response(
                    method=responses.GET,
                    url=url,
                    json=self.get_resp(url),
                    content_type='application/json'
                )
            )
        addon = self.src.get_or_add_addon(addon_short_name, auth=self.auth)
        root = {
            'path': '/',
            'name': '',
            'kind': 'folder',
            # Regression test for OSF-8696 confirming that size attr does not stop folders from recursing
            'size': '100',
        }
        file_tree = addon._get_file_tree(root, self.user, cookie)
        assert FILE_TREE == file_tree
        assert len(responses.calls) == 2

        # Makes a request for folders ('/qwerty') but not files ('/1234567', '/qwerty/asdfgh')
        requests_made_urls = [call.request.url for call in responses.calls]
        assert any('/qwerty' in url for url in requests_made_urls)
        assert not any('/1234567' in url for url in requests_made_urls)
        assert not any('/qwerty/asdfgh' in url for url in requests_made_urls)

    def _test_addon(self, addon_short_name):
        self._test__get_file_tree(addon_short_name)

    # @pytest.mark.skip('Unskip when figshare addon is implemented')
    def test_addons(self):
        #  Test that each addon in settings.ADDONS_ARCHIVABLE other than wiki/forward implements the StorageAddonBase interface
        for addon in [a for a in settings.ADDONS_ARCHIVABLE if a not in ['wiki', 'forward']]:
            self._test_addon(addon)

class TestArchiverTasks(ArchiverTestCase):

    @mock.patch('framework.celery_tasks.handlers.enqueue_task')
    @mock.patch('celery.chain')
    def test_archive(self, mock_chain, mock_enqueue):
        archive(job_pk=self.archive_job._id)
        targets = [self.src.get_addon(name) for name in settings.ADDONS_ARCHIVABLE]
        target_addons = [addon for addon in targets if (addon and addon.complete and isinstance(addon, BaseStorageAddon))]
        assert self.dst.archiving
        mock_chain.assert_called_with(
            [
                celery.group(
                    stat_addon.si(
                        addon_short_name=addon.config.short_name,
                        job_pk=self.archive_job._id,
                    ) for addon in target_addons
                ),
                archive_node.s(job_pk=self.archive_job._id)
            ]
        )

    @mock.patch('website.archiver.tasks.delayed_manual_restart_approval.delay')
    @mock.patch('osf.management.commands.force_archive.archive')
    @mock.patch('osf.management.commands.force_archive.verify')
    def test_force_archive_schedules_manual_restart_approval_check(
        self, mock_verify, mock_archive, mock_delayed_check
    ):
        result = force_archive(
            registration_id=self.dst._id,
            permissible_addons=['osfstorage'],
        )

        assert result == f'Registration {self.dst._id} archive completed'
        mock_verify.assert_called_once()
        mock_archive.assert_called_once()
        mock_delayed_check.assert_called_once_with(self.dst._id, delay_minutes=5)

    def test_stat_addon(self):
        with mock.patch.object(BaseStorageAddon, '_get_file_tree') as mock_file_tree:
            mock_file_tree.return_value = FILE_TREE
            res = stat_addon('osfstorage', self.archive_job._id)
        assert res.target_name == 'osfstorage'
        assert res.disk_usage == 128 + 256

    @mock.patch.object(BaseStorageAddon, '_get_file_tree')
    def test_stat_addon_retries_osfstorage_503(self, get_file_tree):
        get_file_tree.side_effect = [
            HTTPError(503, data={'error': {'code': 503}}),
            {**FILE_TREE, 'children': []},
        ]
        result = stat_addon.apply(
            kwargs={'addon_short_name': 'osfstorage', 'job_pk': self.archive_job._id},
            throw=False,
        ).get()

        assert result.num_files == 0
        assert self.archive_job.get_target('osfstorage').status == ARCHIVER_INITIATED

    @mock.patch.object(BaseStorageAddon, '_get_file_tree')
    def test_stat_addon_records_osfstorage_errors_without_retry(self, get_file_tree):
        for status_code, retries in [(403, 0), (503, stat_addon.max_retries)]:
            with self.subTest(status_code=status_code):
                details = {'code': status_code}
                get_file_tree.side_effect = HTTPError(status_code, data={'error': details})
                with pytest.raises(HTTPError):
                    stat_addon.apply(
                        kwargs={'addon_short_name': 'osfstorage', 'job_pk': self.archive_job._id},
                        retries=retries,
                        throw=True,
                    )

                target = self.archive_job.get_target('osfstorage')
                assert target.status == ARCHIVER_NETWORK_ERROR
                assert target.errors == [str(details)]

    def test_compact_traceback_uses_last_lines(self):
        traceback_text = '\n'.join(f'line {line_num}' for line_num in range(50))
        compact = archiver_utils.compact_traceback(traceback_text, max_lines=5, max_chars=1000)

        assert compact == '\n'.join(f'line {line_num}' for line_num in range(45, 50))

    def test_compact_traceback_handles_empty(self):
        assert archiver_utils.compact_traceback(None) is None

    def test_compact_traceback_uses_last_chars_then_last_lines(self):
        traceback_text = '\n'.join(f'line {line_num}' for line_num in range(20))
        compact = archiver_utils.compact_traceback(traceback_text, max_lines=3, max_chars=45)

        # max_chars keeps only the tail content, then max_lines keeps the tail lines.
        assert compact == '\n'.join(['line 17', 'line 18', 'line 19'])

    @mock.patch('website.archiver.tasks.sentry.log_message')
    def test_archiver_task_load_archive_job_retries_with_context(self, mock_log_message):
        task = ArchiverTask()
        task.name = 'website.archiver.tasks.stat_addon'
        task.max_retries = 3
        task.retry = mock.Mock(side_effect=RuntimeError('retry requested'))
        request = mock.Mock(retries=1, id='task-123', kwargs={'dst_pk': 'reg123'})

        with mock.patch.object(ArchiverTask, 'request', new_callable=mock.PropertyMock, return_value=request):
            with mock.patch('website.archiver.tasks.ArchiveJob.load', return_value=None):
                with pytest.raises(RuntimeError, match='retry requested'):
                    task.load_archive_job('abc123')

        retry_exception = task.retry.call_args.kwargs['exc']
        assert isinstance(retry_exception, ArchiverStateError)
        assert retry_exception.info['job_pk'] == 'abc123'
        assert retry_exception.info['registration_id'] == 'reg123'
        assert retry_exception.info['should_retry'] is True
        assert not mock_log_message.called

    @mock.patch('website.archiver.tasks.sentry.log_exception')
    @mock.patch('website.archiver.tasks.sentry.log_message')
    def test_archiver_task_load_archive_job_final_failure_logs_context(self, mock_log_message, mock_log_exception):
        task = ArchiverTask()
        task.name = 'website.archiver.tasks.stat_addon'
        task.max_retries = 3
        task.retry = mock.Mock()
        request = mock.Mock(retries=3, id='task-456', kwargs={'dst_pk': 'reg456'})

        with mock.patch.object(ArchiverTask, 'request', new_callable=mock.PropertyMock, return_value=request):
            with mock.patch('website.archiver.tasks.ArchiveJob.load', return_value=None):
                with pytest.raises(ArchiverStateError) as exc:
                    task.load_archive_job('def456')

        assert exc.value.info['job_pk'] == 'def456'
        assert exc.value.info['registration_id'] == 'reg456'
        assert exc.value.info['should_retry'] is False
        assert not task.retry.called
        mock_log_message.assert_called_once_with(
            f'ArchiveJob {exc.value.info['job_pk']} not found during archiver task execution',
            extra_data={
                'job_pk': 'def456',
                'registration_id': 'reg456',
                'task_id': 'task-456',
                'task_name': task.name,
                'retries': 3,
                'max_retries': 3,
                'should_retry': False,
            },
        )
        mock_log_exception.assert_called_once()

    @mock.patch.object(archive_node, 'replace')
    @mock.patch('website.archiver.tasks.archive_addon.si')
    def test_archive_node_pass(self, mock_archive_addon, mock_replace):
        settings.MAX_ARCHIVE_SIZE = 1024 ** 3
        with mock.patch.object(BaseStorageAddon, '_get_file_tree') as mock_file_tree:
            mock_file_tree.return_value = FILE_TREE
            results = [stat_addon(addon, self.archive_job._id) for addon in ['osfstorage']]
        archive_node(results, self.archive_job._id)
        mock_archive_addon.assert_called_with(
            addon_short_name='osfstorage',
            job_pk=self.archive_job._id,
        )

    @use_fake_addons
    def test_archive_node_fail(self):
        settings.MAX_ARCHIVE_SIZE = 100
        results = [stat_addon(addon, self.archive_job._id) for addon in ['osfstorage', 'dropbox']]
        with pytest.raises(ArchiverSizeExceeded):  # Note: Requires task_eager_propagates = True in celery
            archive_node.apply(args=(results, self.archive_job._id))

    @mock.patch.object(archive_node, 'replace')
    @mock.patch('website.archiver.tasks.archive_callback.si')
    @mock.patch('website.archiver.tasks.archive_addon.si')
    def test_archive_node_does_not_archive_empty_addons(self, mock_archive_addon, mock_send, mock_replace):
        with mock.patch('osf.models.mixins.AddonModelMixin.get_addon') as mock_get_addon:
            mock_addon = MockAddon()

            def empty_file_tree(user, version):
                return {
                    'path': '/',
                    'kind': 'folder',
                    'name': 'Fake',
                    'children': []
                }
            setattr(mock_addon, '_get_file_tree', empty_file_tree)
            mock_get_addon.return_value = mock_addon
            results = [stat_addon(addon, self.archive_job._id) for addon in ['osfstorage']]
            archive_node(results, job_pk=self.archive_job._id)
        assert not mock_archive_addon.called
        assert mock_send.called

    @use_fake_addons
    @mock.patch.object(archive_node, 'replace')
    @mock.patch('website.archiver.tasks.archive_addon.si')
    def test_archive_node_no_archive_size_limit(self, mock_archive_addon, mock_replace):
        settings.MAX_ARCHIVE_SIZE = 100
        self.archive_job.initiator.add_system_tag(NO_ARCHIVE_LIMIT)
        self.archive_job.initiator.save()
        with mock.patch.object(BaseStorageAddon, '_get_file_tree') as mock_file_tree:
            mock_file_tree.return_value = FILE_TREE
            results = [stat_addon(addon, self.archive_job._id) for addon in ['osfstorage', 'dropbox']]
        archive_node(results, self.archive_job._id)
        mock_archive_addon.assert_called_with(
            addon_short_name='dropbox',
            job_pk=self.archive_job._id,
        )

    def test_archive_addon(self):
        params = archive_addon('osfstorage', self.archive_job._id)
        assert self.archive_job.get_target('osfstorage').status == ARCHIVER_INITIATED
        cookie = self.user.get_or_create_cookie()

        assert params['addon_short_name'] == 'osfstorage'
        assert params['url'] == f'{settings.WATERBUTLER_URL}/v1/resources/{self.src._id}/providers/osfstorage/?cookie={cookie.decode()}'
        assert params['data'] == {
            'action': 'copy',
            'path': '/',
            'rename': 'Archive of OSF Storage',
            'resource': self.archive_job.info()[1]._id,
            'provider': 'osfstorage',
            # 'replace' keeps the copy idempotent so a retried copy request doesn't fail
            # the archive with WaterButler's "already exists" naming conflict.
            'conflict': 'replace',
        }

    @mock.patch('website.archiver.tasks.archive_callback.delay')
    def test_archive_addon_does_not_trigger_callback_immediately(self, mock_archive_callback):
        archive_addon('osfstorage', self.archive_job._id)

        mock_archive_callback.assert_not_called()

    @mock.patch('website.archiver.tasks.requests.post')
    def test_copy_request_is_idempotent_and_uses_archive_timeout(self, mock_post):
        # The copy must be retry-safe: WaterButler defaults to conflict='warn' and raises
        # "already exists" on a retried copy, which fails the whole archive.
        payload = make_waterbutler_payload(self.dst._id, 'Archive of OSF Storage')
        assert payload['conflict'] == 'replace'
        # WaterButler's copy is synchronous; large trees need more than the general 30s timeout.
        assert settings.ARCHIVE_COPY_REQUEST_TIMEOUT[1] > settings.EXTERNAL_REQUEST_TIMEOUT[1]
        mock_post.return_value = mock.Mock(status_code=200)
        params = archive_addon('osfstorage', self.archive_job._id)
        make_copy_request(params, self.archive_job._id)
        assert mock_post.call_args.kwargs['timeout'] == settings.ARCHIVE_COPY_REQUEST_TIMEOUT

    @mock.patch('website.archiver.tasks.requests.post')
    def test_copy_request_skipped_once_waterbutler_reported_success(self, mock_post):
        # A SUCCESS target means the callback already reported the copy as done, even if we
        # never saw the response. Running the task again must not copy a second time: that
        # would replace the files the registration already uses.
        params = archive_addon('osfstorage', self.archive_job._id)
        self.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        make_copy_request(params, self.archive_job._id)
        mock_post.assert_not_called()
        assert self.archive_job.get_target('osfstorage').status == ARCHIVER_SUCCESS

    @mock.patch.object(archive_node, 'replace')
    @mock.patch('website.archiver.tasks.archive_callback.si')
    @mock.patch('website.archiver.tasks.make_copy_request.s')
    @mock.patch('website.archiver.tasks.celery.chain')
    @mock.patch('website.archiver.tasks.celery.group')
    @mock.patch('website.archiver.tasks.archive_addon.si')
    def test_archive_node_only_enqueues_addon_work_before_callback(
        self,
        mock_archive_addon,
        mock_group,
        mock_chain,
        mock_make_copy_request_s,
        mock_archive_callback,
        mock_replace,
    ):
        settings.MAX_ARCHIVE_SIZE = 1024 ** 3
        with mock.patch.object(BaseStorageAddon, '_get_file_tree') as mock_file_tree:
            mock_file_tree.return_value = FILE_TREE
            results = [stat_addon(addon, self.archive_job._id) for addon in ['osfstorage']]

        archive_node(results, self.archive_job._id)

        mock_archive_addon.assert_called_once_with(
            addon_short_name='osfstorage',
            job_pk=self.archive_job._id,
        )
        self.assertEqual(mock_chain.call_count, 2)
        mock_chain.assert_any_call([
            mock_archive_addon.return_value,
            mock_make_copy_request_s.return_value,
        ])
        mock_group.assert_called_once_with([mock_chain.return_value])
        mock_chain.assert_any_call([
            mock_group.return_value,
            mock_archive_callback.return_value,
        ])
        # The built chain must be handed to self.replace() so Celery actually
        # executes it; a bare `return chain` would silently never run.
        mock_replace.assert_called_once_with(mock_chain.return_value)

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_success(self):
        node = factories.NodeFactory(creator=self.user)
        file_trees, selected_files, node_index = generate_file_tree([node])
        data = generate_metadata(
            file_trees,
            selected_files,
            node_index
        )
        schema = generate_schema_from_data(data)
        draft_registration = factories.DraftRegistrationFactory(branched_from=node, registration_schema=schema, registration_metadata=data)
        registration_files = set()
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft_registration, autocomplete=True, autoapprove=True) as registration:
            prearchive_responses = registration.registration_responses
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_trees[node._id])):
                job = factories.ArchiveJobFactory(initiator=registration.creator)
                with capture_notifications():
                    archive_success(registration._id, job._id)

        registration.refresh_from_db()
        for response_block in registration.schema_responses.get().response_blocks.all():
            if response_block.block_type != 'file-input':
                assert response_block.response == prearchive_responses[response_block.schema_key]
                continue
            for file_response in response_block.response:
                file_sha = file_response['file_hashes']['sha256']
                originating_node = Guid.objects.get(_id=node_index[file_sha]).referent
                parent_registration = originating_node.registrations.get()
                assert originating_node._id not in file_response['file_urls']['html']
                assert parent_registration._id in file_response['file_urls']['html']
                registration_files.add(file_sha)

        assert registration_files == set(selected_files.keys())

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_success_escaped_file_names(self):
        file_tree = file_tree_factory(0, 0, 0)
        fake_file = file_factory(name='>and&and<')
        fake_file_name = normalize_unicode_filenames(fake_file['name'])[0]
        file_tree['children'] = [fake_file]

        node = factories.NodeFactory(creator=self.user)
        qid = 'q_' + fake_file_name
        data = {
            qid: {
                'extra': [{
                    'sha256': fake_file['extra']['hashes']['sha256'],
                    'viewUrl': f"/project/{node._id}/files/osfstorage{fake_file['path']}",
                    'selectedFileName': fake_file_name,
                    'nodeId': node._id
                }]
            }
        }
        schema = generate_schema_from_data(data)
        draft = factories.DraftRegistrationFactory(branched_from=node, registration_schema=schema, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft, autocomplete=True, autoapprove=True) as registration:
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
                job = factories.ArchiveJobFactory(initiator=registration.creator)
                with capture_notifications():
                    archive_success(registration._id, job._id)
                registration.refresh_from_db()
                updated_response = registration.schema_responses.get().all_responses[qid]
                assert updated_response[0]['file_name'] == fake_file_name

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_success_with_components(self):
        node = factories.NodeFactory(creator=self.user)
        comp1 = factories.NodeFactory(parent=node, creator=self.user)
        factories.NodeFactory(parent=comp1, creator=self.user)
        factories.NodeFactory(parent=node, creator=self.user)
        nodes = [n for n in node.node_and_primary_descendants()]
        file_trees, selected_files, node_index = generate_file_tree(nodes)
        data = generate_metadata(
            file_trees,
            selected_files,
            node_index
        )
        schema = generate_schema_from_data(data)
        draft_registration = factories.DraftRegistrationFactory(registration_schema=schema, branched_from=node, registration_metadata=data)

        with test_utils.mock_archive(node, schema=schema, draft_registration=draft_registration, autocomplete=True, autoapprove=True) as registration:
            prearchive_responses = registration.registration_responses

            def mock_get_file_tree(self, *args, **kwargs):
                return file_trees[self.owner.registered_from._id]

            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock_get_file_tree):
                job = factories.ArchiveJobFactory(initiator=registration.creator)
                with capture_notifications():
                    archive_success(registration._id, job._id)

        registration.refresh_from_db()
        registration_files = set()
        for response_block in registration.schema_responses.get().response_blocks.all():
            if response_block.block_type != 'file-input':
                assert response_block.response == prearchive_responses[response_block.schema_key]
                continue
            for file_response in response_block.response:
                file_sha = file_response['file_hashes']['sha256']
                originating_node = Guid.objects.get(_id=node_index[file_sha]).referent
                parent_registration = originating_node.registrations.get()
                assert originating_node._id not in file_response['file_urls']['html']
                assert parent_registration._id in file_response['file_urls']['html']
                registration_files.add(file_sha)

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_success_different_name_same_sha(self):
        file_tree = file_tree_factory(0, 0, 0)
        fake_file = file_factory()
        fake_file2 = file_factory(sha256=fake_file['extra']['hashes']['sha256'])
        file_tree['children'] = [fake_file, fake_file2]

        node = factories.NodeFactory(creator=self.user)
        data = generate_file_input_metadata(node, [fake_file])
        schema = generate_schema_from_data(data)
        draft_registration = factories.DraftRegistrationFactory(registration_schema=schema, branched_from=node, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft_registration, autocomplete=True, autoapprove=True) as registration:
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
                job = factories.ArchiveJobFactory(initiator=registration.creator)
                with capture_notifications():
                    archive_success(registration._id, job._id)
                for key, question in registration.registered_meta[schema._id].items():
                    assert question['extra'][0]['selectedFileName'] == fake_file['name']

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_failure_different_name_same_sha(self):
        file_tree = file_tree_factory(0, 0, 0)
        fake_file = file_factory()
        fake_file2 = file_factory(sha256=fake_file['extra']['hashes']['sha256'])
        file_tree['children'] = [fake_file2]

        node = factories.NodeFactory(creator=self.user)
        data = generate_file_input_metadata(node, [fake_file])
        schema = generate_schema_from_data(data)
        draft = factories.DraftRegistrationFactory(branched_from=node, registration_schema=schema, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft, autocomplete=True, autoapprove=True) as registration:
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
                job = factories.ArchiveJobFactory(initiator=registration.creator)
                with pytest.raises(ArchivedFileNotFound):
                    archive_success(registration._id, job._id)

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_success_same_file_in_component(self):
        file_tree = file_tree_factory(3, 3, 3)
        selected = list(select_files_from_tree(file_tree).values())[0]

        child_file_tree = file_tree_factory(0, 0, 0)
        child_file_tree['children'] = [selected]

        node = factories.NodeFactory(creator=self.user)
        child = factories.NodeFactory(creator=self.user, parent=node)

        data = generate_file_input_metadata(child, [selected])
        schema = generate_schema_from_data(data)
        draft_registration = factories.DraftRegistrationFactory(registration_schema=schema, branched_from=node, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft_registration, autocomplete=True, autoapprove=True) as registration:
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
                job = factories.ArchiveJobFactory(initiator=registration.creator)
                with capture_notifications():
                    archive_success(registration._id, job._id)
                registration.reload()
                child_reg = registration.nodes[0]
                for key, question in registration.registered_meta[schema._id].items():
                    assert child_reg._id in question['extra'][0]['viewUrl']

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_success_is_idempotent(self):
        file_tree = file_tree_factory(0, 0, 0)
        fake_file = file_factory()
        file_tree['children'] = [fake_file]
        node = factories.NodeFactory(creator=self.user)
        data = generate_file_input_metadata(node, [fake_file])
        schema = generate_schema_from_data(data)
        draft = factories.DraftRegistrationFactory(branched_from=node, registration_schema=schema, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft, autocomplete=True, autoapprove=True) as registration:
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
                job = factories.ArchiveJobFactory(initiator=registration.creator)
                with capture_notifications():
                    archive_success(registration._id, job._id)
                registration.reload()
                first_pass = [q['extra'][0]['viewUrl'] for q in registration.registered_meta[schema._id].values()]
                archive_success(registration._id, job._id)
        registration.refresh_from_db()
        for key, question in registration.registered_meta[schema._id].items():
            assert node._id not in question['extra'][0]['viewUrl']
            assert registration._id in question['extra'][0]['viewUrl']
        assert [q['extra'][0]['viewUrl'] for q in registration.registered_meta[schema._id].values()] == first_pass

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_archive_success_retry_sees_files_archived_since_the_first_attempt(self):
        copied_file = file_factory()
        slow_file = file_factory()
        partial_tree = file_tree_factory(0, 0, 0)
        partial_tree['children'] = [copied_file]
        complete_tree = file_tree_factory(0, 0, 0)
        complete_tree['children'] = [copied_file, slow_file]
        node = factories.NodeFactory(creator=self.user)
        data = generate_file_input_metadata(node, (copied_file, slow_file))
        schema = generate_schema_from_data(data)
        draft = factories.DraftRegistrationFactory(branched_from=node, registration_schema=schema, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft, autocomplete=True, autoapprove=True) as registration:
            job = factories.ArchiveJobFactory(initiator=registration.creator)
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=partial_tree)):
                with pytest.raises(ArchivedFileNotFound):
                    archive_success(registration._id, job._id)
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=complete_tree)):
                with capture_notifications():
                    archive_success(registration._id, job._id)
        registration.refresh_from_db()
        assert len(registration.registered_meta[schema._id]) == 2
        for key, question in registration.registered_meta[schema._id].items():
            assert node._id not in question['extra'][0]['viewUrl']
            assert registration._id in question['extra'][0]['viewUrl']

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_force_archive_rewrites_file_references(self):
        file_tree = file_tree_factory(0, 0, 0)
        fake_file = file_factory()
        file_tree['children'] = [fake_file]
        node = factories.NodeFactory(creator=self.user)
        data = generate_file_input_metadata(node, [fake_file])
        schema = generate_schema_from_data(data)
        draft = factories.DraftRegistrationFactory(branched_from=node, registration_schema=schema, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft, autocomplete=True, autoapprove=True) as registration:
            # The file links still point at the project here. Force-archive has to
            # rewrite them itself, because archive_success never runs for it.
            for key, question in registration.registered_meta[schema._id].items():
                assert node._id in question['extra'][0]['viewUrl']
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
                assert force_archive_command.verify(registration)
                force_archive_command.archive(registration)
        registration.refresh_from_db()
        for key, question in registration.registered_meta[schema._id].items():
            assert node._id not in question['extra'][0]['viewUrl']
            assert registration._id in question['extra'][0]['viewUrl']

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_force_archive_skips_migration_for_registration_with_revision(self):
        file_tree = file_tree_factory(0, 0, 0)
        fake_file = file_factory()
        file_tree['children'] = [fake_file]
        node = factories.NodeFactory(creator=self.user)
        data = generate_file_input_metadata(node, [fake_file])
        schema = generate_schema_from_data(data)
        draft = factories.DraftRegistrationFactory(branched_from=node, registration_schema=schema, registration_metadata=data)
        with test_utils.mock_archive(node, schema=schema, draft_registration=draft, autocomplete=True, autoapprove=True) as registration:
            # An accepted and then updated registration has more than one schema response,
            # which the rewrite cannot target. It must not fail the force-archive.
            initial = registration.schema_responses.get()
            initial.approvals_state_machine.set_state(ApprovalStates.APPROVED)
            initial.save()
            with capture_notifications():
                SchemaResponse.create_from_previous_response(
                    initiator=registration.creator, previous_response=initial
                )
            with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
                force_archive_command.archive(registration)
        # The rewrite was skipped, so the references are left exactly as they were
        registration.refresh_from_db()
        for key, question in registration.registered_meta[schema._id].items():
            assert node._id in question['extra'][0]['viewUrl']


class TestArchiverUtils(ArchiverTestCase):

    def test_handle_archive_fail(self):
        with capture_notifications() as notifications:
            archiver_utils.handle_archive_fail(
                ARCHIVER_NETWORK_ERROR,
                self.src,
                self.dst,
                self.user,
                {}
            )
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.DESK_ARCHIVE_JOB_COPY_ERROR
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_ARCHIVE_JOB_COPY_ERROR
        assert notifications['emits'][0]['kwargs']['destination_address'] == settings.OSF_SUPPORT_EMAIL
        assert notifications['emits'][1]['kwargs']['user'] == self.user
        self.dst.reload()
        assert self.dst.is_deleted

    def test_handle_archive_fail_copy(self):
        with capture_notifications() as notifications:
            archiver_utils.handle_archive_fail(
                ARCHIVER_NETWORK_ERROR,
                self.src,
                self.dst,
                self.user,
                {}
            )
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.DESK_ARCHIVE_JOB_COPY_ERROR
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_ARCHIVE_JOB_COPY_ERROR
        assert notifications['emits'][0]['kwargs']['destination_address'] == settings.OSF_SUPPORT_EMAIL
        assert notifications['emits'][1]['kwargs']['user'] == self.user

    def test_handle_archive_fail_size(self):
        with capture_notifications() as notifications:
            archiver_utils.handle_archive_fail(
                ARCHIVER_SIZE_EXCEEDED,
                self.src,
                self.dst,
                self.user,
                {}
            )
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.DESK_ARCHIVE_JOB_EXCEEDED
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_ARCHIVE_JOB_EXCEEDED
        assert notifications['emits'][0]['kwargs']['destination_address'] == settings.OSF_SUPPORT_EMAIL
        assert notifications['emits'][1]['kwargs']['user'] == self.user

    def test_handle_archive_uncaught_error(self):
        with capture_notifications() as notifications:
            archiver_utils.handle_archive_fail(
                ARCHIVER_UNCAUGHT_ERROR,
                self.src,
                self.dst,
                self.user,
                {}
            )
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.DESK_ARCHIVE_JOB_UNCAUGHT_ERROR
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_ARCHIVE_JOB_UNCAUGHT_ERROR
        assert notifications['emits'][0]['kwargs']['destination_address'] == settings.OSF_SUPPORT_EMAIL
        assert notifications['emits'][1]['kwargs']['user'] == self.user

    def test_aggregate_file_tree_metadata(self):
        a_stat_result = archiver_utils.aggregate_file_tree_metadata('dropbox', FILE_TREE, self.user)
        assert a_stat_result.disk_usage == 128 + 256
        assert a_stat_result.num_files == 2
        assert len(a_stat_result.targets) == 2

    @use_fake_addons
    def test_archive_provider_for(self):
        provider = self.src.get_addon(settings.ARCHIVE_PROVIDER)
        assert archiver_utils.archive_provider_for(self.src, self.user)._id == provider._id

    @use_fake_addons
    def test_has_archive_provider(self):
        assert archiver_utils.has_archive_provider(self.src, self.user)
        wo = factories.NodeFactory(creator=self.user)
        wo.delete_addon(settings.ARCHIVE_PROVIDER, auth=self.auth, _force=True)
        assert not archiver_utils.has_archive_provider(wo, self.user)

    @use_fake_addons
    def test_link_archive_provider(self):
        wo = factories.NodeFactory(creator=self.user)
        wo.delete_addon(settings.ARCHIVE_PROVIDER, auth=self.auth, _force=True)
        archiver_utils.link_archive_provider(wo, self.user)
        assert archiver_utils.has_archive_provider(wo, self.user)

    def test_get_file_map(self):
        node = factories.NodeFactory(creator=self.user)
        file_tree = file_tree_factory(3, 3, 3)
        with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
            file_map = archiver_utils.get_file_map(node)
        stack = [file_tree]
        file_map = {
            sha256: value
            for sha256, value, _ in file_map
        }
        while len(stack):
            item = stack.pop(0)
            if item['kind'] == 'file':
                sha256 = item['extra']['hashes']['sha256']
                assert sha256 in file_map
                map_file = file_map[sha256]
                assert item == map_file
            else:
                stack = stack + item['children']

    def test_get_file_map_with_components(self):
        node = factories.NodeFactory()
        comp1 = factories.NodeFactory(parent=node)
        factories.NodeFactory(parent=comp1)
        factories.NodeFactory(parent=node)

        file_tree = file_tree_factory(3, 3, 3)
        with mock.patch.object(BaseStorageAddon, '_get_file_tree', mock.Mock(return_value=file_tree)):
            file_map = archiver_utils.get_file_map(node)
            stack = [file_tree]
            file_map = {
                sha256: value
                for sha256, value, _ in file_map
            }
            while len(stack):
                item = stack.pop(0)
                if item['kind'] == 'file':
                    sha256 = item['extra']['hashes']['sha256']
                    assert sha256 in file_map
                    map_file = file_map[sha256]
                    assert item == map_file
                else:
                    stack = stack + item['children']

    def test_get_file_map_memoization(self):
        node = factories.NodeFactory()
        comp1 = factories.NodeFactory(parent=node)
        factories.NodeFactory(parent=comp1)
        factories.NodeFactory(parent=node)

        with mock.patch.object(BaseStorageAddon, '_get_file_tree') as mock_get_file_tree:
            mock_get_file_tree.return_value = file_tree_factory(3, 3, 3)

            # first call
            archiver_utils.get_file_map(node)
            call_count = mock_get_file_tree.call_count
            # second call
            archiver_utils.get_file_map(node)
            assert mock_get_file_tree.call_count == call_count

class TestArchiverListeners(ArchiverTestCase):

    @mock.patch('website.archiver.tasks.archive')
    @mock.patch('website.archiver.utils.before_archive')
    def test_after_register(self, mock_before_archive, mock_archive):
        listeners.after_register(self.src, self.dst, self.user)
        mock_before_archive.assert_called_with(self.dst, self.user)
        mock_archive.assert_called_with(job_pk=self.archive_job._id)

    @mock.patch('website.archiver.tasks.archive')
    @mock.patch('celery.chain')
    def test_after_register_archive_runs_only_for_root(self, mock_chain, mock_archive):
        proj = factories.ProjectFactory()
        c1 = factories.ProjectFactory(parent=proj)
        c2 = factories.ProjectFactory(parent=c1)
        reg = factories.RegistrationFactory(project=proj)
        rc1 = reg.nodes[0]
        rc2 = rc1.nodes[0]
        mock_chain.reset_mock()
        listeners.after_register(c1, rc1, self.user)
        assert not mock_chain.called
        listeners.after_register(c2, rc2, self.user)
        assert not mock_chain.called
        listeners.after_register(proj, reg, self.user)
        for kwargs in [dict(job_pk=n.archive_job._id,) for n in [reg, rc1, rc2]]:
            mock_archive.assert_any_call(**kwargs)

    @mock.patch('website.archiver.tasks.archive')
    @mock.patch('celery.chain')
    def test_after_register_does_not_archive_pointers(self, mock_chain, mock_archive):
        proj = factories.ProjectFactory(creator=self.user)
        c1 = factories.ProjectFactory(creator=self.user, parent=proj)
        other = factories.ProjectFactory(creator=self.user)
        reg = factories.RegistrationFactory(project=proj)
        r1 = reg._nodes.first()
        proj.add_pointer(other, auth=Auth(self.user))
        listeners.after_register(c1, r1, self.user)
        listeners.after_register(proj, reg, self.user)
        for kwargs in [dict(job_pk=n.archive_job._id,) for n in [reg, r1]]:
            mock_archive.assert_any_call(**kwargs)

    @mock.patch('website.archiver.tasks.archive_success.delay')
    def test_archive_callback_pending(self, mock_delay):
        self.archive_job.update_target(
            'osfstorage',
            ARCHIVER_INITIATED
        )
        self.dst.archive_job.update_target(
            'osfstorage',
            ARCHIVER_SUCCESS
        )
        self.dst.archive_job.save()
        with mock.patch('website.archiver.utils.handle_archive_fail') as mock_fail:
            archive_callback(self.dst._id)
        assert not mock_fail.called
        assert mock_delay.called

    @mock.patch('website.archiver.tasks.archive_success.delay')
    def test_archive_callback_done_success(self, mock_archive_success):
        self.dst.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        self.dst.archive_job.save()
        archive_callback(self.dst._id)

    @mock.patch('website.archiver.tasks.archive_success.delay')
    def test_archive_callback_done_embargoed(self, mock_archive_success):
        end_date = timezone.now() + datetime.timedelta(days=30)
        self.dst.archive_job.meta = {
            'embargo_urls': {
                contrib._id: None
                for contrib in self.dst.contributors
            }
        }
        self.dst.embargo_registration(self.user, end_date)
        self.dst.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        self.dst.save()
        archive_callback(self.dst._id)

    def test_archive_callback_done_errors(self):
        self.dst.archive_job.update_target('osfstorage', ARCHIVER_FAILURE)
        self.dst.archive_job.save()
        with mock.patch('website.archiver.utils.handle_archive_fail') as mock_fail:
            archive_callback(self.dst._id)
        call_args = mock_fail.call_args[0]
        assert call_args[0] == ARCHIVER_UNCAUGHT_ERROR
        assert call_args[1] == self.src
        assert call_args[2] == self.dst
        assert call_args[3] == self.user
        assert call_args[4] == self.dst.archive_job.target_info()

    def test_archive_callback_updates_archiving_state_when_done(self):
        proj = factories.NodeFactory()
        factories.NodeFactory(parent=proj)
        reg = factories.RegistrationFactory(project=proj)
        reg.archive_job.update_target('osfstorage', ARCHIVER_INITIATED)
        child = reg.nodes[0]
        child.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        child.save()
        archive_callback(child._id)
        assert not child.archiving

    def test_archive_tree_finished_d1(self):
        self.dst.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        self.dst.save()
        assert self.dst.archive_job.archive_tree_finished()

    def test_archive_tree_finished_d3(self):
        proj = factories.NodeFactory()
        child = factories.NodeFactory(parent=proj)
        factories.NodeFactory(parent=child)
        reg = factories.RegistrationFactory(project=proj)
        rchild = reg._nodes.first()
        rchild2 = rchild._nodes.first()
        for node in [reg, rchild, rchild2]:
            node.archive_job._set_target('osfstorage')
        for node in [reg, rchild, rchild2]:
            node.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        for node in [reg, rchild, rchild2]:
            assert node.archive_job.archive_tree_finished()

    def test_archive_tree_finished_false(self):
        proj = factories.NodeFactory()
        child = factories.NodeFactory(parent=proj)
        factories.NodeFactory(parent=child)
        reg = factories.RegistrationFactory(project=proj)
        rchild = reg._nodes.first()
        rchild2 = rchild._nodes.first()
        for node in [reg, rchild, rchild2]:
            node.archive_job._set_target('osfstorage')
        for node in [reg, rchild]:
            node.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        rchild2.archive_job.update_target('osfstorage', ARCHIVER_INITIATED)
        rchild2.save()
        for node in [reg, rchild, rchild2]:
            assert not node.archive_job.archive_tree_finished()

    def test_archive_tree_finished_false_for_partial_archive(self):
        proj = factories.NodeFactory()
        factories.NodeFactory(parent=proj, title='child')
        factories.NodeFactory(parent=proj, title='sibling')

        reg = factories.RegistrationFactory(project=proj)
        rchild = reg._nodes.filter(title='child').get()
        rsibling = reg._nodes.filter(title='sibling').get()
        for node in [reg, rchild, rsibling]:
            node.archive_job._set_target('osfstorage')
        for node in [reg, rchild]:
            node.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        rsibling.archive_job.update_target('osfstorage', ARCHIVER_INITIATED)
        rsibling.save()
        assert not reg.archive_job.archive_tree_finished()

    @mock.patch('website.archiver.tasks.archive_success.delay')
    def test_archive_callback_on_tree_sends_only_one_email(self, mock_archive_success):
        proj = factories.NodeFactory()
        child = factories.NodeFactory(parent=proj)
        factories.NodeFactory(parent=child)
        reg = factories.RegistrationFactory(project=proj)
        rchild = reg._nodes.first()
        rchild2 = rchild._nodes.first()
        for node in [reg, rchild, rchild2]:
            node.archive_job._set_target('osfstorage')
        for node in [reg, rchild, rchild2]:
            node.archive_job.update_target('osfstorage', ARCHIVER_INITIATED)
        rchild.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        rchild.save()
        archive_callback(rchild._id)
        reg.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        reg.save()
        archive_callback(reg._id)
        rchild2.archive_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        rchild2.save()
        archive_callback(rchild2._id)

class TestArchiverScripts(ArchiverTestCase):

    def test_find_failed_registrations(self):
        failures = []
        legacy = []
        delta = settings.ARCHIVE_TIMEOUT_TIMEDELTA + datetime.timedelta(hours=1)
        for i in range(5):
            reg = factories.RegistrationFactory()
            archive_job = reg.archive_job
            archive_job.datetime_initiated = timezone.now() - delta
            archive_job.save()
            reg.save()
            ArchiveJob.delete(archive_job)
            legacy.append(reg._id)
        for i in range(5):
            reg = factories.RegistrationFactory()
            datetime_initiated = timezone.now() - delta
            archive_job = reg.archive_job
            archive_job.datetime_initiated = datetime_initiated
            archive_job.status = ARCHIVER_INITIATED
            archive_job.save()
            reg.save()
            archive_job._set_target('osfstorage')
            archive_job.update_target('osfstorage', ARCHIVER_INITIATED)
            archive_job.sent = False
            archive_job.save()
            failures.append(reg._id)
        pending = []
        for i in range(5):
            reg = factories.RegistrationFactory()
            archive_job = reg.archive_job
            archive_job._set_target('osfstorage')
            archive_job.update_target('osfstorage', ARCHIVER_INITIATED)
            archive_job.save()
            pending.append(reg)
        failed = Registration.find_failed_registrations()
        assert len(failed) == 5
        failures = list(failures)
        failures.sort()
        failed = list([f._id for f in failed])
        failed.sort()
        assert failed == failures
        for pk in legacy:
            assert pk not in failed

    def test_find_failed_registrations_excludes_archived_registrations(self):
        delta = settings.ARCHIVE_TIMEOUT_TIMEDELTA + datetime.timedelta(hours=1)
        reg = factories.RegistrationFactory()
        archive_job = reg.archive_job
        archive_job.datetime_initiated = timezone.now() - delta
        archive_job.status = ARCHIVER_INITIATED
        archive_job.sent = False
        archive_job.save()
        archive_job._set_target('osfstorage')
        target = archive_job.get_target('osfstorage')
        target.status = ARCHIVER_SUCCESS
        target.save()
        failed = [f._id for f in Registration.find_failed_registrations()]
        assert reg.archive_job.status == ARCHIVER_INITIATED
        assert reg.archive_job.archive_tree_finished()
        assert reg._id not in failed
        assert not reg.is_stuck_registration

    def test_find_failed_registrations_excludes_registrations_whose_archive_failed(self):
        delta = settings.ARCHIVE_TIMEOUT_TIMEDELTA + datetime.timedelta(hours=1)
        reg = factories.RegistrationFactory()
        archive_job = reg.archive_job
        archive_job.datetime_initiated = timezone.now() - delta
        archive_job.status = ARCHIVER_INITIATED
        archive_job.sent = False
        archive_job.save()
        archive_job._set_target('osfstorage')
        target = archive_job.get_target('osfstorage')
        target.status = ARCHIVER_FAILURE
        target.save()
        failed = [f._id for f in Registration.find_failed_registrations()]
        assert reg._id not in failed

    def test_find_failed_registrations_includes_registrations_still_archiving(self):
        delta = settings.ARCHIVE_TIMEOUT_TIMEDELTA + datetime.timedelta(hours=1)
        reg = factories.RegistrationFactory()
        archive_job = reg.archive_job
        archive_job.datetime_initiated = timezone.now() - delta
        archive_job.status = ARCHIVER_INITIATED
        archive_job.sent = False
        archive_job.save()
        archive_job._set_target('osfstorage')
        archive_job.update_target('osfstorage', ARCHIVER_INITIATED)
        failed = [f._id for f in Registration.find_failed_registrations()]
        assert reg._id in failed
        assert reg.is_stuck_registration

    def test_find_failed_registrations_includes_root_of_stuck_component(self):
        delta = settings.ARCHIVE_TIMEOUT_TIMEDELTA + datetime.timedelta(hours=1)
        proj = factories.NodeFactory()
        factories.NodeFactory(parent=proj)
        reg = factories.RegistrationFactory(project=proj)
        rchild = reg._nodes.first()
        root_job = reg.archive_job
        root_job.datetime_initiated = timezone.now() - delta
        root_job.sent = True
        root_job.save()
        root_job._set_target('osfstorage')
        root_job.update_target('osfstorage', ARCHIVER_SUCCESS)
        child_job = rchild.archive_job
        child_job.datetime_initiated = timezone.now() - delta
        child_job.status = ARCHIVER_INITIATED
        child_job.sent = False
        child_job.save()
        child_job._set_target('osfstorage')
        child_job.update_target('osfstorage', ARCHIVER_INITIATED)
        failed = [f._id for f in Registration.find_failed_registrations()]
        assert reg._id in failed


class TestArchiverBehavior(OsfTestCase):

    @mock.patch('osf.models.AbstractNode.update_search')
    def test_archiving_registrations_not_added_to_search_before_archival(self, mock_update_search):
        proj = factories.ProjectFactory()
        reg = factories.RegistrationFactory(project=proj)
        reg.save()
        assert not mock_update_search.called

    @mock.patch('osf.models.AbstractNode.update_search')
    @mock.patch('website.archiver.tasks.archive_success.delay')
    def test_archiving_nodes_added_to_search_on_archive_success_if_public(self, mock_update_search, mock_archive_success):
        proj = factories.ProjectFactory()
        reg = factories.RegistrationFactory(project=proj)
        reg.save()
        with nested(
            mock.patch('osf.models.ArchiveJob.archive_tree_finished', mock.Mock(return_value=True)),
            mock.patch('osf.models.ArchiveJob.success', mock.PropertyMock(return_value=True))
        ) as (mock_finished, mock_success):
            archive_callback(reg._id)
        assert mock_update_search.call_count == 1

    @mock.patch('osf.models.AbstractNode.update_search')
    def test_archiving_nodes_not_added_to_search_on_archive_incomplete(self, mock_update_search):
        proj = factories.ProjectFactory()
        reg = factories.RegistrationFactory(project=proj)
        reg.save()
        with mock.patch('osf.models.ArchiveJob.archive_tree_finished', mock.Mock(return_value=False)):
            archive_callback(reg._id)
        assert not mock_update_search.called

    @mock.patch('osf.models.AbstractNode.update_search')
    @mock.patch('osf.models.Registration.load')
    def test_archive_callback_retry(self, mock_load, mock_update_search):
        proj = factories.ProjectFactory()
        reg = factories.RegistrationFactory(project=proj)
        reg.save()
        with mock.patch('osf.models.ArchiveJob.archive_tree_finished', mock.Mock(return_value=True)):
            archive_callback('random')

        assert mock_load.call_count == 3


class TestArchiveTarget(OsfTestCase):

    def test_repr(self):
        target = ArchiveTarget()
        result = repr(target)
        assert 'ArchiveTarget' in result
        assert str(target._id) in result


class TestArchiveJobModel(OsfTestCase):

    def tearDown(self, *args, **kwargs):
        super().tearDown(*args, **kwargs)
        with open(os.path.join(settings.ROOT, 'addons.json')) as fp:
            addon_settings = json.load(fp)
            settings.ADDONS_ARCHIVABLE = addon_settings['addons_archivable']

    def test_repr(self):
        job = ArchiveJob()
        result = repr(job)
        assert 'ArchiveJob' in result
        assert str(job.done) in result
        assert str(job._id) in result

    def test_target_info(self):
        target = ArchiveTarget(name='neon-archive')
        target.save()
        job = factories.ArchiveJobFactory()
        job.target_addons.add(target)

        result = job.target_info()
        assert len(result) == 1

        item = result[0]

        assert item['name'] == target.name
        assert item['status'] == target.status
        assert item['stat_result'] == target.stat_result
        assert item['errors'] == target.errors

    def test_get_target(self):
        proj = factories.ProjectFactory()
        reg = factories.RegistrationFactory(project=proj)
        job = ArchiveJob.objects.create(src_node=proj, dst_node=reg, initiator=proj.creator)
        job.set_targets()
        osfstorage = job.get_target('osfstorage')
        assert osfstorage
        none = job.get_target('fake')
        assert not none

    def test_set_targets(self):
        proj = factories.ProjectFactory()
        reg = factories.RegistrationFactory(project=proj)
        job = ArchiveJob(src_node=proj, dst_node=reg, initiator=proj.creator)
        job.save()
        job.set_targets()

        assert list(job.target_addons.values_list('name', flat=True)) == ['osfstorage']

    def test_archive_tree_finished_with_nodes(self):
        proj = factories.NodeFactory()
        factories.NodeFactory(parent=proj)
        comp2 = factories.NodeFactory(parent=proj)
        factories.NodeFactory(parent=comp2)
        reg = factories.RegistrationFactory(project=proj)
        rchild1 = reg._nodes.first()
        for node in reg.node_and_primary_descendants():
            assert not node.archive_job.archive_tree_finished()

        for target in rchild1.archive_job.target_addons.all():
            rchild1.archive_job.update_target(target.name, ARCHIVER_SUCCESS)
            rchild1.archive_job.save()

        assert not reg.archive_job.archive_tree_finished()

        for node in reg.node_and_primary_descendants():
            for target in node.archive_job.target_addons.all():
                node.archive_job.update_target(target.name, ARCHIVER_SUCCESS)
        for node in reg.node_and_primary_descendants():
            assert node.archive_job.archive_tree_finished()
