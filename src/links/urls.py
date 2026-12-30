from django.urls import path

from . import views

urlpatterns = [
    path("links/", views.dashboard_view, name="links"),
    path("links/<slug:code>/", views.link_stats_view, name="link_stats"),
    path("links/<slug:code>/qr.svg", views.link_qr_view, name="link_qr"),
    path("links/<slug:code>/delete/", views.link_delete_view, name="link_delete"),
    path("l/<slug:code>/", views.go_view, name="go"),
]
