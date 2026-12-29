from django.conf.urls import include
from django.urls import re_path
from django.contrib import admin
from admin.base.settings import ADMIN_BASE, DEBUG
from admin.base import celery_panel, views
from admin.common_auth.views import LoginView

base_pattern = f'^{ADMIN_BASE}'

# Route Django admin's login through our LoginView so it enforces two-factor auth
admin.site.login = LoginView.as_view()

urlpatterns = [
    ### ADMIN ###
    re_path(
        base_pattern,
        include([
            re_path(r'^$', views.home, name='home'),
            re_path(r'^unprotected_views/$', views.unprotected_views, name='unprotected_views'),
            re_path(r'^middleware_check/$', views.admin_auth_middleware_check, name='middleware_check'),
            re_path(r'^admin/dj-celery-panel/$', celery_panel.overview),
            re_path(r'^admin/dj-celery-panel/celery_stress_test/$', celery_panel.celery_stress_suites, name='celery_stress_test'),
            re_path(r'^admin/dj-celery-panel/celery_stress_test/sync-overdue/$', celery_panel.celery_stress_suites_sync_overdue, name='celery_stress_suites_sync_overdue'),
            re_path(r'^admin/dj-celery-panel/celery_stress_test/new/$', celery_panel.celery_stress_test_view, name='celery_stress_test_new'),
            re_path(r'^admin/dj-celery-panel/celery_stress_test/(?P<suite_id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/$', celery_panel.celery_stress_suite_detail, name='celery_stress_suite_detail'),
            re_path(r'^admin/dj-celery-panel/celery_stress_test/(?P<suite_id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/cancel/$', celery_panel.celery_stress_suite_cancel, name='celery_stress_suite_cancel'),
            re_path(r'^admin/dj-celery-panel/', include('dj_celery_panel.urls')),
            re_path(r'^admin/', admin.site.urls),
            re_path(r'^provider_asset_files/', include('admin.provider_asset_files.urls', namespace='provider_asset_files')),
            re_path(r'^institution_asset_files/', include('admin.institution_asset_files.urls', namespace='institution_asset_files')),
            re_path(r'^banners/', include('admin.banners.urls', namespace='banners')),
            re_path(r'^brands/', include('admin.brands.urls', namespace='brands')),
            re_path(r'^comments/', include('admin.comments.urls', namespace='comments')),
            re_path(r'^institutions/', include('admin.institutions.urls', namespace='institutions')),
            re_path(r'^preprint_providers/', include('admin.preprint_providers.urls', namespace='preprint_providers')),
            re_path(r'^collection_providers/', include('admin.collection_providers.urls', namespace='collection_providers')),
            re_path(r'^registration_providers/', include('admin.registration_providers.urls', namespace='registration_providers')),
            re_path(r'^account/', include('admin.common_auth.urls', namespace='auth')),
            re_path(r'^nodes/', include('admin.nodes.urls', namespace='nodes')),
            re_path(r'^preprints/', include('admin.preprints.urls', namespace='preprints')),
            re_path(r'^subjects/', include('admin.subjects.urls', namespace='subjects')),
            re_path(r'^users/', include('admin.users.urls', namespace='users')),
            re_path(r'^maintenance/', include('admin.maintenance.urls', namespace='maintenance')),
            re_path(r'^meetings/', include('admin.meetings.urls', namespace='meetings')),
            re_path(r'^metrics/', include('admin.metrics.urls', namespace='metrics')),
            re_path(r'^management/', include('admin.management.urls', namespace='management')),
            re_path(r'^internet_archive/', include('admin.internet_archive.urls', namespace='internet_archive')),
            re_path(r'^schema_responses/', include('admin.schema_responses.urls', namespace='schema_responses')),
            re_path(r'^registration_schemas/', include('admin.registration_schemas.urls', namespace='registration_schemas')),
            re_path(r'^cedar_metadata_templates/', include('admin.cedar.urls', namespace='cedar_metadata_templates')),
            re_path(r'^draft_registrations/', include('admin.draft_registrations.urls', namespace='draft_registrations')),
            re_path(r'^files/', include('admin.files.urls', namespace='files')),
            re_path(r'^share_reindex/', include('admin.share_reindex.urls', namespace='share_reindex')),
            re_path(r'^guids/', include('admin.guids.urls', namespace='guids')),
            re_path(r'^admin_log/', include('admin.admin_log.urls', namespace='admin_log')),
            re_path(r'^notifications/', include('admin.notifications.urls', namespace='notifications')),
        ]),
    ),
]

if DEBUG:
    import debug_toolbar

    urlpatterns += [
        re_path(r'^__debug__/', include(debug_toolbar.urls)),
    ]

admin.site.site_header = 'OSF-Admin administration'
