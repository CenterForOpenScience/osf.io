from datetime import timedelta

import pytest
from django.utils import timezone

from api.base.settings.defaults import API_BASE
from osf.models import NodeLicense, Registration, RegistrationProvider
from osf_tests.factories import (
    AuthUserFactory,
    DraftRegistrationFactory,
    EmbargoFactory,
    RegistrationFactory,
    RegistrationProviderFactory,
    ProjectFactory,
    NodeLicenseRecordFactory,
    SubjectFactory,
)


def license_payload(registration_id, license_id, year='2026', holders=None):
    return {
        'data': {
            'type': 'registrations',
            'id': registration_id,
            'attributes': {
                'node_license': {
                    'year': year,
                    'copyright_holders': holders or ['Someone'],
                },
            },
            'relationships': {
                'license': {'data': {'type': 'licenses', 'id': license_id}},
            },
        },
    }


@pytest.mark.django_db
class TestRegistrationLicenseEnforcedByProvider:

    @pytest.fixture()
    def user(self):
        return AuthUserFactory()

    @pytest.fixture()
    def cc0(self):
        return NodeLicense.objects.get(name='CC0 1.0 Universal')

    @pytest.fixture()
    def mit(self):
        return NodeLicense.objects.get(name='MIT License')

    @pytest.fixture()
    def no_license(self):
        return NodeLicense.objects.get(license_id='NONE')

    @pytest.fixture()
    def provider(self, cc0):
        provider = RegistrationProviderFactory()
        provider.licenses_acceptable.add(cc0)
        return provider

    @pytest.fixture()
    def registration(self, user, provider, cc0):
        reg = RegistrationFactory(creator=user, provider=provider, is_public=True)
        reg.node_license = NodeLicenseRecordFactory(node_license=cc0)
        reg.save()
        return reg

    def url(self, registration):
        return f'/{API_BASE}registrations/{registration._id}/'

    def test_accepted_license_saves(self, app, user, registration, cc0):
        res = app.patch_json_api(
            self.url(registration),
            license_payload(registration._id, cc0._id, year='2030'),
            auth=user.auth,
        )
        assert res.status_code == 200
        assert res.json['data']['attributes']['node_license']['year'] == '2030'

    def test_unaccepted_license_rejected(self, app, user, registration, provider, mit):
        res = app.patch_json_api(
            self.url(registration),
            license_payload(registration._id, mit._id),
            auth=user.auth,
            expect_errors=True,
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == f"The license '{mit.name}' is not accepted by {provider.name}."
        registration.refresh_from_db()
        assert registration.node_license.node_license != mit

    def test_no_license_always_rejected_for_registrations(self, app, user, registration, provider, no_license):
        # rejected when the provider does not list it...
        res = app.patch_json_api(
            self.url(registration),
            license_payload(registration._id, no_license._id),
            auth=user.auth,
            expect_errors=True,
        )
        assert res.status_code == 400
        assert 'is not accepted by' in res.json['errors'][0]['detail']
        assert 'Registrations require a license' in res.json['errors'][0]['detail']

        # ...and also when it does
        provider.licenses_acceptable.add(no_license)
        res = app.patch_json_api(
            self.url(registration),
            license_payload(registration._id, no_license._id),
            auth=user.auth,
            expect_errors=True,
        )
        assert res.status_code == 400
        assert 'Registrations require a license' in res.json['errors'][0]['detail']
        registration.refresh_from_db()
        assert registration.node_license.node_license != no_license

    def test_null_node_license_has_clear_message(self, app, user, registration):
        res = app.patch_json_api(
            self.url(registration),
            {'data': {'type': 'registrations', 'id': registration._id, 'attributes': {'node_license': None}}},
            auth=user.auth,
            expect_errors=True,
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'A license is required for a registration.'

    def test_null_license_relationship_rejected(self, app, user, registration):
        res = app.patch_json_api(
            self.url(registration),
            {'data': {'type': 'registrations', 'id': registration._id, 'relationships': {'license': {'data': None}}}},
            auth=user.auth,
            expect_errors=True,
        )
        assert res.status_code == 400
        registration.refresh_from_db()
        assert registration.node_license is not None

    def test_provider_without_restrictions_accepts_any_license(self, app, user, registration, provider, mit):
        provider.licenses_acceptable.clear()
        res = app.patch_json_api(
            self.url(registration),
            license_payload(registration._id, mit._id),
            auth=user.auth,
        )
        assert res.status_code == 200

    def test_embargoed_registration_enforced(self, app, user, provider, cc0, mit):
        reg = RegistrationFactory(creator=user, provider=provider, embargo=EmbargoFactory(user=user), is_public=False)
        reg.node_license = NodeLicenseRecordFactory(node_license=cc0)
        reg.save()
        res = app.patch_json_api(
            self.url(reg),
            license_payload(reg._id, mit._id),
            auth=user.auth,
            expect_errors=True,
        )
        assert res.status_code == 400

        res = app.patch_json_api(
            self.url(reg),
            license_payload(reg._id, cc0._id),
            auth=user.auth,
        )
        assert res.status_code == 200

    def test_registering_still_works_with_unaccepted_license(self, user, provider, mit):
        project = ProjectFactory(creator=user)
        project.node_license = NodeLicenseRecordFactory(node_license=mit)
        project.save()
        reg = RegistrationFactory(project=project, creator=user, provider=provider)
        assert reg.node_license.node_license == mit


@pytest.mark.django_db
class TestRegistrationSubmissionRequiresLicense:

    @pytest.fixture()
    def user(self):
        return AuthUserFactory()

    @pytest.fixture()
    def cc0(self):
        return NodeLicense.objects.get(name='CC0 1.0 Universal')

    @pytest.fixture()
    def mit(self):
        return NodeLicense.objects.get(name='MIT License')

    @pytest.fixture()
    def no_license(self):
        return NodeLicense.objects.get(license_id='NONE')

    @pytest.fixture(params=['default', 'branded'])
    def provider(self, request, cc0):
        if request.param == 'default':
            provider = RegistrationProvider.get_default()
        else:
            provider = RegistrationProviderFactory()
        provider.licenses_acceptable.set([cc0])
        return provider

    @pytest.fixture()
    def project(self, user):
        return ProjectFactory(creator=user)

    @pytest.fixture()
    def draft(self, user, provider, project):
        draft = DraftRegistrationFactory(initiator=user, branched_from=project, provider=provider)
        draft.subjects.add(SubjectFactory())
        return draft

    def set_draft_license(self, draft, node_license):
        draft.node_license = NodeLicenseRecordFactory(node_license=node_license)
        draft.save()

    def submit(self, app, user, draft, embargo_end_date=None, url=None):
        attributes = {'draft_registration_id': draft._id}
        if embargo_end_date:
            attributes['embargo_end_date'] = embargo_end_date
        return app.post_json_api(
            url or f'/{API_BASE}registrations/?version=2.19',
            {'data': {'type': 'registrations', 'attributes': attributes}},
            auth=user.auth,
            expect_errors=True,
        )

    def required_message(self, provider):
        return f'A license is required to submit a registration. Select a license accepted by {provider.name}.'

    def embargo_date(self):
        return (timezone.now() + timedelta(days=30)).strftime('%Y-%m-%dT%H:%M:%S')

    @pytest.mark.parametrize('embargoed', [False, True])
    def test_null_license_rejected(self, app, user, draft, provider, embargoed):
        res = self.submit(app, user, draft, embargo_end_date=self.embargo_date() if embargoed else None)
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == self.required_message(provider)
        assert not Registration.objects.exists()

    def test_project_license_does_not_stand_in_for_draft_license(self, app, user, draft, project, provider, cc0):
        project.node_license = NodeLicenseRecordFactory(node_license=cc0)
        project.save()
        res = self.submit(app, user, draft)
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == self.required_message(provider)

    def test_no_license_rejected(self, app, user, draft, provider, no_license):
        provider.licenses_acceptable.add(no_license)
        self.set_draft_license(draft, no_license)
        res = self.submit(app, user, draft)
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == self.required_message(provider)
        assert not Registration.objects.exists()

    def test_unaccepted_license_rejected(self, app, user, draft, provider, mit):
        self.set_draft_license(draft, mit)
        res = self.submit(app, user, draft)
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == f"The license '{mit.name}' is not accepted by {provider.name}."
        assert not Registration.objects.exists()

    @pytest.mark.parametrize('embargoed', [False, True])
    def test_accepted_license_submits(self, app, user, draft, cc0, embargoed):
        self.set_draft_license(draft, cc0)
        res = self.submit(app, user, draft, embargo_end_date=self.embargo_date() if embargoed else None)
        assert res.status_code == 201
        assert Registration.objects.get().node_license.node_license == cc0

    def test_null_license_rejected_on_node_endpoint(self, app, user, draft, project, provider):
        url = f'/{API_BASE}nodes/{project._id}/registrations/?version=2.19'
        res = self.submit(app, user, draft, url=url)
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == self.required_message(provider)
