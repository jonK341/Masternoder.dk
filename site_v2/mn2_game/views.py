from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from .models import GameSession
from .services import GameClaimError, GameRateLimitError, claim_game_batch, create_game_session, game_status


@login_required
@require_GET
def game_page(request):
    return render(request, "game/index.html", {"status": game_status(request.user)})


@login_required
@require_POST
def start_session(request):
    session = create_game_session(request.user)
    return JsonResponse({"session_id": str(session.pk), "sequence": 0})


@login_required
@require_GET
def status(request):
    return JsonResponse(game_status(request.user))


@login_required
@require_POST
def claim(request):
    try:
        request_id = UUID(request.POST.get("request_id", ""))
        session_id = UUID(request.POST.get("session_id", ""))
        sequence = int(request.POST.get("sequence", "0"))
        clicks = int(request.POST.get("clicks", "0"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid claim request."}, status=400)

    try:
        result = claim_game_batch(
            user=request.user,
            session_id=session_id,
            request_id=request_id,
            sequence=sequence,
            clicks=clicks,
        )
    except GameRateLimitError as exc:
        return JsonResponse({"error": str(exc)}, status=429)
    except (GameClaimError, GameSession.DoesNotExist) as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse(
        {
            "request_id": str(result.request_id),
            "sequence": result.sequence,
            "accepted_clicks": result.accepted_clicks,
            "points_awarded": str(result.points_awarded),
            "xp_awarded": result.xp_awarded,
            "status": game_status(request.user),
        }
    )
