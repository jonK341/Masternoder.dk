from django.contrib import admin

from .models import Order, OrderItem, Product, ProductCategory, UserProduct


@admin.register(ProductCategory)
class ProductCategoryAdmin(admin.ModelAdmin):
    prepopulated_fields = {"slug": ("name",)}
    list_display = ("name", "slug", "sort_order")
    search_fields = ("name", "slug")


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "product_type", "price_points", "stock_quantity", "is_active")
    list_filter = ("category", "product_type", "is_active")
    search_fields = ("name", "slug", "legacy_id")
    readonly_fields = ("legacy_id", "legacy_price", "delivery_metadata", "created_at", "updated_at")


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    readonly_fields = tuple(field.name for field in OrderItem._meta.fields)
    fields = ("product", "legacy_id_snapshot", "name_snapshot", "quantity", "unit_price_points")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "status", "fulfillment_status", "total_points", "created_at")
    list_filter = ("status", "fulfillment_status", "payment_method")
    list_select_related = ("user",)
    search_fields = ("user__username", "idempotency_key")
    readonly_fields = tuple(field.name for field in Order._meta.fields)
    inlines = (OrderItemInline,)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(UserProduct)
class UserProductAdmin(admin.ModelAdmin):
    list_display = ("user", "product", "quantity", "last_order", "updated_at")
    list_select_related = ("user", "product", "last_order")
    search_fields = ("user__username", "product__name", "product__legacy_id")
    readonly_fields = tuple(field.name for field in UserProduct._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
