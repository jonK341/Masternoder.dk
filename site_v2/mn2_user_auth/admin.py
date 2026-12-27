from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    Badge,
    BalanceTransaction,
    SocialSkill,
    User,
    UserBadge,
    UserProfile,
    UserSocialSkill,
)


@admin.register(User)
class SiteUserAdmin(UserAdmin):
    add_fieldsets = UserAdmin.add_fieldsets + (("Contact", {"fields": ("email",)}),)
    list_display = ("username", "email", "is_staff", "is_active")
    search_fields = ("username", "email")


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "display_name", "internal_balance", "xp", "referral_code", "referred_by")
    search_fields = ("user__username", "user__email", "display_name", "referral_code")
    readonly_fields = ("internal_balance", "referral_code", "created_at", "updated_at")


@admin.register(Badge)
class BadgeAdmin(admin.ModelAdmin):
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ("name", "slug")


@admin.register(SocialSkill)
class SocialSkillAdmin(admin.ModelAdmin):
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ("name", "slug")


@admin.register(UserBadge)
class UserBadgeAdmin(admin.ModelAdmin):
    list_display = ("profile", "badge", "source", "awarded_at")
    list_select_related = ("profile__user", "badge")
    search_fields = ("profile__user__username", "badge__name", "source")


@admin.register(UserSocialSkill)
class UserSocialSkillAdmin(admin.ModelAdmin):
    list_display = ("profile", "skill", "xp", "updated_at")
    list_select_related = ("profile__user", "skill")
    search_fields = ("profile__user__username", "skill__name")


@admin.register(BalanceTransaction)
class BalanceTransactionAdmin(admin.ModelAdmin):
    list_display = ("profile", "amount", "balance_before", "balance_after", "source", "reference", "created_at")
    list_select_related = ("profile__user",)
    search_fields = ("profile__user__username", "reference", "source")
    readonly_fields = tuple(field.name for field in BalanceTransaction._meta.fields)
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
