from django.urls import path

from . import views

app_name = "game"

urlpatterns = [
    path("", views.game_page, name="page"),
    path("api/session/start/", views.start_session, name="start_session"),
    path("api/status/", views.status, name="status"),
    path("api/claim/", views.claim, name="claim"),
]
