import datetime
import pytest
from unittest import mock
from operator import attrgetter

from django.core.management import call_command

from osf_tests.factories import (
    PreprintProviderFactory,
    PreprintFactory,
    ProjectFactory,
    RegistrationProviderFactory,
    RegistrationFactory,
    UserFactory,
)


@pytest.mark.django_db
class TestRecatalogMetadata:

    @pytest.fixture
    def mock_update_share_task(self):
        with mock.patch('osf.management.commands.recatalog_metadata.task__update_share') as _shmock:
            yield _shmock

    @pytest.fixture
    def preprint_provider(self):
        return PreprintProviderFactory()

    @pytest.fixture
    def preprints(self, preprint_provider):
        return sorted_by_id([
            PreprintFactory(provider=preprint_provider)
            for _ in range(7)
        ])

    @pytest.fixture
    def registration_provider(self):
        return RegistrationProviderFactory()

    @pytest.fixture
    def registrations(self, registration_provider):
        return sorted_by_id([
            RegistrationFactory(provider=registration_provider, is_public=True)
            for _ in range(7)
        ])

    @pytest.fixture
    def projects(self, registrations):
        return sorted_by_id([
            ProjectFactory(is_public=True)
            for _ in range(7)
        ])

    @pytest.fixture
    def files(self, preprints):
        _files = sorted_by_id([
            preprint.primary_file
            for preprint in preprints
        ])
        for _file in _files:
            _file.get_guid(create=True)
        return _files

    @pytest.fixture
    def users(self, preprints, registrations, projects):
        return sorted_by_id(list(set([
            project.creator
            for project in projects
        ] + [
            registration.creator
            for registration in registrations
        ] + [
            preprint.creator
            for preprint in preprints
        ])))

    @pytest.fixture
    def decatalog_items(self, registrations):
        _user = UserFactory(allow_indexing=False)
        _registration = RegistrationFactory(is_public=False, creator=_user)
        _implicit_projects = [
            _registration.registered_from,
            *(_reg.registered_from for _reg in registrations),
        ]
        return [
            _user,
            _registration,
            *_implicit_projects,
            PreprintFactory(is_published=False, creator=_user),
            ProjectFactory(is_public=False, creator=_user),
            ProjectFactory(deleted=datetime.datetime.now(), creator=_user),
        ]

    def test_recatalog_metadata(
        self,
        mock_update_share_task,
        preprint_provider,
        preprints,
        registration_provider,
        registrations,
        projects,
        files,
        users,
        decatalog_items,
    ):
        def _actual_osfids() -> set[str]:
            return {
                _call[-1]['kwargs']['guid']
                for _call in mock_update_share_task.apply_async.mock_calls
            }

        # test preprints
        call_command(
            'recatalog_metadata',
            '--preprints',
            '--providers',
            preprint_provider._id,
        )
        assert mock_update_share_task.apply_async.mock_calls == expected_apply_async_calls(preprints)

        mock_update_share_task.reset_mock()

        # test registrations
        call_command(
            'recatalog_metadata',
            '--registrations',
            '--providers',
            registration_provider._id,
        )
        assert mock_update_share_task.apply_async.mock_calls == expected_apply_async_calls(registrations)

        mock_update_share_task.reset_mock()

        # test projects
        call_command(
            'recatalog_metadata',
            '--projects',
            '--all-providers',
        )
        assert mock_update_share_task.apply_async.mock_calls == expected_apply_async_calls(projects)

        mock_update_share_task.reset_mock()

        # test files
        call_command(
            'recatalog_metadata',
            '--files',
            '--all-providers',
        )
        assert mock_update_share_task.apply_async.mock_calls == expected_apply_async_calls(files)

        mock_update_share_task.reset_mock()

        # test users
        call_command(
            'recatalog_metadata',
            '--users',
            '--all-providers',
        )
        assert mock_update_share_task.apply_async.mock_calls == expected_apply_async_calls(users)

        mock_update_share_task.reset_mock()

        # test chunking
        call_command(
            'recatalog_metadata',
            '--registrations',
            '--all-providers',
            f'--start-id={registrations[1].id}',
            '--chunk-size=3',
            '--chunk-count=1',
        )
        assert mock_update_share_task.apply_async.mock_calls == expected_apply_async_calls(registrations[1:4])

        mock_update_share_task.reset_mock()

        # slightly different chunking
        call_command(
            'recatalog_metadata',
            '--registrations',
            '--all-providers',
            f'--start-id={registrations[2].id}',
            '--chunk-size=2',
            '--chunk-count=2',
        )
        assert mock_update_share_task.apply_async.mock_calls == expected_apply_async_calls(registrations[2:6])

        mock_update_share_task.reset_mock()

        # all types
        _all_public_items = [*preprints, *registrations, *projects, *files, *users]
        call_command(
            'recatalog_metadata',
            '--all-types',
        )
        _expected_osfids = set(_iter_osfids(_all_public_items))
        assert _expected_osfids == _actual_osfids()

        # also decatalog private/deleted items
        _all_items = [*_all_public_items, *decatalog_items]
        call_command(
            'recatalog_metadata',
            '--all-types',
            '--also-decatalog',
        )
        _expected_osfids = set(_iter_osfids(_all_items))
        assert _expected_osfids == _actual_osfids()

    def test_mark_indexing_success_saves_date_last_indexed(
        self,
        preprints,
        registrations,
        projects,
        files,
        users
    ):
        project = projects[0]
        preprint = preprints[0]
        registration = registrations[0]
        user = users[0]
        file = files[0]
        objects = [project, preprint, registration, user, file]

        def new_mocked_now(*args, **kwargs):
            return datetime.datetime(2020, 10, 10, 0, 0, 0, 0)

        with mock.patch('django.utils.timezone.now') as mocked_now:
            mocked_now.side_effect = new_mocked_now
            for share_object in objects:
                share_object.mark_indexing_success()

        for share_object in objects:
            assert share_object.date_last_indexed == datetime.datetime(2020, 10, 10, 0, 0, 0, 0)


###
# local utils

def expected_apply_async_calls(items):
    return [
        mock.call(
            kwargs={
                'guid': _osfid,
                'is_backfill': True,
            },
            queue='OSF_DEFAULT',
        )
        for _osfid in _iter_osfids(items)
    ]


def _iter_osfids(items):
    for _item in items:
        yield _item.guids.values_list('_id', flat=True).first()


def sorted_by_id(things_with_ids):
    return sorted(
        things_with_ids,
        key=attrgetter('id')
    )
