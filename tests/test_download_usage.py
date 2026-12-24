import datetime
import logging
from unittest import mock

import jwe
import jwt
import pytest
from django.utils import timezone
from redis.exceptions import ConnectionError as RedisConnectionError
from waffle.testutils import override_flag

from api_tests.utils import create_test_file
from osf import features
from osf.utils.download_usage import bucket_key, record_download_usage, window_start
from osf_tests.factories import AuthUserFactory, ProjectFactory
from tests.base import OsfTestCase
from website import settings
from website.util import api_url_for

WINDOW = 60 * 60
EXPIRY = 60 * 60 * 24
START = 1_800_000_000  # a window start: a multiple of WINDOW
NOW = START + 1234

OMIT = object()  # leaves a field out of the WaterButler payload


@pytest.fixture
def window_settings():
    with mock.patch.object(settings, 'DOWNLOAD_USAGE_WINDOW', WINDOW), \
            mock.patch.object(settings, 'DOWNLOAD_USAGE_EXPIRY', EXPIRY):
        yield


@pytest.fixture
def pipeline(window_settings):
    with mock.patch('osf.utils.download_usage.get_redis_connection') as get_connection, \
            mock.patch('osf.utils.download_usage.time') as fake_time:
        fake_time.time.return_value = NOW
        yield get_connection.return_value.pipeline.return_value


def counted(pipeline):
    """{(bucket, member): amount} for every ZINCRBY sent to the pipeline."""
    return {
        (key.split(':')[1], member): amount
        for key, amount, member in (call.args for call in pipeline.zincrby.call_args_list)
    }


class TestWindowStart:

    @pytest.mark.parametrize('timestamp, start', [
        (START, START),
        (NOW, START),
        (START + WINDOW - 1, START),
        (START - 1, START - WINDOW),
    ])
    def test_window_start(self, window_settings, timestamp, start):
        assert window_start(timestamp) == start


class TestRecordDownloadUsage:

    def test_anonymous_download_is_counted_by_ip_user_agent_resource_and_file(self, pipeline):
        record_download_usage(
            resource_guid='abcde', file_id='f1', size_bytes=2048, ip='1.2.3.4', user_agent='curl/8.5',
        )

        assert counted(pipeline) == {
            ('requests_by_ip', '1.2.3.4'): 1,
            ('bytes_by_ip', '1.2.3.4'): 2048,
            ('requests_by_user_agent', 'curl/8.5'): 1,
            ('requests_by_resource', 'abcde'): 1,
            ('bytes_by_resource', 'abcde'): 2048,
            ('bytes_by_file', 'f1'): 2048,
        }
        pipeline.execute.assert_called_once_with()

    def test_logged_in_download_is_counted_by_user_not_ip_or_user_agent(self, pipeline):
        record_download_usage(
            resource_guid='abcde', file_id='f1', size_bytes=2048, user_guid='u1234',
            ip='1.2.3.4', user_agent='curl/8.5',
        )

        assert counted(pipeline) == {
            ('requests_by_user', 'u1234'): 1,
            ('bytes_by_user', 'u1234'): 2048,
            ('requests_by_resource', 'abcde'): 1,
            ('bytes_by_resource', 'abcde'): 2048,
            ('bytes_by_file', 'f1'): 2048,
        }

    def test_unknown_size_counts_requests_only(self, pipeline):
        record_download_usage(resource_guid='abcde', ip='1.2.3.4')

        assert counted(pipeline) == {
            ('requests_by_ip', '1.2.3.4'): 1,
            ('requests_by_resource', 'abcde'): 1,
        }

    @pytest.mark.parametrize('ip', [None, '', 'unknown', '203.0.113'])
    def test_missing_or_invalid_ip_is_left_out(self, pipeline, ip):
        record_download_usage(resource_guid='abcde', ip=ip)

        assert counted(pipeline) == {('requests_by_resource', 'abcde'): 1}

    @pytest.mark.parametrize('ip', [
        '10.0.0.5', '172.16.0.1', '192.168.1.10', '127.0.0.1', '100.64.0.1', '203.0.113.7', '::1', 'fd00::1',
    ])
    def test_address_that_is_not_public_is_left_out(self, pipeline, ip):
        record_download_usage(resource_guid='abcde', ip=ip)

        assert counted(pipeline) == {('requests_by_resource', 'abcde'): 1}

    def test_ipv6_is_normalized(self, pipeline):
        record_download_usage(resource_guid='abcde', ip='2A00:1450:4001:080B:0000:0000:0000:200E')

        assert ('requests_by_ip', '2a00:1450:4001:80b::200e') in counted(pipeline)

    def test_long_user_agent_is_cut(self, pipeline):
        record_download_usage(resource_guid='abcde', user_agent='x' * 1000)

        assert ('requests_by_user_agent', 'x' * 256) in counted(pipeline)

    def test_keys_belong_to_the_window_and_expire_after_it(self, pipeline):
        record_download_usage(resource_guid='abcde', file_id='f1', size_bytes=10)

        keys = [call.args[0] for call in pipeline.zincrby.call_args_list]
        assert keys == [
            bucket_key('requests_by_resource', START),
            bucket_key('bytes_by_resource', START),
            bucket_key('bytes_by_file', START),
        ]
        assert [call.args for call in pipeline.expireat.call_args_list] == [
            (key, START + WINDOW + EXPIRY) for key in keys
        ]

    def test_one_round_trip_to_the_session_redis(self):
        with mock.patch('osf.utils.download_usage.get_redis_connection') as get_connection:
            record_download_usage(resource_guid='abcde')

        get_connection.assert_called_once_with('redis')
        get_connection.return_value.pipeline.assert_called_once_with(transaction=False)

    def test_redis_failure_is_logged_not_raised(self, pipeline, caplog):
        pipeline.execute.side_effect = RedisConnectionError('down')

        with caplog.at_level(logging.ERROR, logger='osf.utils.download_telemetry'):
            record_download_usage(resource_guid='abcde', user_guid='u1234')

        message = caplog.records[0].getMessage()
        assert 'record_download_usage' in message
        assert "resource_guid='abcde'" in message


class TestFileAuthDownloadUsage(OsfTestCase):
    """What /files/auth/ counts, and when it doesn't count at all."""

    def setUp(self):
        super().setUp()
        self.user = AuthUserFactory()
        self.visitor = AuthUserFactory()
        self.node = ProjectFactory(creator=self.user, is_public=True)
        self.file = create_test_file(self.node, self.user, size=2048)
        self.jwe_key = jwe.kdf(settings.WATERBUTLER_JWE_SECRET.encode('utf-8'), settings.WATERBUTLER_JWE_SALT.encode('utf-8'))
        patcher = mock.patch('addons.base.views.record_download_usage')
        self.record = patcher.start()
        self.addCleanup(patcher.stop)

    def build_url(self, **data):
        data = {
            'action': 'download',
            'intent': 'download',
            'nid': self.node._id,
            'provider': 'osfstorage',
            'path': self.file.path,
            'metrics': {'user_agent': 'PytestClient/1.0'},
            **data,
        }
        payload = jwt.encode(
            payload={
                'data': {key: value for key, value in data.items() if value is not OMIT},
                'exp': timezone.now() + datetime.timedelta(seconds=settings.WATERBUTLER_JWT_EXPIRATION),
            },
            key=settings.WATERBUTLER_JWT_SECRET,
            algorithm=settings.WATERBUTLER_JWT_ALGORITHM,
        )
        return api_url_for('get_auth', payload=jwe.encrypt(data=payload.encode(), key=self.jwe_key))

    def get(self, url, **kwargs):
        with override_flag(features.DOWNLOAD_USAGE, active=True):
            return self.app.get(url, **kwargs)

    def test_download_is_counted(self):
        res = self.get(self.build_url(), auth=self.visitor.auth)

        assert res.status_code == 200
        self.record.assert_called_once_with(
            resource_guid=self.node._id,
            file_id=self.file._id,
            size_bytes=2048,
            user_guid=self.visitor._id,
            ip=None,
            user_agent='PytestClient/1.0',
        )

    def test_anonymous_download_passes_on_the_client_address_from_the_forwarded_chain(self):
        # The left end comes from the client and can say anything, the right end is our own proxy
        url = self.build_url(metrics={'user_agent': 'curl/8.5', 'forwarded_for': '9.9.9.9, 1.2.3.4, 10.0.0.5'})

        res = self.get(url)

        assert res.status_code == 200
        kwargs = self.record.call_args.kwargs
        assert kwargs['user_guid'] is None
        assert kwargs['ip'] == '1.2.3.4'
        assert kwargs['user_agent'] == 'curl/8.5'

    def test_zip_is_counted_without_a_file_or_size(self):
        res = self.get(self.build_url(intent='daz', path='/'), auth=self.visitor.auth)

        assert res.status_code == 200
        kwargs = self.record.call_args.kwargs
        assert kwargs['resource_guid'] == self.node._id
        assert kwargs['file_id'] is None
        assert kwargs['size_bytes'] is None

    def test_payload_without_an_intent_is_counted_by_its_action(self):
        res = self.get(self.build_url(intent=OMIT), auth=self.visitor.auth)

        assert res.status_code == 200
        assert self.record.called

    def test_metadata_is_not_counted(self):
        self.get(self.build_url(action='metadata', intent='metadata'), auth=self.visitor.auth)

        assert not self.record.called

    def test_read_side_of_a_copy_is_not_counted(self):
        self.get(self.build_url(intent='copyfrom'), auth=self.visitor.auth)

        assert not self.record.called

    def test_mfr_render_is_not_counted(self):
        self.get(self.build_url(), auth=self.visitor.auth, headers={'X-Cos-Mfr-Render-Request': 'true'})

        assert not self.record.called

    def test_denied_download_is_not_counted(self):
        private = ProjectFactory(creator=self.user, is_public=False)
        private_file = create_test_file(private, self.user)

        res = self.get(self.build_url(nid=private._id, path=private_file.path), auth=self.visitor.auth)

        assert res.status_code == 403
        assert not self.record.called

    def test_nothing_is_counted_with_the_flag_off(self):
        with override_flag(features.DOWNLOAD_USAGE, active=False):
            res = self.app.get(self.build_url(), auth=self.visitor.auth)

        assert res.status_code == 200
        assert not self.record.called

    def test_download_still_goes_through_when_counting_fails(self):
        self.record.side_effect = RedisConnectionError('down')

        res = self.get(self.build_url(), auth=self.visitor.auth)

        assert res.status_code == 200
