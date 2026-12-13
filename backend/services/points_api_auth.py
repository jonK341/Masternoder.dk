"""Caller identity for the points HTTP routes.

Two ways in, nothing else:
- a signed-in Flask session user (never a user id taken from the body, query string or fingerprint), or
- the ops secret (``X-Ops-Secret`` / ``X-Ops-Token`` header) for admin tooling.
"""
from __future__ import annotations

import hmac
import os
from typing import Optional

_OPS_SECRET_ENV = ("DISCORD_OPS_SECRET", "MN2_OPS_SECRET", "MN2_SCAN_SECRET", "ADMIN_OPS_SECRET")


def session_uid() -> str:
    """Signed-in user from the session only; '' when anonymous or the shared default user."""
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


def _configured_secrets() -> list:
    return [v for v in ((os.environ.get(k) or "").strip() for k in _OPS_SECRET_ENV) if v]


def ops_authorized(request) -> bool:
    """True when the request carries a configured ops secret in a header (constant-time compare)."""
    secrets = _configured_secrets()
    if not secrets:
        return False
    for header in ("X-Ops-Secret", "X-Ops-Token"):
        got = (request.headers.get(header) or "").strip()
        if got and any(hmac.compare_digest(got.encode(), s.encode()) for s in secrets):
            return True
    return False


def claimed_user(body: Optional[dict], request) -> str:
    """User id the client claims (body, then query). Only used to detect a mismatch with the session."""
    val = str((body or {}).get("user_id") or "").strip()
    return val or str(request.args.get("user_id") or "").strip()


# Cash, balance and crypto-like point types can never be minted or removed through a public HTTP route.
POINTS_ADD_BLOCKED = frozenset({
    "mn2_balance", "coins", "credits", "crypto_points", "casino_fiat_balance", "mn2_staked", "shop_balance",
})
_BLOCKED_FRAGMENTS = (
    "mn2", "crypto", "fiat", "balance", "staked", "wallet", "coin", "credit", "cash", "money", "token",
)


def points_add_type_blocked(point_type: str) -> bool:
    """True for any balance / money style point type. Public routes must refuse these."""
    pt = (point_type or "").strip().lower()
    return pt in POINTS_ADD_BLOCKED or any(f in pt for f in _BLOCKED_FRAGMENTS)
