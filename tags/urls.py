from django.urls import path

from . import views

app_name = "tags"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("upload/", views.upload, name="upload"),
    path("log/", views.log, name="log"),
    path("batch/<str:batch>/", views.batch_detail, name="batch"),
    path("tags/<int:pk>/", views.scan_detail, name="scan"),
    path("tags/<int:pk>/status/", views.scan_status, name="scan_status"),
    path("tags/<int:pk>/photo/", views.scan_photo, name="scan_photo"),
    path("tags/<int:pk>/emptied/", views.mark_emptied, name="mark_emptied"),
    path("tags/<int:pk>/movements/", views.movement_add, name="movement_add"),
    path("tags/<int:pk>/movements/<int:movement_pk>/delete/", views.movement_delete, name="movement_delete"),
]
