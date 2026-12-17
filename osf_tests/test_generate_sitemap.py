import os

import pytest
from unittest import mock
import shutil
import tempfile
import xml
from urllib.parse import urljoin
from django.db import connection
from django.utils import timezone

from osf.utils.locks import advisory_lock
from scripts import generate_sitemap
from osf_tests.factories import (AuthUserFactory, ProjectFactory, RegistrationFactory, CollectionFactory,
                                 PreprintFactory, PreprintProviderFactory, EmbargoFactory, UnconfirmedUserFactory)
from tests.utils import capture_notifications
from website import settings


def get_all_sitemap_urls():
    # Create temporary directory for the sitemaps to be generated

    generate_sitemap.main()

    # Parse the generated XML sitemap file
    with open(os.path.join(settings.STATIC_FOLDER, 'sitemaps/sitemap_0.xml')) as f:
        tree = xml.etree.ElementTree.parse(f)

    shutil.rmtree(settings.STATIC_FOLDER)

    # Get all the urls in the sitemap
    # Note: namespace was defined in the XML file, therefore necessary to include in tag
    namespace = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
    urls = [element.text for element in tree.iter(namespace + 'loc')]

    return urls


@pytest.mark.django_db
class TestGenerateSitemap:

    @pytest.fixture(autouse=True)
    def user_admin_project_public(self):
        return AuthUserFactory()

    @pytest.fixture(autouse=True)
    def user_unconfirmed(self):
        return UnconfirmedUserFactory()

    @pytest.fixture(autouse=True)
    def user_admin_project_private(self):
        return AuthUserFactory()

    @pytest.fixture(autouse=True)
    def project_registration_public(self, user_admin_project_public):
        return ProjectFactory(creator=user_admin_project_public, is_public=True)

    @pytest.fixture(autouse=True)
    def project_preprint_osf(self, user_admin_project_public):
        return ProjectFactory(creator=user_admin_project_public, is_public=True)

    @pytest.fixture(autouse=True)
    def project_preprint_other(self, user_admin_project_public):
        return ProjectFactory(creator=user_admin_project_public, is_public=True)

    @pytest.fixture(autouse=True)
    def project_private(self, user_admin_project_private):
        return ProjectFactory(creator=user_admin_project_private, is_public=False)

    @pytest.fixture(autouse=True)
    def project_deleted(self, user_admin_project_public):
        return ProjectFactory(creator=user_admin_project_public, is_deleted=True)

    @pytest.fixture(autouse=True)
    def registration_active(self, user_admin_project_public, project_registration_public):
        return RegistrationFactory(project=project_registration_public,
                                             creator=user_admin_project_public,
                                             is_public=True)

    @pytest.fixture(autouse=True)
    def registration_embargoed(self, user_admin_project_public, project_registration_public):
        return RegistrationFactory(project=project_registration_public,
                                             creator=user_admin_project_public,
                                             embargo=EmbargoFactory(user=user_admin_project_public))

    @pytest.fixture(autouse=True)
    def collection(self, user_admin_project_public):
        return CollectionFactory(creator=user_admin_project_public)

    @pytest.fixture(autouse=True)
    def provider_osf(self):
        # Note: at least a provider whose _id == 'osf' have to exist for the script to work
        return PreprintProviderFactory(_id='osf', name='osfprovider')

    @pytest.fixture(autouse=True)
    def provider_other(self):
        return PreprintProviderFactory(_id='adl', name='anotherprovider')

    @pytest.fixture(autouse=True)
    def preprint_osf(self, project_preprint_osf, user_admin_project_public, provider_osf):
        return PreprintFactory(project=project_preprint_osf,
                                             creator=user_admin_project_public,
                                             provider=provider_osf)
    @pytest.fixture(autouse=True)
    def preprint_osf_blank(self, project_preprint_osf, user_admin_project_public, provider_osf):
        return PreprintFactory(project=project_preprint_osf,
                                             creator=user_admin_project_public,
                                             provider=provider_osf)

    @pytest.fixture(autouse=True)
    def preprint_osf_version(self, preprint_osf_blank):
        with capture_notifications():
            return PreprintFactory.create_version(create_from=preprint_osf_blank, creator=preprint_osf_blank.creator)

    @pytest.fixture(autouse=True)
    def preprint_withdrawn(self, project_preprint_osf, user_admin_project_public, provider_osf):
        preprint = PreprintFactory(project=project_preprint_osf,
                                             creator=user_admin_project_public,
                                             provider=provider_osf)
        preprint.date_withdrawn = timezone.now()
        preprint.save()
        return preprint

    @pytest.fixture(autouse=True)
    def preprint_other(self, project_preprint_other, user_admin_project_public, provider_other):
        return PreprintFactory(project=project_preprint_other,
                                             creator=user_admin_project_public,
                                             provider=provider_other)

    @pytest.fixture(autouse=True)
    def project_spammed(self, user_admin_project_public):
        project = ProjectFactory(creator=user_admin_project_public, is_public=True)
        project.confirm_spam(save=True, train_spam_services=False)
        return project

    @pytest.fixture(autouse=True)
    def preprint_spammed(self, project_preprint_osf, user_admin_project_public, provider_osf):
        preprint = PreprintFactory(
            project=project_preprint_osf,
            creator=user_admin_project_public,
            provider=provider_osf
        )
        preprint.confirm_spam(save=True, train_spam_services=False)
        return preprint

    @pytest.fixture(autouse=True)
    def registration_spammed(self, user_admin_project_public, project_registration_public):
        registration = RegistrationFactory(
            project=project_registration_public,
            creator=user_admin_project_public,
            is_public=True
        )
        # Flag the registration as spam
        registration.confirm_spam(save=True, train_spam_services=False)
        return registration

    @pytest.fixture(autouse=True)
    def all_included_links(self, user_admin_project_public, user_admin_project_private, project_registration_public,
                             project_preprint_osf, project_preprint_other,
                             registration_active, provider_other, provider_osf,
                             preprint_osf, preprint_osf_version, preprint_other, preprint_withdrawn):
        # Return urls of all fixtures
        urls_to_include = [item['loc'] for item in settings.SITEMAP_STATIC_URLS]
        urls_to_include.extend([
            # user_admin_project_public.url,
            # user_admin_project_private.url,
            project_registration_public.url + 'overview',
            project_preprint_osf.url + 'overview',
            project_preprint_other.url + 'overview',
            registration_active.url + 'overview',
            f'/preprints/{provider_osf._id}/{preprint_osf._id}',
            f'/preprints/{provider_osf._id}/{preprint_osf_version._id}',
            f'/preprints/{provider_other._id}/{preprint_other._id}',
            f'/preprints/{provider_osf._id}/{preprint_withdrawn._id}',
            f'/download/{preprint_osf._id}/?format=pdf',
            f'/download/{preprint_osf_version._id}/?format=pdf',
            f'/download/{preprint_other._id}/?format=pdf'
        ])
        urls_to_include = [urljoin(settings.DOMAIN, item) for item in urls_to_include]

        return urls_to_include

    @pytest.fixture()
    def create_tmp_directory(self):
        return tempfile.mkdtemp()

    def test_all_links_included(self, all_included_links, create_tmp_directory):

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        urls_to_include = all_included_links

        assert len(urls_to_include) == len(urls)
        assert set(urls_to_include) == set(urls)

    def test_unconfirmed_user_not_included(self, create_tmp_directory, user_unconfirmed):

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        assert urljoin(settings.DOMAIN, user_unconfirmed.url) not in urls

    def test_collection_link_not_included(self, collection, create_tmp_directory):

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        assert urljoin(settings.DOMAIN, collection.url) not in urls

    def test_private_project_link_not_included(self, project_private, create_tmp_directory):

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        assert urljoin(settings.DOMAIN, project_private.url + 'overview') not in urls

    def test_embargoed_registration_link_not_included(self, registration_embargoed, create_tmp_directory):

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        assert urljoin(settings.DOMAIN, registration_embargoed.url + 'overview') not in urls

    def test_deleted_project_link_not_included(self, project_deleted, create_tmp_directory):

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        assert urljoin(settings.DOMAIN, project_deleted.url + 'overview') not in urls

    def test_spammed_project_link_not_included(self, project_spammed, create_tmp_directory):
        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        assert urljoin(settings.DOMAIN, project_spammed.url + 'overview') not in urls

    def test_spammed_preprint_link_not_included(self, preprint_spammed, provider_osf, create_tmp_directory):
        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        spammed_url = urljoin(settings.DOMAIN, f'/preprints/{provider_osf._id}/{preprint_spammed._id}')
        assert spammed_url not in urls

    def test_spammed_registration_link_not_included(self, registration_spammed, create_tmp_directory):
        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        # Verify the spammed registration's overview page does not make it into the XML
        assert urljoin(settings.DOMAIN, registration_spammed.url + 'overview') not in urls


@pytest.mark.django_db
class TestGenerateSitemapSingleInstance:

    LOCK_NAME = 'scripts.generate_sitemap'

    @pytest.fixture()
    def other_session(self):
        """A second database connection, standing in for another worker"""
        other = connection.copy()
        yield other
        other.close()

    @pytest.fixture()
    def mock_sitemap(self):
        with mock.patch.object(generate_sitemap, 'init_app'), \
                mock.patch.object(generate_sitemap, 'Sitemap') as mock_sitemap:
            yield mock_sitemap

    def try_lock(self, session):
        with session.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(hashtext(%s))', [self.LOCK_NAME])
            return cursor.fetchone()[0]

    def test_skips_when_another_run_holds_the_lock(self, other_session, mock_sitemap):
        assert self.try_lock(other_session)

        with mock.patch.object(generate_sitemap.sentry, 'log_message') as mock_log_message:
            generate_sitemap.main()

        mock_sitemap.assert_not_called()
        mock_log_message.assert_called_once()

    def test_holds_the_lock_while_generating(self, other_session, mock_sitemap):
        acquired_during_run = []
        mock_sitemap.return_value.generate.side_effect = lambda: acquired_during_run.append(self.try_lock(other_session))

        generate_sitemap.main()

        assert acquired_during_run == [False]

    def test_releases_the_lock_after_success(self, other_session, mock_sitemap):
        generate_sitemap.main()

        mock_sitemap.return_value.generate.assert_called_once()
        assert self.try_lock(other_session)

    def test_releases_the_lock_after_failure(self, other_session, mock_sitemap):
        mock_sitemap.return_value.generate.side_effect = RuntimeError('boom')

        with pytest.raises(RuntimeError):
            generate_sitemap.main()

        assert self.try_lock(other_session)

    def test_lock_with_another_name_is_independent(self, other_session):
        assert self.try_lock(other_session)

        with advisory_lock('some.other.task') as acquired:
            assert acquired

    def test_task_is_acknowledged_before_running(self):
        assert generate_sitemap.main.acks_late is False

    def test_redirected_project_link_not_included(self, user_admin_project_public, create_tmp_directory):
        project = ProjectFactory(creator=user_admin_project_public, is_public=True)
        guid = project.guids.first()
        guid.redirect_url = 'https://example.com/moved'
        guid.save()

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        assert urljoin(settings.DOMAIN, project.url + 'overview') not in urls

    def test_redirected_preprint_link_not_included(self, preprint_osf, provider_osf, create_tmp_directory):
        base_guid = preprint_osf.versioned_guids.first().guid
        base_guid.redirect_url = 'https://example.com/moved'
        base_guid.save()

        with mock.patch('website.settings.STATIC_FOLDER', create_tmp_directory):
            urls = get_all_sitemap_urls()

        redirected_url = urljoin(settings.DOMAIN, f'/preprints/{provider_osf._id}/{preprint_osf._id}')
        assert redirected_url not in urls
