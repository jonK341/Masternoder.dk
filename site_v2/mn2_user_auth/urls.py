from django.urls import path

from .views import SiteLoginView, SiteLogoutView, profile, register

urlpatterns = [
    path("register/", register, name="register"),
    path("login/", SiteLoginView.as_view(), name="login"),
    path("logout/", SiteLogoutView.as_view(), name="logout"),
    path("profile/", profile, name="profile"),
]
