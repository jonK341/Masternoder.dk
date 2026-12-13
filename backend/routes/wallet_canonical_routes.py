"""Canonical wallet balance endpoint.

GET /api/wallet/balance (registered on mn2_bp so it is live wherever the MN2 routes are, LITE_APP included) is the one place a page asks "what does this user have". /api/mn2/balance serves the same
snapshot (plus its legacy fields), so the two can never disagree.

Which user: the signed-in session user always wins (a stale user_id in localStorage can no longer show another
account's numbers). Without a session the user_id query parameter is used, as before. The ops secret header may
read any user. The response is never cached: a spend or a credit must show on the next read.
"""
from __future__ import annotations

from flask import jsonify, request


def _truthy(name: str) -> bool:
    return str(request.args.get(name) or "").strip().lower() in ("1", "true", "yes")


def resolve_wallet_user() -> tuple:
    """(user_id, info) where info carries session / requested ids so the client can see a mismatch."""
    from backend.services.points_api_auth import ops_authorized, session_uid

    requested = (request.args.get("user_id") or "").strip()
    if requested.lower() == "default_user":
        requested = ""
    session_user = session_uid()
    info = {"session_user": session_user or None, "requested_user": requested or None, "mismatch": False}
    if ops_authorized(request) and requested:
        return requested, info
    if session_user:
        if requested and requested != session_user:
            if _is_phantom_session_user(session_user) and not _is_phantom_session_user(requested):
                # Several legacy routes (unified_points, stats, shop_v3 ...) put a random uuid in the session of
                # any visitor that hits them. That id has no account and no points, so letting it win would show
                # the real user a 0 balance. Keep reading the account the page asked for, as main did.
                info["phantom_session"] = True
                return requested, info
            info["mismatch"] = True
        return session_user, info
    if requested:
        return requested, info
    try:
        from backend.services.account_resolution_service import resolve_user_id

        return resolve_user_id(from_body=False, from_query=False, use_identification=False), info
    except Exception:
        return "", info


def _is_phantom_session_user(user_id: str) -> bool:
    """True for a session id with no account row/profile AND no points file (a legacy auto-generated uuid)."""
    try:
        from backend.services.user_id_policy import user_exists

        if user_exists(user_id) is not False:
            return False
    except Exception:
        return False
    try:
        from backend.services.unified_points_database import unified_points_db

        return not unified_points_db._load_file_store(user_id)
    except Exception:
        return False


def no_store(resp):
    resp.headers["Cache-Control"] = "no-store, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


def wallet_payload(user_id: str, *, enrich: bool) -> dict:
    from backend.services.wallet_canonical import get_wallet_snapshot

    return get_wallet_snapshot(user_id, enrich=enrich)


def wallet_balance():
    """Canonical wallet snapshot. ?enrich=1 adds the on-chain balance, reconcile and USD price; ?lite=1 forces the fast path."""
    user_id, info = resolve_wallet_user()
    if not user_id or user_id.lower() == "default_user":
        return no_store(jsonify({
            "success": False, "error": "sign_in_required", "signed_in": False,
            "user_id": None, "schema": 2,
        })), 200
    enrich = _truthy("enrich") and not _truthy("lite")
    try:
        payload = wallet_payload(user_id, enrich=enrich)
    except Exception as exc:  # never break a page over a wallet chip
        return no_store(jsonify({"success": False, "error": str(exc), "user_id": user_id})), 500
    payload["signed_in"] = bool(info["session_user"])
    payload["user_mismatch"] = bool(info["mismatch"])
    if info["mismatch"]:
        payload["requested_user_id"] = info["requested_user"]
    status = 200 if payload.get("success") else 500
    return no_store(jsonify(payload)), status
