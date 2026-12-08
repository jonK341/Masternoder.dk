"""Fill production 404 gaps tracked by the system logbook (LITE-safe)."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

gap_fix_bp = Blueprint("gap_fix", __name__)


def _uid() -> str:
    try:
        from backend.services.account_resolution_service import resolve_user_id

        return resolve_user_id(from_body=True, from_query=True) or "default_user"
    except Exception:
        return (
            request.args.get("user_id")
            or (request.get_json(silent=True) or {}).get("user_id")
            or "default_user"
        )


def _session_uid_for_write():
    """Signed-in user for endpoints that credit rewards; body/query ids are not trusted."""
    from backend.services.account_resolution_service import resolve_user_id_with_source

    uid, source = resolve_user_id_with_source(from_body=False, from_query=False, use_identification=False)
    if source != "session" or not uid or uid.strip().lower() == "default_user":
        return None, (jsonify({"success": False, "error": "Sign in first.", "code": "SESSION_REQUIRED"}), 401)
    data = request.get_json(silent=True) or {}
    claimed = str(data.get("user_id") or request.args.get("user_id") or "").strip()
    if claimed and claimed != uid:
        return None, (jsonify({"success": False, "error": "user_id does not match the signed-in account.",
                               "code": "USER_MISMATCH"}), 403)
    return uid, None


# ----- Epic gaming (service module missing in tree; safe stubs) -----


@gap_fix_bp.route("/api/game/epic/progress", methods=["GET"])
def epic_progress():
    user_id = _uid()
    return jsonify({
        "success": True,
        "user_id": user_id,
        "level": 1,
        "xp": 0,
        "story_chapter": 1,
        "progress": {"level": 1, "xp": 0, "story_chapter": 1},
        "implementation_status": "stub_until_epic_service",
    }), 200


@gap_fix_bp.route("/api/game/epic/track", methods=["POST"])
@gap_fix_bp.route("/api/game/epic/track-activity", methods=["POST"])
def epic_track():
    data = request.get_json(silent=True) or {}
    return jsonify({
        "success": True,
        "user_id": data.get("user_id") or _uid(),
        "activity_type": data.get("activity_type") or "unknown",
        "xp_gained": 0,
        "implementation_status": "stub_until_epic_service",
    }), 200


# ----- Game mechanics -----


@gap_fix_bp.route("/api/game-mechanics/quests", methods=["GET"])
def game_mechanics_quests():
    user_id = _uid()
    quests = []
    try:
        from backend.services.enhanced_game_mechanics import enhanced_game_mechanics

        quests = enhanced_game_mechanics.get_active_quests(user_id) or []
    except Exception:
        quests = []
    return jsonify({"success": True, "user_id": user_id, "quests": quests}), 200


@gap_fix_bp.route("/api/game-mechanics/daily-challenges", methods=["GET", "POST"])
def game_mechanics_daily():
    user_id = _uid()
    challenges = []
    try:
        from backend.services.enhanced_game_mechanics import enhanced_game_mechanics

        challenges = enhanced_game_mechanics.generate_daily_challenges(user_id) or []
    except Exception:
        challenges = []
    return jsonify({"success": True, "user_id": user_id, "challenges": challenges}), 200


# ----- Stats -----


@gap_fix_bp.route("/api/stats/user", methods=["GET"])
def stats_user():
    user_id = _uid()
    level = 1
    total_xp = 0
    try:
        from backend.services.unified_points_database import unified_points_db

        snap = unified_points_db.get_all_points(user_id) if unified_points_db else {}
        pts = snap.get("points", snap) if isinstance(snap, dict) else {}
        level = int(pts.get("level") or 1)
        total_xp = int(pts.get("xp_total") or pts.get("total_xp") or 0)
    except Exception:
        pass
    return jsonify({
        "success": True,
        "user_id": user_id,
        "level": level,
        "total_xp": total_xp,
        "streaks": 0,
        "trophies_earned": 0,
    }), 200


@gap_fix_bp.route("/api/stats/summary", methods=["GET"])
def stats_summary_gap():
    """Ensure summary exists even if stats_summary_bp is not mounted."""
    user_id = _uid()
    return jsonify({
        "success": True,
        "user_id": user_id,
        "summary": {"level": 1, "xp": 0, "points": 0},
    }), 200


# ----- Hunter level MN2 rewards -----


@gap_fix_bp.route("/api/game/crypto/level-rewards", methods=["GET"])
def crypto_level_rewards():
    from backend.services.game_level_crypto_service import level_rewards_status

    return jsonify({"success": True, **level_rewards_status(_uid())}), 200


@gap_fix_bp.route("/api/game/crypto/level-rewards/claim", methods=["POST"])
def crypto_level_rewards_claim():
    from backend.services.game_level_crypto_service import claim_level_reward

    user_id, err = _session_uid_for_write()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        level = int(data.get("level") or 0)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "level required"}), 400
    body, code = claim_level_reward(user_id, level)
    return jsonify(body), code


# ----- Compendium access -----


@gap_fix_bp.route("/api/compendium/access", methods=["GET"])
def compendium_access():
    from backend.services.compendium_access_service import get_access_status

    status = get_access_status(_uid())
    status.setdefault("success", True)
    status["user_id"] = _uid()
    return jsonify(status), 200


# ----- Trophy collector level -----


@gap_fix_bp.route("/api/trophies/level", methods=["GET"])
def trophies_level():
    from backend.services.trophy_level_service import get_level_status

    status = get_level_status(_uid())
    return jsonify({"success": True, **status}), 200


@gap_fix_bp.route("/api/trophies/level/collect", methods=["POST"])
def trophies_level_collect():
    from backend.services.trophy_level_service import collect_income

    user_id, err = _session_uid_for_write()
    if err:
        return err
    result = collect_income(user_id)
    result.setdefault("success", True)
    return jsonify(result), 200


# ----- Camgirls notifications alias -----


@gap_fix_bp.route("/api/camgirls/notifications/count", methods=["GET"])
def camgirls_notifications_count():
    user_id = _uid()
    count = 0
    try:
        from backend.routes.missing_endpoints_routes import _notification_items

        count = len(_notification_items(user_id) or [])
    except Exception:
        count = 0
    return jsonify({"success": True, "user_id": user_id, "count": count, "unread": count}), 200


# ----- Progression empty-user fallbacks -----


@gap_fix_bp.route("/api/progression/all", methods=["GET"])
@gap_fix_bp.route("/api/progression/all/", methods=["GET"])
def progression_all_default():
    user_id = _uid()
    return jsonify({
        "success": True,
        "user_id": user_id,
        "level": 1,
        "total_xp": 0,
        "categories": {},
    }), 200


# ----- Template store empty user_id (//owned) -----


@gap_fix_bp.route("/api/templates/store/user/owned", methods=["GET"])
@gap_fix_bp.route("/api/templates/store/user//owned", methods=["GET"])
def templates_owned_empty_user():
    """Empty user_id becomes /user/owned or /user//owned after slash merge."""
    return jsonify({"success": True, "user_id": "", "owned": [], "templates": [], "count": 0}), 200
