from django.urls import path

from . import views

app_name = "watch"

urlpatterns = [
    path("", views.index, name="index"),
    path("confirm/<str:token>/", views.confirm, name="confirm"),
    path("unsubscribe/<str:token>/", views.unsubscribe, name="unsubscribe"),
    path("refresh/", views.refresh, name="refresh"),
    path("<str:state>/map.svg", views.state_map_svg, name="state_map"),
    path("<str:state>/areas.geojson", views.state_geojson, name="state_geojson"),
    path("<str:state>/", views.state_detail, name="state"),
]
