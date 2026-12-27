from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from mn2_user_auth.models import BalanceTransaction, UserProfile
from mn2_user_auth.services import InsufficientBalance

from .models import Generation, ModelPricing, PromptQuote
from .services import AiProviderError, AiToolError, create_prompt_quote, execute_prompt_quote

User = get_user_model()


@override_settings(AI_PROVIDER="mock", POINTS_PER_MN2=Decimal("2"))
class PromptGenerationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="writer", password="a-strong-password-2026")
        self.profile = UserProfile.objects.create(user=self.user, internal_balance=Decimal("1"))
        ModelPricing.objects.create(
            model_name="test-model",
            points_per_1k_tokens=Decimal("1"),
            max_output_tokens=10,
        )

    @patch("mn2_ai_tools.services._count_tokens", return_value=(4, "test-encoder"))
    @patch("mn2_ai_tools.services._generate_with_provider", return_value=("A short answer.", 2))
    def test_generation_debits_quoted_max_then_refunds_to_exact_used_cost(self, generate, count):
        quote = create_prompt_quote(user=self.user, model_name="test-model", prompt="Write a short answer.")

        self.assertEqual(quote.total_tokens, 14)
        self.assertEqual(quote.cost_points, Decimal("0.01400000"))
        generation = execute_prompt_quote(
            user=self.user,
            quote_id=quote.pk,
            prompt="Write a short answer.",
        )

        self.assertEqual(generation.status, Generation.Status.COMPLETED)
        self.assertEqual(generation.cost_points, Decimal("0.00600000"))
        self.assertEqual(generation.output_text, "A short answer.")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("0.99400000"))
        self.assertEqual(BalanceTransaction.objects.filter(source="ai_generation").count(), 1)
        self.assertEqual(BalanceTransaction.objects.filter(source="ai_generation_refund").count(), 1)
        generate.assert_called_once()

    @patch("mn2_ai_tools.services._count_tokens", return_value=(4, "test-encoder"))
    def test_quote_rejects_prompt_changes_and_cannot_charge_twice(self, count):
        quote = create_prompt_quote(user=self.user, model_name="test-model", prompt="Original prompt")

        with self.assertRaises(AiToolError):
            execute_prompt_quote(user=self.user, quote_id=quote.pk, prompt="Changed prompt")
        with patch("mn2_ai_tools.services._generate_with_provider", return_value=("Done", 1)):
            generation = execute_prompt_quote(user=self.user, quote_id=quote.pk, prompt="Original prompt")
            replay = execute_prompt_quote(user=self.user, quote_id=quote.pk, prompt="Original prompt")

        self.assertEqual(generation.pk, replay.pk)
        self.assertEqual(Generation.objects.count(), 1)
        self.assertEqual(BalanceTransaction.objects.filter(source="ai_generation").count(), 1)

    def test_quote_uses_tiktoken_or_reports_fallback_tokenizer(self):
        quote = create_prompt_quote(user=self.user, model_name="test-model", prompt="Token count: 123.")

        self.assertGreater(quote.input_tokens, 0)
        self.assertTrue(quote.tokenizer)
        self.assertIsNotNone(quote.cost_mn2)

    def test_authenticated_prompt_page_displays_configured_model(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("ai_tools:page"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Prompt Studio")
        self.assertContains(response, "test-model")

    @patch("mn2_ai_tools.services._count_tokens", return_value=(4, "test-encoder"))
    def test_insufficient_balance_does_not_create_generation_or_debit(self, count):
        self.profile.internal_balance = Decimal("0.001")
        self.profile.save(update_fields=("internal_balance",))
        quote = create_prompt_quote(user=self.user, model_name="test-model", prompt="A costly prompt")

        with self.assertRaises(InsufficientBalance):
            execute_prompt_quote(user=self.user, quote_id=quote.pk, prompt="A costly prompt")

        self.assertFalse(Generation.objects.exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("0.001"))
        self.assertFalse(BalanceTransaction.objects.exists())

    @patch("mn2_ai_tools.services._count_tokens", return_value=(4, "test-encoder"))
    @patch(
        "mn2_ai_tools.services._generate_with_provider",
        side_effect=AiProviderError("provider unavailable"),
    )
    def test_provider_failure_refunds_reserved_points(self, generate, count):
        quote = create_prompt_quote(user=self.user, model_name="test-model", prompt="A prompt")

        with self.assertRaises(AiToolError):
            execute_prompt_quote(user=self.user, quote_id=quote.pk, prompt="A prompt")

        self.profile.refresh_from_db()
        generation = Generation.objects.get(quote=quote)
        quote.refresh_from_db()
        self.assertEqual(generation.status, Generation.Status.FAILED)
        self.assertEqual(quote.status, PromptQuote.Status.FAILED)
        self.assertEqual(self.profile.internal_balance, Decimal("1.00000000"))
        self.assertEqual(BalanceTransaction.objects.filter(source="ai_generation_refund").count(), 1)
