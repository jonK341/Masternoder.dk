"""
Virtual-coins casino API with optional MN2 and PayPal USD rails.
"""
import json
import os
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from backend.services.account_resolution_service import resolve_user_id
from backend.services.points_api_auth import session_uid
from backend.services.user_identification import user_identification
import backend.services.casino_service as casino_service


casino_bp = Blueprint("virtual_casino", __name__)

_MARKETING_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data",
    "casino_marketing.json",
)

# Play / reward mutators resolve identity from the session. Deposits, withdrawals,
# callbacks and ops routes keep their own auth and are intentionally not listed here.
_SESSION_BOUND_PREFIXES = (
    "/api/casino/play/",
    "/api/casino/duels/",
    "/api/casino/crash-crew/",
    "/api/casino/keno-syndicate/",
)
_SESSION_BOUND_PATHS = frozenset({
    "/api/casino/quests/claim",
    "/api/casino/double-or-nothing",
    "/api/casino/daily-wheel/spin",
    "/api/casino/shop/purchase",
    "/api/casino/tournaments/join",
    "/api/casino/blackjack-tournaments/join",
    "/api/casino/streak-shield/apply",
    "/api/casino/coupons/redeem",
    "/api/casino/coupons/redeem-lab",
    # Real-money / reward / fairness mutators: never trust a client-named user_id.
    "/api/casino/mn2/buyin",
    "/api/casino/social/referral/daily-share",
    "/api/casino/social/referral/register",
    "/api/casino/fairness/client-seed",
    "/api/casino/fairness/rotate",
})


# Own-state reads that must agree with the session instead of trusting a query user_id.
_SESSION_BOUND_READ_PATHS = frozenset({"/api/casino/daily-wheel"})


def _is_session_bound_request() -> bool:
    path = request.path
    if request.method == "GET":
        return path in _SESSION_BOUND_READ_PATHS
    if request.method != "POST":
        return False
    return path in _SESSION_BOUND_PATHS or path.startswith(_SESSION_BOUND_PREFIXES)


def _claimed_user_ids() -> list:
    """user_id values the client put in the query string or JSON body (default_user ignored)."""
    claimed = [request.args.get("user_id")]
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        claimed.append(data.get("user_id"))
    cleaned = [str(c).strip() for c in claimed if c is not None and str(c).strip()]
    return [c for c in cleaned if c.lower() != "default_user"]


def _mismatch_response():
    return jsonify({
        "success": False,
        "error": "user_id does not match the signed-in or identified account.",
        "code": "USER_MISMATCH",
    }), 403


def _identify_guest_user_id(claimed_ids: list) -> str:
    """Anonymous identity via identification, seeding the browser MnUserId as localStorage.

    Casino clients send ``user_id`` (not ``localstorage_user_id``). Seeding uses the same
    rules as ``/api/user/identify``: an existing, non-password-protected id wins over a
    stale fingerprint so reads (query user_id) and writes hit the same account. A claim
    that fails those rules is ignored and fingerprint/default identification applies.
    """
    seed = claimed_ids[0] if claimed_ids else None
    result = user_identification.identify_or_create_user(request, localstorage_user_id=seed)
    if result.get("success") and result.get("user_id"):
        return str(result["user_id"]).strip()
    return resolve_user_id(from_body=False, from_query=False, use_session=False)


@casino_bp.before_request
def _enforce_session_identity():
    """Session wins; anonymous claims must match identification (no silent A/B split)."""
    if not _is_session_bound_request():
        return None
    signed_in = session_uid()
    claimed = _claimed_user_ids()
    if signed_in:
        if any(c != signed_in for c in claimed):
            return _mismatch_response()
        return None
    # Guest: refuse when the client labels the request as user A but identification
    # resolves to B (password-protected / unknown claim + different fingerprint).
    if claimed:
        acting = _identify_guest_user_id(claimed)
        if any(c != acting for c in claimed):
            return _mismatch_response()
    return None


def _resolve_session_bound_user_id() -> str:
    """Session user when signed in; otherwise identification (MnUserId-seeded for guests)."""
    signed_in = session_uid()
    if signed_in:
        return signed_in
    return _identify_guest_user_id(_claimed_user_ids())


def _resolve_casino_user_id(from_body: bool = False, from_query: bool = True) -> str:
    """Use explicit user_id from the client; accept default_user without re-identification.

    On session-bound play/reward routes, from_body/from_query are ignored and the
    session (or identification/default) wins — client-supplied user_id is never trusted.
    """
    if _is_session_bound_request():
        return _resolve_session_bound_user_id()
    uid = None
    if from_query:
        uid = request.args.get("user_id")
    if not uid and from_body:
        data = request.get_json(silent=True) or {}
        uid = data.get("user_id")
    if uid and str(uid).strip():
        return str(uid).strip()
    return resolve_user_id(from_body=from_body, from_query=from_query)


def _currency_from_body(data: dict) -> str:
    return (data.get("currency") or "coins").strip().lower()


def _currency_from_query() -> str:
    return (request.args.get("currency") or "coins").strip().lower()


def _casino_base_url() -> str:
    base = (os.environ.get("BASE_URL") or "").strip().rstrip("/")
    if base.endswith("/vidgenerator"):
        base = base.rsplit("/vidgenerator", 1)[0]
    return base or request.url_root.rstrip("/")


def _casino_settings_payload():
    payload = casino_service.get_public_config()
    payload["success"] = True
    return payload


def _load_casino_marketing() -> dict:
    try:
        with open(_MARKETING_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


@casino_bp.route("/api/casino/health", methods=["GET"])
def casino_health():
    return jsonify({
        "success": True,
        "service": "casino",
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }), 200


@casino_bp.route("/api/casino/settings", methods=["GET"])
def casino_settings():
    try:
        return jsonify(_casino_settings_payload()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/config", methods=["GET"])
def casino_config_compat():
    """Backward-compatible alias for older clients."""
    return casino_settings()


@casino_bp.route("/api/casino/marketing", methods=["GET"])
def casino_marketing():
    """Public marketing copy, tags, and banner URLs for store listings and social."""
    try:
        payload = _load_casino_marketing()
        payload["success"] = True
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/balance", methods=["GET"])
def casino_balance():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_balance(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/exchange-bridge", methods=["GET"])
def casino_exchange_bridge():
    """Unified wallet strip: casino balance + exchange profit cash-out."""
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        from backend.services.exchange_user_controller_service import hub_state, load_config as ctrl_cfg

        hub = hub_state(user_id)
        pub = casino_service.get_public_config()
        rm = (pub.get("real_money") or {}) if isinstance(pub, dict) else {}
        bridge = rm.get("exchange_bridge") or {}
        ctrl = ctrl_cfg()
        return jsonify({
            "success": True,
            "user_id": user_id,
            "bridge": bridge,
            "mn2_balance": (hub.get("balances") or {}).get("mn2", 0),
            "shop_coins": (hub.get("balances") or {}).get("coins", 0),
            "exchange_profit_usd": hub.get("cash_out_available_usd", 0),
            "rental_count": hub.get("rental_count", 0),
            "controller_url": bridge.get("exchange_page_url") or "/exchange#cex-control-center",
            "cross_promo": bridge.get("cross_promo") or ctrl.get("casino_bridge", {}).get("note", ""),
            "casino_coins_per_usd": (ctrl.get("cash_out") or {}).get("casino_coins_per_usd", 100),
        }), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/history", methods=["GET"])
def casino_history():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        limit = request.args.get("limit", 25)
        return jsonify(casino_service.get_history(user_id, limit=limit)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/coin-flip", methods=["POST"])
def casino_coin_flip():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_coin_flip(
            user_id=user_id,
            bet=data.get("bet"),
            choice=(data.get("choice") or "").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/dice", methods=["POST"])
def casino_dice():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_dice(
            user_id=user_id,
            bet=data.get("bet"),
            guess=data.get("guess"),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/rps-bet", methods=["POST"])
def casino_rps_bet():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_rps_bet(
            user_id=user_id,
            bet=data.get("bet"),
            choice=(data.get("choice") or "").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/battle-rps-distribution", methods=["GET"])
def casino_battle_rps_distribution():
    try:
        difficulty = request.args.get("difficulty")
        player_move = request.args.get("player_move")
        return jsonify(casino_service.get_battle_rps_distribution(
            difficulty=difficulty,
            player_move=player_move,
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/battle-outcome-distribution", methods=["GET"])
def casino_battle_outcome_distribution():
    try:
        difficulty = request.args.get("difficulty")
        return jsonify(casino_service.get_battle_outcome_distribution(difficulty=difficulty)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/rps-distribution", methods=["POST"])
def casino_rps_distribution_bet():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_rps_distribution_bet(
            user_id=user_id,
            bet=data.get("bet"),
            prediction=(data.get("prediction") or data.get("choice") or "").strip(),
            difficulty=(data.get("difficulty") or "").strip() or None,
            player_move=(data.get("player_move") or "").strip() or None,
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/quests", methods=["GET"])
def casino_quests():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_daily_quests(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/quests/claim", methods=["POST"])
def casino_quest_claim():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.claim_daily_quest(user_id, data.get("quest_id"))
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/leaderboard", methods=["GET"])
def casino_leaderboard():
    try:
        period = request.args.get("period", "today")
        limit = request.args.get("limit", 10)
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_leaderboard(
            period=period,
            limit=limit,
            user_id=user_id,
            currency=_currency_from_query(),
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/global/leaderboard", methods=["GET"])
def casino_global_leaderboard():
    try:
        from backend.services import casino_global_controller
        period = request.args.get("period", "today")
        limit = request.args.get("limit", 25)
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_global_controller.get_global_leaderboard(
            period=period,
            limit=limit,
            user_id=user_id,
            currency=_currency_from_query(),
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/global/stats", methods=["GET"])
def casino_global_stats():
    try:
        from backend.services import casino_global_controller
        return jsonify(casino_global_controller.get_global_stats()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/revenue/daily", methods=["GET"])
def casino_revenue_daily():
    try:
        from backend.services import casino_revenue_report
        days = request.args.get("days", 7)
        return jsonify(casino_revenue_report.daily_reports(days=days)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/revenue/report/today", methods=["GET"])
def casino_revenue_today():
    try:
        from backend.services import casino_revenue_report
        return jsonify(casino_revenue_report.today_summary()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/free-daily-bet", methods=["POST"])
def casino_free_daily_bet():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_free_daily_bet(
            user_id=user_id,
            choice=(data.get("choice") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/double-or-nothing", methods=["POST"])
def casino_double_or_nothing():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_double_or_nothing(user_id, data.get("bet_id"))
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/personal-bests", methods=["GET"])
def casino_personal_bests():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_personal_bests(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/hall-of-fame", methods=["GET"])
def casino_hall_of_fame():
    try:
        limit = request.args.get("limit", 3)
        return jsonify(casino_service.get_hall_of_fame(limit=limit)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/big-wins/hall-of-fame", methods=["GET"])
def casino_big_win_hall_of_fame():
    try:
        days = request.args.get("days", 7, type=int)
        limit = request.args.get("limit", 15, type=int)
        currency = request.args.get("currency") or None
        return jsonify(casino_service.get_big_win_hall_of_fame(
            days=days, limit=limit, currency=currency,
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/slot-of-the-day", methods=["GET"])
def casino_slot_of_the_day():
    try:
        return jsonify(casino_service.get_slot_of_the_day()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/responsible-gaming/status", methods=["GET"])
def casino_responsible_gaming_status():
    try:
        from backend.services.casino_responsible_gaming import status_for_user
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        currency = _currency_from_query()
        return jsonify(status_for_user(user_id, currency)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/revenue/reconcile", methods=["GET"])
def casino_revenue_reconcile():
    try:
        from backend.services import casino_revenue_report
        day = request.args.get("day")
        return jsonify(casino_revenue_report.reconcile_check(day=day)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/shop/rtp-audit", methods=["GET"])
def casino_shop_rtp_audit():
    try:
        from backend.services import casino_shop_service
        return jsonify(casino_shop_service.audit_rtp_compliance()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/mystery-coin-flip", methods=["POST"])
def casino_mystery_coin_flip():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_mystery_coin_flip(
            user_id=user_id,
            bet=data.get("bet"),
            choice=(data.get("choice") or "").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/scratch-card", methods=["POST"])
def casino_scratch_card():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_scratch_card(
            user_id=user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/battle-outcome", methods=["POST"])
def casino_battle_outcome_bet():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_battle_outcome_bet(
            user_id=user_id,
            bet=data.get("bet"),
            prediction=(data.get("prediction") or "").strip(),
            difficulty=(data.get("difficulty") or "").strip() or None,
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/counter-pick-hint", methods=["GET"])
def casino_counter_pick_hint():
    try:
        difficulty = request.args.get("difficulty")
        player_move = request.args.get("player_move")
        return jsonify(casino_service.get_counter_pick_hint(
            difficulty=difficulty,
            player_move=player_move,
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/rps-counter-pick", methods=["POST"])
def casino_rps_counter_pick():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_rps_counter_pick(
            user_id=user_id,
            bet=data.get("bet"),
            choice=(data.get("choice") or "").strip(),
            difficulty=(data.get("difficulty") or "").strip() or None,
            player_move=(data.get("player_move") or "").strip() or None,
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


_LEGACY_SLOT_SUCCESSOR = "/api/casino/play/slot"
# Default Sunset (RFC 8594). Override with casino_config.json key legacy_slot_sunset
# or env CASINO_LEGACY_SLOT_SUNSET (HTTP-date string).
_LEGACY_SLOT_SUNSET_DEFAULT = "Wed, 30 Jun 2027 23:59:59 GMT"


def _legacy_slot_sunset() -> str:
    env = (os.environ.get("CASINO_LEGACY_SLOT_SUNSET") or "").strip()
    if env:
        return env
    try:
        raw = (casino_service._load_config() or {}).get("legacy_slot_sunset")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    except Exception:
        pass
    return _LEGACY_SLOT_SUNSET_DEFAULT


def _legacy_slot_response(result: dict):
    """Legacy slot-classic/slot-diamond aliases: same payload as play/slot plus deprecation headers (KTD6)."""
    response = jsonify(result)
    response.status_code = 200 if result.get("success") else 400
    response.headers["Deprecation"] = "true"
    response.headers["Sunset"] = _legacy_slot_sunset()
    response.headers["Link"] = f'<{_LEGACY_SLOT_SUCCESSOR}>; rel="successor-version"'
    return response


@casino_bp.route("/api/casino/play/slot-classic", methods=["POST"])
def casino_slot_classic():
    """Deprecated alias: use POST /api/casino/play/slot with slot_id=slot_classic."""
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_slot_classic(
            user_id=user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
        )
        return _legacy_slot_response(result)
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/slot-diamond", methods=["POST"])
def casino_slot_diamond():
    """Deprecated alias: use POST /api/casino/play/slot with slot_id=slot_diamond."""
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_slot_diamond(
            user_id=user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
        )
        return _legacy_slot_response(result)
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/slots", methods=["GET"])
def casino_list_slots():
    try:
        lite_raw = (request.args.get("lite") or "1").strip().lower()
        lite = lite_raw not in ("0", "false", "no", "full")
        return jsonify(casino_service.list_slot_machines(lite=lite)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/slots/highscores", methods=["GET"])
def casino_slot_highscores():
    try:
        return jsonify(casino_service.get_slot_highscores(
            limit=request.args.get("limit", 12),
            days=request.args.get("days", 7),
            currency=_currency_from_query(),
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/slots/<slot_id>", methods=["GET"])
def casino_get_slot(slot_id: str):
    try:
        result = casino_service.get_slot_machine(slot_id)
        return jsonify(result), 200 if result.get("success") else 404
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/slot", methods=["POST"])
def casino_play_slot():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        slot_id = (data.get("slot_id") or data.get("game") or "").strip()
        if not slot_id:
            return jsonify({"success": False, "error": "slot_id required"}), 400
        if not slot_id.startswith("slot_"):
            slot_id = "slot_" + slot_id
        result = casino_service.play_slot(
            user_id=user_id,
            slot_id=slot_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
            buy_bonus=bool(data.get("buy_bonus")),
            hold_spin_continue=bool(data.get("hold_spin_continue")),
            race_id=(data.get("race_id") or "").strip() or None,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/slot/race", methods=["POST"])
def casino_play_slot_race_create():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        opponent_id = (data.get("opponent_id") or data.get("opponent") or "").strip()
        slot_id = (data.get("slot_id") or data.get("game") or "").strip()
        if not slot_id:
            return jsonify({"success": False, "error": "slot_id required"}), 400
        result = casino_service.create_slot_race(
            user_id=user_id,
            opponent_id=opponent_id,
            slot_id=slot_id,
            target=float(data.get("target") or 25),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/slot/bonus/pick", methods=["POST"])
def casino_play_slot_bonus_pick():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        bonus_id = (data.get("bonus_id") or "").strip()
        if not bonus_id:
            return jsonify({"success": False, "error": "bonus_id required"}), 400
        if "chest_index" not in data and "chest" not in data:
            return jsonify({"success": False, "error": "chest_index required"}), 400
        chest_index = data.get("chest_index", data.get("chest"))
        result = casino_service.pick_slot_bonus(
            user_id=user_id,
            bonus_id=bonus_id,
            chest_index=chest_index,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/crash", methods=["POST"])
def casino_crash_start():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.start_crash_round(
            user_id=user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
            auto_cashout=data.get("auto_cashout"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/crash/cashout", methods=["POST"])
def casino_crash_cashout():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.cashout_crash_round(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
            multiplier=data.get("multiplier"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/plinko", methods=["POST"])
def casino_plinko():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_plinko(
            user_id=user_id,
            bet=data.get("bet"),
            risk=(data.get("risk") or "medium").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/wheel", methods=["POST"])
def casino_wheel():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_wheel(
            user_id=user_id,
            bet=data.get("bet"),
            risk=(data.get("risk") or "medium").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/mines", methods=["POST"])
def casino_mines_start():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.start_mines_round(
            user_id=user_id,
            bet=data.get("bet"),
            mines=data.get("mines", 3),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/mines/reveal", methods=["POST"])
def casino_mines_reveal():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.reveal_mines_tile(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
            tile=data.get("tile"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/mines/cashout", methods=["POST"])
def casino_mines_cashout():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.cashout_mines_round(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/keno", methods=["POST"])
def casino_keno():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_keno(
            user_id=user_id,
            bet=data.get("bet"),
            spots=data.get("spots") or [],
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/roulette", methods=["POST"])
def casino_roulette():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_roulette(
            user_id=user_id,
            bet=data.get("bet"),
            bet_type=(data.get("bet_type") or "").strip(),
            selection=data.get("selection"),
            currency=_currency_from_body(data),
            side_bet=data.get("side_bet") if isinstance(data.get("side_bet"), dict) else None,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/hilo", methods=["POST"])
def casino_hilo_start():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.start_hilo_round(
            user_id=user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/hilo/guess", methods=["POST"])
def casino_hilo_guess():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.hilo_guess(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
            direction=(data.get("direction") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/hilo/cashout", methods=["POST"])
def casino_hilo_cashout():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.hilo_cashout(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/blackjack", methods=["POST"])
def casino_blackjack_start():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.start_blackjack_round(
            user_id=user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/blackjack/hit", methods=["POST"])
def casino_blackjack_hit():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.blackjack_hit(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/blackjack/stand", methods=["POST"])
def casino_blackjack_stand():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.blackjack_stand(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/blackjack/double", methods=["POST"])
def casino_blackjack_double():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.blackjack_double(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/baccarat", methods=["POST"])
def casino_baccarat():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.play_baccarat(
            user_id=user_id,
            bet=data.get("bet"),
            side=(data.get("side") or data.get("choice") or "").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/video-poker", methods=["POST"])
def casino_video_poker_start():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.start_video_poker_round(
            user_id=user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/play/video-poker/draw", methods=["POST"])
def casino_video_poker_draw():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.video_poker_draw(
            user_id=user_id,
            round_id=(data.get("round_id") or "").strip(),
            hold=data.get("hold"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/video-poker/ladder", methods=["GET"])
def casino_video_poker_ladder():
    try:
        from backend.services import casino_video_poker_ladder_service

        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_video_poker_ladder_service.get_ladder_status(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/progression", methods=["GET"])
def casino_progression():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_progression(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/achievements", methods=["GET"])
def casino_achievements():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_achievements(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/daily-wheel", methods=["GET"])
def casino_daily_wheel_status():
    """Wheel status for the signed-in player: available / already spun / locked."""
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_daily_wheel_status(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


_DAILY_WHEEL_ERROR_STATUS = {
    "DAILY_WHEEL_LOCKED": 403,
    "DAILY_WHEEL_CREDIT_FAILED": 500,
}


@casino_bp.route("/api/casino/daily-wheel/spin", methods=["POST"])
def casino_daily_wheel_spin():
    try:
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.spin_daily_wheel(user_id)
        if result.get("success"):
            return jsonify(result), 200
        return jsonify(result), _DAILY_WHEEL_ERROR_STATUS.get(result.get("code"), 400)
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels", methods=["GET"])
def casino_duels_list():
    try:
        status = request.args.get("status") or "open"
        return jsonify(casino_service.list_pvp_duels(status=status)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/create", methods=["POST"])
def casino_duels_create():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.create_pvp_duel(
            user_id=user_id,
            bet=data.get("bet"),
            game=(data.get("game") or "coin_flip").strip(),
            choice=(data.get("choice") or "").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/accept", methods=["POST"])
def casino_duels_accept():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.accept_pvp_duel(
            user_id=user_id,
            duel_id=(data.get("duel_id") or "").strip(),
            choice=(data.get("choice") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/shop/catalog", methods=["GET"])
def casino_shop_catalog():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_shop_catalog(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/shop/owned", methods=["GET"])
def casino_shop_owned():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_shop_owned(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/shop/purchase", methods=["POST"])
def casino_shop_purchase():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.purchase_shop_item(
            user_id=user_id,
            item_id=(data.get("item_id") or "").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/trophies", methods=["GET"])
def casino_trophies():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_casino_trophies(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/rivals", methods=["GET"])
@casino_bp.route("/api/casino/rival-board", methods=["GET"])
def casino_rivals():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        period = request.args.get("period", "week")
        return jsonify(casino_service.get_rival_board(
            user_id, period=period, currency=_currency_from_query(),
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/achievement-races", methods=["GET"])
def casino_achievement_races():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_achievement_races(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crew-leaderboard", methods=["GET"])
def casino_crew_leaderboard():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_crew_casino_leaderboard(
            user_id, currency=_currency_from_query(),
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crew/leaderboard", methods=["GET"])
def casino_crew_leaderboard_v2():
    """Wave 2 alias — weekly crew net leaderboard with discord guild metadata."""
    return casino_crew_leaderboard()


@casino_bp.route("/api/casino/seasonal/slots", methods=["GET"])
def casino_seasonal_slots():
    try:
        return jsonify(casino_service.get_seasonal_slots()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/vip/lounge", methods=["GET"])
def casino_vip_lounge():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_vip_lounge(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/fairness/export", methods=["GET"])
def casino_fairness_export():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        limit = request.args.get("limit", 100, type=int)
        fmt = (request.args.get("format") or "csv").strip().lower()
        if fmt == "json":
            return jsonify(casino_service.export_fairness_audit(user_id, limit=limit)), 200
        from flask import Response
        csv_body = casino_service.fairness_audit_csv(user_id, limit=limit)
        filename = f"casino-fairness-{user_id[:16]}.csv"
        return Response(
            csv_body,
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/activity-feed/stream", methods=["GET"])
def casino_activity_feed_stream():
    """SSE stream of recent casino wins from ledger mirror — poll fallback in JS."""
    import json
    import time
    from flask import Response, request, stream_with_context

    interval = max(3, min(int(request.args.get("interval", 8)), 60))
    limit = max(3, min(int(request.args.get("limit", 12)), 50))
    currency = request.args.get("currency")
    max_ticks = request.args.get("max_ticks", type=int)

    def generate():
        yield "data: " + json.dumps({
            "type": "connected",
            "channel": "casino_wins",
            "interval_sec": interval,
        }) + "\n\n"
        last_sig = None
        tick = 0
        while True:
            try:
                payload = casino_service.get_activity_feed(limit=limit, currency=currency)
                feed = payload.get("feed") or []
                sig = json.dumps(feed[:3], sort_keys=True, default=str)
                if sig != last_sig:
                    last_sig = sig
                    yield "data: " + json.dumps({
                        "type": "wins",
                        "feed": feed,
                        "count": len(feed),
                        "ts": time.time(),
                    }) + "\n\n"
                else:
                    yield "data: " + json.dumps({"type": "heartbeat", "ts": time.time()}) + "\n\n"
            except Exception as exc:
                yield "data: " + json.dumps({"type": "error", "error": str(exc)}) + "\n\n"
            tick += 1
            if max_ticks is not None and tick >= max_ticks:
                break
            time.sleep(interval)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@casino_bp.route("/api/casino/tournaments", methods=["GET"])
def casino_tournaments_list():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.list_tournaments(user_id=user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/tournaments/<tournament_id>", methods=["GET"])
def casino_tournament_detail(tournament_id):
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_tournament(tournament_id, user_id=user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/tournaments/join", methods=["POST"])
def casino_tournament_join():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.join_tournament(
            user_id=user_id,
            tournament_id=(data.get("tournament_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/tournaments/reconcile", methods=["GET"])
def casino_tournaments_reconcile():
    try:
        return jsonify(casino_service.reconcile_tournaments()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/fairness/seed", methods=["GET"])
def casino_fairness_seed():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_fairness_state(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/fairness/client-seed", methods=["POST"])
def casino_fairness_client_seed():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.set_fairness_client_seed(user_id, (data.get("client_seed") or "").strip())
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/fairness/rotate", methods=["POST"])
def casino_fairness_rotate():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.rotate_fairness(user_id, (data.get("client_seed") or "").strip() or None)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/fairness/verify", methods=["POST"])
def casino_fairness_verify():
    try:
        data = request.get_json(silent=True) or {}
        result = casino_service.verify_fairness(
            server_seed=(data.get("server_seed") or "").strip(),
            client_seed=(data.get("client_seed") or "").strip(),
            nonce=data.get("nonce"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/jackpots", methods=["GET"])
def casino_jackpots():
    try:
        return jsonify(casino_service.get_jackpots()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/jackpots/reconcile", methods=["GET"])
def casino_jackpots_reconcile():
    try:
        return jsonify(casino_service.reconcile_jackpots()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/activity-feed", methods=["GET"])
def casino_activity_feed():
    try:
        limit = request.args.get("limit", 12)
        currency = request.args.get("currency")
        return jsonify(casino_service.get_activity_feed(limit=limit, currency=currency)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/activity-stats", methods=["GET"])
def casino_activity_stats():
    try:
        days = request.args.get("days", 5)
        currency = request.args.get("currency")
        return jsonify(casino_service.get_activity_stats(days=days, currency=currency)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/preferences", methods=["GET", "POST"])
def casino_social_preferences():
    try:
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        if request.method == "GET":
            return jsonify(casino_service.get_casino_social_preferences(user_id)), 200
        data = request.get_json(silent=True) or {}
        result = casino_service.set_casino_social_preferences(
            user_id,
            share_wins=data.get("share_wins"),
            country_code=data.get("country_code"),
            email_win_digest=data.get("email_win_digest"),
            digest_email=data.get("digest_email"),
            push_free_daily=data.get("push_free_daily"),
            push_jackpot=data.get("push_jackpot"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/house-stats", methods=["GET"])
def casino_house_stats():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_house_stats(user_id, currency=_currency_from_query())), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social-mini-board", methods=["GET"])
def casino_social_mini_board():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        period = request.args.get("period", "today")
        limit = request.args.get("limit", 5)
        return jsonify(casino_service.get_social_mini_board(
            user_id=user_id,
            period=period,
            limit=limit,
            currency=_currency_from_query(),
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


def _casino_ops_ok() -> bool:
    secret = (
        os.environ.get("DISCORD_OPS_SECRET")
        or os.environ.get("MN2_OPS_SECRET")
        or os.environ.get("MN2_SCAN_SECRET")
        or ""
    ).strip()
    if not secret:
        return False
    import hmac

    candidates = (
        request.headers.get("X-Ops-Secret"),
        request.headers.get("X-Ops-Token"),
        request.args.get("ops_secret"),
        request.args.get("token"),
    )
    return any(
        hmac.compare_digest(str(c).strip().encode(), secret.encode()) for c in candidates if c
    )


@casino_bp.route("/api/casino/mobile/config", methods=["GET"])
def casino_mobile_config():
    try:
        from backend.services import casino_social_service
        return jsonify(casino_social_service.get_mobile_config()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/mn2/buyin-packs", methods=["GET"])
def casino_mn2_buyin_packs():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_mn2_buyin_packs(user_id=user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/mn2/buyin", methods=["POST"])
def casino_mn2_buyin():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        if user_id.strip().lower() == "default_user":
            return jsonify({
                "success": False,
                "error": "Create an account first",
                "code": "ACCOUNT_REQUIRED",
            }), 400
        from backend.services.account_security_service import check_real_money_action

        token = (data.get("verification_token") or data.get("security_token") or "").strip() or None
        sec_err = check_real_money_action(user_id, verification_token=token)
        if sec_err:
            return jsonify({
                "success": False,
                "error": sec_err,
                "code": "PASSWORD_VERIFICATION_REQUIRED",
                "requires_verification": True,
            }), 403
        result = casino_service.purchase_mn2_buyin_pack(
            user_id=user_id,
            pack_id=(data.get("pack_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/links", methods=["GET"])
def casino_social_links():
    try:
        from backend.services import casino_social_service
        return jsonify(casino_social_service.get_social_links()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/share/big-win", methods=["POST"])
def casino_share_big_win():
    try:
        from backend.services import casino_social_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        mult = data.get("multiplier")
        result = casino_social_service.build_big_win_share(
            user_id,
            game=(data.get("game") or "").strip() or None,
            net=data.get("net"),
            currency=(data.get("currency") or "").strip() or None,
            multiplier=float(mult) if mult is not None else None,
            bet_id=(data.get("bet_id") or "").strip() or None,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/share/big-win/card.svg", methods=["GET"])
def casino_share_big_win_card_svg():
    try:
        from flask import Response
        from backend.services import casino_social_service
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        mult = request.args.get("mult") or request.args.get("multiplier")
        svg = casino_social_service.build_big_win_svg(
            game=(request.args.get("game") or "").strip() or None,
            net=request.args.get("net", type=float),
            currency=(request.args.get("currency") or "").strip() or None,
            multiplier=float(mult) if mult is not None else None,
            handle=casino_social_service.anonymize_user(user_id) if user_id else "Player",
            aspect=(request.args.get("aspect") or "landscape").strip(),
        )
        return Response(svg, mimetype="image/svg+xml")
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/share/big-win/clip", methods=["POST"])
def casino_share_big_win_clip():
    """Encode a 9:16 TikTok/Reels clip from the last big-win card."""
    try:
        from backend.services.casino_clip_export_service import export_big_win_clip
        from backend.services import casino_social_service

        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        mult = data.get("multiplier")
        result = export_big_win_clip(
            user_id=user_id,
            game=(data.get("game") or "").strip() or None,
            net=float(data.get("net") or 0),
            currency=(data.get("currency") or "coins").strip() or "coins",
            multiplier=float(mult) if mult is not None else None,
            handle=casino_social_service.anonymize_user(user_id) if user_id else "Player",
            duration_sec=float(data.get("duration_sec") or 4),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/share/big-win/clip/file/<path:filename>", methods=["GET"])
def casino_share_big_win_clip_file(filename: str):
    try:
        from flask import send_file
        from backend.services.casino_clip_export_service import resolve_clip_file

        path, mime = resolve_clip_file(filename)
        if not path:
            return jsonify({"success": False, "error": "not_found"}), 404
        return send_file(path, mimetype=mime, as_attachment=False, download_name=os.path.basename(path))
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/push/vapid-public-key", methods=["GET"])
def casino_push_vapid_public_key():
    try:
        from backend.services.casino_push_service import get_vapid_public_key

        return jsonify(get_vapid_public_key()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/push/subscribe", methods=["POST"])
def casino_push_subscribe():
    try:
        from backend.services.casino_push_service import subscribe

        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = subscribe(user_id, data.get("subscription") or data)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/push/unsubscribe", methods=["POST", "DELETE"])
def casino_push_unsubscribe():
    try:
        from backend.services.casino_push_service import unsubscribe

        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = unsubscribe(user_id, (data.get("endpoint") or request.args.get("endpoint") or "").strip() or None)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/ops/push-broadcast", methods=["POST"])
def casino_ops_push_broadcast():
    if not _casino_ops_ok():
        return jsonify({"success": False, "error": "ops_secret_required"}), 403
    try:
        from backend.services.casino_push_service import broadcast, notify_free_daily_available

        data = request.get_json(silent=True) or {}
        kind = (data.get("kind") or request.args.get("kind") or "").strip().lower()
        if kind in ("free_daily", "daily", "flip"):
            return jsonify(notify_free_daily_available()), 200
        result = broadcast(
            title=(data.get("title") or "MasterNoder Casino").strip(),
            body=(data.get("body") or "Open the lounge").strip(),
            url=(data.get("url") or "/casino/").strip(),
            tag=(data.get("tag") or "casino").strip(),
            prefer_pref=(data.get("prefer_pref") or None),
        )
        return jsonify(result), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/ops/weekly-win-digest", methods=["POST"])
def casino_ops_weekly_win_digest():
    if not _casino_ops_ok():
        return jsonify({"success": False, "error": "ops_secret_required"}), 403
    try:
        from backend.services.casino_win_digest_service import run_weekly_win_digest

        force = request.args.get("force", "0") in ("1", "true", "yes") or (
            (request.get_json(silent=True) or {}).get("force") is True
        )
        return jsonify(run_weekly_win_digest(force=force)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/partner/<code>/stats", methods=["GET"])
def casino_partner_stats(code: str):
    try:
        from backend.services.casino_partner_affiliate_service import partner_stats

        return jsonify(partner_stats(code)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/partner/resolve/<code>", methods=["GET"])
def casino_partner_resolve(code: str):
    try:
        from backend.services.casino_partner_affiliate_service import resolve_code

        return jsonify(resolve_code(code)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/ops/partners", methods=["GET", "POST"])
def casino_ops_partners():
    try:
        from backend.services.casino_partner_affiliate_service import list_partners, upsert_partner

        if request.method == "GET":
            want_all = request.args.get("all") == "1"
            if want_all and not _casino_ops_ok():
                return jsonify({"success": False, "error": "ops_secret_required"}), 403
            return jsonify(list_partners(include_inactive=want_all)), 200
        if not _casino_ops_ok():
            return jsonify({"success": False, "error": "ops_secret_required"}), 403
        data = request.get_json(silent=True) or {}
        result = upsert_partner(
            code=(data.get("code") or "").strip(),
            partner_id=(data.get("partner_id") or "").strip(),
            display_name=(data.get("display_name") or "").strip(),
            referrer_user_id=(data.get("referrer_user_id") or "").strip(),
            utm_source=(data.get("utm_source") or "partner").strip(),
            utm_medium=(data.get("utm_medium") or "streamer").strip(),
            utm_campaign=(data.get("utm_campaign") or "casino_traffic").strip(),
            active=bool(data.get("active", True)),
            notes=(data.get("notes") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crash-crew/rooms", methods=["GET"])
def casino_crash_crew_rooms():
    try:
        from backend.services import casino_crash_crew_service
        limit = request.args.get("limit", 12, type=int)
        return jsonify(casino_crash_crew_service.list_open_rooms(limit=limit)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crash-crew/create", methods=["POST"])
def casino_crash_crew_create():
    try:
        from backend.services import casino_crash_crew_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_crash_crew_service.create_room(
            user_id,
            data.get("bet"),
            currency=_currency_from_body(data),
            max_players=data.get("max_players"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crash-crew/join", methods=["POST"])
def casino_crash_crew_join():
    try:
        from backend.services import casino_crash_crew_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_crash_crew_service.join_room(
            user_id,
            (data.get("room_id") or "").strip(),
            auto_cashout=data.get("auto_cashout"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crash-crew/launch", methods=["POST"])
def casino_crash_crew_launch():
    try:
        from backend.services import casino_crash_crew_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_crash_crew_service.launch_room(
            user_id,
            (data.get("room_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crash-crew/room/<room_id>", methods=["GET"])
def casino_crash_crew_room(room_id):
    try:
        from backend.services import casino_crash_crew_service
        return jsonify(casino_crash_crew_service.get_room(room_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/crash-crew/cashout", methods=["POST"])
def casino_crash_crew_cashout():
    try:
        from backend.services import casino_crash_crew_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_crash_crew_service.cashout(
            user_id,
            (data.get("room_id") or "").strip(),
            multiplier=data.get("multiplier"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/streak-shield", methods=["GET"])
def casino_streak_shield_status():
    try:
        from backend.services import casino_streak_shield_service
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_streak_shield_service.status(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/streak-shield/apply", methods=["POST"])
def casino_streak_shield_apply():
    try:
        from backend.services import casino_streak_shield_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_streak_shield_service.apply_shield(
            user_id,
            bet=data.get("bet"),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/coupons/redeem-lab", methods=["POST"])
def casino_coupon_redeem_lab():
    """Lab quest completion hook — alias for coupon redeem."""
    try:
        from backend.services import casino_coupon_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_coupon_service.redeem(
            user_id,
            (data.get("code") or data.get("coupon") or "LAB-FREEBET").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/agents/spectate", methods=["GET"])
def casino_agents_spectate():
    try:
        import backend.services.casino_agents_service as agents
        limit = request.args.get("limit", 20, type=int)
        return jsonify(agents.get_spectator_feed(limit=limit)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/plinko-battle/create", methods=["POST"])
def casino_plinko_battle_create():
    try:
        from backend.services import casino_game_duel_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_game_duel_service.create_plinko_battle(
            user_id,
            data.get("bet"),
            risk=(data.get("risk") or "medium").strip(),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/plinko-battle/accept", methods=["POST"])
def casino_plinko_battle_accept():
    try:
        from backend.services import casino_game_duel_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_game_duel_service.accept_plinko_battle(
            user_id,
            (data.get("duel_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/plinko-battle", methods=["GET"])
def casino_plinko_battle_list():
    try:
        from backend.services import casino_game_duel_service
        status = request.args.get("status", "open")
        return jsonify(casino_game_duel_service.list_game_duels("plinko_battle", status=status)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/mines/create", methods=["POST"])
def casino_mines_duel_create():
    try:
        from backend.services import casino_game_duel_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_game_duel_service.create_mines_duel(
            user_id,
            data.get("bet"),
            currency=_currency_from_body(data),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/mines/accept", methods=["POST"])
def casino_mines_duel_accept():
    try:
        from backend.services import casino_game_duel_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_game_duel_service.accept_mines_duel(
            user_id,
            (data.get("duel_id") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/mines/pick", methods=["POST"])
def casino_mines_duel_pick():
    try:
        from backend.services import casino_game_duel_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_game_duel_service.pick_mines_duel_tile(
            user_id,
            (data.get("duel_id") or "").strip(),
            data.get("tile"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/mines", methods=["GET"])
def casino_mines_duel_list():
    try:
        from backend.services import casino_game_duel_service
        status = request.args.get("status", "open")
        return jsonify(casino_game_duel_service.list_mines_duels(status=status)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/mines/<duel_id>", methods=["GET"])
def casino_mines_duel_get(duel_id):
    try:
        from backend.services import casino_game_duel_service
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_game_duel_service.get_mines_duel(duel_id, user_id=user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/coupons/redeem", methods=["POST"])
def casino_coupon_redeem():
    try:
        from backend.services import casino_coupon_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_coupon_service.redeem(
            user_id,
            (data.get("code") or data.get("coupon") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/meta/pixel", methods=["GET"])
def casino_meta_pixel():
    """Public Meta Pixel bootstrap config (pixel id is not a secret)."""
    try:
        from backend.services import casino_social_service
        return jsonify(casino_social_service.get_meta_pixel_config()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/referral", methods=["GET"])
def casino_social_referral():
    try:
        from backend.services import casino_social_service
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_social_service.get_referral_invite(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/referral/landing", methods=["GET"])
def casino_social_referral_landing():
    try:
        from backend.services import casino_social_service
        code = (request.args.get("code") or request.args.get("ref") or "").strip()
        return jsonify(casino_social_service.get_referral_landing(code)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/referral/register", methods=["POST"])
def casino_social_referral_register():
    try:
        from backend.services import casino_social_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_social_service.register_casino_referral(
            user_id,
            data.get("referral_code") or data.get("ref") or "",
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/referral/leaderboard", methods=["GET"])
def casino_social_referral_leaderboard():
    try:
        from backend.services import casino_social_service
        limit = request.args.get("limit", 10, type=int)
        return jsonify(casino_social_service.get_referral_leaderboard(limit=limit)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/referral/quests", methods=["GET"])
def casino_social_referral_quests():
    try:
        from backend.services import casino_social_service
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_social_service.get_referral_quests(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/referral/daily-share", methods=["POST"])
def casino_social_referral_daily_share():
    try:
        from backend.services import casino_social_service
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_social_service.claim_daily_invite_share(user_id)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/referral/weekly-payout", methods=["POST", "GET"])
def casino_social_referral_weekly_payout():
    """Pay / preview weekly Invite Party host prizes (ops or cron)."""
    try:
        from backend.services import casino_social_service
        ops = (os.environ.get("DISCORD_OPS_SECRET") or os.environ.get("ADMIN_OPS_SECRET") or "").strip()
        provided = (request.headers.get("X-Ops-Secret") or request.args.get("ops_secret") or "").strip()
        dry_run = request.args.get("dry_run", "0") in ("1", "true", "yes") or (
            (request.get_json(silent=True) or {}).get("dry_run") is True
        )
        if request.method == "POST" and not dry_run:
            import hmac

            if not ops or not provided or not hmac.compare_digest(provided.encode(), ops.encode()):
                return jsonify({"success": False, "error": "ops_secret_required"}), 403
        result = casino_social_service.payout_weekly_invite_party_prizes(dry_run=dry_run or request.method == "GET")
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/follow", methods=["GET", "POST", "DELETE"])
def casino_social_follow():
    try:
        from backend.services import casino_social_service
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        if request.method == "GET":
            period = request.args.get("period", "week")
            limit = request.args.get("limit", 5, type=int)
            currency = _currency_from_query()
            return jsonify(casino_social_service.get_top_players_to_follow(
                user_id, period=period, limit=limit, currency=currency,
            )), 200
        data = request.get_json(silent=True) or {}
        target = (data.get("target_user_id") or request.args.get("target_user_id") or "").strip()
        if request.method == "DELETE":
            return jsonify(casino_social_service.unfollow_player(user_id, target)), 200
        return jsonify(casino_social_service.follow_player(user_id, target)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/follow/list", methods=["GET"])
def casino_social_follow_list():
    try:
        from backend.services import casino_social_service
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_social_service.get_follow_state(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/feed/reactions", methods=["GET", "POST"])
def casino_social_feed_reactions():
    try:
        from backend.services import casino_social_service
        if request.method == "GET":
            raw_ids = request.args.get("item_ids") or ""
            item_ids = [x.strip() for x in raw_ids.split(",") if x.strip()] or None
            return jsonify(casino_social_service.get_feed_reactions(item_ids)), 200
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_social_service.react_to_feed_item(
            user_id,
            data.get("item_id") or data.get("bet_id") or "",
            data.get("reaction") or "",
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/social/crew-challenge", methods=["GET"])
def casino_social_crew_challenge():
    try:
        from backend.services import casino_social_service
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_social_service.get_crew_casino_challenge_hook(
            user_id, currency=_currency_from_query(),
        )), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


def _fanout_dry_run(data: dict) -> bool:
    """Default dry_run=True for ops/cron safety unless explicitly disabled."""
    if "dry_run" not in data:
        return True
    if data.get("dry_run") is False:
        return False
    return bool(data.get("dry_run"))


@casino_bp.route("/api/casino/discord/notify", methods=["POST"])
def casino_discord_notify():
    """Internal/cron hook — fan out pending casino events to Discord #casino."""
    if not _casino_ops_ok():
        return jsonify({"success": False, "error": "unauthorized"}), 403
    try:
        from backend.services import casino_discord_fanout
        data = request.get_json(silent=True) or {}
        result = casino_discord_fanout.run_fanout(dry_run=_fanout_dry_run(data))
        return jsonify(result), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/news/platform", methods=["GET"])
def casino_news_platform():
    try:
        from backend.routes import platform_news_routes
        limit = request.args.get("limit", 10, type=int)
        items = platform_news_routes._load_news()
        casino_items = [i for i in items if (i.get("channel") or "") == "casino"][:limit]
        return jsonify({"success": True, "count": len(casino_items), "news": casino_items}), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/paypal/deposit-packs", methods=["GET"])
@casino_bp.route("/api/casino/deposit/packs", methods=["GET"])
def casino_paypal_deposit_packs():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_deposit_packs(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


def _casino_paypal_deposit_create():
    data = request.get_json(silent=True) or {}
    user_id = _resolve_casino_user_id(from_body=True, from_query=True)
    if user_id.strip().lower() == "default_user":
        return jsonify({
            "success": False,
            "error": "Create an account first",
            "code": "ACCOUNT_REQUIRED",
        }), 400
    result = casino_service.create_paypal_deposit_order(
        user_id=user_id,
        pack_id=(data.get("pack_id") or "").strip(),
        base_url=_casino_base_url(),
    )
    return jsonify(result), 200 if result.get("success") else 400


@casino_bp.route("/api/casino/paypal/deposit", methods=["POST"])
@casino_bp.route("/api/casino/deposit/paypal/create", methods=["POST"])
def casino_paypal_deposit():
    try:
        return _casino_paypal_deposit_create()
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/paypal/capture", methods=["POST"])
def casino_paypal_capture():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        order_id = data.get("order_id") or request.args.get("token") or request.args.get("order_id")
        result = casino_service.capture_paypal_deposit(
            user_id=user_id,
            order_id=order_id,
            pack_id=(data.get("pack_id") or request.args.get("pack_id") or "").strip() or None,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/withdraw/config", methods=["GET"])
def casino_withdraw_config():
    try:
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(casino_service.get_withdraw_config(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/withdraw", methods=["POST"])
def casino_withdraw():
    try:
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_service.request_fiat_withdraw(
            user_id=user_id,
            amount_usd=data.get("amount_usd") or data.get("amount") or 0,
            paypal_email=(data.get("paypal_email") or data.get("email") or "").strip(),
            idempotency_key=(data.get("idempotency_key") or data.get("request_id") or "").strip() or None,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/ops/income-summary", methods=["GET"])
def casino_ops_income_summary():
    if not _casino_ops_ok():
        return jsonify({"success": False, "error": "Unauthorized", "code": "OPS_AUTH_REQUIRED"}), 403
    try:
        from backend.services.house_income_aggregator import summarize
        hours = int(request.args.get("since_hours", 24))
        venue = (request.args.get("venue") or "all").strip().lower()
        return jsonify(summarize(since_hours=hours, venue=venue)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/callback/bet", methods=["POST"])
def casino_callback_bet():
    """External bet callback — debit MN2/coins. Requires MN2_CALLBACK_SECRET or bypass in dev."""
    from backend.services.mn2_callback_auth import callback_authorized
    if not callback_authorized():
        return jsonify({"success": False, "error": "Unauthorized callback"}), 403
    try:
        data = request.get_json(silent=True) or {}
        user_id = (data.get("user_id") or "").strip()
        currency = (data.get("currency") or "mn2").strip().lower()
        bet = float(data.get("amount") or data.get("bet") or 0)
        game = (data.get("game") or "external_callback").strip()
        if not user_id or bet <= 0:
            return jsonify({"success": False, "error": "user_id and positive amount required"}), 400
        result = casino_service._finalize_bet(
            user_id, game, bet, "callback_bet", 0,
            {"callback": True, "event": "bet", **(data.get("meta") or {})},
            currency=currency,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/callback/win", methods=["POST"])
def casino_callback_win():
    """External win callback — credit MN2/coins payout."""
    from backend.services.mn2_callback_auth import callback_authorized
    if not callback_authorized():
        return jsonify({"success": False, "error": "Unauthorized callback"}), 403
    try:
        data = request.get_json(silent=True) or {}
        user_id = (data.get("user_id") or "").strip()
        currency = (data.get("currency") or "mn2").strip().lower()
        payout = float(data.get("amount") or data.get("payout") or 0)
        bet = float(data.get("bet") or 0)
        game = (data.get("game") or "external_callback").strip()
        if not user_id or payout <= 0:
            return jsonify({"success": False, "error": "user_id and positive payout required"}), 400
        result = casino_service._finalize_bet(
            user_id, game, bet, "callback_win", payout,
            {"callback": True, "event": "win", **(data.get("meta") or {})},
            skip_stake=True,
            currency=currency,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


# --- Wave 4: keno syndicate, BJ tournaments, wheel raid, duel invites, rake progress, podcast bonus, hub nodes ---


@casino_bp.route("/api/casino/keno-syndicate/create", methods=["POST"])
def casino_keno_syndicate_create():
    try:
        from backend.services import casino_keno_syndicate_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_keno_syndicate_service.create_syndicate(
            user_id,
            data.get("stake") or data.get("bet"),
            currency=_currency_from_body(data),
            min_players=data.get("min_players"),
            max_players=data.get("max_players"),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/keno-syndicate/join", methods=["POST"])
def casino_keno_syndicate_join():
    try:
        from backend.services import casino_keno_syndicate_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_keno_syndicate_service.join_syndicate(
            user_id,
            (data.get("syndicate_id") or "").strip(),
            data.get("spots") or [],
            invite_code=(data.get("invite_code") or "").strip(),
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/keno-syndicate/draw", methods=["POST"])
def casino_keno_syndicate_draw():
    try:
        from backend.services import casino_keno_syndicate_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_keno_syndicate_service.draw_syndicate(
            (data.get("syndicate_id") or "").strip(),
            user_id=user_id,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/keno-syndicate", methods=["GET"])
def casino_keno_syndicate_list():
    try:
        from backend.services import casino_keno_syndicate_service
        status = request.args.get("status") or "open"
        return jsonify(casino_keno_syndicate_service.list_syndicates(status=status)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/keno-syndicate/<syndicate_id>", methods=["GET"])
def casino_keno_syndicate_get(syndicate_id):
    try:
        from backend.services import casino_keno_syndicate_service
        return jsonify(casino_keno_syndicate_service.get_syndicate(syndicate_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/duels/invite/<token>", methods=["GET"])
def casino_duel_invite_get(token):
    try:
        from backend.services import casino_game_duel_service
        return jsonify(casino_game_duel_service.resolve_invite_token(token)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/blackjack-tournaments", methods=["GET"])
def casino_bj_tournaments_list():
    try:
        from backend.services import casino_blackjack_tournament_service
        return jsonify(casino_blackjack_tournament_service.list_tournaments()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/blackjack-tournaments/open", methods=["GET"])
def casino_bj_tournaments_open():
    try:
        from backend.services import casino_blackjack_tournament_service
        return jsonify(casino_blackjack_tournament_service.get_or_create_open()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/blackjack-tournaments/join", methods=["POST"])
def casino_bj_tournaments_join():
    try:
        from backend.services import casino_blackjack_tournament_service
        data = request.get_json(silent=True) or {}
        user_id = _resolve_casino_user_id(from_body=True, from_query=True)
        result = casino_blackjack_tournament_service.join(
            user_id,
            tournament_id=(data.get("tournament_id") or "").strip() or None,
        )
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/wheel-raid/status", methods=["GET"])
def casino_wheel_raid_status():
    try:
        from backend.services import casino_wheel_raid_service
        return jsonify(casino_wheel_raid_service.get_status()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/trophy-rake-rebate/progress", methods=["GET"])
def casino_trophy_rake_progress():
    try:
        from backend.services.casino_trophy_rake_rebate import get_progress
        user_id = _resolve_casino_user_id(from_body=False, from_query=True)
        return jsonify(get_progress(user_id)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/podcast-bonus/status", methods=["GET"])
def casino_podcast_bonus_status():
    try:
        from backend.services import casino_podcast_bonus_service
        active = request.args.get("podcast_active", "").lower() in ("1", "true", "yes")
        return jsonify(casino_podcast_bonus_service.get_status(podcast_active=active)), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/global/hub-node", methods=["POST"])
def casino_global_hub_node():
    try:
        from backend.services import casino_global_controller
        data = request.get_json(silent=True) or {}
        result = casino_global_controller.report_hub_node(data)
        return jsonify(result), 200 if result.get("success") else 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@casino_bp.route("/api/casino/global/hub-nodes", methods=["GET"])
def casino_global_hub_nodes_list():
    try:
        from backend.services import casino_global_controller
        return jsonify(casino_global_controller.list_hub_nodes()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500
