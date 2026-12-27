from django.contrib import admin
from django.urls import include, path

from .views import home

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("mn2_user_auth.urls")),
    path("shop/", include("mn2_shop.urls")),
    path("game/", include("mn2_game.urls")),
    path("ai-tools/", include("mn2_ai_tools.urls")),
    path("rpc/", include("mn2_rpc.urls")),
    path("", home, name="home"),
]
