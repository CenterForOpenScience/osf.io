"""
Base settings file, common to all environments.
These settings can be overridden in local.py.
"""

import datetime
import os
import json
import hashlib
import logging
from datetime import timedelta
from collections import OrderedDict
import enum

from celery.schedules import crontab

os_env = os.environ


def parent_dir(path):
    '''Return the parent of a directory.'''
    return os.path.abspath(os.path.join(path, os.pardir))

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_PATH = parent_dir(HERE)  # website/ directory
APP_PATH = parent_dir(BASE_PATH)
ADDON_PATH = os.path.join(APP_PATH, 'addons')
STATIC_FOLDER = os.path.join(BASE_PATH, 'static')
STATIC_URL_PATH = '/static'
ASSET_HASH_PATH = os.path.join(APP_PATH, 'webpack-assets.json')
POLICY_PATH = os.path.join(APP_PATH, 'COS_POLICIES')
PRIVACY_POLICY_PATH = os.path.join(POLICY_PATH, 'PRIVACY_POLICY.md')
TERMS_POLICY_PATH = os.path.join(POLICY_PATH, 'TERMS_OF_USE.md')
ROOT = os.path.join(BASE_PATH, '..')
BCRYPT_LOG_ROUNDS = 12
LOG_LEVEL = logging.INFO
TEST_ENV = False

with open(os.path.join(APP_PATH, 'package.json')) as fobj:
    VERSION = json.load(fobj)['version']

# Expiration time for verification key
EXPIRATION_TIME_DICT = {
    'password': 10,    # 10 minutes for forgot and reset password
    'password_admin': 12* 60, # 12 hours in minutes for reset password sent from admin
    'confirm': 24 * 60,     # 24 hours in minutes for confirm account and email
    'claim': 30 * 24 * 60   # 30 days in minutes for claim contributor-ship
}

CITATION_STYLES_PATH = os.path.join(BASE_PATH, 'static', 'vendor', 'bower_components', 'styles')

# Minimum seconds between forgot password email attempts
SEND_EMAIL_THROTTLE = 30

# Minimum seconds between attempts to change password
CHANGE_PASSWORD_THROTTLE = 30

# Number of incorrect password attempts allowed before throttling.
INCORRECT_PASSWORD_ATTEMPTS_ALLOWED = 3

# Seconds that must elapse before updating a user's date_last_login field
DATE_LAST_LOGIN_THROTTLE = 60
DATE_LAST_LOGIN_THROTTLE_DELTA = datetime.timedelta(seconds=DATE_LAST_LOGIN_THROTTLE)

# Seconds that must elapse before change password attempts are reset(currently 1 hour)
TIME_RESET_CHANGE_PASSWORD_ATTEMPTS = 3600

# Hours before pending embargo/retraction/registration automatically becomes active
RETRACTION_PENDING_TIME = datetime.timedelta(days=2)
EMBARGO_PENDING_TIME = datetime.timedelta(days=2)
EMBARGO_TERMINATION_PENDING_TIME = datetime.timedelta(days=2)
REGISTRATION_APPROVAL_TIME = datetime.timedelta(days=2)
REGISTRATION_UPDATE_APPROVAL_TIME = datetime.timedelta(days=2)
# Date range for embargo periods
EMBARGO_END_DATE_MIN = datetime.timedelta(days=2)
EMBARGO_END_DATE_MAX = datetime.timedelta(days=1460)  # Four years
EMBARGO_REPORT_PAGE_SIZE = 10

# Question titles to be reomved for anonymized VOL
ANONYMIZED_TITLES = ['Authors']

LOAD_BALANCER = False

# Extra proxy hops to skip when resolving the real client address out of
# X-Forwarded-For (download telemetry). Comma-separated CIDRs; add the load
# balancer's own public address(es) here, e.g. '35.190.55.96/32'. Private,
# loopback and link-local ranges and the documented GCP load-balancer source
# ranges are always skipped and don't need listing.
TRUSTED_PROXY_CIDRS = [
    cidr.strip()
    for cidr in os.environ.get('OSF_TRUSTED_PROXY_CIDRS', '').split(',')
    if cidr.strip()
]

# May set these to True in local.py for development
DEV_MODE = False
DEBUG_MODE = False
SECURE_MODE = not DEBUG_MODE  # Set secure cookie
LOCAL_MODE = False  # handles angular and web with different domains in local env

PROTOCOL = 'https://' if SECURE_MODE else 'http://'
DOMAIN = PROTOCOL + 'localhost:5000/'
INTERNAL_DOMAIN = DOMAIN
API_DOMAIN = PROTOCOL + 'localhost:8000/'
RESET_PASSWORD_URL = PROTOCOL + 'localhost:5000/resetpassword/' # TODO set angular reset password url
LOCAL_ANGULAR_DOMAIN = PROTOCOL + 'localhost:4200/'  # Only used when LOCAL_MODE is True

PREPRINT_PROVIDER_DOMAINS = {
    'enabled': False,
    'prefix': PROTOCOL,
    'suffix': '/'
}

LOG_PATH = os.path.join(APP_PATH, 'logs')
TEMPLATES_PATH = os.path.join(BASE_PATH, 'templates')

# User management & registration
CONFIRM_REGISTRATIONS_BY_EMAIL = True
ALLOW_LOGIN = True

# Date the Terms of Use and Privacy Policy last changed. An acceptance older than this no longer counts and the
# user is asked to accept again; their stored timestamp is kept, and will be updated on new approval.
# Set it as a datetime in the private config as an ISO date in an environment variable,
# e.g. LATEST_TERMS_OF_SERVICE_UPDATE=2026-10-01 (no timezone means UTC)
LATEST_TERMS_OF_SERVICE_UPDATE = datetime.datetime(2018, 5, 25, tzinfo=datetime.timezone.utc)  # GDPR terms update

SEARCH_ENGINE = None  # legacy Elasticsearch 2 search was removed; search indexing goes through SHARE
ELASTIC_URI = '127.0.0.1:9200'
ELASTIC8_URI = os.environ.get('ELASTIC8_URI')
ELASTIC8_CERT_PATH = os.environ.get('ELASTIC8_CERT_PATH')
ELASTIC8_ASSERT_HOSTNAME = os.environ.get('ELASTIC8_ASSERT_HOSTNAME')
ELASTIC8_USERNAME = os.environ.get('ELASTIC8_USERNAME', 'elastic')
ELASTIC8_SECRET = os.environ.get('ELASTIC8_SECRET')
ELASTIC_TIMEOUT = 10
ELASTIC_INDEX = 'website'
ELASTIC_KWARGS = {
    # 'use_ssl': False,
    # 'verify_certs': True,
    # 'ca_certs': None,
    # 'client_cert': None,
    # 'client_key': None
}

# Sessions
COOKIE_NAME = 'osf'
# TODO: Override OSF_COOKIE_DOMAIN in local.py in production
OSF_COOKIE_DOMAIN = None
# server-side verification timeout
OSF_SESSION_TIMEOUT = 30 * 24 * 60 * 60  # 30 days in seconds
# TODO: Override SECRET_KEY in local.py in production
SECRET_KEY = 'CHANGEME'
SESSION_COOKIE_SECURE = SECURE_MODE
SESSION_COOKIE_SAMESITE = 'None'
SESSION_COOKIE_HTTPONLY = True

# local path to private key and cert for local development using https, overwrite in local.py
OSF_SERVER_KEY = None
OSF_SERVER_CERT = None

# External services
USE_CDN_FOR_CLIENT_LIBS = True

FROM_EMAIL = 'openscienceframework-noreply@osf.io'
# support email
OSF_SUPPORT_EMAIL = 'support@osf.io'
# admin app base url
OSF_ADMIN_URL = os.environ.get('OSF_ADMIN_URL', 'https://admin.osf.io')
# contact email
OSF_CONTACT_EMAIL = 'contact@osf.io'

# prereg email
PREREG_EMAIL = 'prereg@cos.io'

# Default settings for fake email address generation
FAKE_EMAIL_NAME = 'freddiemercury'
FAKE_EMAIL_DOMAIN = 'cos.io'

# SMTP Settings
MAIL_SERVER = 'smtp.sendgrid.net'
MAIL_PORT = 1025

MAIL_USERNAME = 'osf-smtp'
MAIL_PASSWORD = ''  # Set this in local.py

MAILHOG_HOST = 'mailhog'
MAILHOG_PORT = 1025
MAILHOG_API_HOST = 'http://mailhog:8025'

# OR, if using Sendgrid's API
# WARNING: If `SENDGRID_WHITELIST_MODE` is True,
# API key of either the primary/default SendGrid user or a different sub-suer, both without Event Webhook enabled
SENDGRID_API_KEY = None
# API key of the SendGrid sub-user with Event Webhook enabled
SENDGRID_API_KEY_WITH_WEBHOOK = None
# Public verification key from SendGrid Event Webhook (Mail Settings -> Event Webhook -> Signed Event Webhook)
SENDGRID_EVENT_WEBHOOK_PUBLIC_KEY = None

# Mailchimp
MAILCHIMP_API_KEY = None
MAILCHIMP_WEBHOOK_SECRET_KEY = 'CHANGEME'  # OSF secret key to ensure webhook is secure
ENABLE_EMAIL_SUBSCRIPTIONS = True
MAILCHIMP_GENERAL_LIST = 'Open Science Framework General'
MAILCHIMP_LIST_MAP = {
    MAILCHIMP_GENERAL_LIST: '123',
}
NOTIFICATION_TYPES_YAML = 'notifications.yaml'

# Triggered emails - updated by Notification Refactor release
OSF_HELP_LIST = 'Open Science Framework Help'
WAIT_BETWEEN_MAILS = timedelta(days=7)  # Deprecated setting, used by deprecated `scripts.send_queued_mails`
NO_ADDON_WAIT_TIME = timedelta(weeks=8)  # 2 months for "Link an add-on to your OSF project" email
NO_LOGIN_WAIT_TIME = timedelta(weeks=52)   # 1 year for "We miss you at OSF" email
NO_LOGIN_OSF4M_WAIT_TIME = timedelta(weeks=52)  # 1 year for "We miss you at OSF" email to users created from OSF4M
NOTIFICATIONS_CLEANUP_AGE = timedelta(weeks=12)  # 3 months to clean up old notifications and email tasks
NOTIFICATIONS_CLEANUP_BATCH_SIZE = 10000  # Batch size for notifications and email tasks cleanup
NOTIFICATION_CAMPAIGN_RECIPIENTS_CLEANUP_AGE = timedelta(weeks=12)  # 3 months to clean up old notification campaign recipients
NOTIFICATION_CAMPAIGN_RECIPIENTS_CLEANUP_BATCH_SIZE = 5000  # Batch size for notification campaign recipients cleanup

# Notification campaign execution defaults (overridable per campaign in admin metadata)
DEFAULT_CAMPAIGN_ACTIVITY_THRESHOLD = 3  # Users at/above this activity total are scheduled in the high-activity phase
DEFAULT_CAMPAIGN_BATCH_SIZE = 1000
DEFAULT_CAMPAIGN_MAX_RETRIES = 3
DEFAULT_CAMPAIGN_WINDOW_TIME = 28800  # 8 hours
# Execution defaults applied in admin when "SendGrid Bulk" is selected. A bulk batch is a single SendGrid Mail Send
# request (max 1000 personalizations), and batches finish within seconds, so each dispatch sends up to
# `max_queued_batches` requests at once: 10 requests x 1000 recipients every 60s = ~10k emails/minute. Bursts are
# kept small to avoid SendGrid 429 rate limiting; tune per SendGrid plan.
DEFAULT_CAMPAIGN_BULK_BATCH_SIZE = 1000
DEFAULT_CAMPAIGN_BULK_MAX_QUEUED_BATCHES = 10
DEFAULT_CAMPAIGN_BULK_DISPATCH_INTERVAL = 60  # 1 minute
# Mark remaining QUEUED and AWAITING_DELIVERY as FAILED after DEFAULT_CAMPAIGN_DELIVERY_TIMEOUT from started_at
DEFAULT_CAMPAIGN_DELIVERY_TIMEOUT = 86400  # 24 hours
# Max QUEUED (Celery send in flight) batches before new batches are dispatched.
# Note: AWAITING_DELIVERY (i.e. webhook result pending) does not count.
MAX_QUEUED_CAMPAIGN_BATCHES = 100
# This is the minimum time before checking and dispatching new campaign batches.
CAMPAIGN_DISPATCH_INTERVAL = 300  # 5 minutes
# The following are rough estimates so that we can log batches and sendgrid quests that run longer than normal.
# On production, sending one email via SendGrid takes 0.20~0.50s, and we also see ones taking more than 1s up to 5s.
# set default alert threshold at 5s, this way we don't flood the sentry logs
ESTIMATED_PER_REQUEST_THRESHOLD = 5  #  5 seconds
# On production, with default batch size 1000, we rarely encounter slow batch warning, even though we have many super
# slow single requests, thus we expect each batch to finish within 600s, i.e. average 0.6s per single item
ESTIMATED_BATCH_RUN_TIME_THRESHOLD = 600  # 10 minutes

# Configuration for "We miss you at OSF" email (`NotificationTypeEnum.USER_NO_LOGIN`)
# Note: 1) we can gradually increase `MAX_DAILY_NO_LOGIN_EMAILS` to 10000, 100000, etc. or set it to `None` after we
# have verified that users are not spammed by this email after NR release. 2) If we want to clean up database for those
# already sent `USER_NO_LOGIN` emails, we need to adjust the cut-off time to the day we clean the DB.
MAX_DAILY_NO_LOGIN_EMAILS = 1000
# Note: set to 26/3/13 which is the date we release to `master` and deploy to test server; prod server has a different
# date, which is configured in the private config, using the date when it is deployed to prod.
NO_LOGIN_EMAIL_CUTOFF = datetime.datetime(2026, 3, 13)

# TODO: Override in local.py
MAILGUN_API_KEY = None

# Use Celery for file rendering
USE_CELERY = True

# Trashed File Retention
PURGE_DELTA = timedelta(days=30)

# TODO: Override in local.py in production
DB_HOST = 'localhost'
DB_PORT = os_env.get('OSF_DB_PORT', 27017)

# TODO: Configuration should not change between deploys - this should be dynamic.
COOKIE_DOMAIN = '.openscienceframework.org'  # Beaker

# TODO: Combine Python and JavaScript config
# If you change COMMENT_MAXLENGTH, make sure you create a corresponding migration.
COMMENT_MAXLENGTH = 1000

# Profile image options
PROFILE_IMAGE_LARGE = 70
PROFILE_IMAGE_MEDIUM = 40
# Currently (8/21/2017) only gravatar supported.
PROFILE_IMAGE_PROVIDER = 'gravatar'

# Conference options
CONFERENCE_MIN_COUNT = 5

WIKI_WHITELIST = {
    'tags': {
        'a', 'abbr', 'acronym', 'b', 'bdo', 'big', 'blockquote', 'br',
        'center', 'cite', 'code',
        'dd', 'del', 'dfn', 'div', 'dl', 'dt', 'em', 'embed', 'font',
        'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'i', 'img', 'ins',
        'kbd', 'li', 'object', 'ol', 'param', 'pre', 'p', 'q',
        's', 'samp', 'small', 'span', 'strike', 'strong', 'sub', 'sup',
        'table', 'tbody', 'td', 'th', 'thead', 'tr', 'tt', 'ul', 'u',
        'var', 'wbr',
    },
    'attributes': [
        'align', 'alt', 'border', 'cite', 'class', 'dir',
        'height', 'href', 'id', 'src', 'style', 'title', 'type', 'width',
        'face', 'size',  # font tags
        'salign', 'align', 'wmode', 'target',
    ],
    # Styles currently used in Reproducibility Project wiki pages
    'styles': {
        'top', 'left', 'width', 'height', 'position',
        'background', 'font-size', 'text-align', 'z-index',
        'list-style',
    },
}

# Maps category identifier => Human-readable representation for use in
# titles, menus, etc.
# Use an OrderedDict so that menu items show in the correct order
NODE_CATEGORY_MAP = OrderedDict([
    ('analysis', 'Analysis'),
    ('communication', 'Communication'),
    ('data', 'Data'),
    ('hypothesis', 'Hypothesis'),
    ('instrumentation', 'Instrumentation'),
    ('methods and measures', 'Methods and Measures'),
    ('procedure', 'Procedure'),
    ('project', 'Project'),
    ('software', 'Software'),
    ('other', 'Other'),
    ('', 'Uncategorized')
])

# Add-ons
# Load addons from addons.json
with open(os.path.join(ROOT, 'addons.json')) as fp:
    addon_settings = json.load(fp)
    ADDONS_REQUESTED = addon_settings['addons']
    ADDONS_ARCHIVABLE = addon_settings['addons_archivable']
    ADDONS_COMMENTABLE = addon_settings['addons_commentable']
    ADDONS_BASED_ON_IDS = addon_settings['addons_based_on_ids']
    ADDONS_DEFAULT = addon_settings['addons_default']
    ADDONS_OAUTH_NO_REDIRECT = addon_settings['addons_oauth_no_redirect']

SYSTEM_ADDED_ADDONS = {
    'user': [],
    'node': [],
}

SENTRY_DSN = None
SENTRY_DSN_JS = None

MISSING_FILE_NAME = 'untitled'

# Most Popular and New and Noteworthy Nodes
POPULAR_LINKS_NODE = None  # TODO Override in local.py in production.
NEW_AND_NOTEWORTHY_LINKS_NODE = None  # TODO Override in local.py in production.

MAX_POPULAR_PROJECTS = 10

NEW_AND_NOTEWORTHY_CONTRIBUTOR_BLACKLIST = []  # TODO Override in local.py in production.

# FOR EMERGENCIES ONLY: Setting this to True will disable forks, registrations,
# and uploads in order to save disk space.
DISK_SAVING_MODE = False

# Seconds before another notification email can be sent to a contributor when added to a project
CONTRIBUTOR_ADDED_EMAIL_THROTTLE = 24 * 3600

# Seconds before another notification email can be sent to group members when added to a project
GROUP_CONNECTED_EMAIL_THROTTLE = 24 * 3600

# Google Analytics
GOOGLE_ANALYTICS_ID = None
GOOGLE_TAG_MANAGER_ID = None
GOOGLE_SITE_VERIFICATION = None

DEFAULT_HMAC_SECRET = 'changeme'
DEFAULT_HMAC_ALGORITHM = hashlib.sha256
WATERBUTLER_URL = 'http://localhost:7777'
WATERBUTLER_INTERNAL_URL = WATERBUTLER_URL
GRAVYVALET_URL = 'http://192.168.168.167:8004'

####################
#   Identifiers   #
###################
PID_VALIDATION_ENABLED = False
PID_VALIDATION_ENDPOINTS = {
    'doi': 'https://doi.org/ra/'
}

DOI_URL_PREFIX = 'https://doi.org/'

# General Format for DOIs
DOI_FORMAT = '{prefix}/osf.io/{guid}'

# datacite
DATACITE_ENABLED = True
DATACITE_USERNAME = None
DATACITE_PASSWORD = None
DATACITE_URL = 'https://mds.datacite.org'
DATACITE_PREFIX = '10.70102'  # Datacite's test DOI prefix -- update in production


# OSF's RepoId on Datacite to track stats for DOIs. See https://support.datacite.org/docs/datacite-usage-tracker.
DATACITE_TRACKER_REPO_ID = None

# crossref
CROSSREF_USERNAME = None
CROSSREF_PASSWORD = None
CROSSREF_URL = None  # Location to POST crossref data. In production, change this to the production CrossRef API endpoint
CROSSREF_DEPOSITOR_EMAIL = 'None'  # This email will receive confirmation/error messages from CrossRef on submission
CROSSREF_UNAVAILABLE_DELAY = 24 * 60 * 60

ECSARXIV_CROSSREF_USERNAME = None
ECSARXIV_CROSSREF_PASSWORD = None

# for metadata records maintained by this instance of osf
# TODO: remove defaults
HOSTING_INSTITUTION_NAME = os.environ.get('HOSTING_INSTITUTION_NAME', 'Center for Open Science')
HOSTING_INSTITUTION_IRL = os.environ.get('HOSTING_INSTITUTION_IRL', 'https://cos.io/')
HOSTING_INSTITUTION_ROR_ID = os.environ.get('HOSTING_INSTITUTION_ROR_ID', '05d5mza29')

# if our DOIs cannot be confirmed after X amount of days email the admin
DAYS_CROSSREF_DOIS_MUST_BE_STUCK_BEFORE_EMAIL = 2

# Crossref has a second metadata api that uses JSON with different features
CROSSREF_JSON_API_URL = 'https://api.crossref.org/'

# Max preprints to work on same time and wait for the confirmation
PREPRINT_DOI_RESYNC_MAX_IN_FLIGHT = 1000
# Reschedule interval while there's still eligible work and free capacity.
PREPRINT_DOI_RESYNC_DISPATCH_INTERVAL = timedelta(minutes=5)
# Upper bound for the exponential backoff applied while the dispatcher cannot queue anything (waiting on Crossref).
PREPRINT_DOI_RESYNC_MAX_BACKOFF = timedelta(hours=1)
# Preprint that hasn't received a Crossref confirmation within this window is treated as `stale` and it becomes eligible to be resync again.
# Crossref can take days to process a large backlog, so this must be longer than that to avoid duplicate submissions.
PREPRINT_DOI_RESYNC_INFLIGHT_TIMEOUT = timedelta(days=4)


# Leave as `None` for production, test/staging/local envs must set
SHARE_PROVIDER_PREPEND = None

SHARE_ENABLED = True  # This should be False for most local development
SHARE_REGISTRATION_URL = ''
SHARE_URL = 'https://share.osf.io/'
SHARE_API_TOKEN = None  # Required to send project updates to SHARE

EXTERNAL_REQUEST_TIMEOUT = (10, 30)  # (connect, read) timeout for outbound requests to external services
SPAM_SERVICE_REQUEST_TIMEOUT = (5, 10)
# The archive copy request is synchronous on WaterButler's side: it holds the connection open until
# the whole osfstorage tree has been copied. Large registrations exceed the 30s general read timeout,
# so give this specific request a longer read timeout while keeping the connect timeout short.
ARCHIVE_COPY_REQUEST_TIMEOUT = (10, 600)

SHARE_UPDATE_TASK_SOFT_TIME_LIMIT = 90
SHARE_UPDATE_TASK_HARD_TIME_LIMIT = 120
SPAM_SUBMIT_TASK_SOFT_TIME_LIMIT = 60
SPAM_SUBMIT_TASK_HARD_TIME_LIMIT = 90

CAS_SERVER_URL = 'http://localhost:8080'
ORCID_OAUTH_CLIENT_ID = os.environ.get('ORCID_OAUTH_CLIENT_ID', 'changeme')
ORCID_OAUTH_CLIENT_SECRET = os.environ.get('ORCID_OAUTH_CLIENT_SECRET', 'changeme')
ORCID_OAUTH_REVOKE_URL = os.environ.get('ORCID_OAUTH_REVOKE_URL', 'https://orcid.org/oauth/revoke')
ORCID_OAUTH_REVOKE_REQUEST_TIMEOUT = os.environ.get('ORCID_OAUTH_REVOKE_REQUEST_TIMEOUT', 15)
# Retries apply to user-initiated ORCiD disconnects only; GDPR delete's revoke call is admin-triggered and unretried.
ORCID_OAUTH_REVOKE_MAX_RETRIES = int(os.environ.get('ORCID_OAUTH_REVOKE_MAX_RETRIES', 3))

MFR_SERVER_URL = 'http://localhost:7778'

###### ARCHIVER ###########
ARCHIVE_PROVIDER = 'osfstorage'

MAX_ARCHIVE_SIZE = 5 * 1024 ** 3  # == math.pow(1024, 3) == 1 GB

ARCHIVE_TIMEOUT_TIMEDELTA = timedelta(1)  # 24 hours
STUCK_FILES_DELETE_TIMEOUT = timedelta(days=45) # Registration files stuck for x days are marked as deleted.

ENABLE_ARCHIVER = True

JWT_SECRET = 'changeme'
JWT_ALGORITHM = 'HS256'

##### CELERY #####

# Default RabbitMQ broker
RABBITMQ_USERNAME = os.environ.get('RABBITMQ_USERNAME', 'guest')
RABBITMQ_PASSWORD = os.environ.get('RABBITMQ_PASSWORD', 'guest')
RABBITMQ_HOST = os.environ.get('RABBITMQ_HOST', 'localhost')
RABBITMQ_PORT = os.environ.get('RABBITMQ_PORT', '5672')
RABBITMQ_VHOST = os.environ.get('RABBITMQ_VHOST', '/')

# Seconds, not an actual celery setting
CELERY_RETRY_BACKOFF_BASE = 5

# Only these configured queues may receive synthetic stress-test work.
CELERY_STRESS_TEST_QUEUES = ('OSF_HIGH', 'OSF_SHORT', 'OSF_LONG', 'OSF_NOTIFICATIONS', 'OSF_EXTERNAL', 'OSF_DEFAULT')
CELERY_STRESS_TEST_MAX_TASKS = 20000
CELERY_STRESS_TEST_RETENTION_DAYS = 30


class TaskPriority(enum.IntEnum):
    """Message priority presets for ordering short and medium tasks within a queue.

    The enum omits LONG_IMPORTANT and LONG_UNIMPORTANT because long-running
    tasks belong on OSF_LONG. Prefer a preset and adjust it by +1 or -1 only
    to move a task ahead of or behind other waiting tasks at that preset in
    the same queue.
    Keep adjustments within the range from 0 to CeleryConfig.max_task_priority.
    """

    SHORT_IMPORTANT = 9
    SHORT_UNIMPORTANT = 3
    MEDIUM_IMPORTANT = 6
    MEDIUM_UNIMPORTANT = 0


class CeleryConfig:
    """
    Celery Configuration
    http://docs.celeryproject.org/en/latest/userguide/configuration.html
    """
    timezone = 'UTC'
    max_task_priority = 10

    task_legacy_default_queue = 'celery'
    task_low_queue = 'low'
    task_med_queue = 'med'
    task_high_queue = 'high'
    task_project_enter_queue = 'project_enter'
    task_remote_computing_queue = 'remote'
    task_account_status_changes_queue = 'account_status_changes'
    task_external_high_queue = 'external_high'
    task_external_low_queue = 'external_low'
    task_background_migration_queue = 'background_migration'

    task_osf_high_queue = 'OSF_HIGH'  # Time-sensitive OSF workflows.
    task_osf_external_queue = 'OSF_EXTERNAL'  # Tasks published by external services such as GravyValet.
    task_osf_short_queue = 'OSF_SHORT'  # Routine short and medium tasks.
    task_osf_long_queue = 'OSF_LONG'  # Long-running jobs and bulk background work.
    task_default_queue = 'OSF_DEFAULT'  # Unrouted tasks and operator-triggered maintenance.
    task_osf_notifications_queue = 'OSF_NOTIFICATIONS'  # Notification emails, digests, and campaigns.

    try:
        from kombu import Queue, Exchange
    except ImportError:
        pass
    else:
        task_queues = (
            Queue(
                task_remote_computing_queue,
                Exchange(task_remote_computing_queue),
                routing_key=task_remote_computing_queue,
                consumer_arguments={'x-priority': -10},
            ),
            Queue(
                task_low_queue,
                Exchange(task_low_queue),
                routing_key=task_low_queue,
                consumer_arguments={'x-priority': -1},
            ),
            Queue(
                task_legacy_default_queue,
                Exchange(task_legacy_default_queue),
                routing_key=task_legacy_default_queue,
                consumer_arguments={'x-priority': 0},
            ),
            Queue(
                task_med_queue,
                Exchange(task_med_queue),
                routing_key=task_med_queue,
                consumer_arguments={'x-priority': 1},
            ),
            Queue(
                task_high_queue,
                Exchange(task_high_queue),
                routing_key=task_high_queue,
                consumer_arguments={'x-priority': 10},
            ),
            Queue(
                task_project_enter_queue,
                Exchange(task_project_enter_queue),
                routing_key=task_project_enter_queue,
                consumer_arguments={'x-priority': 8},
            ),
            Queue(
                task_account_status_changes_queue,
                Exchange(task_account_status_changes_queue),
                routing_key=task_account_status_changes_queue,
            ),
            Queue(
                task_external_high_queue,
                Exchange(task_external_high_queue),
                routing_key=task_external_high_queue,
                consumer_arguments={'x-priority': 9},
            ),
            Queue(
                task_external_low_queue,
                Exchange(task_external_low_queue),
                routing_key=task_external_low_queue,
                consumer_arguments={'x-priority': -2},
            ),
            Queue(
                task_background_migration_queue,
                Exchange(task_background_migration_queue),
                routing_key=task_background_migration_queue,
                consumer_arguments={'x-priority': -1},
            ),
            Queue(
                task_osf_high_queue,
                Exchange(task_osf_high_queue),
                routing_key=task_osf_high_queue,
                consumer_arguments={'x-priority': int(os.environ.get('OSF_HIGH_CONSUMER_PRIORITY', 0))},
                max_priority=max_task_priority,
            ),
            Queue(
                task_osf_external_queue,
                Exchange(task_osf_external_queue),
                routing_key=task_osf_external_queue,
                consumer_arguments={'x-priority': int(os.environ.get('OSF_EXTERNAL_CONSUMER_PRIORITY', 0))},
                max_priority=max_task_priority,
            ),
            Queue(
                task_osf_short_queue,
                Exchange(task_osf_short_queue),
                routing_key=task_osf_short_queue,
                consumer_arguments={'x-priority': int(os.environ.get('OSF_SHORT_CONSUMER_PRIORITY', 0))},
                max_priority=max_task_priority,
            ),
            Queue(
                task_osf_long_queue,
                Exchange(task_osf_long_queue),
                routing_key=task_osf_long_queue,
                consumer_arguments={'x-priority': int(os.environ.get('OSF_LONG_CONSUMER_PRIORITY', 0))},
                max_priority=max_task_priority,
            ),
            Queue(
                task_default_queue,
                Exchange(task_default_queue),
                routing_key=task_default_queue,
                consumer_arguments={'x-priority': int(os.environ.get('OSF_DEFAULT_CONSUMER_PRIORITY', 0))},
                max_priority=max_task_priority,
            ),
            Queue(
                task_osf_notifications_queue,
                Exchange(task_osf_notifications_queue),
                routing_key=task_osf_notifications_queue,
                consumer_arguments={'x-priority': int(os.environ.get('OSF_NOTIFICATIONS_CONSUMER_PRIORITY', 0))},
                max_priority=max_task_priority,
            ),
        )

        task_default_exchange_type = 'direct'

        # The following tasks store successful results through ignore_result=False on the decorator.
        # - Registration archiver tasks, including the chord and the force-archive action.
        # - OSF beat_schedule tasks, except the five-minute jobs.
        # - Tasks explicitly routed to OSF_DEFAULT, except stress_testing.simulated_workload.
        # - Selected admin and operator actions whose outcomes need to be visible, such as
        #   account merges, campaign recipient creation and launch, and Internet Archive requests.
        # All other tasks skip successful result writes by default, including per-request,
        # per-save, and high-volume fan-out tasks. Failures and retries are still stored unless
        # a task opts out with store_errors_even_if_ignored=False, as the synthetic workload does.
        # Keep the "Stores results" route comments in sync with the task decorators.
        task_routes = {
            # OSF_HIGH
            'api.users.tasks.merge_users': {'queue': task_osf_high_queue},  # Support needs account merges applied promptly. Stores results.
            'osf.external.spam.tasks.check_resource_for_domains_async': {'queue': task_osf_high_queue},  # Checks a resource for spam domains promptly.
            'osf.external.spam.tasks.check_resource_for_spam_postcommit': {'queue': task_osf_high_queue},  # Runs the resource spam check after commit.
            'osf.management.commands.approve_pending_schema_responses': {'queue': task_osf_high_queue},  # Applies overdue schema approvals. Stores results.
            'osf.management.commands.reject_pending_node_requests': {'queue': task_osf_high_queue},  # Resolves pending access requests promptly. Stores results.
            'scripts.approve_embargo_terminations': {'queue': task_osf_high_queue},  # Applies pending embargo terminations promptly. Stores results.
            'scripts.approve_registrations': {'queue': task_osf_high_queue},  # Publishes eligible registrations promptly. Stores results.
            'scripts.check_manual_restart_approval': {'queue': task_osf_high_queue},  # Unblocks an individual registration restart.
            'scripts.check_manual_restart_approvals_batch': {'queue': task_osf_high_queue},  # Checks restart eligibility across a bounded batch.
            'scripts.delayed_manual_restart_approval': {'queue': task_osf_high_queue},  # Runs the restart check when its countdown expires.
            'scripts.embargo_registrations': {'queue': task_osf_high_queue},  # Applies time-sensitive embargo transitions. Stores results.
            'scripts.manual_restart_approval_batch': {'queue': task_osf_high_queue},  # Processes approved manual registration restarts.
            'scripts.retract_registrations': {'queue': task_osf_high_queue},  # Applies scheduled registration retractions. Stores results.
            'website.archiver.tasks.archive_addon': {'queue': task_osf_high_queue},  # Prepares a copy payload for registration archiving. Stores results.
            'website.archiver.tasks.archive_callback': {'queue': task_osf_high_queue},  # Advances registration archiving after a copy callback. Stores results.
            'website.archiver.tasks.archive_node': {'queue': task_osf_high_queue},  # Checks archive size and starts copy chains. Stores results.
            'website.archiver.tasks.archive_success': {'queue': task_osf_high_queue},  # Finalizes a completed registration archive. Stores results.
            'website.archiver.tasks.stat_addon': {'queue': task_osf_high_queue},  # Pre-copy file counts gate registration archiving. Stores results.

            # OSF_EXTERNAL
            'osf.tasks.log_gv_addon': {'queue': task_osf_external_queue},  # GravyValet publishes add-on activity events.
            'website.identifiers.tasks.task__update_verified_links': {'queue': task_osf_external_queue},  # GravyValet publishes verified-link metadata changes.

            # OSF_SHORT
            'addons.osfstorage.listeners.checkin_files_task': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Releases file checkouts after access is lost.
            'addons.osfstorage.utils.update_analytics_async': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # File analytics can be updated later.
            'admin.files.tasks.purge_file_version_task': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Purges a single file version. Stores results.
            'api.caching.tasks.ban_url': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Invalidates a single cached URL.
            'api.caching.tasks.update_storage_usage_cache': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Storage-usage cache refresh can wait.
            'api.providers.tasks.monitor_registration_bulk_upload_jobs': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Picks up bulk jobs and delegates creation. Ignores results.
            'api.providers.tasks.prepare_for_registration_bulk_creation': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Validates and stages bulk registration input.
            'api.share.utils.share_delete_cedar_metadata_record': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # One CEDAR metadata deletion.
            'api.share.utils.share_update_cedar_metadata_record': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # One CEDAR metadata publish.
            'api.share.utils.task__delete_share_records_for_old_guid': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Removes stale records after GUID reassignment.
            'api.share.utils.task__update_share_for_related_after_guid_reassign': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_UNIMPORTANT.value},  # Dispatches related SHARE updates in chunks.
            'api.users.tasks.confirm_user_ham': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Applies a Support-initiated ham classification. Stores results.
            'framework.analytics.increment_user_activity_counters': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Deferrable user activity metrics.
            'framework.auth.tasks.update_affiliation_for_orcid_sso_users': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Refreshes a user's affiliation after ORCID sign-in.
            'framework.auth.tasks.update_user_from_activity': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Updates one user's login-related data.
            'framework.celery_tasks.error_handler': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Records a single task failure.
            'management.commands.daily_reporter_go': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_UNIMPORTANT.value},  # Runs a deferrable daily report.
            'management.commands.daily_reporters_go': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Dispatches scheduled daily reporting. Stores results.
            'management.commands.deactivate_requested_accounts': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Processes requested account deactivations. Stores results.
            'management.commands.registration_schema_metrics': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_UNIMPORTANT.value},  # Scheduled registration metrics can wait. Stores results.
            'notifications.tasks.delete_batch': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_UNIMPORTANT.value},  # Deletes expired records in maintenance batches.
            'notifications.tasks.notifications_cleanup_task': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Schedules deferred notification retention cleanup. Stores results.
            'notifications.tasks.remove_subscription_task': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Removes a single node subscription.
            'notifications.tasks.remove_supplemental_node_from_preprints': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Removes the supplemental-node association.
            'osf.external.askismet.tasks.submit_ham': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends one ham classification to Akismet.
            'osf.external.askismet.tasks.submit_spam': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends one spam classification to Akismet.
            'osf.external.chronos.tasks.update_submissions_status_async': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Syncs one submission with Chronos.
            'osf.external.internet_archive.tasks._archive_to_ia': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Deferrable Internet Archive submission. Stores results.
            'osf.external.internet_archive.tasks._create_ia_provider_subcollection': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Creates one Internet Archive provider subcollection.
            'osf.external.internet_archive.tasks._update_ia_metadata': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Deferrable Internet Archive metadata refresh. Stores results.
            'osf.management.commands.async_request_identifier_update': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Requests a DOI update for one preprint.
            'osf.management.commands.monthly_reporters_go.monthly_reporter_do': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_UNIMPORTANT.value},  # Generates a deferrable monthly report.
            'osf.management.commands.monthly_reporters_go.monthly_reporters_go': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Dispatches scheduled monthly reporting. Stores results.
            'osf.management.commands.monthly_reporters_go.schedule_monthly_reporter': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_UNIMPORTANT.value},  # Schedules a deferrable monthly report.
            'osf.management.commands.reject_pending_collection_submissions': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Applies a collection moderation decision. Stores results.
            'osf.management.commands.resync_preprint_dois_v1': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Deferrable DOI resync dispatches work in batches.
            'osf.management.commands.sync_doi_metadata': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Refreshes metadata for one DOI.
            'osf.metrics.events.delete_expired_djelme_indexes': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Removes expired analytics indices. Stores results.
            'osf.utils.download_telemetry.write_download_event': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Download telemetry can be recorded later.
            'scripts.disable_removed_beat_tasks': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Housekeeping for obsolete beat schedules. Stores results.
            'scripts.stuck_registration_audit': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Diagnostic audit can wait.
            'website.collections.tasks.on_collection_updated': {'queue': task_osf_short_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # Deferrable collection visibility reindex.
            'website.identifiers.tasks.task__update_doi_metadata_on_change': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Updates DOI metadata for one target.
            'website.identifiers.tasks.update_doi_metadata_on_change': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Dispatches a DOI refresh for one target.
            'website.identifiers.tasks.update_verified_links': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Dispatches the verified-link metadata refresh.
            'website.mailchimp_utils.subscribe_mailchimp_async': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends one Mailchimp list subscription.
            'website.mailchimp_utils.unsubscribe_mailchimp_async': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends one Mailchimp list unsubscription.
            'website.preprints.tasks.mint_doi_on_crossref_fail': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Recovers preprint DOI minting after a Crossref failure.
            'website.preprints.tasks.on_preprint_updated': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Applies a single preprint's update side effects.
            'website.project.tasks.on_node_updated': {'queue': task_osf_short_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Refreshes metadata after a project change.

            # OSF_LONG
            'addons.boa.tasks.submit_to_boa': {'queue': task_osf_long_queue},  # Runs a remote query and uploads its results.
            'addons.osfstorage.listeners.delete_files_task': {'queue': task_osf_long_queue},  # Storage deletion can span a large project.
            'api.providers.tasks.bulk_create_registrations': {'queue': task_osf_long_queue},  # Creates registrations for an entire upload.
            'api.share.utils.task__update_share': {'queue': task_osf_long_queue},  # Provider-backed SHARE updates can run unbounded.
            'management.commands.delete_withdrawn_or_failed_registration_files': {'queue': task_osf_long_queue},  # Cleanup can traverse entire registration file trees. Stores results.
            'notifications.tasks.delete_notification_campaign_recipients': {'queue': task_osf_long_queue},  # Recipient cleanup can span many campaigns. Stores results.
            'osf.external.spam.tasks.reclassify_domain_references': {'queue': task_osf_long_queue},  # Reclassification can touch many domain references.
            'osf.management.commands.clear_expired_sessions': {'queue': task_osf_long_queue},  # Deletes all expired sessions and session mappings. Stores results.
            'osf.management.commands.restart_stuck_registrations': {'queue': task_osf_long_queue},  # Scans and restarts stuck registrations in bulk. Stores results.
            'osf.management.commands.sync_collection_provider_indices': {'queue': task_osf_long_queue},  # Rebuild scope grows with collection providers.
            'osf.management.commands.sync_doi_empty_metadata_dataarchive_registrations_command': {'queue': task_osf_long_queue},  # Scans and dispatches DataArchive DOI repairs in bulk. Stores results.
            'osf.management.commands.sync_doi_metadata_command': {'queue': task_osf_long_queue},  # Scans a range of identifiers and dispatches updates. Stores results.
            'osf.management.commands.sync_preprint_missing_dois': {'queue': task_osf_long_queue},  # Scans preprints without a confirmed DOI.
            'scripts.add_missing_identifiers_to_preprints': {'queue': task_osf_long_queue},  # Scans preprints for missing identifiers. Stores results.
            'scripts.enhanced_stuck_registration_audit': {'queue': task_osf_long_queue},  # Scans for stuck registrations without a fixed bound.
            'scripts.generate_sitemap': {'queue': task_osf_long_queue},  # Scheduled rebuild scans the public sitemap data. Stores results.
            'scripts.refresh_addon_tokens': {'queue': task_osf_long_queue},  # Refresh time grows with the connected add-ons.
            'website.archiver.tasks.force_archive': {'queue': task_osf_long_queue},  # Admin archive request can involve multiple add-ons. Stores results.
            'website.archiver.tasks.make_copy_request': {'queue': task_osf_long_queue},  # Archive copy requests can block on the provider. Stores results.

            # OSF_DEFAULT
            'api.share.utils.task__reindex_failed_or_not_indexed_resource_into_share': {'queue': task_default_queue},  # Admin-triggered bulk SHARE reindex. Stores results.
            'management.commands.addon_deleted_date': {'queue': task_default_queue},  # Runs a manual add-on timestamp backfill. Stores results.
            'management.commands.correct_registration_moderation_states': {'queue': task_default_queue},  # Runs a manual moderation-state repair. Stores results.
            'management.commands.data_storage_usage': {'queue': task_default_queue},  # Operator-run storage usage report. Stores results.
            'management.commands.ingest_cedar_metadata_templates': {'queue': task_default_queue},  # Operator-triggered CEDAR template import. Stores results.
            'management.commands.migrate_deleted_date': {'queue': task_default_queue},  # Runs a manual deleted-timestamp backfill. Stores results.
            'management.commands.migrate_pagecounter_data': {'queue': task_default_queue},  # Runs a manual page-counter migration. Stores results.
            'management.commands.migrate_registration_responses': {'queue': task_default_queue},  # Runs a manual legacy registration migration. Stores results.
            'management.commands.populate_branched_from': {'queue': task_default_queue},  # Runs a manual node lineage backfill. Stores results.
            'management.commands.populate_initial_schema_responses': {'queue': task_default_queue},  # Runs a manual historical schema backfill. Stores results.
            'management.commands.update_storage_usage': {'queue': task_default_queue},  # Operator-run storage cache backfill. Stores results.
            'osf.management.commands.archive_registrations_on_IA': {'queue': task_default_queue},  # Operator-triggered Internet Archive submission. Stores results.
            'osf.management.commands.check_crossref_dois': {'queue': task_default_queue},  # Operator-run DOI consistency check. Stores results.
            'osf.management.commands.find_spammy_files': {'queue': task_default_queue},  # Operator-run scan for suspicious filenames. Stores results.
            'osf.management.commands.sync_datacite_doi_metadata': {'queue': task_default_queue},  # Operator-triggered missing DOI backfill. Stores results.
            'scripts.osfstorage.usage_audit': {'queue': task_default_queue},  # Runs an on-demand storage usage audit. Stores results.
            'scripts.populate_new_and_noteworthy_projects': {'queue': task_default_queue},  # On-demand featured project refresh can wait. Stores results.
            'scripts.premigrate_created_modified': {'queue': task_default_queue},  # Manually dispatches a legacy timestamp backfill. Stores results.
            'scripts.premigrate_created_modified.run_sql': {'queue': task_default_queue},  # Executes SQL for the one-off timestamp backfill. Stores results.
            'scripts.remove_after_use.merge_notification_subscription_provider_ct': {'queue': task_default_queue},  # Runs a one-off subscription data repair. Stores results.
            'stress_testing.simulated_workload': {'queue': task_default_queue},  # Synthetic workload uses the default test queue. Ignores results.
            'stress_testing.start_celery_stress_test': {'queue': task_default_queue},  # Starts an operator-requested stress test. Stores results.
            'stress_testing.cleanup_history': {'queue': task_default_queue},  # Cleans up old stress-test history. Stores results.
            'stress_testing.sync_overdue_suites': {'queue': task_default_queue},  # Syncs overdue stress-test suites to the database. Stores results.
            'stress_testing.scenario': {'queue': task_default_queue},  # Runs a single stress-test scenario. Stores results.

            # OSF_NOTIFICATIONS
            'email.create_campaign_recipients': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.MEDIUM_IMPORTANT.value},  # ENTER controller prepares campaign recipients. Stores results.
            'email.dispatch_campaign': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value + 1},  # ENTER controller dispatches send batches.
            'email.process_campaign_retry': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value + 1},  # ENTER controller schedules retries and completion.
            'email.process_sendgrid_campaign_events': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Applies SendGrid delivery results.
            'email.send_campaign_batch': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_UNIMPORTANT.value},  # Sends one ENTER campaign batch. Ignores results.
            'email.send_campaign_log_email': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends ENTER status email to campaign staff.
            'email.start_notification_campaign': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # ENTER controller starts or restarts a campaign. Stores results.
            'notifications.tasks.send_moderator_email_task': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends standard moderator email.
            'notifications.tasks.send_moderators_digest_email': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Dispatches scheduled moderator digests. Stores results.
            'notifications.tasks.send_moderators_instant_digest_email': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Dispatches instant moderator digests. Ignores results.
            'notifications.tasks.send_no_addon_email': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends scheduled no-add-on emails. Stores results.
            'notifications.tasks.send_user_email_task': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends standard user email.
            'notifications.tasks.send_users_digest_email': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Dispatches scheduled user digests. Stores results.
            'notifications.tasks.send_users_instant_digest_email': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Dispatches instant user digests. Ignores results.
            'scripts.triggered_mails': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Dispatches scheduled triggered emails. Stores results.
            'scripts.triggered_no_login_email': {'queue': task_osf_notifications_queue, 'priority': TaskPriority.SHORT_IMPORTANT.value},  # Sends an individual no-login email.
        }

    broker_url = os.environ.get('BROKER_URL', f'amqp://{RABBITMQ_USERNAME}:{RABBITMQ_PASSWORD}@{RABBITMQ_HOST}:{RABBITMQ_PORT}/{RABBITMQ_VHOST}')
    broker_use_ssl = False

    task_ignore_result = True
    task_store_errors_even_if_ignored = True
    # task_track_started inherits Celery's False default to avoid a write when a task starts.
    result_backend = 'django-db'
    result_extended = False
    result_expires = timedelta(days=3)  # Beat's daily backend cleanup deletes expired rows.

    beat_scheduler = 'django_celery_beat.schedulers:DatabaseScheduler'

    # Modules to import when celery launches
    imports = (
        'framework.celery_tasks',
        'osf.external.chronos.tasks',
        'osf.management.commands.data_storage_usage',
        'osf.management.commands.registration_schema_metrics',
        'website.mailchimp_utils',
        'notifications.tasks',
        'website.archiver.tasks',
        'website.identifiers.tasks',
        'website.search.search',
        'website.project.tasks',
        'scripts.populate_new_and_noteworthy_projects',
        'scripts.refresh_addon_tokens',
        'scripts.retract_registrations',
        'scripts.embargo_registrations',
        'scripts.approve_registrations',
        'scripts.approve_embargo_terminations',
        'scripts.triggered_mails',
        'scripts.generate_sitemap',
        'scripts.premigrate_created_modified',
        'scripts.add_missing_identifiers_to_preprints',
        'osf.management.commands.clear_expired_sessions',
        'osf.management.commands.deactivate_requested_accounts',
        'osf.management.commands.correct_registration_moderation_states',
        'osf.management.commands.sync_collection_provider_indices',
        'osf.management.commands.sync_datacite_doi_metadata',
        'osf.management.commands.archive_registrations_on_IA',
        'osf.management.commands.approve_pending_schema_responses',
        'osf.management.commands.sync_doi_metadata',
        'osf.management.commands.resync_preprint_dois_v1',
        'api.providers.tasks',
        'api.users.tasks',
        'osf.utils.download_telemetry',
        'osf.management.commands.daily_reporters_go',
        'osf.management.commands.monthly_reporters_go',
        'osf.external.spam.tasks',
        'api.share.utils',
        'scripts.remove_after_use.merge_notification_subscription_provider_ct',
        'scripts.disable_removed_beat_tasks',
        'osf.management.commands.delete_withdrawn_or_failed_registration_files',
        'osf.management.commands.restart_stuck_registrations',
        'osf.email.notification_campaign',
        'osf.celery_stress_test.tasks',
        'osf.celery_stress_test.scenarios',
        'addons.boa.tasks',
        'addons.osfstorage.listeners',
        'addons.osfstorage.utils',
        'admin.files.tasks',
        'api.caching.tasks',
        'framework.analytics',
        'framework.auth.tasks',
        'osf.external.askismet.tasks',
        'osf.external.internet_archive.tasks',
        'osf.management.commands.addon_deleted_date',
        'osf.management.commands.check_crossref_dois',
        'osf.management.commands.fetch_cedar_metadata_templates',
        'osf.management.commands.find_spammy_files',
        'osf.management.commands.migrate_deleted_date',
        'osf.management.commands.migrate_pagecounter_data',
        'osf.management.commands.migrate_registration_responses',
        'osf.management.commands.populate_branched_from_node',
        'osf.management.commands.populate_initial_schema_responses',
        'osf.management.commands.reject_pending_collection_submissions',
        'osf.management.commands.reject_pending_node_requests',
        'osf.management.commands.update_storage_usage',
        'osf.metrics.events',
        'osf.tasks',
        'scripts.check_manual_restart_approval',
        'scripts.enhanced_stuck_registration_audit',
        'scripts.osfstorage.usage_audit',
        'scripts.stuck_registration_audit',
        'website.collections.tasks',
        'website.preprints.tasks',
    )

    # Modules that need metrics and release requirements
    # imports += (
    #     'scripts.osfstorage.usage_audit',
    #     'scripts.stuck_registration_audit',
    #     'scripts.analytics.tasks',
    #     'scripts.analytics.upload',
    # )

    #  Setting up a scheduler, essentially replaces an independent cron job
    # Note: these times must be in UTC. Scheduled tasks store results except the five-minute jobs.
    beat_schedule = {
        'cleanup-celery-test-history': {
            'task': 'stress_testing.cleanup_history',
            'schedule': crontab(minute=30, hour=3),
        },
        'disable_removed_beat_tasks': {
            'task': 'scripts.disable_removed_beat_tasks',
            'schedule': crontab(minute=0, hour=0),  # Daily 8:00 PM EDT
        },
        'retract_registrations': {
            'task': 'scripts.retract_registrations',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'embargo_registrations': {
            'task': 'scripts.embargo_registrations',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'add_missing_identifiers_to_preprints': {
            'task': 'scripts.add_missing_identifiers_to_preprints',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'approve_registrations': {
            'task': 'scripts.approve_registrations',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'approve_embargo_terminations': {
            'task': 'scripts.approve_embargo_terminations',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'triggered_mails': {
            'task': 'scripts.triggered_mails',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'no_addon_emails': {
            'task': 'notifications.tasks.send_no_addon_email',
            'schedule': crontab(minute=0, hour=17),  # Daily 12 p.m
            'kwargs': {'dry_run': False},
        },
        '5-minute-user-emails': {
            'task': 'notifications.tasks.send_users_instant_digest_email',
            'schedule': crontab(minute='*/5'),
            'kwargs': {'dry_run': False},
        },
        '5-minute-moderator-emails': {
            'task': 'notifications.tasks.send_moderators_instant_digest_email',
            'schedule': crontab(minute='*/5'),
            'kwargs': {'dry_run': False},
        },
        'send_moderators_digest_email': {
            'task': 'notifications.tasks.send_moderators_digest_email',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'send_users_digest_email': {
            'task': 'notifications.tasks.send_users_digest_email',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'notifications_cleanup_task': {
            'task': 'notifications.tasks.notifications_cleanup_task',
            'schedule': crontab(minute=0, hour=7),  # Daily 2 a.m
            'kwargs': {'dry_run': False},
        },
        'delete_notification_campaign_recipients': {
            'task': 'notifications.tasks.delete_notification_campaign_recipients',
            'schedule': crontab(minute=0, hour=3, day_of_month=1),
        },
        'clear_expired_sessions': {
            'task': 'osf.management.commands.clear_expired_sessions',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'registration_schema_metrics': {
            'task': 'management.commands.registration_schema_metrics',
            'schedule': crontab(minute=45, hour=7, day_of_month=3),  # Third day of month 2:45 a.m.
            'kwargs': {'dry_run': False}
        },
        'daily_reporters_go': {
            'task': 'management.commands.daily_reporters_go',
            'schedule': crontab(minute=0, hour=6),  # Daily 1:00 a.m.
        },
        'monthly_reporters_go': {
            'task': 'osf.management.commands.monthly_reporters_go.monthly_reporters_go',
            'schedule': crontab(minute=30, hour=6, day_of_month=2),     # Second day of month 1:30 a.m.
        },
        'generate_sitemap': {
            'task': 'scripts.generate_sitemap',
            'schedule': crontab(minute=0, hour=5),  # Daily 12:00 a.m.
        },
        'deactivate_requested_accounts': {
            'task': 'management.commands.deactivate_requested_accounts',
            'schedule': crontab(minute=0, hour=5),  # Daily 12:00 a.m.
        },
        'delete_withdrawn_or_failed_registration_files': {
            'task': 'management.commands.delete_withdrawn_or_failed_registration_files',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {
                'dry_run': False,
                'batch_size_withdrawn': 10,
                'batch_size_stuck': 10
            }
        },
        'monitor_registration_bulk_upload_jobs': {
            'task': 'api.providers.tasks.monitor_registration_bulk_upload_jobs',
            # 'schedule': crontab(hour='*/3'),  # Every 3 hours
            'schedule': crontab(minute='*/5'),  # Every 5 minutes for staging server QA test
            'kwargs': {'dry_run': False}
        },
        'approve_registration_updates': {
            'task': 'osf.management.commands.approve_pending_schema_responses',
            'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
            'kwargs': {'dry_run': False},
        },
        'restart_stuck_registrations': {
            'task': 'osf.management.commands.restart_stuck_registrations',
            'schedule': crontab(minute=30, hour=5),  # Daily 12:30 a.m
            'kwargs': {'dry_run': False},
        },
        'delete_expired_djelme_indexes': {
            'task': 'osf.metrics.events.delete_expired_djelme_indexes',
            'schedule': crontab(minute=30, hour=7, day_of_month=5),     # Fifth day of month 2:30 a.m. EST
        },
    }


        # Tasks that need metrics and release requirements
        # beat_schedule.update({
        #     'usage_audit': {
        #         'task': 'scripts.osfstorage.usage_audit',
        #         'schedule': crontab(minute=0, hour=5),  # Daily 12 a.m
        #         'kwargs': {'send_mail': True},
        #     },
        #     'stuck_registration_audit': {
        #         'task': 'scripts.stuck_registration_audit',
        #         'schedule': crontab(minute=0, hour=11),  # Daily 6 a.m
        #         'kwargs': {},
        #     },
        # })


WATERBUTLER_JWE_SALT = 'yusaltydough'
WATERBUTLER_JWE_SECRET = 'CirclesAre4Squares'

WATERBUTLER_JWT_SECRET = 'ILiekTrianglesALot'
WATERBUTLER_JWT_ALGORITHM = 'HS256'
WATERBUTLER_JWT_EXPIRATION = 15

SENSITIVE_DATA_SALT = 'yusaltydough'
SENSITIVE_DATA_SECRET = 'TrainglesAre5Squares'

DRAFT_REGISTRATION_APPROVAL_PERIOD = datetime.timedelta(days=10)
assert (DRAFT_REGISTRATION_APPROVAL_PERIOD > EMBARGO_END_DATE_MIN), 'The draft registration approval period should be more than the minimum embargo end date.'

# TODO: Remove references to this flag
ENABLE_INSTITUTIONS = True

ENABLE_STORAGE_USAGE_CACHE = True

ENABLE_VARNISH = False
ENABLE_ESI = False
VARNISH_SERVERS = []  # This should be set in local.py or cache invalidation won't work
ESI_MEDIA_TYPES = {'application/vnd.api+json', 'application/json'}

# Used for gathering meta information about the current build
GITHUB_API_TOKEN = None

# External Identity Provider
EXTERNAL_IDENTITY_PROFILE = {
    'OrcidProfile': 'ORCID',
}

ORCID_PUBLIC_API_ACCESS_TOKEN = None
ORCID_PUBLIC_API_V3_URL = 'https://pub.orcid.org/v3.0/'
ORCID_PUBLIC_API_REQUEST_TIMEOUT = None
ORCID_RECORD_ACCEPT_TYPE = 'application/vnd.orcid+xml'
ORCID_RECORD_EMPLOYMENT_PATH = '/employments'
ORCID_RECORD_EDUCATION_PATH = '/educations'

# Source: https://github.com/maxd/fake_email_validator/blob/master/config/fake_domains.list
BLACKLISTED_DOMAINS = [
    '0-mail.com',
    '0815.ru',
    '0815.su',
    '0clickemail.com',
    '0wnd.net',
    '0wnd.org',
    '10mail.org',
    '10minut.com.pl',
    '10minutemail.cf',
    '10minutemail.co.uk',
    '10minutemail.co.za',
    '10minutemail.com',
    '10minutemail.de',
    '10minutemail.eu',
    '10minutemail.ga',
    '10minutemail.gq',
    '10minutemail.info',
    '10minutemail.ml',
    '10minutemail.net',
    '10minutemail.org',
    '10minutemail.ru',
    '10minutemail.us',
    '10minutesmail.co.uk',
    '10minutesmail.com',
    '10minutesmail.eu',
    '10minutesmail.net',
    '10minutesmail.org',
    '10minutesmail.ru',
    '10minutesmail.us',
    '123-m.com',
    '15qm-mail.red',
    '15qm.com',
    '1chuan.com',
    '1mail.ml',
    '1pad.de',
    '1usemail.com',
    '1zhuan.com',
    '20mail.in',
    '20mail.it',
    '20minutemail.com',
    '2prong.com',
    '30minutemail.com',
    '30minutesmail.com',
    '33mail.com',
    '3d-painting.com',
    '3mail.ga',
    '4mail.cf',
    '4mail.ga',
    '4warding.com',
    '4warding.net',
    '4warding.org',
    '5mail.cf',
    '5mail.ga',
    '60minutemail.com',
    '675hosting.com',
    '675hosting.net',
    '675hosting.org',
    '6ip.us',
    '6mail.cf',
    '6mail.ga',
    '6mail.ml',
    '6paq.com',
    '6url.com',
    '75hosting.com',
    '75hosting.net',
    '75hosting.org',
    '7mail.ga',
    '7mail.ml',
    '7mail7.com',
    '7tags.com',
    '8mail.cf',
    '8mail.ga',
    '8mail.ml',
    '99experts.com',
    '9mail.cf',
    '9ox.net',
    'a-bc.net',
    'a45.in',
    'abcmail.email',
    'abusemail.de',
    'abyssmail.com',
    'acentri.com',
    'advantimo.com',
    'afrobacon.com',
    'agedmail.com',
    'ajaxapp.net',
    'alivance.com',
    'ama-trade.de',
    'amail.com',
    'amail4.me',
    'amilegit.com',
    'amiri.net',
    'amiriindustries.com',
    'anappthat.com',
    'ano-mail.net',
    'anobox.ru',
    'anonbox.net',
    'anonmails.de',
    'anonymail.dk',
    'anonymbox.com',
    'antichef.com',
    'antichef.net',
    'antireg.ru',
    'antispam.de',
    'antispammail.de',
    'appixie.com',
    'armyspy.com',
    'artman-conception.com',
    'asdasd.ru',
    'azmeil.tk',
    'baxomale.ht.cx',
    'beddly.com',
    'beefmilk.com',
    'beerolympics.se',
    'bestemailaddress.net',
    'bigprofessor.so',
    'bigstring.com',
    'binkmail.com',
    'bio-muesli.net',
    'biojuris.com',
    'biyac.com',
    'bladesmail.net',
    'bloatbox.com',
    'bobmail.info',
    'bodhi.lawlita.com',
    'bofthew.com',
    'bootybay.de',
    'bossmail.de',
    'boun.cr',
    'bouncr.com',
    'boxformail.in',
    'boximail.com',
    'boxtemp.com.br',
    'breakthru.com',
    'brefmail.com',
    'brennendesreich.de',
    'broadbandninja.com',
    'bsnow.net',
    'bspamfree.org',
    'buffemail.com',
    'bugmenot.com',
    'bumpymail.com',
    'bund.us',
    'bundes-li.ga',
    'burnthespam.info',
    'burstmail.info',
    'buymoreplays.com',
    'buyusedlibrarybooks.org',
    'byom.de',
    'c2.hu',
    'cachedot.net',
    'card.zp.ua',
    'casualdx.com',
    'cbair.com',
    'cdnqa.com',
    'cek.pm',
    'cellurl.com',
    'cem.net',
    'centermail.com',
    'centermail.net',
    'chammy.info',
    'cheatmail.de',
    'chewiemail.com',
    'childsavetrust.org',
    'chogmail.com',
    'choicemail1.com',
    'chong-mail.com',
    'chong-mail.net',
    'chong-mail.org',
    'clixser.com',
    'clrmail.com',
    'cmail.net',
    'cmail.org',
    'coldemail.info',
    'consumerriot.com',
    'cool.fr.nf',
    'correo.blogos.net',
    'cosmorph.com',
    'courriel.fr.nf',
    'courrieltemporaire.com',
    'crapmail.org',
    'crazymailing.com',
    'cubiclink.com',
    'curryworld.de',
    'cust.in',
    'cuvox.de',
    'd3p.dk',
    'dacoolest.com',
    'daintly.com',
    'dandikmail.com',
    'dayrep.com',
    'dbunker.com',
    'dcemail.com',
    'deadaddress.com',
    'deadfake.cf',
    'deadfake.ga',
    'deadfake.ml',
    'deadfake.tk',
    'deadspam.com',
    'deagot.com',
    'dealja.com',
    'delikkt.de',
    'despam.it',
    'despammed.com',
    'devnullmail.com',
    'dfgh.net',
    'digitalsanctuary.com',
    'dingbone.com',
    'dingfone.com',
    'discard.cf',
    'discard.email',
    'discard.ga',
    'discard.gq',
    'discard.ml',
    'discard.tk',
    'discardmail.com',
    'discardmail.de',
    'dispomail.eu',
    'disposable-email.ml',
    'disposable.cf',
    'disposable.ga',
    'disposable.ml',
    'disposableaddress.com',
    'disposableemailaddresses.com',
    'disposableinbox.com',
    'dispose.it',
    'disposeamail.com',
    'disposemail.com',
    'dispostable.com',
    'divermail.com',
    'dodgeit.com',
    'dodgemail.de',
    'dodgit.com',
    'dodgit.org',
    'dodsi.com',
    'doiea.com',
    'domozmail.com',
    'donemail.ru',
    'dontmail.net',
    'dontreg.com',
    'dontsendmespam.de',
    'dotmsg.com',
    'drdrb.com',
    'drdrb.net',
    'droplar.com',
    'dropmail.me',
    'duam.net',
    'dudmail.com',
    'dump-email.info',
    'dumpandjunk.com',
    'dumpmail.de',
    'dumpyemail.com',
    'duskmail.com',
    'e-mail.com',
    'e-mail.org',
    'e4ward.com',
    'easytrashmail.com',
    'ee1.pl',
    'ee2.pl',
    'eelmail.com',
    'einmalmail.de',
    'einrot.com',
    'einrot.de',
    'eintagsmail.de',
    'email-fake.cf',
    'email-fake.com',
    'email-fake.ga',
    'email-fake.gq',
    'email-fake.ml',
    'email-fake.tk',
    'email60.com',
    'email64.com',
    'emailage.cf',
    'emailage.ga',
    'emailage.gq',
    'emailage.ml',
    'emailage.tk',
    'emaildienst.de',
    'emailgo.de',
    'emailias.com',
    'emailigo.de',
    'emailinfive.com',
    'emaillime.com',
    'emailmiser.com',
    'emailproxsy.com',
    'emails.ga',
    'emailsensei.com',
    'emailspam.cf',
    'emailspam.ga',
    'emailspam.gq',
    'emailspam.ml',
    'emailspam.tk',
    'emailtemporanea.com',
    'emailtemporanea.net',
    'emailtemporar.ro',
    'emailtemporario.com.br',
    'emailthe.net',
    'emailtmp.com',
    'emailto.de',
    'emailwarden.com',
    'emailx.at.hm',
    'emailxfer.com',
    'emailz.cf',
    'emailz.ga',
    'emailz.gq',
    'emailz.ml',
    'emeil.in',
    'emeil.ir',
    'emeraldwebmail.com',
    'emil.com',
    'emkei.cf',
    'emkei.ga',
    'emkei.gq',
    'emkei.ml',
    'emkei.tk',
    'emz.net',
    'enterto.com',
    'ephemail.net',
    'ero-tube.org',
    'etranquil.com',
    'etranquil.net',
    'etranquil.org',
    'evopo.com',
    'example.com',
    'explodemail.com',
    'express.net.ua',
    'eyepaste.com',
    'facebook-email.cf',
    'facebook-email.ga',
    'facebook-email.ml',
    'facebookmail.gq',
    'facebookmail.ml',
    'fake-box.com',
    'fake-mail.cf',
    'fake-mail.ga',
    'fake-mail.ml',
    'fakeinbox.cf',
    'fakeinbox.com',
    'fakeinbox.ga',
    'fakeinbox.ml',
    'fakeinbox.tk',
    'fakeinformation.com',
    'fakemail.fr',
    'fakemailgenerator.com',
    'fakemailz.com',
    'fammix.com',
    'fansworldwide.de',
    'fantasymail.de',
    'fastacura.com',
    'fastchevy.com',
    'fastchrysler.com',
    'fastkawasaki.com',
    'fastmazda.com',
    'fastmitsubishi.com',
    'fastnissan.com',
    'fastsubaru.com',
    'fastsuzuki.com',
    'fasttoyota.com',
    'fastyamaha.com',
    'fatflap.com',
    'fdfdsfds.com',
    'fightallspam.com',
    'fiifke.de',
    'filzmail.com',
    'fivemail.de',
    'fixmail.tk',
    'fizmail.com',
    'fleckens.hu',
    'flurre.com',
    'flurred.com',
    'flurred.ru',
    'flyspam.com',
    'footard.com',
    'forgetmail.com',
    'forward.cat',
    'fr33mail.info',
    'frapmail.com',
    'free-email.cf',
    'free-email.ga',
    'freemails.cf',
    'freemails.ga',
    'freemails.ml',
    'freundin.ru',
    'friendlymail.co.uk',
    'front14.org',
    'fuckingduh.com',
    'fudgerub.com',
    'fux0ringduh.com',
    'fyii.de',
    'garliclife.com',
    'gehensiemirnichtaufdensack.de',
    'gelitik.in',
    'germanmails.biz',
    'get-mail.cf',
    'get-mail.ga',
    'get-mail.ml',
    'get-mail.tk',
    'get1mail.com',
    'get2mail.fr',
    'getairmail.cf',
    'getairmail.com',
    'getairmail.ga',
    'getairmail.gq',
    'getairmail.ml',
    'getairmail.tk',
    'getmails.eu',
    'getonemail.com',
    'getonemail.net',
    'gfcom.com',
    'ghosttexter.de',
    'giantmail.de',
    'girlsundertheinfluence.com',
    'gishpuppy.com',
    'gmailwe.com',
    'gmial.com',
    'goemailgo.com',
    'gorillaswithdirtyarmpits.com',
    'gotmail.com',
    'gotmail.net',
    'gotmail.org',
    'gowikibooks.com',
    'gowikicampus.com',
    'gowikicars.com',
    'gowikifilms.com',
    'gowikigames.com',
    'gowikimusic.com',
    'gowikinetwork.com',
    'gowikitravel.com',
    'gowikitv.com',
    'grandmamail.com',
    'grandmasmail.com',
    'great-host.in',
    'greensloth.com',
    'grr.la',
    'gsrv.co.uk',
    'guerillamail.biz',
    'guerillamail.com',
    'guerillamail.de',
    'guerillamail.net',
    'guerillamail.org',
    'guerillamailblock.com',
    'guerrillamail.biz',
    'guerrillamail.com',
    'guerrillamail.de',
    'guerrillamail.info',
    'guerrillamail.net',
    'guerrillamail.org',
    'guerrillamailblock.com',
    'gustr.com',
    'h8s.org',
    'hacccc.com',
    'haltospam.com',
    'haqed.com',
    'harakirimail.com',
    'hartbot.de',
    'hat-geld.de',
    'hatespam.org',
    'headstrong.de',
    'hellodream.mobi',
    'herp.in',
    'hidemail.de',
    'hideme.be',
    'hidzz.com',
    'hiru-dea.com',
    'hmamail.com',
    'hochsitze.com',
    'hopemail.biz',
    'hot-mail.cf',
    'hot-mail.ga',
    'hot-mail.gq',
    'hot-mail.ml',
    'hot-mail.tk',
    'hotpop.com',
    'hulapla.de',
    'hushmail.com',
    'ieatspam.eu',
    'ieatspam.info',
    'ieh-mail.de',
    'ihateyoualot.info',
    'iheartspam.org',
    'ikbenspamvrij.nl',
    'imails.info',
    'imgof.com',
    'imgv.de',
    'imstations.com',
    'inbax.tk',
    'inbox.si',
    'inboxalias.com',
    'inboxclean.com',
    'inboxclean.org',
    'inboxproxy.com',
    'incognitomail.com',
    'incognitomail.net',
    'incognitomail.org',
    'ineec.net',
    'infocom.zp.ua',
    'inoutmail.de',
    'inoutmail.eu',
    'inoutmail.info',
    'inoutmail.net',
    'insorg-mail.info',
    'instant-mail.de',
    'instantemailaddress.com',
    'instantlyemail.com',
    'ip6.li',
    'ipoo.org',
    'irish2me.com',
    'iwi.net',
    'jetable.com',
    'jetable.fr.nf',
    'jetable.net',
    'jetable.org',
    'jnxjn.com',
    'jourrapide.com',
    'junk1e.com',
    'junkmail.com',
    'junkmail.ga',
    'junkmail.gq',
    'jupimail.com',
    'kasmail.com',
    'kaspop.com',
    'keepmymail.com',
    'killmail.com',
    'killmail.net',
    'kimsdisk.com',
    'kingsq.ga',
    'kiois.com',
    'kir.ch.tc',
    'klassmaster.com',
    'klassmaster.net',
    'klzlk.com',
    'kook.ml',
    'koszmail.pl',
    'kulturbetrieb.info',
    'kurzepost.de',
    'l33r.eu',
    'labetteraverouge.at',
    'lackmail.net',
    'lags.us',
    'laldo.com',
    'landmail.co',
    'lastmail.co',
    'lawlita.com',
    'lazyinbox.com',
    'legitmail.club',
    'letthemeatspam.com',
    'lhsdv.com',
    'libox.fr',
    'lifebyfood.com',
    'link2mail.net',
    'litedrop.com',
    'loadby.us',
    'login-email.cf',
    'login-email.ga',
    'login-email.ml',
    'login-email.tk',
    'lol.ovpn.to',
    'lolfreak.net',
    'lookugly.com',
    'lopl.co.cc',
    'lortemail.dk',
    'losbanosforeclosures.com',
    'lovemeleaveme.com',
    'lr78.com',
    'lroid.com',
    'lukop.dk',
    'm21.cc',
    'm4ilweb.info',
    'maboard.com',
    'mail-filter.com',
    'mail-temporaire.fr',
    'mail.by',
    'mail.mezimages.net',
    'mail.zp.ua',
    'mail114.net',
    'mail1a.de',
    'mail21.cc',
    'mail2rss.org',
    'mail333.com',
    'mail4trash.com',
    'mailbidon.com',
    'mailbiz.biz',
    'mailblocks.com',
    'mailblog.biz',
    'mailbucket.org',
    'mailcat.biz',
    'mailcatch.com',
    'mailde.de',
    'mailde.info',
    'maildrop.cc',
    'maildrop.cf',
    'maildrop.ga',
    'maildrop.gq',
    'maildrop.ml',
    'maildu.de',
    'maildx.com',
    'maileater.com',
    'mailed.ro',
    'maileimer.de',
    'mailexpire.com',
    'mailfa.tk',
    'mailforspam.com',
    'mailfree.ga',
    'mailfree.gq',
    'mailfree.ml',
    'mailfreeonline.com',
    'mailfs.com',
    'mailguard.me',
    'mailhazard.com',
    'mailhazard.us',
    'mailhz.me',
    'mailimate.com',
    'mailin8r.com',
    'mailinater.com',
    'mailinator.com',
    'mailinator.gq',
    'mailinator.net',
    'mailinator.org',
    'mailinator.us',
    'mailinator2.com',
    'mailinator2.net',
    'mailincubator.com',
    'mailismagic.com',
    'mailjunk.cf',
    'mailjunk.ga',
    'mailjunk.gq',
    'mailjunk.ml',
    'mailjunk.tk',
    'mailmate.com',
    'mailme.gq',
    'mailme.ir',
    'mailme.lv',
    'mailme24.com',
    'mailmetrash.com',
    'mailmoat.com',
    'mailms.com',
    'mailnator.com',
    'mailnesia.com',
    'mailnull.com',
    'mailorg.org',
    'mailpick.biz',
    'mailproxsy.com',
    'mailquack.com',
    'mailrock.biz',
    'mailscrap.com',
    'mailshell.com',
    'mailsiphon.com',
    'mailslapping.com',
    'mailslite.com',
    'mailspeed.ru',
    'mailtemp.info',
    'mailtome.de',
    'mailtothis.com',
    'mailtrash.net',
    'mailtv.net',
    'mailtv.tv',
    'mailzilla.com',
    'mailzilla.org',
    'mailzilla.orgmbx.cc',
    'makemetheking.com',
    'mallinator.com',
    'manifestgenerator.com',
    'manybrain.com',
    'mbx.cc',
    'mciek.com',
    'mega.zik.dj',
    'meinspamschutz.de',
    'meltmail.com',
    'messagebeamer.de',
    'mezimages.net',
    'mfsa.ru',
    'mierdamail.com',
    'migmail.pl',
    'migumail.com',
    'mindless.com',
    'ministry-of-silly-walks.de',
    'mintemail.com',
    'misterpinball.de',
    'mjukglass.nu',
    'moakt.com',
    'mobi.web.id',
    'mobileninja.co.uk',
    'moburl.com',
    'mohmal.com',
    'moncourrier.fr.nf',
    'monemail.fr.nf',
    'monmail.fr.nf',
    'monumentmail.com',
    'moyencuen.buzz',
    'msa.minsmail.com',
    'mt2009.com',
    'mt2014.com',
    'mt2015.com',
    'mx0.wwwnew.eu',
    'my10minutemail.com',
    'myalias.pw',
    'mycard.net.ua',
    'mycleaninbox.net',
    'myemailboxy.com',
    'mymail-in.net',
    'mymailoasis.com',
    'mynetstore.de',
    'mypacks.net',
    'mypartyclip.de',
    'myphantomemail.com',
    'myrambler.ru',
    'mysamp.de',
    'myspaceinc.com',
    'myspaceinc.net',
    'myspaceinc.org',
    'myspacepimpedup.com',
    'myspamless.com',
    'mytemp.email',
    'mytempemail.com',
    'mytempmail.com',
    'mytrashmail.com',
    'nabuma.com',
    'neomailbox.com',
    'nepwk.com',
    'nervmich.net',
    'nervtmich.net',
    'netmails.com',
    'netmails.net',
    'netzidiot.de',
    'neverbox.com',
    'nice-4u.com',
    'nincsmail.com',
    'nincsmail.hu',
    'nmail.cf',
    'nnh.com',
    'no-spam.ws',
    'noblepioneer.com',
    'nobulk.com',
    'noclickemail.com',
    'nogmailspam.info',
    'nomail.pw',
    'nomail.xl.cx',
    'nomail2me.com',
    'nomorespamemails.com',
    'nonspam.eu',
    'nonspammer.de',
    'noref.in',
    'nospam.ze.tc',
    'nospam4.us',
    'nospamfor.us',
    'nospammail.net',
    'nospamthanks.info',
    'notmailinator.com',
    'notsharingmy.info',
    'notvn.com',
    'nowhere.org',
    'nowmymail.com',
    'nurfuerspam.de',
    'nwldx.com',
    'objectmail.com',
    'obobbo.com',
    'odaymail.com',
    'odnorazovoe.ru',
    'one-time.email',
    'oneoffemail.com',
    'oneoffmail.com',
    'onewaymail.com',
    'onlatedotcom.info',
    'online.ms',
    'oopi.org',
    'opayq.com',
    'opentrash.com',
    'ordinaryamerican.net',
    'otherinbox.com',
    'ourklips.com',
    'outlawspam.com',
    'ovpn.to',
    'owlpic.com',
    'pancakemail.com',
    'paplease.com',
    'pepbot.com',
    'pfui.ru',
    'pimpedupmyspace.com',
    'pjjkp.com',
    'plexolan.de',
    'poczta.onet.pl',
    'politikerclub.de',
    'poofy.org',
    'pookmail.com',
    'pop3.xyz',
    'postalmail.biz',
    'privacy.net',
    'privatdemail.net',
    'privy-mail.com',
    'privymail.de',
    'proxymail.eu',
    'prtnx.com',
    'prtz.eu',
    'pubmail.io',
    'punkass.com',
    'putthisinyourspamdatabase.com',
    'pwrby.com',
    'q314.net',
    'qisdo.com',
    'qisoa.com',
    'qoika.com',
    'qq.com',
    'quickinbox.com',
    'quickmail.nl',
    'rambler.ru',
    'rainmail.biz',
    'rcpt.at',
    're-gister.com',
    'reallymymail.com',
    'realtyalerts.ca',
    'recode.me',
    'reconmail.com',
    'recursor.net',
    'recyclemail.dk',
    'regbypass.com',
    'regbypass.comsafe-mail.net',
    'rejectmail.com',
    'reliable-mail.com',
    'remail.cf',
    'remail.ga',
    'renraku.in',
    'rhyta.com',
    'rklips.com',
    'rmqkr.net',
    'royal.net',
    'rppkn.com',
    'rtrtr.com',
    's0ny.net',
    'safe-mail.net',
    'safersignup.de',
    'safetymail.info',
    'safetypost.de',
    'sandelf.de',
    'sayawaka-dea.info',
    'saynotospams.com',
    'scatmail.com',
    'sciencejrq.com',
    'schafmail.de',
    'schrott-email.de',
    'secretemail.de',
    'secure-mail.biz',
    'secure-mail.cc',
    'selfdestructingmail.com',
    'selfdestructingmail.org',
    'sendspamhere.com',
    'senseless-entertainment.com',
    'services391.com',
    'sharedmailbox.org',
    'sharklasers.com',
    'shieldedmail.com',
    'shieldemail.com',
    'shiftmail.com',
    'shitmail.me',
    'shitmail.org',
    'shitware.nl',
    'shmeriously.com',
    'shortmail.net',
    'showslow.de',
    'sibmail.com',
    'sinnlos-mail.de',
    'siteposter.net',
    'skeefmail.com',
    'slapsfromlastnight.com',
    'slaskpost.se',
    'slipry.net',
    'slopsbox.com',
    'slowslow.de',
    'slushmail.com',
    'smashmail.de',
    'smellfear.com',
    'smellrear.com',
    'smoug.net',
    'snakemail.com',
    'sneakemail.com',
    'sneakmail.de',
    'snkmail.com',
    'sofimail.com',
    'sofort-mail.de',
    'softpls.asia',
    'sogetthis.com',
    'soisz.com',
    'solvemail.info',
    'soodonims.com',
    'spam.la',
    'spam.su',
    'spam4.me',
    'spamail.de',
    'spamarrest.com',
    'spamavert.com',
    'spambob.com',
    'spambob.net',
    'spambob.org',
    'spambog.com',
    'spambog.de',
    'spambog.net',
    'spambog.ru',
    'spambooger.com',
    'spambox.info',
    'spambox.irishspringrealty.com',
    'spambox.us',
    'spambpg.com',
    'spamcannon.com',
    'spamcannon.net',
    'spamcero.com',
    'spamcon.org',
    'spamcorptastic.com',
    'spamcowboy.com',
    'spamcowboy.net',
    'spamcowboy.org',
    'spamday.com',
    'spamex.com',
    'spamfighter.cf',
    'spamfighter.ga',
    'spamfighter.gq',
    'spamfighter.ml',
    'spamfighter.tk',
    'spamfree.eu',
    'spamfree24.com',
    'spamfree24.de',
    'spamfree24.eu',
    'spamfree24.info',
    'spamfree24.net',
    'spamfree24.org',
    'spamgoes.in',
    'spamgourmet.com',
    'spamgourmet.net',
    'spamgourmet.org',
    'spamherelots.com',
    'spamhereplease.com',
    'spamhole.com',
    'spamify.com',
    'spaminator.de',
    'spamkill.info',
    'spaml.com',
    'spaml.de',
    'spammotel.com',
    'spamobox.com',
    'spamoff.de',
    'spamsalad.in',
    'spamslicer.com',
    'spamsphere.com',
    'spamspot.com',
    'spamstack.net',
    'spamthis.co.uk',
    'spamthisplease.com',
    'spamtrail.com',
    'spamtroll.net',
    'speed.1s.fr',
    'spikio.com',
    'spoofmail.de',
    'spybox.de',
    'squizzy.de',
    'srcitation.com',
    'ssoia.com',
    'startkeys.com',
    'stexsy.com',
    'stinkefinger.net',
    'stop-my-spam.cf',
    'stop-my-spam.com',
    'stop-my-spam.ga',
    'stop-my-spam.ml',
    'stop-my-spam.tk',
    'streetwisemail.com',
    'stuffmail.de',
    'super-auswahl.de',
    'supergreatmail.com',
    'supermailer.jp',
    'superrito.com',
    'superstachel.de',
    'suremail.info',
    'sute.jp',
    'svk.jp',
    'sweetxxx.de',
    'tafmail.com',
    'tagyourself.com',
    'talkinator.com',
    'tapchicuoihoi.com',
    'teewars.org',
    'teleworm.com',
    'teleworm.us',
    'temp-mail.com',
    'temp-mail.net',
    'temp-mail.org',
    'temp-mail.ru',
    'temp15qm.com',
    'tempail.com',
    'tempalias.com',
    'tempe-mail.com',
    'tempemail.biz',
    'tempemail.co.za',
    'tempemail.com',
    'tempemail.net',
    'tempemail.org',
    'tempinbox.co.uk',
    'tempinbox.com',
    'tempmail.de',
    'tempmail.eu',
    'tempmail.it',
    'tempmail2.com',
    'tempmaildemo.com',
    'tempmailer.com',
    'tempmailer.de',
    'tempomail.fr',
    'temporarily.de',
    'temporarioemail.com.br',
    'temporaryemail.net',
    'temporaryemail.us',
    'temporaryforwarding.com',
    'temporaryinbox.com',
    'temporarymailaddress.com',
    'tempsky.com',
    'tempthe.net',
    'tempymail.com',
    'test.com',
    'thanksnospam.info',
    'thankyou2010.com',
    'thc.st',
    'thecloudindex.com',
    'thisisnotmyrealemail.com',
    'thismail.net',
    'thismail.ru',
    'throam.com',
    'throwam.com',
    'throwawayemailaddress.com',
    'throwawaymail.com',
    'tilien.com',
    'tittbit.in',
    'tizi.com',
    'tmail.ws',
    'tmailinator.com',
    'tmpeml.info',
    'toiea.com',
    'tokenmail.de',
    'toomail.biz',
    'topranklist.de',
    'tormail.net',
    'tormail.org',
    'tradermail.info',
    'trash-amil.com',
    'trash-mail.at',
    'trash-mail.cf',
    'trash-mail.com',
    'trash-mail.de',
    'trash-mail.ga',
    'trash-mail.gq',
    'trash-mail.ml',
    'trash-mail.tk',
    'trash-me.com',
    'trash2009.com',
    'trash2010.com',
    'trash2011.com',
    'trashdevil.com',
    'trashdevil.de',
    'trashemail.de',
    'trashmail.at',
    'trashmail.com',
    'trashmail.de',
    'trashmail.me',
    'trashmail.net',
    'trashmail.org',
    'trashmail.ws',
    'trashmailer.com',
    'trashymail.com',
    'trashymail.net',
    'trayna.com',
    'trbvm.com',
    'trialmail.de',
    'trickmail.net',
    'trillianpro.com',
    'tryalert.com',
    'turual.com',
    'twinmail.de',
    'twoweirdtricks.com',
    'tyldd.com',
    'ubismail.net',
    'uggsrock.com',
    'umail.net',
    'unlimit.com',
    'unmail.ru',
    'upliftnow.com',
    'uplipht.com',
    'uroid.com',
    'us.af',
    'valemail.net',
    'venompen.com',
    'vermutlich.net',
    'veryrealemail.com',
    'vidchart.com',
    'viditag.com',
    'viewcastmedia.com',
    'viewcastmedia.net',
    'viewcastmedia.org',
    'viralplays.com',
    'vmail.me',
    'voidbay.com',
    'vomoto.com',
    'vpn.st',
    'vsimcard.com',
    'vubby.com',
    'w3internet.co.uk',
    'walala.org',
    'walkmail.net',
    'watchever.biz',
    'webemail.me',
    'webm4il.info',
    'webuser.in',
    'wee.my',
    'weg-werf-email.de',
    'wegwerf-email-addressen.de',
    'wegwerf-email.at',
    'wegwerf-emails.de',
    'wegwerfadresse.de',
    'wegwerfemail.com',
    'wegwerfemail.de',
    'wegwerfmail.de',
    'wegwerfmail.info',
    'wegwerfmail.net',
    'wegwerfmail.org',
    'wem.com',
    'wetrainbayarea.com',
    'wetrainbayarea.org',
    'wifimaple.com',
    'wh4f.org',
    'whatiaas.com',
    'whatpaas.com',
    'whatsaas.com',
    'whopy.com',
    'whyspam.me',
    'wickmail.net',
    'wilemail.com',
    'willhackforfood.biz',
    'willselfdestruct.com',
    'winemaven.info',
    'wmail.cf',
    'writeme.com',
    'wronghead.com',
    'wuzup.net',
    'wuzupmail.net',
    'wwwnew.eu',
    'wzukltd.com',
    'xagloo.com',
    'xakw1.com',
    'xemaps.com',
    'xents.com',
    'xmaily.com',
    'xoxy.net',
    'xww.ro',
    'xyzfree.net',
    'yapped.net',
    'yep.it',
    'yogamaven.com',
    'yomail.info',
    'yopmail.com',
    'yopmail.fr',
    'yopmail.gq',
    'yopmail.net',
    'yopmail.org',
    'yoru-dea.com',
    'you-spam.com',
    'youmail.ga',
    'yourdomain.com',
    'ypmail.webarnak.fr.eu.org',
    'yuurok.com',
    'yyhmail.com',
    'z1p.biz',
    'za.com',
    'zebins.com',
    'zebins.eu',
    'zehnminuten.de',
    'zehnminutenmail.de',
    'zetmail.com',
    'zippymail.info',
    'zoaxe.com',
    'zoemail.com',
    'zoemail.net',
    'zoemail.org',
    'zomg.info',
    'zxcv.com',
    'zxcvbnm.com',
    'zzz.com',
]

# reCAPTCHA API
# NOTE: Using the recaptcha.net domain h/t https://github.com/google/recaptcha/issues/87#issuecomment-368252094
RECAPTCHA_SITE_KEY = None
RECAPTCHA_SECRET_KEY = None
RECAPTCHA_VERIFY_URL = 'https://recaptcha.net/recaptcha/api/siteverify'

# akismet spam check
AKISMET_APIKEY = None
AKISMET_ENABLED = False
DOMAIN_EXTRACTION_TIMEOUT = 10  # seconds

# OOPSpam options
OOPSPAM_APIKEY = None
OOPSPAM_SPAM_LEVEL = 3  # The minimum level (out of 6) that is flagged as spam.
OOPSPAM_CHECK_IP = True  # Whether OOPSpam checks IP addresses. When testing locally, turn this off
OOPSPAM_ENABLED = False

# spam options
SPAM_SERVICES_ENABLED = False
SPAM_CHECK_PUBLIC_ONLY = True
SPAM_ACCOUNT_SUSPENSION_ENABLED = False
SPAM_ACCOUNT_SUSPENSION_THRESHOLD = timedelta(hours=24)
SPAM_FLAGGED_MAKE_NODE_PRIVATE = False
SPAM_FLAGGED_REMOVE_FROM_SEARCH = False
SPAM_AUTOBAN_IP_BLOCK = True
SPAM_THROTTLE_AUTOBAN = True
SPAM_CREATION_THROTTLE_LIMIT = 5

# CEDAR API configs
CEDAR_API_HOST = ''
CEDAR_API_KEY = ''
CEDAR_HOME_FOLDER_ID = ''

# refresh campaign every 5 minutes
CAMPAIGN_REFRESH_THRESHOLD = 5 * 60  # 5 minutes in seconds


AWS_ACCESS_KEY_ID = None
AWS_SECRET_ACCESS_KEY = None

# sitemap default settings
SITEMAP_TO_S3 = False
SITEMAP_AWS_BUCKET = None
SITEMAP_URL_MAX = 25000
SITEMAP_INDEX_MAX = 50000
SITEMAP_STATIC_URLS = [
    OrderedDict([('loc', ''), ('changefreq', 'yearly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'preprints'), ('changefreq', 'yearly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'prereg'), ('changefreq', 'yearly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'meetings'), ('changefreq', 'yearly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'registries'), ('changefreq', 'yearly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'reviews'), ('changefreq', 'yearly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'explore/activity'), ('changefreq', 'weekly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'support'), ('changefreq', 'yearly'), ('priority', '0.5')]),
    OrderedDict([('loc', 'faq'), ('changefreq', 'yearly'), ('priority', '0.5')]),

]

SITEMAP_USER_CONFIG = OrderedDict([('loc', ''), ('changefreq', 'yearly'), ('priority', '0.5')])
SITEMAP_NODE_CONFIG = OrderedDict([('loc', ''), ('lastmod', ''), ('changefreq', 'monthly'), ('priority', '0.5')])
SITEMAP_PREPRINT_CONFIG = OrderedDict([('loc', ''), ('lastmod', ''), ('changefreq', 'yearly'), ('priority', '0.5')])
SITEMAP_PREPRINT_FILE_CONFIG = OrderedDict([('loc', ''), ('lastmod', ''), ('changefreq', 'yearly'), ('priority', '0.5')])

# For preventing indexing of QA nodes by Elastic and SHARE
DO_NOT_INDEX_LIST = {
    'tags': ['qatest', 'qa test'],
    'titles': ['Bulk stress 201', 'Bulk stress 202', 'OSF API Registration test'],
}

CUSTOM_CITATIONS = {
    'bluebook-law-review': 'bluebook',
    'bluebook2': 'bluebook',
    'bluebook-inline': 'bluebook'
}

#Email templates logo
OSF_LOGO = 'osf_logo'
OSF_PREPRINTS_LOGO = 'osf_preprints'
OSF_MEETINGS_LOGO = 'osf_meetings'
OSF_PREREG_LOGO = 'osf_prereg'
OSF_REGISTRIES_LOGO = 'osf_registries'
OSF_LOGO_LIST = [OSF_LOGO, OSF_PREPRINTS_LOGO, OSF_MEETINGS_LOGO, OSF_PREREG_LOGO, OSF_REGISTRIES_LOGO]

PRIVACY_POLICY_GITHUB_LINK = 'https://github.com/CenterForOpenScience/centerforopenscience.org/blob/master/PRIVACY_POLICY.md'
TERMS_POLICY_GITHUB_LINK = 'https://github.com/CenterForOpenScience/centerforopenscience.org/blob/master/TERMS_OF_USE.md'
FOOTER_LINKS = {
    'terms': 'https://osf.io/terms_of_use/',
    'privacyPolicy': 'https://osf.io/privacy_policy/',
    'cookies': 'https://osf.io/privacy_policy/#f-cookies',
    'cos': 'https://cos.io',
    'statusPage': 'https://status.cos.io/',
    'apiDocs': 'https://developer.osf.io/',
    'topGuidelines': 'http://cos.io/top/',
    'rpp': 'https://osf.io/ezcuj/wiki/home/',
    'rpcb': 'https://osf.io/e81xl/wiki/home/',
    'twitter': 'http://twitter.com/OSFramework',
    'facebook': 'https://www.facebook.com/CenterForOpenScience/',
    'googleGroup': 'https://groups.google.com/forum/#!forum/openscienceframework',
    'github': 'https://www.github.com/centerforopenscience',
}

CHRONOS_USE_FAKE_FILE = False
CHRONOS_FAKE_FILE_URL = ''
CHRONOS_USERNAME = os_env.get('CHRONOS_USERNAME', '')
CHRONOS_PASSWORD = os_env.get('CHRONOS_PASSWORD', '')
CHRONOS_API_KEY = os_env.get('CHRONOS_API_KEY', '')
CHRONOS_HOST = os_env.get('CHRONOS_HOST', 'https://sandbox.api.chronos-oa.com')
VERIFY_CHRONOS_SSL_CERT = not DEV_MODE
# Maximum minutes we allow ChronosSubmission status to be stale (only update when user is requesting it)
CHRONOS_SUBMISSION_UPDATE_TIME = timedelta(minutes=5)

DS_METRICS_OSF_TOKEN = None
DS_METRICS_BASE_FOLDER = None
REG_METRICS_OSF_TOKEN = None
REG_METRICS_BASE_FOLDER = None

STORAGE_WARNING_THRESHOLD = .9  # percent of maximum storage used before users get a warning message
STORAGE_LIMIT_PUBLIC = 50
STORAGE_LIMIT_PRIVATE = 5

GBs = 10 ** 9


#  Needs to be here so the enum can be used in the admin template
def forDjango(cls):
    cls.do_not_call_in_templates = True
    return cls

@forDjango
@enum.unique
class StorageLimits(enum.IntEnum):
    """
    Values here are in GBs
    """
    NOT_CALCULATED = 0
    DEFAULT = 1
    APPROACHING_PRIVATE = 2
    OVER_PRIVATE = 3
    APPROACHING_PUBLIC = 4
    OVER_PUBLIC = 5


    @classmethod
    def from_node_usage(cls,  usage_bytes, private_limit=None, public_limit=None):
        """ This should indicate if a node is at or over a certain storage threshold indicating a status."""

        public_limit = public_limit or STORAGE_LIMIT_PUBLIC
        private_limit = private_limit or STORAGE_LIMIT_PRIVATE

        if usage_bytes is None:
            return cls.NOT_CALCULATED
        if usage_bytes >= float(public_limit) * GBs:
            return cls.OVER_PUBLIC
        elif usage_bytes >= float(public_limit) * STORAGE_WARNING_THRESHOLD * GBs:
            return cls.APPROACHING_PUBLIC
        elif usage_bytes >= float(private_limit) * GBs:
            return cls.OVER_PRIVATE
        elif usage_bytes >= float(private_limit) * STORAGE_WARNING_THRESHOLD * GBs:
            return cls.APPROACHING_PRIVATE
        else:
            return cls.DEFAULT

STORAGE_USAGE_CACHE_TIMEOUT = 3600 * 24  # seconds in hour times hour (one day)
OSF_PIGEON_URL = os.environ.get('OSF_PIGEON_URL', None)
IA_ARCHIVE_ENABLED = bool(OSF_PIGEON_URL)
ID_VERSION = 'staging_v2'
IA_ROOT_COLLECTION = 'cos-dev-sandbox'
PIGEON_CALLBACK_BEARER_TOKEN = os.getenv('PIGEON_CALLBACK_BEARER_TOKEN')

PRODUCT_OWNER_EMAIL_ADDRESS = {}

CAS_LOG_LEVEL = 3  # ERROR

WAFFLE_VALUES_YAML = 'osf/features.yaml'
DEFAULT_DRAFT_NODE_TITLE = 'Untitled'
USE_COLOR = False

# path to newrelic.ini config file
# newrelic is only enabled when DEBUG_MODE is False
NEWRELIC_INI_PATH = None

TTL_CACHE_LIFETIME = 60 * 60 * 2  # 2 hours
