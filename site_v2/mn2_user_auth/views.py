from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.db import transaction
from django.db.utils import IntegrityError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .forms import RegistrationForm
from .models import UserBadge, UserProfile, UserSocialSkill


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("profile")

    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                UserProfile.objects.create(
                    user=user,
                    referred_by=form.referrer_profile,
                )
        except IntegrityError:
            form.add_error(None, "That username or email is already registered.")
            return render(request, "accounts/register.html", {"form": form})
        login(request, user)
        return redirect("profile")
    return render(request, "accounts/register.html", {"form": form})


class SiteLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True


class SiteLogoutView(LogoutView):
    http_method_names = ["post", "options"]


@login_required
def profile(request):
    user_profile, _ = UserProfile.objects.get_or_create(user=request.user)
    return render(
        request,
        "accounts/profile.html",
        {
            "profile": user_profile,
            "badges": UserBadge.objects.filter(profile=user_profile).select_related("badge"),
            "social_skills": UserSocialSkill.objects.filter(profile=user_profile).select_related("skill"),
            "referral_count": user_profile.referred_profiles.count(),
        },
    )
