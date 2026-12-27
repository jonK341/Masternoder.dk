from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from mn2_rpc.client import RPCUnavailable
from mn2_user_auth.models import BalanceTransaction, UserProfile

from .models import WithdrawalRequest

User = get_user_model()


@override_settings(
    MN2_WITHDRAWALS_ENABLED=True,
    POINTS_PER_MN2=Decimal("2"),
    MN2_MIN_WITHDRAWAL=Decimal("1"),
    MN2_DAILY_WITHDRAWAL_LIMIT=Decimal("100"),
    MN2_LARGE_WITHDRAWAL_THRESHOLD=Decimal("25"),
    MN2_WITHDRAWAL_COOLDOWN_SECONDS=60,
)
class WithdrawalFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="withdrawer", password="a-strong-password-2026")
        self.profile = UserProfile.objects.create(user=self.user, internal_balance=Decimal("100"))
        self.client.force_login(self.user)

    @override_settings(MN2_WITHDRAWALS_ENABLED=False)
    def test_withdrawal_page_renders_disabled_when_wallet_toggle_is_off(self):
        response = self.client.get(reverse("rpc:withdrawals"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wallet withdrawals are currently disabled")

    def payload(self, *, amount="5", address="MN2validAddress", key=None):
        return {
            "amount_mn2": amount,
            "destination_address": address,
            "idempotency_key": str(key or uuid4()),
        }

    @patch("mn2_rpc.transactions.validate_address", return_value=True)
    @patch("mn2_rpc.transactions.send_to_address", return_value="tx-123")
    def test_withdrawal_debits_exact_points_and_sends_only_after_reservation(self, send, validate):
        response = self.client.post(reverse("rpc:withdrawals"), self.payload())

        withdrawal = WithdrawalRequest.objects.get()
        self.assertRedirects(response, reverse("rpc:withdrawals"))
        self.assertEqual(withdrawal.status, WithdrawalRequest.Status.SENT)
        self.assertEqual(withdrawal.amount_points, Decimal("10.00000000"))
        self.assertEqual(withdrawal.txid, "tx-123")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("90.00000000"))
        self.assertEqual(BalanceTransaction.objects.get(source="mn2_withdrawal").amount, Decimal("-10.00000000"))
        validate.assert_called_once_with("MN2validAddress")
        send.assert_called_once()

    @patch("mn2_rpc.transactions.validate_address", return_value=True)
    @patch("mn2_rpc.transactions.send_to_address", return_value="tx-repeat")
    def test_idempotent_request_replay_does_not_broadcast_twice(self, send, validate):
        key = uuid4()
        payload = self.payload(key=key)
        self.client.post(reverse("rpc:withdrawals"), payload)
        self.client.post(reverse("rpc:withdrawals"), payload)

        self.assertEqual(WithdrawalRequest.objects.count(), 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("90.00000000"))
        validate.assert_called_once()
        send.assert_called_once()

    @patch("mn2_rpc.transactions.validate_address", return_value=False)
    @patch("mn2_rpc.transactions.send_to_address")
    def test_invalid_address_does_not_create_or_debit_request(self, send, validate):
        response = self.client.post(reverse("rpc:withdrawals"), self.payload())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "destination wallet address is invalid")
        self.assertFalse(WithdrawalRequest.objects.exists())
        self.assertFalse(BalanceTransaction.objects.exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("100"))
        send.assert_not_called()

    @patch("mn2_rpc.transactions.validate_address", return_value=True)
    @patch("mn2_rpc.transactions.send_to_address")
    def test_insufficient_balance_prevents_withdrawal_and_rpc_send(self, send, validate):
        self.profile.internal_balance = Decimal("5")
        self.profile.save(update_fields=("internal_balance",))

        response = self.client.post(reverse("rpc:withdrawals"), self.payload())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Insufficient internal points")
        self.assertFalse(WithdrawalRequest.objects.exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("5"))
        send.assert_not_called()

    @patch("mn2_rpc.transactions.validate_address", side_effect=RPCUnavailable("offline"))
    @patch("mn2_rpc.transactions.send_to_address")
    def test_rpc_offline_during_address_validation_does_not_reserve_points(self, send, validate):
        response = self.client.post(reverse("rpc:withdrawals"), self.payload())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "daemon is unavailable")
        self.assertFalse(WithdrawalRequest.objects.exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("100"))
        send.assert_not_called()

    @patch("mn2_rpc.transactions.validate_address", return_value=True)
    @patch("mn2_rpc.transactions.send_to_address", side_effect=RPCUnavailable("connection lost after send"))
    def test_uncertain_send_failure_keeps_debit_reserved_for_reconciliation(self, send, validate):
        self.client.post(reverse("rpc:withdrawals"), self.payload())

        withdrawal = WithdrawalRequest.objects.get()
        self.assertEqual(withdrawal.status, WithdrawalRequest.Status.UNKNOWN)
        self.assertEqual(withdrawal.error_code, "rpc_outcome_unknown")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("90.00000000"))
        self.assertEqual(BalanceTransaction.objects.filter(source="mn2_withdrawal").count(), 1)

    @patch("mn2_rpc.transactions.validate_address", return_value=True)
    @patch("mn2_rpc.transactions.send_to_address", return_value="large-tx")
    def test_large_withdrawal_requires_staff_approval_before_send(self, send, validate):
        response = self.client.post(
            reverse("rpc:withdrawals"),
            self.payload(amount="25"),
        )
        withdrawal = WithdrawalRequest.objects.get()

        self.assertRedirects(response, reverse("rpc:withdrawals"))
        self.assertEqual(withdrawal.status, WithdrawalRequest.Status.PENDING_APPROVAL)
        self.assertTrue(withdrawal.approval_required)
        send.assert_not_called()

        staff = User.objects.create_superuser(
            username="walletadmin",
            email="walletadmin@example.com",
            password="a-strong-password-2026",
        )
        self.client.force_login(staff)
        response = self.client.post(
            reverse("rpc:approve_withdrawal", args=(withdrawal.pk,)),
        )

        self.assertEqual(response.status_code, 302)
        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, WithdrawalRequest.Status.SENT)
        self.assertEqual(withdrawal.approved_by, staff)
        send.assert_called_once()

    @patch("mn2_rpc.transactions.validate_address", return_value=True)
    @patch("mn2_rpc.transactions.send_to_address", return_value="first-tx")
    def test_successful_request_enforces_cooldown(self, send, validate):
        self.client.post(reverse("rpc:withdrawals"), self.payload())
        response = self.client.post(reverse("rpc:withdrawals"), self.payload(amount="1"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "wait for the cooldown")
        self.assertEqual(WithdrawalRequest.objects.count(), 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("90.00000000"))
        send.assert_called_once()

    @patch("mn2_rpc.transactions.validate_address", return_value=True)
    @patch("mn2_rpc.transactions.send_to_address")
    def test_staff_rejection_refunds_points_once(self, send, validate):
        self.client.post(
            reverse("rpc:withdrawals"),
            self.payload(amount="25"),
        )
        withdrawal = WithdrawalRequest.objects.get()
        staff = User.objects.create_superuser(
            username="walletadmin2",
            email="walletadmin2@example.com",
            password="a-strong-password-2026",
        )
        self.client.force_login(staff)

        self.client.post(reverse("rpc:reject_withdrawal", args=(withdrawal.pk,)))
        self.client.post(reverse("rpc:reject_withdrawal", args=(withdrawal.pk,)))

        withdrawal.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(withdrawal.status, WithdrawalRequest.Status.REJECTED)
        self.assertEqual(self.profile.internal_balance, Decimal("100"))
        self.assertEqual(BalanceTransaction.objects.filter(source="mn2_withdrawal_refund").count(), 1)
        send.assert_not_called()
