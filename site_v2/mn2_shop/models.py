from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class ProductCategory(models.Model):
    slug = models.SlugField(max_length=100, unique=True)
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=240, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "name")
        verbose_name_plural = "product categories"

    def __str__(self):
        return self.name


class Product(models.Model):
    class ProductType(models.TextChoices):
        DIGITAL = "digital", "Digital"
        PHYSICAL = "physical", "Physical"

    slug = models.SlugField(max_length=180, unique=True)
    legacy_id = models.CharField(max_length=180, null=True, blank=True, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.ForeignKey(ProductCategory, on_delete=models.PROTECT, related_name="products")
    product_type = models.CharField(max_length=16, choices=ProductType.choices, default=ProductType.DIGITAL)
    icon = models.CharField(max_length=16, blank=True)
    price_points = models.DecimalField(
        max_digits=24,
        decimal_places=8,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    legacy_price = models.JSONField(default=dict, blank=True)
    delivery_metadata = models.JSONField(default=dict, blank=True)
    stock_quantity = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("category__sort_order", "category__name", "name")
        constraints = [
            models.CheckConstraint(
                condition=Q(price_points__gte=Decimal("0")) | Q(price_points__isnull=True),
                name="product_point_price_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(stock_quantity__gte=0) | Q(stock_quantity__isnull=True),
                name="product_stock_nonnegative",
            ),
        ]

    @property
    def purchasable_with_points(self):
        return self.is_active and self.price_points is not None

    def __str__(self):
        return self.name


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = "pending_payment", "Pending payment"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"
        REFUNDED = "refunded", "Refunded"

    class PaymentMethod(models.TextChoices):
        INTERNAL_POINTS = "internal_points", "Internal points"
        MN2_ONCHAIN = "mn2_onchain", "Masternoder2 (on-chain)"

    class FulfillmentStatus(models.TextChoices):
        PENDING = "pending", "Pending fulfillment"
        FULFILLED = "fulfilled", "Fulfilled"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="shop_orders")
    idempotency_key = models.UUIDField(unique=True)
    payment_method = models.CharField(
        max_length=24,
        choices=PaymentMethod.choices,
        default=PaymentMethod.INTERNAL_POINTS,
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PAID)
    fulfillment_status = models.CharField(
        max_length=16,
        choices=FulfillmentStatus.choices,
        default=FulfillmentStatus.PENDING,
    )
    total_points = models.DecimalField(max_digits=24, decimal_places=8, validators=[MinValueValidator(Decimal("0"))])
    shipping_full_name = models.CharField(max_length=120, blank=True)
    shipping_address1 = models.CharField(max_length=180, blank=True)
    shipping_address2 = models.CharField(max_length=180, blank=True)
    shipping_city = models.CharField(max_length=100, blank=True)
    shipping_postal_code = models.CharField(max_length=24, blank=True)
    shipping_country_code = models.CharField(max_length=2, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(condition=Q(total_points__gte=0), name="order_total_points_nonnegative"),
        ]

    def __str__(self):
        return f"Order {self.pk} for {self.user}"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_items")
    legacy_id_snapshot = models.CharField(max_length=180, blank=True)
    name_snapshot = models.CharField(max_length=200)
    product_type_snapshot = models.CharField(max_length=16, choices=Product.ProductType.choices)
    quantity = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    unit_price_points = models.DecimalField(
        max_digits=24,
        decimal_places=8,
        validators=[MinValueValidator(Decimal("0"))],
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("order", "product"), name="unique_product_per_order"),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="order_item_quantity_positive"),
            models.CheckConstraint(
                condition=Q(unit_price_points__gte=0),
                name="order_item_unit_price_nonnegative",
            ),
        ]

    @property
    def line_total(self):
        return self.unit_price_points * self.quantity


class UserProduct(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="product_entitlements")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="owners")
    quantity = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    last_order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="entitlements")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "product"), name="unique_user_product_entitlement"),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="user_product_quantity_positive"),
        ]

    def __str__(self):
        return f"{self.product} owned by {self.user}"
