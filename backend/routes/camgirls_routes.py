"""Camgirls platform API — directory, MN2 unlock/tip (Phase 1)."""
from __future__ import annotations

import os

import json

from flask import Blueprint, Response, jsonify, request, session

from backend.services.studio_floor_service import snapshot

camgirls_bp = Blueprint("camgirls", __name__)


def _session_uid() -> str:
    """Signed-in user from the Flask session only (no body/query/fingerprint fallback)."""
    try:
        from backend.services.account_resolution_service import resolve_user_id_with_source

        uid, source = resolve_user_id_with_source(
            from_body=False, from_query=False, use_identification=False
        )
    except Exception:
        return ""
    uid = (uid or "").strip()
    if source != "session" or not uid or uid.lower() == "default_user":
        return ""
    return uid


def _claimed_uid(*, from_body: bool = False) -> str:
    uid = (request.args.get("user_id") or request.headers.get("X-User-Id") or "").strip()
    if not uid and from_body:
        body = request.get_json(silent=True) or {}
        uid = str(body.get("user_id") or "").strip()
    return uid


def _resolve_user_id(*, from_body: bool = False, anonymous_ok: bool = False) -> str:
    """Identity for READ endpoints: signed-in session first, then an explicit id.

    The session wins so the list, the unlock state and later charges all describe the same
    account. Spending endpoints use `_require_user` instead and never trust a bare id.
    """
    su = _session_uid()
    if su:
        return su
    uid = _claimed_uid(from_body=from_body)
    if uid and uid.lower() != "default_user":
        return uid
    return "default_user"


def _require_user(*, from_body: bool = True):
    """Signed-in user for endpoints that spend MN2 or record consent.

    Returns (uid, None), or (None, (response, status)):
    * no session            -> 401 SESSION_REQUIRED (before: every visitor shared `default_user`)
    * id differs from session -> 403 USER_MISMATCH
    """
    uid = _session_uid()
    if not uid:
        return None, (
            jsonify({
                "success": False,
                "error": "Sign in first.",
                "code": "SESSION_REQUIRED",
                "login_required": True,
            }),
            401,
        )
    claimed = _claimed_uid(from_body=from_body)
    if claimed and claimed.lower() != "default_user" and claimed != uid:
        return None, (
            jsonify({
                "success": False,
                "error": "user_id does not match the signed-in account.",
                "code": "USER_MISMATCH",
            }),
            403,
        )
    return uid, None


def _num(value, default=0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return float(default)
    return out if out == out and abs(out) != float("inf") else float(default)


def _int_arg(name: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(request.args.get(name, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _viewer_payload(uid: str) -> dict:
    signed_in = bool(_session_uid())
    return {"signed_in": signed_in, "user_id": uid if signed_in else ""}


def _ops_ok() -> bool:
    secret = (
        os.environ.get("MN2_OPS_SECRET")
        or os.environ.get("MN2_SCAN_SECRET")
        or os.environ.get("DISCORD_OPS_SECRET")
        or os.environ.get("ADMIN_OPS_SECRET")
        or ""
    ).strip()
    if not secret:
        return request.environ.get("REMOTE_ADDR") in ("127.0.0.1", "::1")
    return request.headers.get("X-Ops-Secret") == secret


@camgirls_bp.route("/api/floor", methods=["GET"])
def studio_floor():
    """Portraits, one wallet, NFTs, hosting spots, and Discord audio in one payload."""
    user_id = (request.args.get("user_id") or "").strip()
    frame = str(request.args.get("frame") or "").strip().lower() in ("1", "true", "yes")
    return jsonify(snapshot(user_id=user_id, frame_wallet=frame)), 200


@camgirls_bp.route("/api/camgirls/performers", methods=["GET"])
def performers_list():
    """Catalog. `limit`/`offset`/`q`/`ids` page it (the full roster is 250 rows, 600 KB)."""
    try:
        from backend.services.camgirls_service import list_performers_catalog
        lite = request.args.get("lite") in ("1", "true", "yes")
        uid = _resolve_user_id(anonymous_ok=True)
        limit = _int_arg("limit", 0, 0, 100) or None
        offset = _int_arg("offset", 0, 0, 100000)
        ids_raw = (request.args.get("ids") or "").strip()
        ids = [i.strip() for i in ids_raw.split(",") if i.strip()][:100] or None
        result = list_performers_catalog(
            user_id=uid,
            lite=lite,
            limit=limit,
            offset=offset,
            query=(request.args.get("q") or "")[:80],
            ids=ids,
        )
        result["viewer"] = _viewer_payload(uid)
        return jsonify(result), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@camgirls_bp.route("/api/camgirls/performers/<performer_id>", methods=["GET"])
def performer_detail(performer_id: str):
    from backend.services.camgirls_service import get_performer_detail
    uid = _resolve_user_id()
    result = get_performer_detail(performer_id, user_id=uid)
    result["viewer"] = _viewer_payload(uid)
    code = 200 if result.get("success") else 404
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/media", methods=["GET"])
def performer_media(performer_id: str):
    from backend.services.camgirls_media_service import (
        load_resell_manifest_file,
        media_paths_for_performer,
        resell_pack_for_performer,
    )
    from backend.services.camgirls_service import get_performer_row

    p = get_performer_row(performer_id)
    if not p:
        return jsonify({"success": False, "error": "performer_not_found"}), 404
    manifest = load_resell_manifest_file(performer_id)
    pack = manifest or resell_pack_for_performer(
        performer_id, str(p.get("display_name") or "")
    )
    return jsonify(
        {
            "success": True,
            "performer_id": performer_id,
            "media": media_paths_for_performer(performer_id),
            "resell_pack": pack,
        }
    ), 200


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/unlock", methods=["POST"])
def performer_unlock(performer_id: str):
    from backend.services.camgirls_service import unlock_performer
    uid, err = _require_user()
    if err:
        return err
    result = unlock_performer(uid, performer_id)
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("error") == "insufficient_mn2":
        return jsonify(result), 402
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/tip", methods=["POST"])
def performer_tip(performer_id: str):
    from backend.services.camgirls_service import tip_performer
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    amount = body.get("amount_mn2") or body.get("amount")
    result = tip_performer(uid, performer_id, _num(amount, 0))
    if result.get("code") in ("invalid_amount", "below_minimum"):
        return jsonify(result), 400
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("error") == "insufficient_mn2":
        return jsonify(result), 402
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/age-verify", methods=["POST"])
def age_verify():
    from backend.services.camgirls_service import record_age_verification
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    if not body.get("confirm"):
        return jsonify({"success": False, "error": "confirm_required"}), 400
    result = record_age_verification(uid, birth_year=body.get("birth_year"))
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/ops/performers", methods=["POST"])
def ops_upsert_performer():
    if not _ops_ok():
        return jsonify({"success": False, "error": "admin_required"}), 403
    from backend.services.camgirls_service import upsert_performer
    body = request.get_json(silent=True) or {}
    result = upsert_performer(body)
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/ops/sync-catalog-db", methods=["POST"])
def ops_sync_catalog_db():
    if not _ops_ok():
        return jsonify({"success": False, "error": "admin_required"}), 403
    from backend.services.camgirls_catalog_sync_service import sync_json_catalog_to_db

    body = request.get_json(silent=True) or {}
    dry_run = bool(body.get("dry_run"))
    result = sync_json_catalog_to_db(dry_run=dry_run)
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/ops/payout-addresses", methods=["GET", "POST"])
def ops_payout_addresses():
    if not _ops_ok():
        return jsonify({"success": False, "error": "admin_required"}), 403
    from backend.services.camgirls_payout_service import list_payout_addresses, provision_payout_addresses
    if request.method == "GET":
        return jsonify(list_payout_addresses()), 200
    body = request.get_json(silent=True) or {}
    performer_id = (body.get("performer_id") or body.get("id") or "").strip()
    ids = [performer_id] if performer_id else None
    result = provision_payout_addresses(performer_ids=ids)
    code = 200 if result.get("success") else 502
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/ops/wallet-audit", methods=["GET", "POST"])
def ops_wallet_audit():
    if not _ops_ok():
        return jsonify({"success": False, "error": "admin_required"}), 403
    from backend.services.camgirls_payout_service import audit_performer_wallets, provision_payout_addresses

    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        performer_id = (body.get("performer_id") or body.get("id") or "").strip()
        if body.get("provision"):
            ids = [performer_id] if performer_id else None
            provision_payout_addresses(performer_ids=ids)
        ids = [performer_id] if performer_id else None
    else:
        performer_id = (request.args.get("performer_id") or request.args.get("id") or "").strip()
        ids = [performer_id] if performer_id else None
    check_rpc = request.args.get("check_rpc", "1") not in ("0", "false", "no")
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        if "check_rpc" in body:
            check_rpc = bool(body.get("check_rpc"))
    result = audit_performer_wallets(ids, check_rpc=check_rpc)
    return jsonify(result), 200


@camgirls_bp.route("/api/camgirls/ops/assign-agents", methods=["GET", "POST"])
def ops_assign_agents():
    if not _ops_ok():
        return jsonify({"success": False, "error": "admin_required"}), 403
    from backend.services.camgirls_assignments_service import assign_all_performers, assign_performer, list_assignments

    if request.method == "GET":
        return jsonify(list_assignments()), 200
    body = request.get_json(silent=True) or {}
    performer_id = (body.get("performer_id") or body.get("id") or "").strip()
    dry_run = bool(body.get("dry_run"))
    reward = bool(body.get("reward_on_chain", True))
    amount = float(body.get("reward_amount_mn2") or body.get("amount_mn2") or 0.0001)
    provision = bool(body.get("provision_addresses", True))
    if performer_id:
        result = assign_performer(
            performer_id,
            reward_on_chain=reward,
            reward_amount_mn2=amount,
            dry_run=dry_run,
        )
    else:
        result = assign_all_performers(
            provision_missing_addresses=provision,
            reward_on_chain=reward,
            reward_amount_mn2=amount,
            dry_run=dry_run,
        )
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/studio/catalog", methods=["GET"])
def camgirls_studio_catalog():
    try:
        from backend.services.camgirls_studio_service import studio_catalog
        return jsonify(studio_catalog()), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/gift", methods=["POST"])
def performer_gift(performer_id: str):
    from backend.services.camgirls_studio_service import tip_with_gift
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    gift_id = body.get("gift_id") or body.get("gift")
    amount = body.get("amount_mn2") or body.get("amount")
    result = tip_with_gift(
        uid,
        performer_id,
        gift_id=str(gift_id) if gift_id else None,
        amount_mn2=_num(amount, 0) if amount is not None else None,
    )
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("error") == "insufficient_mn2":
        return jsonify(result), 402
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/dance", methods=["POST"])
def performer_dance(performer_id: str):
    from backend.services.camgirls_studio_service import request_dance
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    dance_id = body.get("dance_id") or body.get("dance") or ""
    result = request_dance(uid, performer_id, str(dance_id))
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("code") == "unlock_required":
        return jsonify(result), 403
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/favorites", methods=["GET"])
def camgirls_favorites_list():
    from backend.services.camgirls_social_service import list_favorites
    uid = _resolve_user_id()
    return jsonify(list_favorites(uid)), 200


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/favorite", methods=["POST"])
def performer_favorite_toggle(performer_id: str):
    from backend.services.camgirls_social_service import toggle_favorite
    uid, err = _require_user()
    if err:
        return err
    return jsonify(toggle_favorite(uid, performer_id)), 200


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/fan-club", methods=["POST"])
def performer_fan_club(performer_id: str):
    from backend.services.camgirls_social_service import join_fan_club
    uid, err = _require_user()
    if err:
        return err
    result = join_fan_club(uid, performer_id)
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("code") == "unlock_required":
        return jsonify(result), 403
    if result.get("error") == "insufficient_mn2":
        return jsonify(result), 402
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/offline", methods=["POST"])
def performer_offline_message(performer_id: str):
    from backend.services.camgirls_social_service import send_offline_message
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    message = body.get("message") or body.get("text") or ""
    result = send_offline_message(uid, performer_id, str(message))
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("error") == "insufficient_mn2":
        return jsonify(result), 402
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/private-show", methods=["POST", "GET"])
def performer_private_show(performer_id: str):
    from backend.services.camgirls_social_service import get_private_show_status, start_private_show
    if request.method == "GET":
        return jsonify(get_private_show_status(_resolve_user_id(), performer_id)), 200
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    minutes = int(_num(body.get("minutes"), 5)) or 5
    result = start_private_show(uid, performer_id, minutes)
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("code") == "unlock_required":
        return jsonify(result), 403
    if result.get("error") == "insufficient_mn2":
        return jsonify(result), 402
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/leaderboard", methods=["GET"])
def performer_leaderboard(performer_id: str):
    from backend.services.camgirls_social_service import get_leaderboard
    return jsonify(get_leaderboard(performer_id, limit=_int_arg("limit", 10, 1, 50))), 200


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/chat/history", methods=["GET"])
def performer_chat_history(performer_id: str):
    from backend.services.camgirls_service import get_chat_history
    uid = _resolve_user_id()
    result = get_chat_history(uid, performer_id, limit=_int_arg("limit", 30, 1, 200))
    if result.get("code") == "unlock_required":
        return jsonify(result), 403
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/mood", methods=["POST"])
def performer_mood(performer_id: str):
    from backend.services.camgirls_service import get_performer, user_has_unlock
    from backend.services.camgirls_social_service import pick_mood_lingo
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    mood_id = str(body.get("mood_id") or body.get("mood") or "cozy")
    row = get_performer(performer_id)
    if not row:
        return jsonify({"success": False, "error": "performer_not_found"}), 404
    if not user_has_unlock(uid, (row.get("id") or "")):
        return jsonify({"success": False, "error": "unlock_required", "code": "unlock_required"}), 403
    lingo = pick_mood_lingo(row, mood_id)
    return jsonify({"success": True, "mood_id": mood_id, "lingo": lingo}), 200


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/chat/stream", methods=["POST"])
def performer_chat_stream(performer_id: str):
    from backend.services.camgirls_service import iter_chat_stream

    body = request.get_json(silent=True) or {}
    message = str(body.get("message") or body.get("text") or "")
    uid, err = _require_user()
    if err:
        return err

    def generate():
        for evt in iter_chat_stream(uid, performer_id, message):
            yield f"data: {json.dumps(evt)}\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@camgirls_bp.route("/api/camgirls/chat", methods=["POST"])
def camgirls_chat():
    from backend.services.camgirls_service import chat_with_performer
    uid, err = _require_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    performer_id = body.get("performer_id") or body.get("performer")
    message = body.get("message") or body.get("text") or ""
    result = chat_with_performer(uid, str(performer_id or ""), str(message))
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    if result.get("code") == "unlock_required":
        return jsonify(result), 403
    if result.get("error") == "insufficient_mn2":
        return jsonify(result), 402
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/agents", methods=["GET"])
def camgirls_agents_roster():
    try:
        from backend.services.camgirls_agents_service import list_agent_models
        agents = list_agent_models()
        if not isinstance(agents, list):
            agents = []
        total = len(agents)
        limit = _int_arg("limit", 0, 0, 1000)
        if limit:
            agents = agents[:limit]
        return jsonify({"success": True, "agents": agents, "count": total, "returned": len(agents)}), 200
    except Exception as exc:
        return jsonify({
            "success": True,
            "agents": [],
            "count": 0,
            "returned": 0,
            "warning": str(exc),
        }), 200


@camgirls_bp.route("/api/camgirls/agent-tools", methods=["GET"])
def camgirls_agent_tools():
    from backend.services.camgirls_agents_service import AGENT_TOOLS
    return jsonify({
        "success": True,
        "tools": AGENT_TOOLS,
        "note": "Mutating actions via /api/camgirls/agent-action require approved=true.",
    }), 200


@camgirls_bp.route("/api/camgirls/agent-action", methods=["POST"])
def camgirls_agent_action():
    """Execute camgirls action as an autonomous agent (agent-native parity)."""
    try:
        body = request.get_json(silent=True) or {}
        action = (body.get("action") or "").strip()
        uid = (body.get("user_id") or _resolve_user_id(from_body=True)).strip()
        from backend.services.camgirls_agents_service import execute_agent_action
        result = execute_agent_action(
            action,
            uid,
            approved=bool(body.get("approved")),
            performer_id=str(body.get("performer_id") or body.get("performer") or ""),
            message=str(body.get("message") or body.get("text") or ""),
            amount_mn2=body.get("amount_mn2"),
            gift_id=str(body.get("gift_id") or ""),
            dance_id=str(body.get("dance_id") or ""),
            minutes=body.get("minutes"),
        )
        if result.get("error") == "unknown_action":
            return jsonify(result), 400
        if result.get("error") == "mutating_action_requires_approved_true":
            return jsonify(result), 403
        code = 200 if result.get("success", True) else 400
        if result.get("code") == "age_verification_required":
            code = 403
        if result.get("error") == "insufficient_mn2":
            code = 402
        return jsonify(result), code
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/chat", methods=["POST"])
def performer_chat(performer_id: str):
    """Per-performer chat path from main (alongside /api/camgirls/chat)."""
    from backend.services.camgirls_service import chat_with_performer
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    uid, err = _require_user()
    if err:
        return err
    result = chat_with_performer(uid, performer_id, message)
    if result.get("code") == "age_verification_required":
        return jsonify(result), 403
    code = 200 if result.get("success") else 400
    return jsonify(result), code


@camgirls_bp.route("/api/camgirls/performers/<performer_id>/goal", methods=["GET"])
def performer_goal(performer_id: str):
    from backend.services.camgirls_social_service import get_goal_status
    return jsonify(get_goal_status(performer_id)), 200


@camgirls_bp.route("/api/camgirls/intel/top10", methods=["GET"])
def camgirls_intel_top10():
    user_id = _resolve_user_id(anonymous_ok=True)
    from backend.services.camgirls_ui_intel_service import top10_performers

    return jsonify(top10_performers(user_id=user_id)), 200


@camgirls_bp.route("/api/camgirls/status", methods=["GET"])
def platform_status_route():
    from backend.services.camgirls_status_service import platform_status
    compact = request.args.get("compact") in ("1", "true", "yes")
    out = platform_status(compact=compact)
    out["viewer"] = _viewer_payload(_resolve_user_id())
    return jsonify(out), 200


@camgirls_bp.route("/api/camgirls/livekit/status", methods=["GET"])
def camgirls_livekit_status():
    """D2 — LiveKit voice availability (configured vs stub)."""
    from backend.services.camgirls_livekit_service import public_status
    return jsonify(public_status()), 200


@camgirls_bp.route("/api/camgirls/livekit/token", methods=["POST"])
def camgirls_livekit_token():
    """D2 — Issue LiveKit room token for unlocked fan voice session."""
    try:
        body = request.get_json(silent=True) or {}
        uid, err = _require_user()
        if err:
            return err
        pid = (body.get("performer_id") or "").strip()
        from backend.services.camgirls_livekit_service import issue_voice_token
        out = issue_voice_token(uid, pid)
        code = 200 if out.get("success") else 400
        if out.get("error") == "unlock_required":
            code = 403
        return jsonify(out), code
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


def _camgirls_public_base(req) -> str:
    """Prefer /app/ when studio is served on camgirls subdomain."""
    host = (req.host or "").split(":")[0].lower()
    if host == "camgirls.masternoder.dk":
        return "/app"
    if (req.headers.get("X-Forwarded-Prefix") or "").rstrip("/") == "/app":
        return "/app"
    return "/camgirls"


@camgirls_bp.route("/camgirls/p/<performer_id>", methods=["GET"])
@camgirls_bp.route("/camgirls/p/<performer_id>/", methods=["GET"])
def performer_landing_page(performer_id: str):
    """Per-performer SEO landing with server-injected meta."""
    import html as html_module

    from flask import redirect

    from backend.services.camgirls_service import get_performer

    pub = _camgirls_public_base(request)
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    row = get_performer((performer_id or "").strip())
    if not row:
        return redirect(pub + "/", code=302)
    # The template lives outside camgirls/ because nginx serves that directory as static files,
    # which exposed the raw {{BIO}} template at /camgirls/performer.html.
    page_path = ""
    for candidate in (
        os.path.join(base, "backend", "templates", "camgirls", "performer.html"),
        os.path.join(base, "camgirls", "performer.html"),
    ):
        if os.path.isfile(candidate):
            page_path = candidate
            break
    if not page_path:
        return redirect(pub + "/?performer=" + html_module.escape(performer_id), code=302)
    with open(page_path, "r", encoding="utf-8") as f:
        content = f.read()
    pid = html_module.escape(str(row.get("id") or performer_id))
    name = html_module.escape(str(row.get("display_name") or performer_id))
    bio = html_module.escape(str(row.get("bio") or row.get("tagline") or ""))
    avatar = html_module.escape(str(row.get("avatar_url") or "/static/camgirls/avatar-demo.svg"))
    picture = avatar
    try:
        from backend.services.camgirls_media_service import media_paths_for_performer

        media = media_paths_for_performer(str(row.get("id") or performer_id))
        pic = str(media.get("picture_url") or row.get("picture_url") or "").strip()
        if pic:
            picture = html_module.escape(pic)
    except Exception:
        pass
    host = (request.host or "").split(":")[0].lower()
    if host == "camgirls.masternoder.dk":
        origin = "https://camgirls.masternoder.dk"
        canonical = f"{origin}{pub}/p/{pid}/"
    else:
        origin = (os.environ.get("BASE_URL") or "https://masternoder.dk").rstrip("/")
        canonical = f"{origin}/camgirls/p/{pid}/"
    for key, val in (
        ("PERFORMER_ID", pid),
        ("DISPLAY_NAME", name),
        ("BIO", bio),
        ("AVATAR_URL", avatar),
        ("PICTURE_URL", picture),
        ("CANONICAL_URL", html_module.escape(canonical)),
        ("SITE_ORIGIN", html_module.escape(origin)),
    ):
        content = content.replace("{{" + key + "}}", val)
    return content, 200, {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "public, max-age=300, stale-while-revalidate=60",
    }
