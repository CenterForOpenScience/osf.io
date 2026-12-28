from django.urls import re_path

from admin.management import views

app_name = 'admin'

urlpatterns = [
    re_path(r'^$', views.ManagementCommands.as_view(), name='commands'),
    re_path(r'^waffle_flag', views.WaffleFlag.as_view(), name='waffle_flag'),
    re_path(r'^update_registration_schemas',
        views.UpdateRegistrationSchemas.as_view(),
        name='update_registration_schemas'),
    re_path(r'^get_spam_csv', views.GetSpamDataCSV.as_view(), name='get_spam_csv'),
    re_path(r'^ban_spam_regex', views.BanSpamByRegex.as_view(), name='ban_spam_regex'),
    re_path(r'^daily_reporters_go', views.DailyReportersGo.as_view(), name='daily_reporters_go'),
    re_path(r'^monthly_reporters_go', views.MonthlyReportersGo.as_view(), name='monthly_reporters_go'),
    re_path(r'^ingest_cedar_metadata_templates', views.IngestCedarMetadataTemplates.as_view(), name='ingest_cedar_metadata_templates'),
    re_path(r'^bulk_resync', views.BulkResync.as_view(), name='bulk-resync'),
    re_path(r'^empty_metadata_dataarchive_registration_bulk_resync', views.EmptyMetadataDataarchiveRegistrationBulkResync.as_view(),
            name='empty-metadata-dataarchive-registration-bulk-resync'),
    re_path(r'^sync_notification_templates', views.SyncNotificationTemplates.as_view(),
            name='sync_notification_templates'),
    re_path(r'^remove_orcid_from_user_social', views.RemoveOrcidFromUserSocial.as_view(),
            name='remove_orcid_from_user_social'),
    re_path(r'^migrate_funder_names_to_ror', views.MigrateFunderNamesToRor.as_view(),
            name='migrate_funder_names_to_ror'),
    re_path(r'^stuck_registration_report', views.StuckRegistrationReport.as_view(),
            name='stuck_registration_report'),
    re_path(r'^reject_pending_collection_submissions', views.RejectPendingCollectionSubmissions.as_view(),
            name='reject_pending_collection_submissions'),
    re_path(r'^reject_pending_node_requests', views.RejectPendingNodeRequests.as_view(),
            name='reject_pending_node_requests'),
    re_path(r'^fix_restored_trashed_files', views.FixRestoredTrashedFiles.as_view(),
            name='fix_restored_trashed_files'),
    re_path(r'^generate_api_permissions_report', views.GenerateAPIPermissionsReport.as_view(),
            name='generate_api_permissions_report'),
]
