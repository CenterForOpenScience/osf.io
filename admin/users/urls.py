from django.urls import re_path

from . import views

app_name = 'admin'

urlpatterns = [
    re_path(r'^$', views.UserSearchView.as_view(), name='search'),
    re_path(r'^flagged_spam$', views.UserFlaggedSpamList.as_view(), name='flagged-spam'),
    re_path(r'^known_spam$', views.UserKnownSpamList.as_view(), name='known-spam'),
    re_path(r'^known_ham$', views.UserKnownHamList.as_view(), name='known-ham'),
    re_path(r'^search/(?P<name>.*)/$', views.UserSearchList.as_view(), name='search-list'),
    re_path(r'^(?P<guid>[a-z0-9]+)/$', views.UserView.as_view(), name='user'),
    re_path(r'^(?P<guid>[a-z0-9]+)/reset-password/$', views.ResetPasswordView.as_view(), name='reset-password'),
    re_path(r'^(?P<guid>[a-z0-9]+)/gdpr_delete/$', views.UserGDPRDeleteView.as_view(), name='GDPR-delete'),
    re_path(r'^(?P<guid>[a-z0-9]+)/disable_spam/$', views.UserConfirmSpamView.as_view(), name='confirm-spam'),
    re_path(r'^(?P<guid>[a-z0-9]+)/enable_ham/$', views.UserConfirmHamView.as_view(), name='confirm-ham'),
    re_path(r'^(?P<guid>[a-z0-9]+)/confirm_unflag/$', views.UserConfirmUnflagView.as_view(), name='confirm-unflag'),
    re_path(r'^(?P<guid>[a-z0-9]+)/reactivate/$', views.UserDisableView.as_view(), name='reactivate'),
    re_path(r'^(?P<guid>[a-z0-9]+)/disable/$', views.UserDisableView.as_view(), name='disable'),
    re_path(r'^(?P<guid>[a-z0-9]+)/get_claim_urls/$', views.GetUserClaimLinks.as_view(), name='get-claim-urls'),
    re_path(r'^(?P<guid>[a-z0-9]+)/two-factor/disable/$', views.User2FactorDeleteView.as_view(), name='remove2factor'),
    re_path(
        r'^(?P<guid>[a-z0-9]+)/external-identity/(?P<provider>[\w-]+)/(?P<external_id>[\w.:-]+)/remove/$',
        views.UserRemoveExternalIdentityView.as_view(),
        name='remove-external-identity',
    ),
    re_path(r'^(?P<guid>[a-z0-9]+)/system_tags/add/$', views.UserAddSystemTag.as_view(), name='add-system-tag'),
    re_path(r'^(?P<guid>[a-z0-9]+)/system_tags/(?P<tag_id>[a-z0-9]+)/remove/$', views.UserRemoveSystemTag.as_view(), name='remove-system-tag'),
    re_path(r'^(?P<guid>[a-z0-9]+)/add_email/$', views.UserAddEmailView.as_view(), name='add-email'),
    re_path(r'^(?P<guid>[a-z0-9]+)/get_confirmation/$', views.GetUserConfirmationLink.as_view(), name='get-confirmation'),
    re_path(r'^(?P<guid>[a-z0-9]+)/get_reset_password/$', views.GetPasswordResetLink.as_view(), name='get-reset-password'),
    re_path(r'^(?P<guid>[a-z0-9]+)/reindex_elastic_user/$', views.UserReindexElastic.as_view(),
        name='reindex-elastic-user'),
    re_path(r'^(?P<guid>[a-z0-9]+)/reindex_share_user/$', views.UserShareReindex.as_view(),
        name='reindex-share-user'),
    re_path(r'^(?P<guid>[a-z0-9]+)/reindex_share_user_content/$', views.UserShareReindexContent.as_view(),
        name='reindex-share-user-content'),
    re_path(r'^(?P<guid>[a-z0-9]+)/share_indexing/$', views.UserUpdateShareIndexing.as_view(),
        name='share-indexing'),
    re_path(r'^(?P<guid>[a-z0-9]+)/merge_accounts/$', views.UserMergeAccounts.as_view(), name='merge-accounts'),
    re_path(r'^(?P<guid>[a-z0-9]+)/draft_registrations/$', views.UserDraftRegistrationsList.as_view(), name='draft-registrations'),
    re_path(r'^(?P<guid>[a-z0-9]+)/affiliations/$', views.UserListAndAddAffiliations.as_view(), name='affiliations'),
    re_path(r'^(?P<guid>[a-z0-9]+)/remove_affiliations/$', views.UserRemoveAffiliations.as_view(), name='remove_affiliations'),
]
