"""Canonical wallet balance endpoint.

GET /api/wallet/balance (registered on mn2_bp so it is live wherever the MN2 routes are, LITE_APP included) is the one place a page asks "what does this user have". /api/mn2/balance serves the same
snapshot (plus its legacy fields), so the two can never disagree.

Which user: owner only. The signed-in session user (a user_id query must match it, else 403; no session is 401).
The ops secret header may read any user. The response is never cached: a spend or a credit must show on the next read.
"""
from __future__ import annotations

from flask import jsonify, request


def _truthy(name: str) -> bool:
    return str(request.args.get(name) or "").strip().lower() in ("1", "true", "yes")


def resolve_wallet_user() -> tuple:
    """(user_id, info). Owner only: the signed-in session user, or any id with the ops secret.

    info carries session / requested ids, and info["error"] = (body, status) when the read is refused:
    401 without a session, 403 when a user_id query names someone other than the session user.
    """
    from backend.services.points_api_auth import ops_authorized, session_uid

    requested = (request.args.get("user_id") or "").strip()
    if requested.lower() == "default_user":
        requested = ""
    session_user = session_uid()
    info = {"session_user": session_user or None, "requested_user": requested or None, "mismatch": False}
    if ops_authorized(request) and requested:
        return requested, info
    if not session_user:
        info["error"] = ({"success": False, "error": "Sign in to see your balance.", "code": "SESSION_REQUIRED",
                          "signed_in": False, "schema": 2}, 401)
        return "", info
    if requested and requested != session_user:
        info["mismatch"] = True
        info["error"] = ({"success": False, "error": "user_id does not match the signed-in account.",
                          "code": "USER_MISMATCH"}, 403)
        return "", info
    return session_user, info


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
    if info.get("error"):
        return no_store(jsonify(info["error"][0])), info["error"][1]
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
