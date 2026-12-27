import uuid

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

class MN2Payment(models.Model):
    class Status(models.TextChoices):
        ADDRESS_PENDING = "address_pending", "Address pending"
        ADDRESS_CREATING = "address_creating", "Creating address"
        AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
        PARTIAL = "partial", "Partially paid"
        CONFIRMING = "confirming", "Confirming"
        CONFIRMED = "confirmed", "Confirmed"
        EXPIRED = "expired", "Expired"
        REORGED = "reorged", "Reorg detected"
        ERROR = "error", "Payment setup error"

    order = models.OneToOneField("mn2_shop.Order", on_delete=models.PROTECT, related_name="mn2_payment")
    address = models.CharField(max_length=128, unique=True, null=True, blank=True)
    amount_due = models.DecimalField(max_digits=24, decimal_places=8, validators=[MinValueValidator(0)])
    received_amount = models.DecimalField(
        max_digits=24,
        decimal_places=8,
        default=0,
        validators=[MinValueValidator(0)],
    )
    confirmed_amount = models.DecimalField(
        max_digits=24,
        decimal_places=8,
        default=0,
        validators=[MinValueValidator(0)],
    )
    required_confirmations = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.ADDRESS_PENDING)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(condition=Q(amount_due__gt=0), name="mn2_payment_amount_positive"),
            models.CheckConstraint(
                condition=Q(received_amount__gte=0) & Q(confirmed_amount__gte=0),
                name="mn2_payment_received_nonnegative",
            ),
        ]


class WithdrawalRequest(models.Model):
    class Status(models.TextChoices):
        PENDING_APPROVAL = "pending_approval", "Pending staff approval"
        READY = "ready", "Ready to send"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed and refunded"
        UNKNOWN = "unknown", "Needs wallet reconciliation"
        REJECTED = "rejected", "Rejected and refunded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(
        "mn2_user_auth.UserProfile",
        on_delete=models.PROTECT,
        related_name="withdrawals",
    )
    destination_address = models.CharField(max_length=128)
    amount_mn2 = models.DecimalField(max_digits=24, decimal_places=8, validators=[MinValueValidator(0)])
    amount_points = models.DecimalField(max_digits=24, decimal_places=8, validators=[MinValueValidator(0)])
    points_per_mn2 = models.DecimalField(max_digits=24, decimal_places=8, validators=[MinValueValidator(0)])
    approval_required = models.BooleanField(default=False)
    status = models.CharField(max_length=24, choices=Status.choices)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="approved_mn2_withdrawals",
    )
    txid = models.CharField(max_length=128, blank=True)
    error_code = models.CharField(max_length=48, blank=True)
    idempotency_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    attempted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(condition=Q(amount_mn2__gt=0), name="withdrawal_mn2_amount_positive"),
            models.CheckConstraint(condition=Q(amount_points__gt=0), name="withdrawal_points_amount_positive"),
            models.CheckConstraint(condition=Q(points_per_mn2__gt=0), name="withdrawal_conversion_positive"),
        ]
