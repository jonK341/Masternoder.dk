from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from .models import ModelPricing
from .services import AiToolError, PricingUnavailable, create_prompt_quote, execute_prompt_quote


@login_required
@require_GET
def prompt_page(request):
    return render(
        request,
        "ai_tools/index.html",
        {"models": ModelPricing.objects.filter(is_active=True)},
    )


@login_required
@require_POST
def quote(request):
    try:
        result = create_prompt_quote(
            user=request.user,
            model_name=request.POST.get("model", ""),
            prompt=request.POST.get("prompt", ""),
        )
    except PricingUnavailable as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    except AiToolError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {
            "quote_id": str(result.pk),
            "input_tokens": result.input_tokens,
            "max_output_tokens": result.max_output_tokens,
            "total_tokens": result.total_tokens,
            "tokenizer": result.tokenizer,
            "cost_points": str(result.cost_points),
            "cost_mn2": str(result.cost_mn2) if result.cost_mn2 is not None else None,
            "expires_at": result.expires_at.isoformat(),
        }
    )


@login_required
@require_POST
def generate(request):
    try:
        result = execute_prompt_quote(
            user=request.user,
            quote_id=request.POST.get("quote_id", ""),
            prompt=request.POST.get("prompt", ""),
        )
    except (AiToolError, ValueError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {
            "generation_id": str(result.pk),
            "status": result.status,
            "output": result.output_text,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "cost_points": str(result.cost_points),
        }
    )
