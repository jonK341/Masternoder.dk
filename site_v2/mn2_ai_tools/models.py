import uuid

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class ModelPricing(models.Model):
    model_name = models.CharField(max_length=100, unique=True)
    points_per_1k_tokens = models.DecimalField(
        max_digits=16,
        decimal_places=8,
        validators=[MinValueValidator(0)],
    )
    max_output_tokens = models.PositiveIntegerField(default=512)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("model_name",)
        constraints = [
            models.CheckConstraint(
                condition=Q(points_per_1k_tokens__gt=0),
                name="ai_model_price_positive",
            ),
            models.CheckConstraint(condition=Q(max_output_tokens__gte=1), name="ai_output_tokens_positive"),
        ]

    def __str__(self):
        return self.model_name


class PromptQuote(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="prompt_quotes")
    model_name = models.CharField(max_length=100)
    provider = models.CharField(max_length=24)
    prompt_hash = models.CharField(max_length=64)
    tokenizer = models.CharField(max_length=64)
    input_tokens = models.PositiveIntegerField()
    max_output_tokens = models.PositiveIntegerField()
    total_tokens = models.PositiveIntegerField()
    points_per_1k_tokens = models.DecimalField(max_digits=16, decimal_places=8)
    points_per_mn2 = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)
    cost_points = models.DecimalField(max_digits=24, decimal_places=8)
    cost_mn2 = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(condition=Q(cost_points__gt=0), name="ai_quote_cost_positive"),
        ]


class Generation(models.Model):
    class Status(models.TextChoices):
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    quote = models.OneToOneField(PromptQuote, on_delete=models.PROTECT, related_name="generation")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PROCESSING)
    output_text = models.TextField(blank=True)
    input_tokens = models.PositiveIntegerField()
    output_tokens = models.PositiveIntegerField(default=0)
    cost_points = models.DecimalField(max_digits=24, decimal_places=8)
    error_code = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
