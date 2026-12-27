from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from mn2_user_auth.models import BalanceTransaction, UserProfile

from .models import Order, Product, ProductCategory, UserProduct

User = get_user_model()


class ShopFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="shopper", password="a-strong-password-2026")
        self.profile = UserProfile.objects.create(user=self.user, internal_balance=Decimal("20.00000000"))
        self.category = ProductCategory.objects.create(slug="perks", name="Perks")
        self.product = Product.objects.create(
            slug="ai-credit",
            legacy_id="legacy-ai-credit",
            name="AI credit",
            description="One generation credit",
            category=self.category,
            price_points=Decimal("2.12345678"),
        )

    def add_product_to_cart(self, product=None, quantity=1):
        product = product or self.product
        return self.client.post(
            reverse("shop:cart_add", args=(product.slug,)),
            {"quantity": quantity},
        )

    def test_catalog_filters_category_and_detail_renders(self):
        other_category = ProductCategory.objects.create(slug="hosting", name="Hosting")
        Product.objects.create(
            slug="node-hosting",
            name="Node hosting",
            category=other_category,
            price_points=Decimal("5"),
        )

        response = self.client.get(reverse("shop:catalog"), {"category": "perks"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "AI credit")
        self.assertNotContains(response, "Node hosting")
        self.assertEqual(
            self.client.get(reverse("shop:product_detail", args=(self.product.slug,))).status_code,
            200,
        )

    def test_legacy_unpriced_product_cannot_be_checked_out(self):
        self.product.price_points = None
        self.product.save(update_fields=("price_points",))
        self.add_product_to_cart()
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": str(uuid4())},
        )

        self.assertRedirects(response, reverse("shop:cart"))
        self.assertFalse(Order.objects.exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("20.00000000"))

    def test_insufficient_balance_rolls_back_order_and_inventory(self):
        self.profile.internal_balance = Decimal("1.00000000")
        self.profile.save(update_fields=("internal_balance",))
        self.add_product_to_cart(quantity=2)
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": str(uuid4())},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(BalanceTransaction.objects.exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("1.00000000"))

    def test_checkout_debits_decimal_balance_and_grants_entitlement_once(self):
        self.add_product_to_cart(quantity=2)
        self.client.force_login(self.user)
        checkout_key = str(uuid4())
        payload = {"checkout_key": checkout_key}

        response = self.client.post(reverse("shop:checkout"), payload)

        order = Order.objects.get()
        self.assertRedirects(response, reverse("shop:order_detail", args=(order.pk,)))
        self.assertEqual(order.total_points, Decimal("4.24691356"))
        self.assertEqual(order.items.get().line_total, Decimal("4.24691356"))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("15.75308644"))
        self.assertEqual(BalanceTransaction.objects.filter(source="shop_checkout").count(), 1)
        entitlement = UserProduct.objects.get(user=self.user, product=self.product)
        self.assertEqual(entitlement.quantity, 2)

        replay = self.client.post(reverse("shop:checkout"), payload)

        self.assertRedirects(replay, reverse("shop:order_detail", args=(order.pk,)))
        self.assertEqual(Order.objects.count(), 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("15.75308644"))
        entitlement.refresh_from_db()
        self.assertEqual(entitlement.quantity, 2)

    def test_checkout_retry_key_cannot_be_reused_by_another_user(self):
        self.add_product_to_cart()
        self.client.force_login(self.user)
        checkout_key = str(uuid4())
        response = self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": checkout_key},
        )
        order = Order.objects.get()
        self.assertRedirects(response, reverse("shop:order_detail", args=(order.pk,)))

        other_user = User.objects.create_user(
            username="other-shopper",
            email="other-shopper@example.com",
            password="another-strong-password-2026",
        )
        self.client.force_login(other_user)
        replay = self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": checkout_key},
        )

        self.assertRedirects(replay, reverse("shop:cart"))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(
            self.client.get(reverse("shop:order_detail", args=(order.pk,))).status_code,
            404,
        )

    def test_physical_checkout_snapshots_address_and_decrements_stock(self):
        physical = Product.objects.create(
            slug="printed-sticker",
            name="Printed sticker",
            category=self.category,
            product_type=Product.ProductType.PHYSICAL,
            price_points=Decimal("1.25000000"),
            stock_quantity=3,
        )
        self.add_product_to_cart(physical, quantity=2)
        self.client.force_login(self.user)
        checkout_key = str(uuid4())

        response = self.client.post(
            reverse("shop:checkout"),
            {
                "checkout_key": checkout_key,
                "shipping_full_name": "Test Member",
                "shipping_address1": "1 Main Street",
                "shipping_city": "Copenhagen",
                "shipping_postal_code": "1000",
                "shipping_country_code": "dk",
            },
        )

        order = Order.objects.get()
        self.assertRedirects(response, reverse("shop:order_detail", args=(order.pk,)))
        self.assertEqual(order.shipping_country_code, "DK")
        self.assertEqual(order.shipping_address1, "1 Main Street")
        self.assertEqual(order.fulfillment_status, Order.FulfillmentStatus.PENDING)
        physical.refresh_from_db()
        self.assertEqual(physical.stock_quantity, 1)
