from django.contrib import admin

# Register your models here.
from django.contrib import admin

from .models import MN2Payment, WithdrawalRequest


@admin.register(MN2Payment)
class MN2PaymentAdmin(admin.ModelAdmin):
    list_display = ("order", "address", "amount_due", "confirmed_amount", "status", "expires_at")
    list_filter = ("status",)
    search_fields = ("address", "order__id")
    readonly_fields = tuple(field.name for field in MN2Payment._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WithdrawalRequest)
class WithdrawalRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "profile", "amount_mn2", "status", "approval_required", "created_at")
    list_filter = ("status", "approval_required")
    search_fields = ("profile__user__username", "destination_address", "txid")
    readonly_fields = tuple(field.name for field in WithdrawalRequest._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
