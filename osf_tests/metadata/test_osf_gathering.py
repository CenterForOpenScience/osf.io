import datetime
from unittest import mock

import pytest
from django.test import TestCase
from django.utils import timezone
import rdflib
from rdflib import Literal, URIRef

from api_tests.utils import create_test_file
from framework.auth import Auth
from osf.management.commands.populate_notification_types import populate_notification_types
from osf.metadata import osf_gathering
from osf.metadata.rdfutils import (
    FOAF,
    OSF,
    OSFIO,
    DCAT,
    DCTERMS,
    DCMITYPE,
    DOI,
    OWL,
    PROV,
    RDF,
    SKOS,
    checksum_iri,
)
from osf import models as osfdb
from osf.metrics.monthly_reports import MonthlyPublicItemUsageReport
from osf.metrics.utils import YearMonth
from osf.utils import permissions, workflows
from osf_tests import factories
from tests.utils import capture_notifications
from website import settings as website_settings
from website.project import new_bookmark_collection
from osf_tests.metadata._utils import assert_triples


class TestOsfGathering(TestCase):
    @classmethod
    def setUpTestData(cls):

        populate_notification_types()
        # users:
        cls.user__admin = factories.UserFactory()
        cls.user__readwrite = factories.UserFactory(
            external_identity={'ORCID': {'1234-4321-5678-8765': 'VERIFIED'}},
        )
        cls.user__readonly = factories.UserFactory(
            external_identity={'ORCID': {'1234-4321-6789-9876': 'CREATE'}},  # unverified orcid
            social={
                'profileWebsites': ['http://mysite.example', 'http://myothersite.example/foo'],
                'baiduScholar': 'blarg',
            },
        )
        cls.user__invisible = factories.UserFactory()
        # cedar metadata template
        cls.cedar_template = factories.CedarMetadataTemplateFactory(
            cedar_id='https://repo.metadatacenter.org/templates/this-is-a-cedar-id',
            schema_name='Hype Boy',
            active=True,
            template_version=1,
        )
        # project (with components):
        cls.project = factories.ProjectFactory(creator=cls.user__admin, is_public=True)
        cls.project.add_addon('box', auth=None)
        cls.project.add_addon('gitlab', auth=None)
        cls.project.add_contributor(cls.user__readwrite, permissions=permissions.WRITE)
        cls.project.add_contributor(cls.user__readonly, permissions=permissions.READ)
        cls.project.add_contributor(cls.user__invisible, permissions=permissions.WRITE, visible=False)
        cls.component = factories.ProjectFactory(parent=cls.project, creator=cls.user__admin, is_public=True)
        cls.sibcomponent = factories.ProjectFactory(parent=cls.project, creator=cls.user__admin, is_public=True)
        cls.subcomponent = factories.ProjectFactory(parent=cls.component, creator=cls.user__admin, is_public=True)
        cls.project_cedar_record = factories.CedarMetadataRecordFactory(
            template=cls.cedar_template,
            is_published=True,
            guid=cls.project.guids.first()
        )
        # file:
        cls.file_sha256 = '876b99ba1225de6b7f55ef52b068d0da3aa2ec4271875954c3b87b6659ae3823'
        cls.file = create_test_file(
            cls.project,
            cls.user__admin,
            size=123456,
            filename='blarg.txt',
            sha256=cls.file_sha256,
        )
        cls.file_cedar_record = factories.CedarMetadataRecordFactory(
            template=cls.cedar_template,
            is_published=True,
            guid=cls.file.get_guid()
        )
        # registration:
        cls.registration = factories.RegistrationFactory(
            project=cls.project,
            creator=cls.user__admin,
            is_public=True,
        )
        cls.registration.registered_date = datetime.datetime(2121, 2, 1, tzinfo=datetime.UTC)
        cls.registration.save()
        # preprint:
        cls.preprint = factories.PreprintFactory(
            creator=cls.user__admin,
            is_public=True,
        )
        cls.preprint.add_contributor(cls.user__readwrite, permissions=permissions.WRITE)
        cls.preprint.add_contributor(cls.user__readonly, permissions=permissions.READ)
        cls.preprint.add_contributor(cls.user__invisible, permissions=permissions.WRITE, visible=False)
        cls.registration_cedar_record = factories.CedarMetadataRecordFactory(
            template=cls.cedar_template,
            is_published=True,
            guid=cls.registration.guids.first()
        )
        # "focus" objects:
        cls.projectfocus = osf_gathering.OsfFocus(cls.project)
        cls.componentfocus = osf_gathering.OsfFocus(cls.component)
        cls.sibcomponentfocus = osf_gathering.OsfFocus(cls.sibcomponent)
        cls.subcomponentfocus = osf_gathering.OsfFocus(cls.subcomponent)
        cls.filefocus = osf_gathering.OsfFocus(cls.file)
        cls.registrationfocus = osf_gathering.OsfFocus(cls.registration)
        cls.preprintfocus = osf_gathering.OsfFocus(cls.preprint)
        cls.userfocus__admin = osf_gathering.OsfFocus(cls.user__admin)
        cls.userfocus__readwrite = osf_gathering.OsfFocus(cls.user__readwrite)
        cls.userfocus__readonly = osf_gathering.OsfFocus(cls.user__readonly)

    def test_setupdata(self):
        assert self.projectfocus.iri == OSFIO[self.project._id]
        assert self.projectfocus.rdftype == OSF.Project
        assert self.projectfocus.dbmodel is self.project
        assert self.registrationfocus.iri == OSFIO[self.registration._id]
        assert self.registrationfocus.rdftype == OSF.Registration
        assert self.registrationfocus.dbmodel is self.registration
        assert self.preprintfocus.iri == OSFIO[self.preprint.get_guid()._id]
        assert self.preprintfocus.rdftype == OSF.Preprint
        assert self.preprintfocus.dbmodel is self.preprint
        assert self.filefocus.iri == OSFIO[self.file.get_guid()._id]
        assert self.filefocus.rdftype == OSF.File
        assert self.filefocus.dbmodel is self.file

    def test_gather_identifiers(self):
        # focus: project
        assert_triples(osf_gathering.gather_identifiers(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.identifier, Literal(self.projectfocus.iri)),
        })
        self.project.set_identifier_value('doi', '10.dot.ten/mydoi')
        assert_triples(osf_gathering.gather_identifiers(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.identifier, Literal(self.projectfocus.iri)),
            (self.projectfocus.iri, DCTERMS.identifier, Literal('https://doi.org/10.dot.ten/mydoi')),
            (self.projectfocus.iri, OWL.sameAs, URIRef('https://doi.org/10.dot.ten/mydoi')),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_identifiers(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.identifier, Literal(self.registrationfocus.iri)),
        })
        self.registration.set_identifier_value('doi', '10.dot.ten/myreg')
        assert_triples(osf_gathering.gather_identifiers(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.identifier, Literal(self.registrationfocus.iri)),
            (self.registrationfocus.iri, DCTERMS.identifier, Literal('https://doi.org/10.dot.ten/myreg')),
            (self.registrationfocus.iri, OWL.sameAs, URIRef('https://doi.org/10.dot.ten/myreg')),
        })
        # focus: file
        assert_triples(osf_gathering.gather_identifiers(self.filefocus), {
            (self.filefocus.iri, DCTERMS.identifier, Literal(self.filefocus.iri)),
        })

    def test_gather_guid_redirect_urls(self):
        project_redirect_url = 'https://example.org/projects/redirected'
        project_guid = self.project.guids.first()
        project_guid.redirect_url = project_redirect_url
        project_guid.save()

        assert_triples(osf_gathering.gather_identifiers(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.isReplacedBy, Literal(project_redirect_url)),
            (self.projectfocus.iri, OWL.sameAs, URIRef(project_redirect_url)),
            (self.projectfocus.iri, DCTERMS.identifier, Literal(self.projectfocus.iri)),
        })

        preprint_redirect_url = 'https://example.org/preprints/redirected'
        preprint_guid = self.preprint.guids.first()
        preprint_guid.redirect_url = preprint_redirect_url
        preprint_guid.save()
        _identifier_iri = Literal('https://doi.org/None/FK2osf.io/' + self.preprint._id)

        assert_triples(osf_gathering.gather_identifiers(self.preprintfocus), {
            (self.preprintfocus.iri, DCTERMS.isReplacedBy, Literal(preprint_redirect_url)),
            (self.preprintfocus.iri, OWL.sameAs, URIRef(preprint_redirect_url)),
            (self.preprintfocus.iri, DCTERMS.identifier, _identifier_iri),
            (self.preprintfocus.iri, DCTERMS.identifier, Literal(self.preprintfocus.iri)),
        })

    def test_gather_flexible_types(self):
        # focus: project
        assert_triples(osf_gathering.gather_flexible_types(self.projectfocus), {
        })
        self.projectfocus.guid_metadata_record.resource_type_general = 'Book'
        _datacite_book_ref = URIRef('https://schema.datacite.org/meta/kernel-4/#Book')
        assert_triples(osf_gathering.gather_flexible_types(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.type, _datacite_book_ref),
            (_datacite_book_ref, rdflib.RDFS.label, Literal('Book', lang='en')),
        })
        # focus: registration (users can't change its type)
        _datacite_studyregistration_ref = URIRef('https://schema.datacite.org/meta/kernel-4/#StudyRegistration')
        assert_triples(osf_gathering.gather_flexible_types(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.type, _datacite_studyregistration_ref),
            (_datacite_studyregistration_ref, rdflib.RDFS.label, Literal('StudyRegistration', lang='en')),
        })
        self.registrationfocus.guid_metadata_record.resource_type_general = 'Book'
        assert_triples(osf_gathering.gather_flexible_types(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.type, _datacite_studyregistration_ref),
            (_datacite_studyregistration_ref, rdflib.RDFS.label, Literal('StudyRegistration', lang='en')),
        })
        _datacite_dataset_ref = URIRef('https://schema.datacite.org/meta/kernel-4/#Dataset')
        self.registrationfocus.dbmodel.provider = factories.RegistrationProviderFactory(_id='dataarchive')
        assert_triples(osf_gathering.gather_flexible_types(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.type, _datacite_dataset_ref),
            (_datacite_dataset_ref, rdflib.RDFS.label, Literal('Dataset', lang='en')),
        })
        # focus: registration component
        _regcomponentfocus = osf_gathering.OsfFocus(osfdb.Registration.objects.get(registered_from=self.component))
        assert _regcomponentfocus.rdftype == OSF.RegistrationComponent
        assert_triples(osf_gathering.gather_flexible_types(_regcomponentfocus), {
            (_regcomponentfocus.iri, DCTERMS.type, _datacite_studyregistration_ref),
            (_datacite_studyregistration_ref, rdflib.RDFS.label, Literal('StudyRegistration', lang='en')),
        })
        # focus: file
        assert_triples(osf_gathering.gather_flexible_types(self.filefocus), set())
        self.filefocus.guid_metadata_record.resource_type_general = 'Dataset'
        assert_triples(osf_gathering.gather_flexible_types(self.filefocus), {
            (self.filefocus.iri, DCTERMS.type, _datacite_dataset_ref),
            (_datacite_dataset_ref, rdflib.RDFS.label, Literal('Dataset', lang='en')),
        })

    def test_gather_created(self):
        # focus: project
        assert_triples(osf_gathering.gather_created(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.created, Literal(str(self.project.created.date()))),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_created(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.created, Literal('2121-02-01')),
        })
        # focus: file
        assert_triples(osf_gathering.gather_created(self.filefocus), {
            (self.filefocus.iri, DCTERMS.created, Literal(str(self.file.created.date()))),
        })

    def test_gather_available(self):
        # focus: project
        assert_triples(osf_gathering.gather_available(self.projectfocus), set())
        # focus: registration
        assert_triples(osf_gathering.gather_available(self.registrationfocus), set())
        factories.EmbargoFactory(
            target_item=self.registration,
            user=self.user__admin,
            end_date=datetime.datetime(1973, 7, 3, tzinfo=datetime.UTC),
        )
        assert_triples(osf_gathering.gather_available(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.available, Literal('1973-07-03')),
        })
        # focus: file
        assert_triples(osf_gathering.gather_available(self.filefocus), set())

    def test_gather_modified(self):
        # focus: project
        assert_triples(osf_gathering.gather_modified(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.modified, Literal(str(self.project.last_logged.date()))),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_modified(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.modified, Literal(str(self.registration.last_logged.date()))),
        })
        # focus: file
        assert_triples(osf_gathering.gather_modified(self.filefocus), {
            (self.filefocus.iri, DCTERMS.modified, Literal(str(self.file.modified.date()))),
        })

    def test_gather_moderation_dates(self):
        # focus: project
        assert_triples(osf_gathering.gather_moderation_dates(self.projectfocus), set())
        # focus: registration
        assert_triples(osf_gathering.gather_moderation_dates(self.registrationfocus), set())
        # focus: file
        assert_triples(osf_gathering.gather_moderation_dates(self.filefocus), set())
        # TODO: put registration thru moderation

    def test_gather_licensing(self):
        # focus: project
        assert_triples(osf_gathering.gather_licensing(self.projectfocus), set())
        assert_triples(osf_gathering.gather_licensing(self.componentfocus), set())
        assert_triples(osf_gathering.gather_licensing(self.subcomponentfocus), set())
        self.project.node_license = factories.NodeLicenseRecordFactory(
            year='1952-2001',
            copyright_holders=['foo', 'bar', 'baz baz'],
        )
        self.project.save()
        del self.component.parent_node  # force refresh
        del self.subcomponent.parent_node  # force refresh
        license_bnode = rdflib.BNode()
        assert_triples(osf_gathering.gather_licensing(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.dateCopyrighted, Literal('1952-2001')),
            (self.projectfocus.iri, DCTERMS.rightsHolder, Literal('foo')),
            (self.projectfocus.iri, DCTERMS.rightsHolder, Literal('bar')),
            (self.projectfocus.iri, DCTERMS.rightsHolder, Literal('baz baz')),
            (self.projectfocus.iri, DCTERMS.rights, license_bnode),
            (license_bnode, FOAF.name, Literal('No license')),
        })
        assert_triples(osf_gathering.gather_licensing(self.componentfocus), {
            (self.componentfocus.iri, DCTERMS.dateCopyrighted, Literal('1952-2001')),
            (self.componentfocus.iri, DCTERMS.rightsHolder, Literal('foo')),
            (self.componentfocus.iri, DCTERMS.rightsHolder, Literal('bar')),
            (self.componentfocus.iri, DCTERMS.rightsHolder, Literal('baz baz')),
            (self.componentfocus.iri, DCTERMS.rights, license_bnode),
            (license_bnode, FOAF.name, Literal('No license')),
        })
        assert_triples(osf_gathering.gather_licensing(self.subcomponentfocus), {
            (self.subcomponentfocus.iri, DCTERMS.dateCopyrighted, Literal('1952-2001')),
            (self.subcomponentfocus.iri, DCTERMS.rightsHolder, Literal('foo')),
            (self.subcomponentfocus.iri, DCTERMS.rightsHolder, Literal('bar')),
            (self.subcomponentfocus.iri, DCTERMS.rightsHolder, Literal('baz baz')),
            (self.subcomponentfocus.iri, DCTERMS.rights, license_bnode),
            (license_bnode, FOAF.name, Literal('No license')),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_licensing(self.registrationfocus), set())
        self.registration.node_license = factories.NodeLicenseRecordFactory(
            year='1957-2008',
            copyright_holders=['bar bar', 'baz baz', 'quux'],
            node_license=osfdb.NodeLicense.objects.get(
                name='CC-By Attribution 4.0 International',
            ),
        )
        expected_license_iri = URIRef('https://creativecommons.org/licenses/by/4.0/legalcode')
        assert_triples(osf_gathering.gather_licensing(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.dateCopyrighted, Literal('1957-2008')),
            (self.registrationfocus.iri, DCTERMS.rightsHolder, Literal('bar bar')),
            (self.registrationfocus.iri, DCTERMS.rightsHolder, Literal('baz baz')),
            (self.registrationfocus.iri, DCTERMS.rightsHolder, Literal('quux')),
            (self.registrationfocus.iri, DCTERMS.rights, expected_license_iri),
            (expected_license_iri, FOAF.name, Literal('CC-By Attribution 4.0 International')),
            (expected_license_iri, DCTERMS.identifier, Literal(expected_license_iri)),
        })
        # focus: file
        assert_triples(osf_gathering.gather_licensing(self.filefocus), set())

    def test_gather_title(self):
        # focus: project
        assert_triples(osf_gathering.gather_title(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.title, Literal(self.project.title)),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_title(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.title, Literal(self.registration.title)),
        })
        # focus: file
        assert_triples(osf_gathering.gather_title(self.filefocus), set())
        self.filefocus.guid_metadata_record.title = 'my title!'
        assert_triples(osf_gathering.gather_title(self.filefocus), {
            (self.filefocus.iri, DCTERMS.title, Literal('my title!')),
        })

    def test_gather_language(self):
        # focus: project
        assert_triples(osf_gathering.gather_language(self.projectfocus), set())
        self.projectfocus.guid_metadata_record.language = 'es'
        assert_triples(osf_gathering.gather_language(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.language, Literal('es')),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_language(self.registrationfocus), set())
        self.registrationfocus.guid_metadata_record.language = 'es'
        assert_triples(osf_gathering.gather_language(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.language, Literal('es')),
        })
        # focus: file
        assert_triples(osf_gathering.gather_language(self.filefocus), set())
        self.filefocus.guid_metadata_record.language = 'es'
        assert_triples(osf_gathering.gather_language(self.filefocus), {
            (self.filefocus.iri, DCTERMS.language, Literal('es')),
        })

    def test_gather_description(self):
        # focus: project
        assert_triples(osf_gathering.gather_description(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.description, Literal(self.project.description)),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_description(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.description, Literal(self.registration.description)),
        })
        # focus: file
        assert_triples(osf_gathering.gather_description(self.filefocus), set())
        self.filefocus.guid_metadata_record.description = 'woop a doo'
        assert_triples(osf_gathering.gather_description(self.filefocus), {
            (self.filefocus.iri, DCTERMS.description, Literal('woop a doo')),
        })

    def test_gather_keywords(self):
        # focus: project
        assert_triples(osf_gathering.gather_keywords(self.projectfocus), set())
        self.project.update_tags(['woop', 'a', 'doo'], auth=Auth(self.user__admin))
        assert_triples(osf_gathering.gather_keywords(self.projectfocus), {
            (self.projectfocus.iri, OSF.keyword, Literal('woop')),
            (self.projectfocus.iri, OSF.keyword, Literal('a')),
            (self.projectfocus.iri, OSF.keyword, Literal('doo')),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_keywords(self.registrationfocus), set())
        self.registration.update_tags(['boop', 'a', 'doop'], auth=Auth(self.user__admin))
        assert_triples(osf_gathering.gather_keywords(self.registrationfocus), {
            (self.registrationfocus.iri, OSF.keyword, Literal('boop')),
            (self.registrationfocus.iri, OSF.keyword, Literal('a')),
            (self.registrationfocus.iri, OSF.keyword, Literal('doop')),
        })
        # focus: file
        assert_triples(osf_gathering.gather_keywords(self.filefocus), set())

    def test_gather_subjects(self):
        # because osf:Subject, as implemented, is inextricable from osf:Provider
        # (a "bepress subject" must belong to a provider with _id == "osf")
        try:
            _osf_provider = osfdb.PreprintProvider.objects.get(_id='osf')
        except osfdb.PreprintProvider.DoesNotExist:
            _osf_provider = factories.PreprintProviderFactory(_id='osf')
        # focus: project
        assert_triples(osf_gathering.gather_subjects(self.projectfocus), set())
        _bloo_subject = factories.SubjectFactory(text='Bloomy', provider=_osf_provider)
        self.project.set_subjects([[_bloo_subject._id]], auth=Auth(self.user__admin))
        _bloo_iri = URIRef(_bloo_subject.get_semantic_iri())
        _bepress_iri = rdflib.URIRef('https://bepress.com/reference_guide_dc/disciplines/')
        assert_triples(osf_gathering.gather_subjects(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.subject, _bloo_iri),
            (_bloo_iri, RDF.type, SKOS.Concept),
            (_bloo_iri, SKOS.inScheme, _bepress_iri),
            (_bepress_iri, RDF.type, SKOS.ConceptScheme),
            (_bepress_iri, DCTERMS.title, Literal('bepress Digital Commons Three-Tiered Taxonomy')),
            (_bloo_iri, SKOS.prefLabel, Literal('Bloomy')),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_subjects(self.registrationfocus), set())
        _parent_subj = factories.SubjectFactory(text='Parent', provider=_osf_provider)
        _child_subj = factories.SubjectFactory(text='Child', parent=_parent_subj, provider=_osf_provider)
        _customparent_subj = factories.SubjectFactory(text='Custom-parent', bepress_subject=_parent_subj, provider=self.registration.provider)
        _customchild_subj = factories.SubjectFactory(text='Custom-child', parent=_customparent_subj, bepress_subject=_child_subj, provider=self.registration.provider)
        self.registration.set_subjects([
            [_customchild_subj._id, _customparent_subj._id],
            [_bloo_subject._id],
        ], auth=Auth(self.user__admin))
        _parent_iri = URIRef(_parent_subj.get_semantic_iri())
        _child_iri = URIRef(_child_subj.get_semantic_iri())
        _customparent_iri = URIRef(_customparent_subj.get_semantic_iri())
        _customchild_iri = URIRef(_customchild_subj.get_semantic_iri())
        _customtax_iri = URIRef(f'{self.registration.provider.absolute_api_v2_url}subjects/')
        assert_triples(osf_gathering.gather_subjects(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.subject, _bloo_iri),
            (self.registrationfocus.iri, DCTERMS.subject, _parent_iri),
            (self.registrationfocus.iri, DCTERMS.subject, _child_iri),
            (self.registrationfocus.iri, DCTERMS.subject, _customparent_iri),
            (self.registrationfocus.iri, DCTERMS.subject, _customchild_iri),
            (_bloo_iri, RDF.type, SKOS.Concept),
            (_parent_iri, RDF.type, SKOS.Concept),
            (_child_iri, RDF.type, SKOS.Concept),
            (_customparent_iri, RDF.type, SKOS.Concept),
            (_customchild_iri, RDF.type, SKOS.Concept),
            (_bloo_iri, SKOS.inScheme, _bepress_iri),
            (_parent_iri, SKOS.inScheme, _bepress_iri),
            (_child_iri, SKOS.inScheme, _bepress_iri),
            (_customparent_iri, SKOS.inScheme, _customtax_iri),
            (_customchild_iri, SKOS.inScheme, _customtax_iri),
            (_bloo_iri, SKOS.prefLabel, Literal('Bloomy')),
            (_parent_iri, SKOS.prefLabel, Literal('Parent')),
            (_child_iri, SKOS.prefLabel, Literal('Child')),
            (_customparent_iri, SKOS.prefLabel, Literal('Custom-parent')),
            (_customchild_iri, SKOS.prefLabel, Literal('Custom-child')),
            (_child_iri, SKOS.broader, _parent_iri),
            (_customchild_iri, SKOS.broader, _customparent_iri),
            (_customchild_iri, SKOS.related, _child_iri),
            (_customparent_iri, SKOS.related, _parent_iri),
            (_bepress_iri, RDF.type, SKOS.ConceptScheme),
            (_customtax_iri, RDF.type, SKOS.ConceptScheme),
            (_bepress_iri, DCTERMS.title, Literal('bepress Digital Commons Three-Tiered Taxonomy')),
            (_customtax_iri, DCTERMS.title, Literal(
                self.registration.provider.share_title
                or self.registration.provider.name
            )),
        })
        # focus: file
        assert_triples(osf_gathering.gather_subjects(self.filefocus), set())

    def test_gather_file_basics(self):
        # focus: project
        assert_triples(osf_gathering.gather_file_basics(self.projectfocus), set())
        # focus: registration
        assert_triples(osf_gathering.gather_file_basics(self.registrationfocus), set())
        # focus: file
        assert_triples(osf_gathering.gather_file_basics(self.filefocus), {
            (self.filefocus.iri, OSF.isContainedBy, osf_gathering.OsfFocus(self.file.target)),
            (self.filefocus.iri, OSF.fileName, Literal(self.file.name)),
            (self.filefocus.iri, OSF.filePath, Literal(self.file.materialized_path)),
        })

    def test_gather_versions(self):
        # focus: project
        assert_triples(osf_gathering.gather_versions(self.projectfocus), set())
        # focus: registration
        assert_triples(osf_gathering.gather_versions(self.registrationfocus), set())
        # focus: file
        fileversion = self.file.versions.first()
        fileversion_iri = URIRef(f'{self.filefocus.iri}?revision={fileversion.identifier}')
        storageregion_iri = URIRef(f'{website_settings.API_DOMAIN}v2/regions/us/')
        assert_triples(osf_gathering.gather_versions(self.filefocus), {
            (self.filefocus.iri, OSF.hasFileVersion, fileversion_iri),
            (fileversion_iri, RDF.type, OSF.FileVersion),
            (fileversion_iri, DCTERMS.creator, osf_gathering.OsfFocus(fileversion.creator)),
            (fileversion_iri, DCTERMS.created, Literal(str(fileversion.created.date()))),
            (fileversion_iri, DCTERMS.modified, Literal(str(fileversion.modified.date()))),
            (fileversion_iri, DCTERMS['format'], Literal(fileversion.content_type)),
            (fileversion_iri, DCTERMS.extent, Literal('0.118 MB')),
            (fileversion_iri, OSF.versionNumber, Literal(fileversion.identifier)),
            (fileversion_iri, DCTERMS.requires, checksum_iri('sha-256', self.file_sha256)),
            (fileversion_iri, OSF.storageRegion, storageregion_iri),
            (storageregion_iri, SKOS.prefLabel, Literal('United States', lang='en')),
        })

    def test_gather_files(self):
        # focus: project
        assert_triples(osf_gathering.gather_files(self.projectfocus), {
            (self.projectfocus.iri, OSF.contains, self.filefocus),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_files(self.registrationfocus), set())
        # focus: file
        assert_triples(osf_gathering.gather_files(self.filefocus), set())

    def test_gather_parts(self):
        # focus: project
        assert_triples(osf_gathering.gather_parts(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.hasPart, self.componentfocus),
            (self.projectfocus.iri, DCTERMS.hasPart, self.sibcomponentfocus),
        })
        assert_triples(osf_gathering.gather_parts(self.componentfocus), {
            (self.componentfocus.iri, OSF.hasRoot, self.projectfocus),
            (self.componentfocus.iri, DCTERMS.isPartOf, self.projectfocus),
            (self.componentfocus.iri, DCTERMS.hasPart, self.subcomponentfocus),
        })
        assert_triples(osf_gathering.gather_parts(self.sibcomponentfocus), {
            (self.sibcomponentfocus.iri, OSF.hasRoot, self.projectfocus),
            (self.sibcomponentfocus.iri, DCTERMS.isPartOf, self.projectfocus),
        })
        assert_triples(osf_gathering.gather_parts(self.subcomponentfocus), {
            (self.subcomponentfocus.iri, OSF.hasRoot, self.projectfocus),
            (self.subcomponentfocus.iri, DCTERMS.isPartOf, self.componentfocus),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_parts(self.registrationfocus), set())
        # focus: file
        assert_triples(osf_gathering.gather_parts(self.filefocus), set())

    def test_gather_related_items(self):
        # focus: project
        assert_triples(osf_gathering.gather_project_related_items(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.hasVersion, self.registrationfocus),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_registration_related_items(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.isVersionOf, self.projectfocus),
        })
        self.registration.article_doi = '10.blarg/blerg'
        doi_iri = DOI[self.registration.article_doi]
        assert_triples(osf_gathering.gather_registration_related_items(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.relation, doi_iri),
            (doi_iri, DCTERMS.identifier, Literal(doi_iri)),
            (self.registrationfocus.iri, DCTERMS.isVersionOf, self.projectfocus),
        })

    def test_gather_agents(self):
        # focus: project
        assert_triples(osf_gathering.gather_agents(self.projectfocus), {
            (self.projectfocus.iri, DCTERMS.creator, self.userfocus__admin),
            (self.projectfocus.iri, DCTERMS.creator, self.userfocus__readwrite),
            (self.projectfocus.iri, DCTERMS.creator, self.userfocus__readonly),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_agents(self.registrationfocus), {
            (self.registrationfocus.iri, DCTERMS.creator, self.userfocus__admin),
            (self.registrationfocus.iri, DCTERMS.creator, self.userfocus__readwrite),
            (self.registrationfocus.iri, DCTERMS.creator, self.userfocus__readonly),
        })
        # focus: preprint
        assert_triples(osf_gathering.gather_agents(self.preprintfocus), {
            (self.preprintfocus.iri, DCTERMS.creator, self.userfocus__admin),
            (self.preprintfocus.iri, DCTERMS.creator, self.userfocus__readwrite),
            (self.preprintfocus.iri, DCTERMS.creator, self.userfocus__readonly),
        })
        # focus: file
        assert_triples(osf_gathering.gather_agents(self.filefocus), set())

    def test_gather_affiliated_institutions(self):
        # focus: project
        assert_triples(osf_gathering.gather_affiliated_institutions(self.projectfocus), set())
        assert_triples(osf_gathering.gather_affiliated_institutions(self.userfocus__admin), set())
        institution = factories.InstitutionFactory()
        institution_iri = URIRef(institution.ror_uri)
        self.user__admin.add_or_update_affiliated_institution(institution)
        with capture_notifications():
            self.project.add_affiliated_institution(institution, self.user__admin)
            self.preprint.add_affiliated_institution(institution, self.user__admin)
        assert_triples(osf_gathering.gather_affiliated_institutions(self.projectfocus), {
            (self.projectfocus.iri, OSF.affiliation, institution_iri),
            (institution_iri, RDF.type, DCTERMS.Agent),
            (institution_iri, RDF.type, FOAF.Organization),
            (institution_iri, FOAF.name, Literal(institution.name)),
            (institution_iri, DCTERMS.identifier, Literal(institution.identifier_domain)),
            (institution_iri, DCTERMS.identifier, Literal(institution.ror_uri)),
        })
        # focus: user
        assert_triples(osf_gathering.gather_affiliated_institutions(self.userfocus__admin), {
            (self.userfocus__admin.iri, OSF.affiliation, institution_iri),
            (institution_iri, RDF.type, DCTERMS.Agent),
            (institution_iri, RDF.type, FOAF.Organization),
            (institution_iri, FOAF.name, Literal(institution.name)),
            (institution_iri, DCTERMS.identifier, Literal(institution.identifier_domain)),
            (institution_iri, DCTERMS.identifier, Literal(institution.ror_uri)),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_affiliated_institutions(self.registrationfocus), set())
        # focus: file
        assert_triples(osf_gathering.gather_affiliated_institutions(self.filefocus), set())
        # focus: preprint
        assert_triples(osf_gathering.gather_affiliated_institutions(self.preprintfocus), {
            (self.preprintfocus.iri, OSF.affiliation, institution_iri),
            (institution_iri, RDF.type, DCTERMS.Agent),
            (institution_iri, RDF.type, FOAF.Organization),
            (institution_iri, FOAF.name, Literal(institution.name)),
            (institution_iri, DCTERMS.identifier, Literal(institution.identifier_domain)),
            (institution_iri, DCTERMS.identifier, Literal(institution.ror_uri)),
        })

    def test_gather_affiliated_institutions_survives_deactivation(self):
        """
        Turning an institution off hides it from the front end and search, but metadata and
        DOIs that already have its ROR id keep that id, even though the record is updated
        """
        institution = factories.InstitutionFactory()
        institution_iri = URIRef(institution.ror_uri)
        self.user__admin.add_or_update_affiliated_institution(institution)
        with capture_notifications():
            self.project.add_affiliated_institution(institution, self.user__admin)
            self.preprint.add_affiliated_institution(institution, self.user__admin)
        institution.deactivated = timezone.now()
        institution.save()
        for focus in (self.projectfocus, self.preprintfocus, self.userfocus__admin):
            assert_triples(osf_gathering.gather_affiliated_institutions(focus), {
                (focus.iri, OSF.affiliation, institution_iri),
                (institution_iri, RDF.type, DCTERMS.Agent),
                (institution_iri, RDF.type, FOAF.Organization),
                (institution_iri, FOAF.name, Literal(institution.name)),
                (institution_iri, DCTERMS.identifier, Literal(institution.identifier_domain)),
                (institution_iri, DCTERMS.identifier, Literal(institution.ror_uri)),
            })

    def test_gather_funding(self):
        # focus: project
        assert_triples(osf_gathering.gather_funding(self.projectfocus), set())
        self.projectfocus.guid_metadata_record.funding_info = [
            {'funder_name': 'hooray'},
            {
                'funder_name': 'NIH',
                'funder_identifier': 'https://doi.org/10.fake/NIH',
                'funder_identifier_type': 'Crossref Funder ID',
                'award_title': 'big fun',
                'award_uri': 'https://nih.example/award',
                'award_number': '27',
            },
            {
                'funder_name': 'NSF',
                'funder_identifier': 'https://ror.org/021nxhr62',
                'funder_identifier_type': 'ROR',
            },
        ]
        _bnode1 = rdflib.BNode()
        _award_uri = URIRef('https://nih.example/award')
        _funder_uri = URIRef('https://doi.org/10.fake/NIH')
        _ror_funder_uri = URIRef('https://ror.org/021nxhr62')
        assert_triples(osf_gathering.gather_funding(self.projectfocus), {
            (self.projectfocus.iri, OSF.funder, _bnode1),
            (_bnode1, RDF.type, DCTERMS.Agent),
            (_bnode1, FOAF.name, Literal('hooray')),
            (self.projectfocus.iri, OSF.funder, _funder_uri),
            (_funder_uri, RDF.type, DCTERMS.Agent),
            (_funder_uri, DCTERMS.identifier, Literal(_funder_uri)),
            (_funder_uri, FOAF.name, Literal('NIH')),
            (self.projectfocus.iri, OSF.hasFunding, _award_uri),
            (_award_uri, RDF.type, OSF.FundingAward),
            (_award_uri, DCTERMS.identifier, Literal(_award_uri)),
            (_award_uri, DCTERMS.title, Literal('big fun')),
            (_award_uri, OSF.awardNumber, Literal('27')),
            (_award_uri, DCTERMS.contributor, _funder_uri),
            (self.projectfocus.iri, OSF.funder, _ror_funder_uri),
            (_ror_funder_uri, RDF.type, DCTERMS.Agent),
            (_ror_funder_uri, DCTERMS.identifier, Literal(_ror_funder_uri)),
            (_ror_funder_uri, FOAF.name, Literal('NSF')),
        })
        # focus: registration
        assert_triples(osf_gathering.gather_funding(self.registrationfocus), set())
        self.registrationfocus.guid_metadata_record.funding_info = [
            {
                'funder_name': 'blooray',
                'funder_identifier': 'https://doi.org/11.bloo',
                'award_title': 'blaward',
            },
        ]
        _funder_uri = rdflib.URIRef('https://doi.org/11.bloo')
        assert_triples(osf_gathering.gather_funding(self.registrationfocus), {
            (self.registrationfocus.iri, OSF.funder, _funder_uri),
            (_funder_uri, RDF.type, DCTERMS.Agent),
            (_funder_uri, DCTERMS.identifier, Literal(_funder_uri)),
            (_funder_uri, FOAF.name, Literal('blooray')),
            (self.registrationfocus.iri, OSF.hasFunding, _bnode1),
            (_bnode1, RDF.type, OSF.FundingAward),
            (_bnode1, DCTERMS.title, Literal('blaward')),
            (_bnode1, DCTERMS.contributor, _funder_uri),
        })
        # focus: file
        assert_triples(osf_gathering.gather_funding(self.filefocus), set())
        self.filefocus.guid_metadata_record.funding_info = [
            {
                'funder_name': 'exray',
                'funder_identifier': 'https://doi.org/11.ex',
            },
        ]
        _funder_uri = rdflib.URIRef('https://doi.org/11.ex')
        assert_triples(osf_gathering.gather_funding(self.filefocus), {
            (self.filefocus.iri, OSF.funder, _funder_uri),
            (_funder_uri, RDF.type, DCTERMS.Agent),
            (_funder_uri, DCTERMS.identifier, Literal(_funder_uri)),
            (_funder_uri, FOAF.name, Literal('exray')),
        })

    def test_gather_user_basics(self):
        # focus: admin user
        assert_triples(osf_gathering.gather_user_basics(self.userfocus__admin), {
            (self.userfocus__admin.iri, RDF.type, FOAF.Person),
            (self.userfocus__admin.iri, FOAF.name, Literal(self.user__admin.fullname)),
            (self.userfocus__admin.iri, FOAF.givenName, Literal(self.user__admin.given_name)),
            (self.userfocus__admin.iri, FOAF.familyName, Literal(self.user__admin.family_name)),
        })
        # focus: readwrite user
        assert_triples(osf_gathering.gather_user_basics(self.userfocus__readwrite), {
            (self.userfocus__readwrite.iri, RDF.type, FOAF.Person),
            (self.userfocus__readwrite.iri, FOAF.name, Literal(self.user__readwrite.fullname)),
            (self.userfocus__readwrite.iri, FOAF.givenName, Literal(self.user__readwrite.given_name)),
            (self.userfocus__readwrite.iri, FOAF.familyName, Literal(self.user__readwrite.family_name)),
            (self.userfocus__readwrite.iri, DCTERMS.identifier, Literal('https://orcid.org/1234-4321-5678-8765')),
            (self.userfocus__readwrite.iri, OWL.sameAs, URIRef('https://orcid.org/1234-4321-5678-8765')),
        })
        # focus: readonly user
        assert_triples(osf_gathering.gather_user_basics(self.userfocus__readonly), {
            (self.userfocus__readonly.iri, RDF.type, FOAF.Person),
            (self.userfocus__readonly.iri, FOAF.name, Literal(self.user__readonly.fullname)),
            (self.userfocus__readonly.iri, FOAF.givenName, Literal(self.user__readonly.given_name)),
            (self.userfocus__readonly.iri, FOAF.familyName, Literal(self.user__readonly.family_name)),
            # orcid not verified, should be excluded
            (self.userfocus__readonly.iri, DCTERMS.identifier, Literal('http://mysite.example')),
            (self.userfocus__readonly.iri, DCTERMS.identifier, Literal('http://myothersite.example/foo')),
            (self.userfocus__readonly.iri, DCTERMS.identifier, Literal('http://xueshu.baidu.com/scholarID/blarg')),
        })

    def test_gather_collection_membership(self):
        # add bookmark-collection membership that should be ignored
        new_bookmark_collection(self.user__readonly).collect_object(self.project, self.user__readonly)
        _collection_provider = factories.CollectionProviderFactory(
            reviews_workflow='post-moderation',
        )
        _collection = factories.CollectionFactory(provider=_collection_provider)
        with capture_notifications():
            osfdb.CollectionSubmission.objects.create(
                guid=self.project.guids.first(),
                collection=_collection,
                creator=self.project.creator,
            )
        _collection_ref = rdflib.URIRef(
            f'{website_settings.DOMAIN}collections/{_collection_provider._id}',
        )
        assert_triples(osf_gathering.gather_collection_membership(self.projectfocus), {
            (self.projectfocus.iri, OSF.isPartOfCollection, _collection_ref),
            (_collection_ref, DCTERMS.type, DCMITYPE.Collection),
            (_collection_ref, DCTERMS.title, Literal(_collection_provider.name)),
        })

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_gather_registration_withdrawal(self):
        # focus: registration
        assert_triples(osf_gathering.gather_registration_withdrawal(self.registrationfocus), set())
        _retraction = factories.WithdrawnRegistrationFactory(
            registration=self.registration,
            justification='did bad. oopsie.',
        )
        self.registration.refresh_from_db()
        _withdrawal_bnode = rdflib.BNode()
        assert_triples(osf_gathering.gather_registration_withdrawal(self.registrationfocus), {
            (self.registrationfocus.iri, OSF.dateWithdrawn, Literal(str(_retraction.date_retracted.date()))),
            (self.registrationfocus.iri, OSF.withdrawal, _withdrawal_bnode),
            (_withdrawal_bnode, RDF.type, OSF.Withdrawal),
            (_withdrawal_bnode, DCTERMS.description, Literal('did bad. oopsie.')),
            (_withdrawal_bnode, DCTERMS.created, Literal(str(_retraction.initiation_date.date()))),
            (_withdrawal_bnode, DCTERMS.dateAccepted, Literal(str(_retraction.date_retracted.date()))),
            (_withdrawal_bnode, DCTERMS.creator, osf_gathering.OsfFocus(_retraction.initiated_by)),
        })

    @pytest.mark.usefixtures('mock_gravy_valet_get_verified_links')
    def test_gather_registration_withdrawal_without_initiator(self):
        _retraction = factories.WithdrawnRegistrationFactory(
            registration=self.registration,
            justification='withdrawn by support',
        )
        _retraction.initiated_by = None
        _retraction.save()
        self.registration.refresh_from_db()
        _withdrawal_bnode = rdflib.BNode()
        assert_triples(osf_gathering.gather_registration_withdrawal(self.registrationfocus), {
            (self.registrationfocus.iri, OSF.dateWithdrawn, Literal(str(_retraction.date_retracted.date()))),
            (self.registrationfocus.iri, OSF.withdrawal, _withdrawal_bnode),
            (_withdrawal_bnode, RDF.type, OSF.Withdrawal),
            (_withdrawal_bnode, DCTERMS.description, Literal('withdrawn by support')),
            (_withdrawal_bnode, DCTERMS.created, Literal(str(_retraction.initiation_date.date()))),
            (_withdrawal_bnode, DCTERMS.dateAccepted, Literal(str(_retraction.date_retracted.date()))),
        })

    def test_gather_preprint_withdrawal(self):
        # non-withdrawn
        assert_triples(osf_gathering.gather_preprint_withdrawal(self.preprintfocus), set())
        # withdrawn (but not via PreprintRequest)
        self.preprint.date_withdrawn = datetime.datetime.now(tz=datetime.UTC)
        self.preprint.withdrawal_justification = 'postprint unprint'
        _withdrawal_bnode = rdflib.BNode()
        assert_triples(osf_gathering.gather_preprint_withdrawal(self.preprintfocus), {
            (self.preprintfocus.iri, OSF.dateWithdrawn, Literal(str(self.preprint.date_withdrawn.date()))),
            (self.preprintfocus.iri, OSF.withdrawal, _withdrawal_bnode),
            (_withdrawal_bnode, RDF.type, OSF.Withdrawal),
            (_withdrawal_bnode, DCTERMS.description, Literal('postprint unprint')),
            (_withdrawal_bnode, DCTERMS.created, Literal(str(self.preprint.date_withdrawn.date()))),
            (_withdrawal_bnode, DCTERMS.dateAccepted, Literal(str(self.preprint.date_withdrawn.date()))),
        })
        # withdrawn via PreprintRequest
        _withdrawal_request = factories.PreprintRequestFactory(
            target=self.preprint,
            machine_state=workflows.ReviewStates.ACCEPTED.value,
            request_type=workflows.RequestTypes.WITHDRAWAL.value,
            creator=self.user__admin,
            comment='request unprint',
            created=datetime.datetime(2121, 2, 1, tzinfo=datetime.UTC),
            date_last_transitioned=datetime.datetime(2121, 2, 2, tzinfo=datetime.UTC),
        )
        assert_triples(osf_gathering.gather_preprint_withdrawal(self.preprintfocus), {
            (self.preprintfocus.iri, OSF.dateWithdrawn, Literal(str(self.preprint.date_withdrawn.date()))),
            (self.preprintfocus.iri, OSF.withdrawal, _withdrawal_bnode),
            (_withdrawal_bnode, RDF.type, OSF.Withdrawal),
            (_withdrawal_bnode, DCTERMS.description, Literal('request unprint')),
            (_withdrawal_bnode, DCTERMS.created, Literal(str(_withdrawal_request.created.date()))),
            (_withdrawal_bnode, DCTERMS.dateAccepted, Literal(str(_withdrawal_request.date_last_transitioned.date()))),
            (_withdrawal_bnode, DCTERMS.creator, osf_gathering.OsfFocus(_withdrawal_request.creator)),
        })

    def test_gather_cedar_templates(self):
        cedar_template_iri = rdflib.URIRef(self.cedar_template.cedar_id)
        assert_triples(osf_gathering.gather_cedar_templates(self.projectfocus), {
            (self.projectfocus.iri, OSF.hasCedarTemplate, cedar_template_iri),
            (cedar_template_iri, DCTERMS.title, Literal(self.cedar_template.schema_name))
        })
        assert_triples(osf_gathering.gather_cedar_templates(self.registrationfocus), {
            (self.registrationfocus.iri, OSF.hasCedarTemplate, cedar_template_iri),
            (cedar_template_iri, DCTERMS.title, Literal(self.cedar_template.schema_name))
        })
        assert_triples(osf_gathering.gather_cedar_templates(self.filefocus), {
            (self.filefocus.iri, OSF.hasCedarTemplate, cedar_template_iri),
            (cedar_template_iri, DCTERMS.title, Literal(self.cedar_template.schema_name))
        })

    def test_gather_last_month_usage(self):
        # no usage report:
        with mock.patch(
            'osf.metrics.monthly_reports.MonthlyPublicItemUsageReport.from_last_month',
            return_value=[],
        ):
            assert_triples(osf_gathering.gather_last_month_usage(self.projectfocus), set())
        # yes usage report:
        _ym = YearMonth.from_date(datetime.datetime.now(tz=datetime.UTC))
        with mock.patch(
            'osf.metrics.monthly_reports.MonthlyPublicItemUsageReport.from_last_month',
            return_value=[MonthlyPublicItemUsageReport(
                item_iri=self.project.get_semantic_iri(),
                item_osfids=[self.project._id],
                report_yearmonth=_ym,
                view_count=71,
                view_session_count=13,
                download_count=43,
                download_session_count=11,
            )],
        ):
            _usage_bnode = rdflib.BNode()
            assert_triples(osf_gathering.gather_last_month_usage(self.projectfocus), {
                (self.projectfocus.iri, OSF.usage, _usage_bnode),
                (_usage_bnode, DCTERMS.temporal, Literal(str(_ym), datatype=rdflib.XSD.gYearMonth)),
                (_usage_bnode, DCAT.accessService, rdflib.URIRef(website_settings.DOMAIN.rstrip('/'))),
                (_usage_bnode, FOAF.primaryTopic, self.projectfocus.iri),
                (_usage_bnode, OSF.viewCount, Literal(71)),
                (_usage_bnode, OSF.viewSessionCount, Literal(13)),
                (_usage_bnode, OSF.downloadCount, Literal(43)),
                (_usage_bnode, OSF.downloadSessionCount, Literal(11)),
            })

    def test_gather_addons(self):
        # registration (without non-default addon)
        assert_triples(osf_gathering.gather_addons(self.registrationfocus), set())
        # project (with non-default addons)
        _box_ref = rdflib.URIRef('urn:osf.io:addons:box')
        _gitlab_ref = rdflib.URIRef('urn:osf.io:addons:gitlab')
        assert_triples(osf_gathering.gather_addons(self.projectfocus), {
            (self.projectfocus.iri, OSF.hasOsfAddon, _box_ref),
            (_box_ref, RDF.type, OSF.AddonImplementation),
            (_box_ref, DCTERMS.identifier, Literal('box')),
            (_box_ref, SKOS.prefLabel, Literal('Box')),
            (self.projectfocus.iri, OSF.hasOsfAddon, _gitlab_ref),
            (_gitlab_ref, RDF.type, OSF.AddonImplementation),
            (_gitlab_ref, DCTERMS.identifier, Literal('gitlab')),
            (_gitlab_ref, SKOS.prefLabel, Literal('GitLab')),
        })

    def test_gather_storage_region(self):
        _default_region_ref = rdflib.URIRef(f'{website_settings.API_DOMAIN}v2/regions/us/')
        assert_triples(osf_gathering.gather_storage_region(self.projectfocus), {
            (self.projectfocus.iri, OSF.storageRegion, _default_region_ref),
            (_default_region_ref, SKOS.prefLabel, Literal('United States', lang='en')),
        })
        assert_triples(osf_gathering.gather_storage_region(self.registrationfocus), {
            (self.registrationfocus.iri, OSF.storageRegion, _default_region_ref),
            (_default_region_ref, SKOS.prefLabel, Literal('United States', lang='en')),
        })
        assert_triples(osf_gathering.gather_storage_region(self.preprintfocus), {
            (self.preprintfocus.iri, OSF.storageRegion, _default_region_ref),
            (_default_region_ref, SKOS.prefLabel, Literal('United States', lang='en')),
        })

    def test_gather_qualified_attributions(self):
        _attribution_admin = rdflib.BNode()
        _attribution_readwrite = rdflib.BNode()
        _attribution_readonly = rdflib.BNode()
        assert_triples(osf_gathering.gather_qualified_attributions(self.projectfocus), {
            (self.projectfocus.iri, PROV.qualifiedAttribution, _attribution_admin),
            (_attribution_admin, PROV.agent, self.userfocus__admin),
            (_attribution_admin, OSF.order, Literal(0)),
            (_attribution_admin, DCAT.hadRole, OSF['admin-contributor']),
            (self.projectfocus.iri, PROV.qualifiedAttribution, _attribution_readwrite),
            (_attribution_readwrite, OSF.order, Literal(1)),
            (_attribution_readwrite, PROV.agent, self.userfocus__readwrite),
            (_attribution_readwrite, DCAT.hadRole, OSF['write-contributor']),
            (self.projectfocus.iri, PROV.qualifiedAttribution, _attribution_readonly),
            (_attribution_readonly, OSF.order, Literal(2)),
            (_attribution_readonly, PROV.agent, self.userfocus__readonly),
            (_attribution_readonly, DCAT.hadRole, OSF['readonly-contributor']),
        })
        assert_triples(osf_gathering.gather_qualified_attributions(self.registrationfocus), {
            (self.registrationfocus.iri, PROV.qualifiedAttribution, _attribution_admin),
            (_attribution_admin, PROV.agent, self.userfocus__admin),
            (_attribution_admin, OSF.order, Literal(0)),
            (_attribution_admin, DCAT.hadRole, OSF['admin-contributor']),
            (self.registrationfocus.iri, PROV.qualifiedAttribution, _attribution_readwrite),
            (_attribution_readwrite, PROV.agent, self.userfocus__readwrite),
            (_attribution_readwrite, DCAT.hadRole, OSF['write-contributor']),
            (_attribution_readwrite, OSF.order, Literal(1)),
            (self.registrationfocus.iri, PROV.qualifiedAttribution, _attribution_readonly),
            (_attribution_readonly, PROV.agent, self.userfocus__readonly),
            (_attribution_readonly, DCAT.hadRole, OSF['readonly-contributor']),
            (_attribution_readonly, OSF.order, Literal(2)),
        })
        assert_triples(osf_gathering.gather_qualified_attributions(self.preprintfocus), {
            (self.preprintfocus.iri, PROV.qualifiedAttribution, _attribution_admin),
            (_attribution_admin, PROV.agent, self.userfocus__admin),
            (_attribution_admin, DCAT.hadRole, OSF['admin-contributor']),
            (_attribution_admin, OSF.order, Literal(0)),
            (self.preprintfocus.iri, PROV.qualifiedAttribution, _attribution_readwrite),
            (_attribution_readwrite, PROV.agent, self.userfocus__readwrite),
            (_attribution_readwrite, OSF.order, Literal(1)),
            (_attribution_readwrite, DCAT.hadRole, OSF['write-contributor']),
            (self.preprintfocus.iri, PROV.qualifiedAttribution, _attribution_readonly),
            (_attribution_readonly, PROV.agent, self.userfocus__readonly),
            (_attribution_readonly, DCAT.hadRole, OSF['readonly-contributor']),
            (_attribution_readonly, OSF.order, Literal(2)),
        })

    def test_gather_storage_byte_count(self):
        assert_triples(osf_gathering.gather_storage_byte_count(self.projectfocus), {
            (self.projectfocus.iri, OSF.storageByteCount, Literal(123456)),
        })
        assert_triples(osf_gathering.gather_storage_byte_count(self.registrationfocus), {
            (self.registrationfocus.iri, OSF.storageByteCount, Literal(0)),
        })
        assert_triples(osf_gathering.gather_storage_byte_count(self.preprintfocus), {
            (self.preprintfocus.iri, OSF.storageByteCount, Literal(1337)),
        })
