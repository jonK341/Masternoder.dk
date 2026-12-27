from decimal import Decimal, ROUND_DOWN
from math import floor

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from mn2_user_auth.models import SocialSkill, UserProfile, UserSocialSkill
from mn2_user_auth.services import adjust_internal_balance

from .models import GameClaim, GameRateLimit, GameSession


class GameClaimError(ValueError):
    pass


class GameRateLimitError(GameClaimError):
    pass


def create_game_session(user):
    now = timezone.now()
    with transaction.atomic():
        UserProfile.objects.select_for_update().get(user=user)
        GameRateLimit.objects.get_or_create(user=user, defaults={"last_refill_at": now})
        return GameSession.objects.create(user=user, last_claim_at=now)


def claim_game_batch(*, user, session_id, request_id, sequence, clicks):
    if isinstance(clicks, bool) or not isinstance(clicks, int) or not 1 <= clicks <= settings.GAME_MAX_CLAIM_SIZE:
        raise GameClaimError("Submit between 1 and the configured maximum batch size.")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise GameClaimError("Claim sequence must be positive.")
    if settings.GAME_MAX_CLICKS_PER_SECOND < 1:
        raise GameClaimError("Game rate-limit settings are invalid.")
    reward_per_click = settings.GAME_POINTS_PER_CLICK
    xp_per_click = int(getattr(settings, "GAME_XP_PER_CLICK", 1))
    if (
        reward_per_click <= 0
        or reward_per_click.quantize(Decimal("0.00000001")) != reward_per_click
        or xp_per_click < 0
    ):
        raise GameClaimError("Game reward settings are invalid.")

    with transaction.atomic():
        profile = UserProfile.objects.select_for_update().get(user=user)
        game_session = GameSession.objects.select_for_update().get(pk=session_id, user=user)
        rate_limit, _ = GameRateLimit.objects.get_or_create(
            user=user,
            defaults={"last_refill_at": timezone.now()},
        )
        rate_limit = GameRateLimit.objects.select_for_update().get(pk=rate_limit.pk)
        previous = GameClaim.objects.filter(session=game_session, request_id=request_id).first()
        if previous:
            return previous
        if sequence != game_session.last_sequence + 1:
            raise GameClaimError("Claim sequence is out of date; refresh the game.")

        now = timezone.now()
        elapsed = max(0, (now - rate_limit.last_refill_at).total_seconds())
        capacity = Decimal(settings.GAME_MAX_CLICKS_PER_SECOND)
        available_clicks = min(
            capacity,
            rate_limit.available_clicks + Decimal(str(elapsed)) * capacity,
        ).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)

        daily_total = (
            GameClaim.objects.filter(
                session__user=user,
                created_at__date=timezone.localdate(),
            ).aggregate(total=Sum("points_awarded"))["total"]
            or Decimal("0")
        )
        remaining_points = settings.GAME_MAX_DAILY_POINTS - daily_total
        if remaining_points < reward_per_click:
            raise GameRateLimitError("The daily game reward limit has been reached.")

        daily_click_limit = int(remaining_points // reward_per_click)
        accepted_clicks = min(clicks, settings.GAME_MAX_CLAIM_SIZE, floor(available_clicks), daily_click_limit)
        if accepted_clicks < 1:
            if daily_click_limit < 1:
                raise GameRateLimitError("The daily game reward limit has been reached.")
            retry_after = max(1, int((1 - float(available_clicks % 1)) / settings.GAME_MAX_CLICKS_PER_SECOND))
            raise GameRateLimitError(f"Claim again in about {retry_after} second(s).")

        points = (reward_per_click * accepted_clicks).quantize(Decimal("0.00000001"))
        xp_awarded = accepted_clicks * xp_per_click
        claim = GameClaim.objects.create(
            session=game_session,
            request_id=request_id,
            sequence=sequence,
            requested_clicks=clicks,
            accepted_clicks=accepted_clicks,
            points_awarded=points,
            xp_awarded=xp_awarded,
        )
        adjust_internal_balance(
            profile_id=profile.pk,
            amount=points,
            source="game_clicker",
            reference=f"game-claim:{claim.pk}",
        )
        profile.xp += xp_awarded
        profile.save(update_fields=("xp", "updated_at"))
        skill, _ = SocialSkill.objects.get_or_create(
            slug="node-building",
            defaults={"name": "Node Building", "description": "Progress through the node-builder game."},
        )
        user_skill, _ = UserSocialSkill.objects.get_or_create(profile=profile, skill=skill)
        UserSocialSkill.objects.filter(pk=user_skill.pk).update(xp=user_skill.xp + xp_awarded)
        game_session.last_sequence = sequence
        game_session.last_claim_at = now
        game_session.save(update_fields=("last_sequence", "last_claim_at"))
        rate_limit.available_clicks = available_clicks - accepted_clicks
        rate_limit.last_refill_at = now
        rate_limit.save(update_fields=("available_clicks", "last_refill_at"))
        return claim


def game_status(user):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    today_total = (
        GameClaim.objects.filter(
            session__user=user,
            created_at__date=timezone.localdate(),
        ).aggregate(total=Sum("points_awarded"))["total"]
        or Decimal("0")
    )
    return {
        "balance": str(profile.internal_balance),
        "xp": profile.xp,
        "daily_points": str(today_total),
        "daily_limit": str(settings.GAME_MAX_DAILY_POINTS),
        "points_per_click": str(settings.GAME_POINTS_PER_CLICK),
        "max_claim_size": settings.GAME_MAX_CLAIM_SIZE,
        "max_clicks_per_second": settings.GAME_MAX_CLICKS_PER_SECOND,
    }
