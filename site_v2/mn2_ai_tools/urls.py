from django.urls import path

from . import views

app_name = "ai_tools"

urlpatterns = [
    path("", views.prompt_page, name="page"),
    path("api/quote/", views.quote, name="quote"),
    path("api/generate/", views.generate, name="generate"),
]
