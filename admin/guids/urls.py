from django.urls import re_path
from admin.guids import views

app_name = 'admin'

urlpatterns = [
    re_path(r'^$', views.GuidSearchView.as_view(), name='search'),
    # version guids (abcde_v1) are matched too, so the detail view can explain why they are not supported
    re_path(r'^guids_list/$', views.GuidListView.as_view(), name='guids_list'),
    re_path(r'^(?P<guid>[a-z0-9]+(?:_v[0-9]+)?)/$', views.GuidDetailView.as_view(), name='detail'),
    re_path(r'^(?P<guid>[a-z0-9]+)/reassign/$', views.GuidReassignView.as_view(), name='reassign'),
    re_path(r'^(?P<guid>[a-z0-9]+)/redirect_url/$', views.GuidRedirectUrlView.as_view(), name='redirect_url'),
    re_path(r'^guid_bulk_update_redirect_url/$', views.GuidBulkUpdateRedirectUrl.as_view(), name='guid_bulk_update_redirect_url'),
    re_path(r'^guid_bulk_update_redirect_url/template/$', views.GuidBulkUpdateRedirectUrlTemplate.as_view(), name='guid_bulk_update_redirect_url_template'),
]
