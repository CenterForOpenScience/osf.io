from unittest import mock

import pytest
from django.utils import timezone

from api.base.settings.defaults import API_BASE
from api.users.views import ClaimUser
from api_tests.utils import only_supports_methods
from framework.auth.core import Auth
from osf.models import NotificationTypeEnum
from osf_tests.factories import (
    AuthUserFactory,
    DraftRegistrationFactory,
    ProjectFactory,
    PreprintFactory,
    RegistrationFactory,
)
from tests.utils import capture_notifications


@pytest.mark.django_db
class TestClaimUser:

    @pytest.fixture()
    def referrer(self):
        return AuthUserFactory()

    @pytest.fixture()
    def project(self, referrer):
        return ProjectFactory(creator=referrer)

    @pytest.fixture()
    def preprint(self, referrer, project):
        return PreprintFactory(creator=referrer, project=project)

    @pytest.fixture()
    def wrong_preprint(self, referrer):
        return PreprintFactory(creator=referrer)

    @pytest.fixture()
    def unreg_user(self, referrer, project):
        return project.add_unregistered_contributor(
            'David Davidson',
            'david@david.son',
            auth=Auth(referrer),
            notification_type=False
        )

    @pytest.fixture()
    def draft_registration(self, referrer, project):
        return DraftRegistrationFactory(branched_from=project, initiator=referrer)

    @pytest.fixture()
    def draft_unreg_user(self, referrer, draft_registration):
        return draft_registration.add_unregistered_contributor(
            'Daisy Davidson',
            'daisy@david.son',
            auth=Auth(referrer),
            notification_type=False
        )

    @pytest.fixture()
    def claimer(self):
        return AuthUserFactory()

    @pytest.fixture()
    def url(self):
        return f'/{API_BASE}users/{{}}/claim/'

    def payload(self, **kwargs):
        payload = {
            'data': {
                'attributes': {}
            }
        }
        _id = kwargs.pop('id', None)
        if _id:
            payload['data']['id'] = _id
        if kwargs:
            payload['data']['attributes'] = kwargs
        return payload

    def test_unacceptable_methods(self):
        assert only_supports_methods(ClaimUser, ['POST'])

    def test_claim_unauth_failure(self, app, url, unreg_user, project, wrong_preprint):
        _url = url.format(unreg_user._id)
        # no record locator
        payload = self.payload(email='david@david.son')
        res = app.post_json_api(
            _url,
            payload,
            expect_errors=True
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'Must specify record "id".'

        # bad record locator
        payload = self.payload(email='david@david.son', id='notaguid')
        res = app.post_json_api(
            _url,
            payload,
            expect_errors=True
        )
        assert res.status_code == 404
        assert res.json['errors'][0]['detail'] == 'Unable to find specified record.'

        # wrong record locator
        payload = self.payload(email='david@david.son', id=wrong_preprint._id)
        res = app.post_json_api(
            _url,
            payload,
            expect_errors=True
        )
        assert res.status_code == 404
        assert res.json['errors'][0]['detail'] == 'Unable to find specified record.'

        # no email
        payload = self.payload(id=project._id)
        res = app.post_json_api(
            _url,
            payload,
            expect_errors=True
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'Must either be logged in or specify claim email.'

        # active user
        _url = url.format(project.creator._id)
        payload = self.payload(email=project.creator.email, id=project._id)
        res = app.post_json_api(
            _url,
            payload,
            expect_errors=True
        )
        assert res.status_code == 401

    def test_claim_unauth_success_with_original_email(self, app, url, project, unreg_user):
        with capture_notifications() as notifications:
            res = app.post_json_api(
                url.format(unreg_user._id),
                self.payload(email='david@david.son', id=project._id),
            )
        assert len(notifications['emits']) == 1
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_INVITE_DEFAULT
        assert res.status_code == 204

    def test_claim_unauth_success_with_claimer_email(self, app, url, unreg_user, project, claimer):
        with capture_notifications() as notifications:
            res = app.post_json_api(
                url.format(unreg_user._id),
                self.payload(email=claimer.username, id=project._id)
            )
        assert res.status_code == 204
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_FORWARD_INVITE_REGISTERED
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_PENDING_VERIFICATION_REGISTERED

    def test_claim_unauth_success_with_unknown_email(self, app, url, project, unreg_user):
        with capture_notifications() as notifications:
            res = app.post_json_api(
                url.format(unreg_user._id),
                self.payload(email='asdf@fdsa.com', id=project._id),
            )
        assert res.status_code == 204
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_PENDING_VERIFICATION
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_FORWARD_INVITE

    def test_claim_unauth_success_with_preprint_id(self, app, url, preprint, unreg_user):
        with capture_notifications() as notifications:
            res = app.post_json_api(
                url.format(unreg_user._id),
                self.payload(email='david@david.son', id=preprint._id),
            )
        assert res.status_code == 204
        assert len(notifications['emits']) == 1
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_INVITE_DEFAULT

    def test_claim_auth_failure(self, app, url, claimer, wrong_preprint, project, unreg_user, referrer):
        _url = url.format(unreg_user._id)
        # no record locator
        payload = self.payload(email='david@david.son')
        res = app.post_json_api(
            _url,
            payload,
            auth=claimer.auth,
            expect_errors=True
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'Must specify record "id".'

        # bad record locator
        payload = self.payload(email='david@david.son', id='notaguid')
        res = app.post_json_api(
            _url,
            payload,
            auth=claimer.auth,
            expect_errors=True
        )
        assert res.status_code == 404
        assert res.json['errors'][0]['detail'] == 'Unable to find specified record.'

        # wrong record locator
        payload = self.payload(email='david@david.son', id=wrong_preprint._id)
        res = app.post_json_api(
            _url,
            payload,
            auth=claimer.auth,
            expect_errors=True
        )
        assert res.status_code == 404
        assert res.json['errors'][0]['detail'] == 'Unable to find specified record.'

        # referrer auth
        payload = self.payload(email='david@david.son', id=project._id)
        res = app.post_json_api(
            _url,
            payload,
            auth=referrer.auth,
            expect_errors=True
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'Referrer cannot claim user.'

        # active user
        _url = url.format(project.creator._id)
        payload = self.payload(email=project.creator.email, id=project._id)
        res = app.post_json_api(
            _url,
            payload,
            auth=claimer.auth,
            expect_errors=True
        )
        assert res.status_code == 403

    def test_claim_auth_throttle_error(self, app, url, claimer, unreg_user, project):
        with mock.patch('osf.email.send_email_with_send_grid', return_value=None):
            with capture_notifications(passthrough=True) as notifications:
                app.post_json_api(
                    url.format(unreg_user._id),
                    self.payload(id=project._id),
                    auth=claimer.auth,
                    expect_errors=True
                )
            assert len(notifications['emits']) == 2
            assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_FORWARD_INVITE_REGISTERED
            assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_PENDING_VERIFICATION_REGISTERED
        res = app.post_json_api(
            url.format(unreg_user._id),
            self.payload(id=project._id),
            auth=claimer.auth,
            expect_errors=True
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'User account can only be claimed with an existing user once every 24 hours'

    def test_claim_auth_success(self, app, url, claimer, unreg_user, project):
        with capture_notifications() as notifications:
            res = app.post_json_api(
                url.format(unreg_user._id),
                self.payload(id=project._id),
                auth=claimer.auth
            )
        assert res.status_code == 204
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_FORWARD_INVITE_REGISTERED
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_PENDING_VERIFICATION_REGISTERED

    def test_claim_auth_success_with_draft_registration_id(self, app, url, claimer, draft_unreg_user, draft_registration):
        with capture_notifications() as notifications:
            res = app.post_json_api(
                url.format(draft_unreg_user._id),
                self.payload(id=draft_registration._id),
                auth=claimer.auth
            )
        assert res.status_code == 204
        assert len(notifications['emits']) == 2
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_FORWARD_INVITE_REGISTERED
        assert notifications['emits'][1]['type'] == NotificationTypeEnum.USER_PENDING_VERIFICATION_REGISTERED

    def test_claim_unauth_success_with_draft_registration_id(self, app, url, draft_unreg_user, draft_registration):
        with capture_notifications() as notifications:
            res = app.post_json_api(
                url.format(draft_unreg_user._id),
                self.payload(email='daisy@david.son', id=draft_registration._id),
            )
        assert res.status_code == 204
        assert len(notifications['emits']) == 1
        assert notifications['emits'][0]['type'] == NotificationTypeEnum.USER_INVITE_DEFAULT

    def test_claim_failure_with_registered_or_deleted_draft_registration_id(self, app, url, claimer, project, draft_unreg_user, draft_registration):
        draft_registration.registered_node = RegistrationFactory(project=project)
        draft_registration.save()
        res = app.post_json_api(
            url.format(draft_unreg_user._id),
            self.payload(id=draft_registration._id),
            auth=claimer.auth,
            expect_errors=True
        )
        assert res.status_code == 404
        assert res.json['errors'][0]['detail'] == 'Unable to find specified record.'

        draft_registration.registered_node = None
        draft_registration.deleted = timezone.now()
        draft_registration.save()
        res = app.post_json_api(
            url.format(draft_unreg_user._id),
            self.payload(id=draft_registration._id),
            auth=claimer.auth,
            expect_errors=True
        )
        assert res.status_code == 404
        assert res.json['errors'][0]['detail'] == 'Unable to find specified record.'


@pytest.mark.django_db
class TestConfirmClaimUser:

    @pytest.fixture()
    def referrer(self):
        return AuthUserFactory()

    @pytest.fixture()
    def project(self, referrer):
        return ProjectFactory(creator=referrer)

    @pytest.fixture()
    def preprint(self, referrer, project):
        return PreprintFactory(creator=referrer, project=project)

    @pytest.fixture()
    def wrong_preprint(self, referrer):
        return PreprintFactory(creator=referrer)

    @pytest.fixture()
    def unreg_user(self, referrer, project):
        return project.add_unregistered_contributor(
            'David Davidson',
            'david@david.son',
            auth=Auth(referrer),
        )

    @pytest.fixture()
    def draft_registration(self, referrer, project):
        return DraftRegistrationFactory(branched_from=project, initiator=referrer)

    @pytest.fixture()
    def draft_unreg_user(self, referrer, draft_registration):
        return draft_registration.add_unregistered_contributor(
            'Daisy Davidson',
            'daisy@david.son',
            auth=Auth(referrer),
        )

    @pytest.fixture()
    def url(self):
        return f'/{API_BASE}users/{{}}/confirm_claim/'

    def payload(self, **kwargs):
        payload = {
            'data': {
                'attributes': {}
            }
        }
        _id = kwargs.pop('id', None)
        if _id:
            payload['data']['id'] = _id
        if kwargs:
            payload['data']['attributes'] = kwargs
        return payload

    def test_confirm_claim(self, app, url, unreg_user, project, wrong_preprint):
        _url = url.format(unreg_user._id)
        unclaimed_record = unreg_user.get_unclaimed_record(project._id)
        token = unclaimed_record['token']
        payload = self.payload(guid=project._id, password='password1234', accepted_terms_of_service=True, token=token)
        res = app.post_json_api(
            _url,
            payload,
        )
        assert res.status_code == 200
        unreg_user.reload()
        assert unreg_user.is_registered

    def test_confirm_claim_with_draft_registration_id(self, app, url, draft_unreg_user, draft_registration):
        _url = url.format(draft_unreg_user._id)
        token = draft_unreg_user.get_unclaimed_record(draft_registration._id)['token']
        payload = self.payload(guid=draft_registration._id, password='password1234', accepted_terms_of_service=True, token=token)
        res = app.post_json_api(
            _url,
            payload,
        )
        assert res.status_code == 200
        assert res.json['next'] == draft_registration.absolute_url
        draft_unreg_user.reload()
        assert draft_unreg_user.is_registered

    def test_confirm_claim_wrong_pid(self, app, url, unreg_user, project, wrong_preprint):
        _url = url.format(unreg_user._id)
        token = 'someinvalidtoken'
        payload = self.payload(guid=wrong_preprint._id, password='password1234', accepted_terms_of_service=True, token=token)
        res = app.post_json_api(
            _url,
            payload,
            expect_errors=True
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'Claim user does not exists, the token in the URL is invalid or has expired.'

    def test_claimed_user(self, app, url, unreg_user, project, wrong_preprint):
        _url = url.format(unreg_user._id)
        unclaimed_record = unreg_user.get_unclaimed_record(project._id)
        token = unclaimed_record['token']
        payload = self.payload(guid=project._id, password='password1234', accepted_terms_of_service=True, token=token)
        res = app.post_json_api(
            _url,
            payload,
        )
        assert res.status_code == 200
        unreg_user.reload()
        assert unreg_user.is_registered

        res = app.post_json_api(
            _url,
            payload,
            expect_errors=True
        )
        assert res.status_code == 400
        assert res.json['errors'][0]['detail'] == 'User has already been claimed.'
