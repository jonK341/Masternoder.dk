import uuid

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class GameSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="game_sessions")
    started_at = models.DateTimeField(auto_now_add=True)
    last_claim_at = models.DateTimeField()
    last_sequence = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("-started_at",)
        indexes = [models.Index(fields=("user", "started_at"), name="game_user_started_idx")]


class GameRateLimit(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="game_rate_limit")
    available_clicks = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    last_refill_at = models.DateTimeField()


class GameClaim(models.Model):
    session = models.ForeignKey(GameSession, on_delete=models.CASCADE, related_name="claims")
    request_id = models.UUIDField()
    sequence = models.PositiveIntegerField()
    requested_clicks = models.PositiveSmallIntegerField()
    accepted_clicks = models.PositiveSmallIntegerField()
    points_awarded = models.DecimalField(max_digits=24, decimal_places=8)
    xp_awarded = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(fields=("session", "request_id"), name="unique_game_claim_request"),
            models.UniqueConstraint(fields=("session", "sequence"), name="unique_game_claim_sequence"),
            models.CheckConstraint(condition=Q(accepted_clicks__gte=1), name="game_claim_clicks_positive"),
            models.CheckConstraint(
                condition=Q(points_awarded__gt=0),
                name="game_claim_reward_positive",
            ),
        ]
