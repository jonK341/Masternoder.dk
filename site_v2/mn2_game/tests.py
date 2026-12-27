from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from mn2_user_auth.models import BalanceTransaction, SocialSkill, UserProfile, UserSocialSkill

from .models import GameClaim, GameRateLimit
from .services import GameRateLimitError, claim_game_batch, create_game_session

User = get_user_model()


@override_settings(
    GAME_MAX_CLICKS_PER_SECOND=5,
    GAME_MAX_CLAIM_SIZE=50,
    GAME_POINTS_PER_CLICK=Decimal("0.000001"),
    GAME_MAX_DAILY_POINTS=Decimal("1"),
)
class GameClaimTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="miner", password="a-strong-password-2026")
        self.profile = UserProfile.objects.create(user=self.user)
        self.session = create_game_session(self.user)
        rate = GameRateLimit.objects.get(user=self.user)
        rate.available_clicks = Decimal("5")
        rate.last_refill_at = timezone.now() - timedelta(seconds=1)
        rate.save(update_fields=("available_clicks", "last_refill_at"))

    def test_batch_claim_credits_ledger_xp_and_social_skill_idempotently(self):
        request_id = uuid4()
        claim = claim_game_batch(
            user=self.user,
            session_id=self.session.pk,
            request_id=request_id,
            sequence=1,
            clicks=20,
        )
        replay = claim_game_batch(
            user=self.user,
            session_id=self.session.pk,
            request_id=request_id,
            sequence=1,
            clicks=20,
        )

        self.assertEqual(claim.pk, replay.pk)
        self.assertEqual(claim.accepted_clicks, 5)
        self.assertEqual(claim.points_awarded, Decimal("0.00000500"))
        self.assertEqual(BalanceTransaction.objects.filter(source="game_clicker").count(), 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("0.00000500"))
        self.assertEqual(self.profile.xp, 5)
        skill = SocialSkill.objects.get(slug="node-building")
        self.assertEqual(UserSocialSkill.objects.get(profile=self.profile, skill=skill).xp, 5)

    def test_second_session_cannot_bypass_per_user_rate_limit(self):
        claim_game_batch(
            user=self.user,
            session_id=self.session.pk,
            request_id=uuid4(),
            sequence=1,
            clicks=5,
        )
        second_session = create_game_session(self.user)

        with self.assertRaises(GameRateLimitError):
            claim_game_batch(
                user=self.user,
                session_id=second_session.pk,
                request_id=uuid4(),
                sequence=1,
                clicks=5,
            )
        self.assertEqual(GameClaim.objects.count(), 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("0.00000500"))

    def test_claim_rejects_non_integer_or_oversized_batch(self):
        for clicks in (0, 51, True):
            with self.subTest(clicks=clicks):
                with self.assertRaises(ValueError):
                    claim_game_batch(
                        user=self.user,
                        session_id=self.session.pk,
                        request_id=uuid4(),
                        sequence=1,
                        clicks=clicks,
                    )

    def test_authenticated_game_page_renders_status_and_clicker(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("game:page"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Node Builder")
        self.assertContains(response, "game-click")
