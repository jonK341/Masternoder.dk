from django.contrib import admin

from .models import Generation, ModelPricing, PromptQuote


@admin.register(ModelPricing)
class ModelPricingAdmin(admin.ModelAdmin):
    list_display = ("model_name", "points_per_1k_tokens", "max_output_tokens", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("model_name",)


@admin.register(PromptQuote)
class PromptQuoteAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "model_name", "total_tokens", "cost_points", "status", "created_at")
    list_filter = ("status", "provider", "tokenizer")
    search_fields = ("user__username", "prompt_hash", "id")
    readonly_fields = tuple(field.name for field in PromptQuote._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Generation)
class GenerationAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "cost_points", "input_tokens", "output_tokens", "created_at")
    list_filter = ("status",)
    readonly_fields = tuple(field.name for field in Generation._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
