from django.urls import path

from . import views

app_name = "watch"

urlpatterns = [
    path("", views.index, name="index"),
    path("confirm/<str:token>/", views.confirm, name="confirm"),
    path("unsubscribe/<str:token>/", views.unsubscribe, name="unsubscribe"),
    path("<str:state>/", views.state_detail, name="state"),
]
