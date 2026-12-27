from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from mn2_rpc.client import RPCUnavailable
from mn2_rpc.models import MN2Payment
from mn2_user_auth.models import UserProfile

from .models import Order, Product, ProductCategory, UserProduct

User = get_user_model()


@override_settings(
    MN2_PAYMENTS_ENABLED=True,
    POINTS_PER_MN2=Decimal("2"),
    MN2_REQUIRED_CONFIRMATIONS=2,
    MN2_PAYMENT_EXPIRY_MINUTES=30,
)
class OnchainShopPaymentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="chainbuyer", password="a-strong-password-2026")
        self.profile = UserProfile.objects.create(user=self.user, internal_balance=Decimal("10"))
        self.category = ProductCategory.objects.create(slug="onchain-perks", name="On-chain perks")
        self.product = Product.objects.create(
            slug="onchain-credit",
            name="On-chain credit",
            category=self.category,
            price_points=Decimal("2.12345678"),
        )
        self.client.force_login(self.user)
        self.client.post(reverse("shop:cart_add", args=(self.product.slug,)), {"quantity": 1})

    @patch("mn2_shop.payments.new_deposit_address", return_value="MN2testDepositAddress")
    def test_order_gets_unique_address_qr_and_fulfills_after_required_confirmations(self, new_address):
        response = self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": str(uuid4()), "payment_method": "mn2_onchain"},
        )

        order = Order.objects.get()
        payment = MN2Payment.objects.get(order=order)
        self.assertRedirects(response, reverse("shop:order_detail", args=(order.pk,)))
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(payment.amount_due, Decimal("1.06172839"))
        self.assertEqual(payment.address, "MN2testDepositAddress")
        self.assertEqual(payment.status, MN2Payment.Status.AWAITING_PAYMENT)
        self.assertFalse(UserProduct.objects.filter(user=self.user, product=self.product).exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("10"))
        detail = self.client.get(reverse("shop:order_detail", args=(order.pk,)))
        self.assertContains(detail, "data:image/svg+xml;base64,")

        with patch(
            "mn2_shop.payments.received_by_address",
            side_effect=(Decimal("1.06172839"), Decimal("1.06172839")),
        ) as received:
            verified = self.client.post(reverse("shop:verify_payment", args=(order.pk,)))
        self.assertRedirects(verified, reverse("shop:order_detail", args=(order.pk,)))
        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, MN2Payment.Status.CONFIRMED)
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.fulfillment_status, Order.FulfillmentStatus.FULFILLED)
        self.assertEqual(UserProduct.objects.get(user=self.user, product=self.product).quantity, 1)
        self.assertEqual(received.call_args_list[0].args, ("MN2testDepositAddress", 0))
        self.assertEqual(received.call_args_list[1].args, ("MN2testDepositAddress", 2))

    @patch("mn2_shop.payments.new_deposit_address", return_value="MN2partialAddress")
    @patch("mn2_shop.payments.received_by_address", side_effect=(Decimal("0.5"), Decimal("0.1")))
    def test_partial_payment_does_not_mark_order_paid(self, received, new_address):
        self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": str(uuid4()), "payment_method": "mn2_onchain"},
        )
        order = Order.objects.get()

        self.client.post(reverse("shop:verify_payment", args=(order.pk,)))

        payment = MN2Payment.objects.get(order=order)
        order.refresh_from_db()
        self.assertEqual(payment.status, MN2Payment.Status.PARTIAL)
        self.assertEqual(payment.received_amount, Decimal("0.5"))
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertFalse(UserProduct.objects.filter(user=self.user, product=self.product).exists())

    @patch("mn2_shop.payments.new_deposit_address", return_value="MN2reorgAddress")
    def test_confirmed_payment_reorg_is_flagged_without_duplicate_fulfillment(self, new_address):
        self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": str(uuid4()), "payment_method": "mn2_onchain"},
        )
        order = Order.objects.get()
        payment = MN2Payment.objects.get(order=order)

        with patch(
            "mn2_shop.payments.received_by_address",
            side_effect=(payment.amount_due, payment.amount_due),
        ):
            self.client.post(reverse("shop:verify_payment", args=(order.pk,)))
        with patch(
            "mn2_shop.payments.received_by_address",
            side_effect=(Decimal("0"), Decimal("0")),
        ):
            self.client.post(reverse("shop:verify_payment", args=(order.pk,)))

        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, MN2Payment.Status.REORGED)
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(UserProduct.objects.get(user=self.user, product=self.product).quantity, 1)

    @patch("mn2_shop.payments.new_deposit_address", return_value="MN2offlineCheck")
    def test_rpc_offline_during_payment_check_leaves_payment_unchanged(self, new_address):
        self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": str(uuid4()), "payment_method": "mn2_onchain"},
        )
        order = Order.objects.get()
        payment = MN2Payment.objects.get(order=order)

        with patch("mn2_shop.payments.received_by_address", side_effect=RPCUnavailable("offline")):
            response = self.client.post(reverse("shop:verify_payment", args=(order.pk,)))

        self.assertRedirects(response, reverse("shop:order_detail", args=(order.pk,)))
        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, MN2Payment.Status.AWAITING_PAYMENT)
        self.assertIsNone(payment.last_checked_at)
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)

    @patch("mn2_shop.payments.new_deposit_address", side_effect=RPCUnavailable("offline"))
    def test_address_rpc_failure_cancels_order_without_debit(self, new_address):
        response = self.client.post(
            reverse("shop:checkout"),
            {"checkout_key": str(uuid4()), "payment_method": "mn2_onchain"},
        )

        order = Order.objects.get()
        payment = MN2Payment.objects.get(order=order)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(payment.status, MN2Payment.Status.ERROR)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("10"))
