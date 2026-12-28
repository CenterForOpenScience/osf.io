import json
from unittest import mock

import pytest
from ellipticcurve.ecdsa import Ecdsa
from ellipticcurve.privateKey import PrivateKey

from api.base.permissions import Special
from api.sendgrid.views import SendGridEventWebhook
from osf.email.notification_campaign import CAMPAIGN_CUSTOM_ARG_KEYS

URL = '/_/sendgrid/events/'
SIGNATURE_HEADER = 'X-Twilio-Email-Event-Webhook-Signature'
TIMESTAMP_HEADER = 'X-Twilio-Email-Event-Webhook-Timestamp'
KEY_SETTING = 'api.sendgrid.permissions.settings.SENDGRID_EVENT_WEBHOOK_PUBLIC_KEY'
TASK = 'api.sendgrid.views.process_sendgrid_campaign_events.delay'
TIMESTAMP = '1700000000'


def public_key_b64(private_key):
    pem = private_key.publicKey().toPem()
    return ''.join(line for line in pem.strip().splitlines() if not line.startswith('-----'))


def signed_headers(body, private_key):
    signature = Ecdsa.sign(TIMESTAMP + body, private_key).toBase64()
    return {SIGNATURE_HEADER: signature, TIMESTAMP_HEADER: TIMESTAMP}


def campaign_event(**extra):
    return {**{k: 'x' for k in CAMPAIGN_CUSTOM_ARG_KEYS}, 'event': 'delivered', **extra}


@pytest.fixture(scope='module')
def private_key():
    return PrivateKey()


@pytest.fixture(scope='module')
def other_private_key():
    return PrivateKey()


@pytest.fixture
def configured_key(private_key):
    with mock.patch(KEY_SETTING, public_key_b64(private_key)):
        yield


@pytest.fixture
def task():
    with mock.patch(TASK) as task:
        yield task


@pytest.mark.django_db
class TestSendGridEventWebhook:

    def post(self, app, body, headers):
        return app.post(URL, body, headers=headers, content_type='application/json', expect_errors=True)

    def signed_post(self, app, payload, private_key, raw=False):
        body = payload if raw else json.dumps(payload)
        return self.post(app, body, signed_headers(body, private_key))

    def test_is_marked_special(self):
        assert Special in SendGridEventWebhook.permission_classes

    @pytest.mark.usefixtures('configured_key')
    @pytest.mark.parametrize('method', ['get', 'put', 'patch', 'delete'])
    def test_non_post_methods_rejected(self, app, method):
        res = getattr(app, method)(URL, expect_errors=True)
        assert res.status_code == 405

    def test_rejected_without_configured_public_key(self, app, private_key, task):
        with mock.patch(KEY_SETTING, None):
            res = self.signed_post(app, [campaign_event()], private_key)
        assert res.status_code in (401, 403)
        task.assert_not_called()

    @pytest.mark.usefixtures('configured_key')
    def test_rejected_without_signature_headers(self, app, task):
        res = self.post(app, json.dumps([campaign_event()]), headers={})
        assert res.status_code == 400
        task.assert_not_called()

    @pytest.mark.usefixtures('configured_key')
    def test_rejected_with_signature_from_another_key(self, app, other_private_key, task):
        res = self.signed_post(app, [campaign_event()], other_private_key)
        assert res.status_code == 400
        task.assert_not_called()

    @pytest.mark.usefixtures('configured_key')
    def test_rejected_when_body_tampered_after_signing(self, app, private_key, task):
        original = json.dumps([campaign_event()])
        headers = signed_headers(original, private_key)
        res = self.post(app, json.dumps([campaign_event(event='bounce')]), headers)
        assert res.status_code == 400
        task.assert_not_called()

    @pytest.mark.usefixtures('configured_key')
    def test_valid_signature_enqueues_only_campaign_events(self, app, private_key, task):
        events = [campaign_event(), {'event': 'delivered'}, 'junk']
        res = self.signed_post(app, events, private_key)
        assert res.status_code == 200
        task.assert_called_once_with([events[0]])

    @pytest.mark.usefixtures('configured_key')
    def test_single_event_object_accepted(self, app, private_key, task):
        res = self.signed_post(app, campaign_event(), private_key)
        assert res.status_code == 200
        task.assert_called_once()

    @pytest.mark.usefixtures('configured_key')
    def test_non_campaign_events_not_enqueued(self, app, private_key, task):
        res = self.signed_post(app, [{'event': 'open'}], private_key)
        assert res.status_code == 200
        task.assert_not_called()

    @pytest.mark.usefixtures('configured_key')
    def test_signed_invalid_json_returns_400(self, app, private_key, task):
        res = self.signed_post(app, '{not json', private_key, raw=True)
        assert res.status_code == 400
        task.assert_not_called()

    @pytest.mark.usefixtures('configured_key')
    def test_signed_non_list_non_object_json_returns_400(self, app, private_key, task):
        res = self.signed_post(app, '"a string"', private_key, raw=True)
        assert res.status_code == 400
        task.assert_not_called()
