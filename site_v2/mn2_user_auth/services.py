from decimal import Decimal, InvalidOperation

from django.db import transaction

from .models import BalanceTransaction, UserProfile

_POINT_QUANTUM = Decimal("0.00000001")


class InsufficientBalance(ValueError):
    pass


def adjust_internal_balance(*, profile_id, amount, source, reference):
    try:
        amount = Decimal(str(amount))
        normalized_amount = amount.quantize(_POINT_QUANTUM)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Balance changes must be finite decimal amounts") from exc
    if not amount.is_finite() or amount != normalized_amount or amount == 0:
        raise ValueError("Balance changes must be nonzero and have at most 8 decimal places")
    if not source or len(source) > 48 or not reference or len(reference) > 100:
        raise ValueError("A valid source and idempotency reference are required")

    with transaction.atomic():
        profile = UserProfile.objects.select_for_update().get(pk=profile_id)
        existing = BalanceTransaction.objects.filter(profile=profile, reference=reference).first()
        if existing:
            if existing.amount != amount or existing.source != source:
                raise ValueError("The reference was already used for a different balance change")
            return existing

        before = profile.internal_balance
        after = before + amount
        if after < 0:
            raise InsufficientBalance("Insufficient internal points")

        entry = BalanceTransaction.objects.create(
            profile=profile,
            amount=amount,
            balance_before=before,
            balance_after=after,
            source=source,
            reference=reference,
        )
        profile.internal_balance = after
        profile.save(update_fields=("internal_balance", "updated_at"))
        return entry
