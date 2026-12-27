import hashlib
import re
from decimal import Decimal, ROUND_CEILING
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from mn2_user_auth.models import UserProfile
from mn2_user_auth.services import InsufficientBalance, adjust_internal_balance

from .models import Generation, ModelPricing, PromptQuote

_POINT_QUANTUM = Decimal("0.00000001")
_MAX_PROMPT_LENGTH = 20000


class AiToolError(ValueError):
    pass


class PricingUnavailable(AiToolError):
    pass


class AiProviderError(RuntimeError):
    pass


def _count_tokens(text, model_name):
    try:
        import tiktoken
    except ImportError:
        tokens = re.findall(r"\w+|[^\w\s]", text, flags=re.UNICODE)
        return len(tokens), "unicode-word-fallback"

    try:
        encoding = tiktoken.encoding_for_model(model_name)
        return len(encoding.encode(text)), encoding.name
    except KeyError:
        encoding = tiktoken.get_encoding("cl100k_base")
        return len(encoding.encode(text)), "cl100k_base-fallback"


def _cost_for_tokens(token_count, rate):
    return (Decimal(token_count) * rate / Decimal("1000")).quantize(_POINT_QUANTUM, rounding=ROUND_CEILING)


def _prompt_hash(prompt):
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def create_prompt_quote(*, user, model_name, prompt):
    prompt = prompt.strip()
    if not prompt or len(prompt) > _MAX_PROMPT_LENGTH:
        raise AiToolError(f"Prompt must contain 1 to {_MAX_PROMPT_LENGTH} characters.")
    pricing = ModelPricing.objects.filter(model_name=model_name, is_active=True).first()
    if pricing is None:
        raise PricingUnavailable("Pricing is not configured for this model.")

    input_tokens, tokenizer = _count_tokens(prompt, model_name)
    total_tokens = input_tokens + pricing.max_output_tokens
    cost_points = _cost_for_tokens(total_tokens, pricing.points_per_1k_tokens)
    points_per_mn2 = getattr(settings, "POINTS_PER_MN2", None)
    cost_mn2 = (
        (cost_points / points_per_mn2).quantize(_POINT_QUANTUM, rounding=ROUND_CEILING)
        if points_per_mn2
        else None
    )
    return PromptQuote.objects.create(
        user=user,
        model_name=model_name,
        provider=settings.AI_PROVIDER,
        prompt_hash=_prompt_hash(prompt),
        tokenizer=tokenizer,
        input_tokens=input_tokens,
        max_output_tokens=pricing.max_output_tokens,
        total_tokens=total_tokens,
        points_per_1k_tokens=pricing.points_per_1k_tokens,
        points_per_mn2=points_per_mn2,
        cost_points=cost_points,
        cost_mn2=cost_mn2,
        expires_at=timezone.now() + timezone.timedelta(minutes=5),
    )


def _generate_with_provider(*, provider, model_name, prompt, max_output_tokens):
    if provider == "mock":
        cleaned = " ".join(prompt.split())
        output = f"Mock generation for {model_name}: {cleaned[:240]}"
        output_tokens, _ = _count_tokens(output, model_name)
        return output, output_tokens
    if provider != "openai":
        raise AiProviderError("The configured AI provider is not supported.")
    if not settings.OPENAI_API_KEY:
        raise AiProviderError("OPENAI_API_KEY must be configured for the OpenAI provider.")

    from openai import OpenAI
    from openai import OpenAIError

    try:
        client = OpenAI(
            api_key=settings.OPENAI_API_KEY,
            base_url=settings.OPENAI_BASE_URL,
            timeout=30.0,
            max_retries=0,
        )
        response = client.chat.completions.create(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_output_tokens,
        )
    except (OpenAIError, ValueError) as exc:
        raise AiProviderError("The AI provider could not complete this generation.") from exc
    if not response.choices:
        raise AiProviderError("The AI provider returned no output.")
    output = response.choices[0].message.content or ""
    used_tokens = getattr(getattr(response, "usage", None), "completion_tokens", None)
    if used_tokens is None:
        used_tokens, _ = _count_tokens(output, model_name)
    if isinstance(used_tokens, bool):
        raise AiProviderError("The AI provider returned invalid token usage.")
    try:
        used_tokens = int(used_tokens)
    except (TypeError, ValueError, OverflowError) as exc:
        raise AiProviderError("The AI provider returned invalid token usage.") from exc
    if used_tokens < 0:
        raise AiProviderError("The AI provider returned invalid token usage.")
    return output, used_tokens


def execute_prompt_quote(*, user, quote_id, prompt):
    prompt = prompt.strip()
    try:
        quote_id = UUID(str(quote_id))
    except (TypeError, ValueError) as exc:
        raise AiToolError("Invalid quote ID.") from exc

    with transaction.atomic():
        quote = PromptQuote.objects.select_for_update().get(id=quote_id, user=user)
        generation = Generation.objects.filter(quote=quote).first()
        if generation:
            if generation.status == Generation.Status.COMPLETED:
                return generation
            raise AiToolError("This quote has already been used; create a new quote.")
        if quote.expires_at <= timezone.now():
            raise AiToolError("This quote has expired; request a new quote.")
        if _prompt_hash(prompt) != quote.prompt_hash:
            raise AiToolError("The prompt changed after quoting; request a new quote.")

        profile = UserProfile.objects.select_for_update().get(user=user)
        generation = Generation.objects.create(
            quote=quote,
            input_tokens=quote.input_tokens,
            cost_points=quote.cost_points,
        )
        adjust_internal_balance(
            profile_id=profile.pk,
            amount=-quote.cost_points,
            source="ai_generation",
            reference=f"ai-generation:{generation.pk}",
        )

    try:
        output, output_tokens = _generate_with_provider(
            provider=quote.provider,
            model_name=quote.model_name,
            prompt=prompt,
            max_output_tokens=quote.max_output_tokens,
        )
    except AiProviderError:
        with transaction.atomic():
            generation = Generation.objects.select_for_update().get(pk=generation.pk)
            adjust_internal_balance(
                profile_id=user.profile.pk,
                amount=quote.cost_points,
                source="ai_generation_refund",
                reference=f"ai-generation-refund:{generation.pk}",
            )
            generation.status = Generation.Status.FAILED
            generation.error_code = "provider_error"
            generation.completed_at = timezone.now()
            generation.save(update_fields=("status", "error_code", "completed_at"))
            quote.status = PromptQuote.Status.FAILED
            quote.save(update_fields=("status",))
        raise AiToolError("The generation failed; the reserved points were refunded.")

    if output_tokens > quote.max_output_tokens:
        with transaction.atomic():
            generation = Generation.objects.select_for_update().get(pk=generation.pk)
            adjust_internal_balance(
                profile_id=user.profile.pk,
                amount=quote.cost_points,
                source="ai_generation_refund",
                reference=f"ai-generation-refund:{generation.pk}",
            )
            generation.status = Generation.Status.FAILED
            generation.error_code = "provider_token_limit"
            generation.completed_at = timezone.now()
            generation.save(update_fields=("status", "error_code", "completed_at"))
            quote.status = PromptQuote.Status.FAILED
            quote.save(update_fields=("status",))
        raise AiToolError("Provider output exceeded the quoted token budget; points were refunded.")

    actual_cost = _cost_for_tokens(quote.input_tokens + output_tokens, quote.points_per_1k_tokens)
    refund = quote.cost_points - actual_cost
    with transaction.atomic():
        generation = Generation.objects.select_for_update().get(pk=generation.pk)
        if refund > 0:
            adjust_internal_balance(
                profile_id=user.profile.pk,
                amount=refund,
                source="ai_generation_refund",
                reference=f"ai-generation-refund:{generation.pk}",
            )
        generation.status = Generation.Status.COMPLETED
        generation.output_text = output
        generation.output_tokens = output_tokens
        generation.cost_points = actual_cost
        generation.completed_at = timezone.now()
        generation.save(
            update_fields=("status", "output_text", "output_tokens", "cost_points", "completed_at")
        )
        quote.status = PromptQuote.Status.COMPLETED
        quote.save(update_fields=("status",))
    return generation
