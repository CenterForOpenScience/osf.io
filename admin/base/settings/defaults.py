"""
Django settings for the admin project.
"""

from django.contrib import messages
from api.base.settings import *  # noqa
# TODO ALL SETTINGS FROM API WILL BE IMPORTED AND WILL NEED TO BE OVERRIDDEN
# TODO THIS IS A STEP TOWARD INTEGRATING ADMIN & API INTO ONE PROJECT

# import local  # Build own local.py (used with postgres)

# TODO - remove duplicated items, as this is now using settings from the API

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/1.8/howto/deployment/checklist/

# from the OSF settings
# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = osf_settings.SECRET_KEY


# Don't allow migrations
DATABASE_ROUTERS = ['admin.base.db.router.NoMigrationRouter']

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = osf_settings.DEBUG_MODE
DEBUG_PROPAGATE_EXCEPTIONS = True


# session:
SESSION_COOKIE_NAME = 'admin'
SESSION_COOKIE_SECURE = osf_settings.SESSION_COOKIE_SECURE
SESSION_COOKIE_HTTPONLY = osf_settings.SESSION_COOKIE_HTTPONLY

# csrf:
CSRF_COOKIE_NAME = 'admin-csrf'
CSRF_COOKIE_SECURE = osf_settings.SESSION_COOKIE_SECURE
CSRF_COOKIE_HTTPONLY = True

ALLOWED_HOSTS = [
    '.osf.io'
]

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {
            'min_length': 5,
        }
    },
]

USE_L10N = False

# Email settings. Account created for testing. Password shouldn't be hardcoded
EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

# SendGrid Email Settings - Using OSF credentials.
# Add settings references to local.py

EMAIL_HOST = osf_settings.MAIL_SERVER
EMAIL_HOST_USER = osf_settings.MAIL_USERNAME
EMAIL_HOST_PASSWORD = osf_settings.MAIL_PASSWORD
EMAIL_PORT = 587
EMAIL_USE_TLS = True

# Application definition

INSTALLED_APPS = (
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.messages',
    'django.contrib.sessions',
    'django.contrib.staticfiles',

    # 3rd party
    'django_celery_beat',
    'django_celery_results',
    'dj_control_room_base',
    'dj_celery_panel',
    'webpack_loader',
    'guardian',
    'waffle',
    'elasticsearch_metrics.apps.ElasticsearchMetricsConfig',
    'rangefilter',

    # OSF
    'osf',

    # Addons: the same as in the API settings (INSTALLED_APPS from the star import above) that the Celery
    # worker runs with, so admin can import every task module in CeleryConfig.imports
    *(app for app in INSTALLED_APPS if app.startswith('addons.')),

    # Internal apps
    'admin.common_auth',
    'admin.base',
    'admin.comments',
    'admin.metrics',
    'admin.nodes',
    'admin.users',
    'admin.meetings',
    'admin.institutions',
    'admin.preprint_providers',

)

DJ_CELERY_PANEL_SETTINGS = {
    'queues_backend': 'admin.base.celery_panel.RoutedTasksQueuesBackend',
    # Superusers always have access; users in these groups must also be staff
    'ALLOWED_GROUPS': ['osf_admin', 'celery_panel'],
}

# Admin shares the database with the API but does not manage migrations.
# Addons are installed in admin to allow dj-celery-panel to import their tasks.
# Disable addon migrations as they depend on the disabled OSF migrations.
MIGRATION_MODULES = {
    'osf': None,
    'reviews': None,
    **{app.replace('.', '_'): None for app in INSTALLED_APPS if app.startswith('addons.')},
}

USE_TZ = True
TIME_ZONE = 'UTC'

# local development using https
if osf_settings.SECURE_MODE and osf_settings.DEBUG_MODE:
    INSTALLED_APPS += ('sslserver',)

# Custom user model (extends AbstractBaseUser)
AUTH_USER_MODEL = 'osf.OSFUser'

# Settings related to CORS Headers addon: allow API to receive authenticated requests from OSF
# CORS plugin only matches based on "netloc" part of URL, so as workaround we add that to the list
CORS_ORIGIN_ALLOW_ALL = False
CORS_ORIGIN_WHITELIST = (
    osf_settings.DOMAIN.rstrip('/'),
)
CORS_ALLOW_CREDENTIALS = True

MIDDLEWARE = (
    # TokuMX transaction support
    # Needs to go before CommonMiddleware, so that transactions are always started,
    # even in the event of a redirect. CommonMiddleware may cause other middlewares'
    # process_request to be skipped, e.g. when a trailing slash is omitted
    'api.base.middleware.DjangoGlobalMiddleware',
    'api.base.middleware.CeleryTaskMiddleware',
    'api.base.middleware.PostcommitTaskMiddleware',

    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'admin.base.middleware.AdminLoginRequiredMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'waffle.middleware.WaffleMiddleware',
)

MESSAGE_TAGS = {
    messages.SUCCESS: 'text-success',
    messages.ERROR: 'text-danger',
    messages.WARNING: 'text-warning',
}

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        }
    }]

ROOT_URLCONF = 'admin.base.urls'
WSGI_APPLICATION = 'admin.base.wsgi.application'
ADMIN_BASE = ''
STATIC_URL = '/static/'
LOGIN_URL = 'account/login/'
LOGIN_REDIRECT_URL = ADMIN_BASE

# Cache used for login rate limit
LOGIN_RATE_LIMIT_CACHE = 'redis'
# Rate limit window in seconds.
LOGIN_RATE_LIMIT_WINDOW = 15 * 60
# Failed password login attempt allowed per window
LOGIN_RATE_LIMIT = 50
# Email address to which we send notifications when rate limit is reached.
LOGIN_RATE_LIMIT_NOTIFY_EMAIL = ''

STATIC_ROOT = os.path.join(os.path.dirname(BASE_DIR), 'static_root')

STATICFILES_DIRS = (
    os.path.join(BASE_DIR, 'static'),
    os.path.join(BASE_DIR, '../website/static'),
)

LANGUAGE_CODE = 'en-us'

WEBPACK_LOADER = {
    'DEFAULT': {
        'BUNDLE_DIR_NAME': 'public/js/',
        'STATS_FILE': os.path.join(BASE_DIR, 'webpack-stats.json'),
    }
}

TEST_RUNNER = 'django_nose.NoseTestSuiteRunner'
NOSE_ARGS = ['--verbosity=2']


# Set in local.py
DESK_KEY = ''
DESK_KEY_SECRET = ''

TINYMCE_APIKEY = ''
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'

SHARE_URL = osf_settings.SHARE_URL
API_DOMAIN = osf_settings.API_DOMAIN

if DEBUG:
    INSTALLED_APPS += ('debug_toolbar', 'nplusone.ext.django',)
    MIDDLEWARE += ('debug_toolbar.middleware.DebugToolbarMiddleware', 'nplusone.ext.django.NPlusOneMiddleware',)
    DEBUG_TOOLBAR_CONFIG = {
        'SHOW_TOOLBAR_CALLBACK': lambda _: True,
        'DISABLE_PANELS': {
            'debug_toolbar.panels.templates.TemplatesPanel',
            'debug_toolbar.panels.redirects.RedirectsPanel'
        }
    }

# If set to True, automated tests with extra queries will fail.
NPLUSONE_RAISE = False

# Temporarily disabled: the guid remove/reassign buttons are hidden and the reassign endpoint refuses requests.
# The guid lookup/detail pages stay available.
GUID_REASSIGN_ENABLED = False
