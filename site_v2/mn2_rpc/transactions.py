from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from mn2_user_auth.models import UserProfile
from mn2_user_auth.services import InsufficientBalance, adjust_internal_balance

from .client import RPCError, send_to_address, validate_address
from .models import WithdrawalRequest

_POINT_QUANTUM = Decimal("0.00000001")
_ACTIVE_STATUSES = (
    WithdrawalRequest.Status.PENDING_APPROVAL,
    WithdrawalRequest.Status.READY,
    WithdrawalRequest.Status.SENDING,
    WithdrawalRequest.Status.SENT,
    WithdrawalRequest.Status.UNKNOWN,
)


class WithdrawalError(ValueError):
    pass


class InvalidWithdrawalAddress(WithdrawalError):
    pass


def _normalized_amount(value):
    try:
        amount = Decimal(str(value))
        normalized = amount.quantize(_POINT_QUANTUM)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise WithdrawalError("Enter a valid MN2 amount.") from exc
    if not amount.is_finite() or amount <= 0 or amount != normalized:
        raise WithdrawalError("Withdrawal amount must be positive with at most 8 decimal places.")
    return normalized


def create_withdrawal_request(*, user, destination_address, amount_mn2, idempotency_key):
    if not settings.MN2_WITHDRAWALS_ENABLED:
        raise WithdrawalError("Wallet withdrawals are disabled.")
    amount_mn2 = _normalized_amount(amount_mn2)
    if amount_mn2 < settings.MN2_MIN_WITHDRAWAL:
        raise WithdrawalError(f"The minimum withdrawal is {settings.MN2_MIN_WITHDRAWAL} MN2.")
    if amount_mn2 > settings.MN2_DAILY_WITHDRAWAL_LIMIT:
        raise WithdrawalError("The requested amount exceeds the daily withdrawal limit.")
    points_per_mn2 = settings.POINTS_PER_MN2
    if points_per_mn2 is None or points_per_mn2 <= 0:
        raise WithdrawalError("Withdrawal conversion pricing is not configured.")
    destination_address = destination_address.strip()
    if not destination_address:
        raise InvalidWithdrawalAddress("Enter a destination wallet address.")
    existing = WithdrawalRequest.objects.select_related("profile").filter(
        idempotency_key=idempotency_key
    ).first()
    if existing:
        if existing.profile.user_id != user.pk:
            raise WithdrawalError("This withdrawal request key cannot be reused.")
        return existing
    if not validate_address(destination_address):
        raise InvalidWithdrawalAddress("The destination wallet address is invalid.")

    amount_points = (amount_mn2 * points_per_mn2).quantize(_POINT_QUANTUM, rounding=ROUND_CEILING)
    if amount_points <= 0:
        raise WithdrawalError("The withdrawal converts to an invalid point amount.")
    approval_required = amount_mn2 >= settings.MN2_LARGE_WITHDRAWAL_THRESHOLD

    with transaction.atomic():
        profile = UserProfile.objects.select_for_update().get(user=user)
        existing = WithdrawalRequest.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            if existing.profile_id != profile.pk:
                raise WithdrawalError("This withdrawal request key cannot be reused.")
            return existing

        now = timezone.now()
        active = WithdrawalRequest.objects.filter(profile=profile, status__in=_ACTIVE_STATUSES)
        cooldown = timedelta(seconds=settings.MN2_WITHDRAWAL_COOLDOWN_SECONDS)
        if active.filter(created_at__gte=now - cooldown).exists():
            raise WithdrawalError("A withdrawal was submitted recently; wait for the cooldown to expire.")

        daily_total = (
            active.filter(created_at__date=timezone.localdate())
            .aggregate(total=Sum("amount_mn2"))["total"]
            or Decimal("0")
        )
        if daily_total + amount_mn2 > settings.MN2_DAILY_WITHDRAWAL_LIMIT:
            raise WithdrawalError("The requested amount exceeds the remaining daily withdrawal limit.")

        withdrawal = WithdrawalRequest.objects.create(
            profile=profile,
            destination_address=destination_address,
            amount_mn2=amount_mn2,
            amount_points=amount_points,
            points_per_mn2=points_per_mn2,
            approval_required=approval_required,
            status=(
                WithdrawalRequest.Status.PENDING_APPROVAL
                if approval_required
                else WithdrawalRequest.Status.READY
            ),
            idempotency_key=idempotency_key,
        )
        adjust_internal_balance(
            profile_id=profile.pk,
            amount=-amount_points,
            source="mn2_withdrawal",
            reference=f"withdrawal:{withdrawal.pk}",
        )

    if withdrawal.status == WithdrawalRequest.Status.READY:
        return dispatch_withdrawal(withdrawal.pk)
    return withdrawal


def dispatch_withdrawal(withdrawal_id):
    if not settings.MN2_WITHDRAWALS_ENABLED:
        raise WithdrawalError("Wallet withdrawals are disabled.")
    with transaction.atomic():
        withdrawal = WithdrawalRequest.objects.select_for_update().get(pk=withdrawal_id)
        if withdrawal.status != WithdrawalRequest.Status.READY:
            return withdrawal
        withdrawal.status = WithdrawalRequest.Status.SENDING
        withdrawal.attempted_at = timezone.now()
        withdrawal.save(update_fields=("status", "attempted_at", "updated_at"))
        address = withdrawal.destination_address
        amount = withdrawal.amount_mn2
        reference = str(withdrawal.pk)

    try:
        txid = send_to_address(address, amount, reference)
    except RPCError:
        with transaction.atomic():
            withdrawal = WithdrawalRequest.objects.select_for_update().get(pk=withdrawal_id)
            withdrawal.status = WithdrawalRequest.Status.UNKNOWN
            withdrawal.error_code = "rpc_outcome_unknown"
            withdrawal.save(update_fields=("status", "error_code", "updated_at"))
            return withdrawal

    with transaction.atomic():
        withdrawal = WithdrawalRequest.objects.select_for_update().get(pk=withdrawal_id)
        withdrawal.status = WithdrawalRequest.Status.SENT
        withdrawal.txid = txid
        withdrawal.error_code = ""
        withdrawal.save(update_fields=("status", "txid", "error_code", "updated_at"))
        return withdrawal


def approve_withdrawal(*, withdrawal_id, staff_user):
    if not settings.MN2_WITHDRAWALS_ENABLED:
        raise WithdrawalError("Wallet withdrawals are disabled.")
    with transaction.atomic():
        withdrawal = WithdrawalRequest.objects.select_for_update().get(pk=withdrawal_id)
        if withdrawal.status != WithdrawalRequest.Status.PENDING_APPROVAL:
            raise WithdrawalError("This withdrawal is not awaiting approval.")
        withdrawal.status = WithdrawalRequest.Status.READY
        withdrawal.approved_by = staff_user
        withdrawal.save(update_fields=("status", "approved_by", "updated_at"))
    return dispatch_withdrawal(withdrawal_id)


def reject_withdrawal(*, withdrawal_id, staff_user):
    with transaction.atomic():
        withdrawal = WithdrawalRequest.objects.select_for_update().get(pk=withdrawal_id)
        if withdrawal.status != WithdrawalRequest.Status.PENDING_APPROVAL:
            raise WithdrawalError("This withdrawal is not awaiting approval.")
        adjust_internal_balance(
            profile_id=withdrawal.profile_id,
            amount=withdrawal.amount_points,
            source="mn2_withdrawal_refund",
            reference=f"withdrawal-refund:{withdrawal.pk}",
        )
        withdrawal.status = WithdrawalRequest.Status.REJECTED
        withdrawal.approved_by = staff_user
        withdrawal.save(update_fields=("status", "approved_by", "updated_at"))
        return withdrawal
