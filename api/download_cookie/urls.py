from django.urls import re_path

from api.download_cookie import views

app_name = 'osf'

urlpatterns = [
    re_path(r'^$', views.DownloadCookie.as_view(), name=views.DownloadCookie.view_name),
]
