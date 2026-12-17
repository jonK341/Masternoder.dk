"""
Account resolution for shop and PayPal.
Resolves user_id from: session > request param > user_identification (IP/fingerprint).
Ensures purchases are attached to the correct account.

Logout sets session["signed_out"]=True so fingerprint identification cannot silently
re-bind the visitor until they explicitly bind/login/create again.

Authenticated sessions also track last_activity_at and auto-log off after
INACTIVITY_TIMEOUT_SEC (default 1 hour) of idle time.
"""
import json
import os
import time
from typing import Optional, Tuple

from flask import request, session

AUTH_STATE_GUEST = "guest"
AUTH_STATE_AUTHENTICATED = "authenticated"

# Idle auto-logoff: no authenticated activity for this many seconds → guest.
_DEFAULT_INACTIVITY_TIMEOUT_SEC = 3600
SESSION_LOGIN_AT_KEY = "login_at"
SESSION_LAST_ACTIVITY_KEY = "last_activity_at"
SESSION_IDLE_LOGOFF_KEY = "idle_logoff"


def inactivity_timeout_sec() -> int:
    raw = (os.environ.get("SESSION_INACTIVITY_TIMEOUT_SEC") or "").strip()
    if raw:
        try:
            return max(60, int(raw))
        except ValueError:
            pass
    return _DEFAULT_INACTIVITY_TIMEOUT_SEC


def _now_ts() -> float:
    return time.time()


def touch_session_activity(now: Optional[float] = None) -> None:
    """Refresh last_activity_at for an authenticated session (call on real use)."""
    if not session.get("user_id"):
        return
    ts = float(now if now is not None else _now_ts())
    session[SESSION_LAST_ACTIVITY_KEY] = ts
    if SESSION_LOGIN_AT_KEY not in session:
        session[SESSION_LOGIN_AT_KEY] = ts
    session.permanent = True


def session_idle_seconds(now: Optional[float] = None) -> Optional[float]:
    """Seconds since last_activity_at, or None if not authenticated / no stamp."""
    if not session.get("user_id"):
        return None
    last = session.get(SESSION_LAST_ACTIVITY_KEY)
    if last is None:
        # Legacy sessions without a stamp: treat login moment as activity, or now.
        last = session.get(SESSION_LOGIN_AT_KEY)
    if last is None:
        return 0.0
    try:
        return max(0.0, float(now if now is not None else _now_ts()) - float(last))
    except (TypeError, ValueError):
        return 0.0


def enforce_inactivity_timeout(now: Optional[float] = None) -> bool:
    """
    If the authenticated session has been idle longer than the timeout, clear it
    (same durable signed_out guest state as explicit logout).

    Returns True when an idle logoff was applied.
    """
    if not session.get("user_id") or session.get("signed_out"):
        return False
    idle = session_idle_seconds(now=now)
    if idle is None:
        return False
    if idle < float(inactivity_timeout_sec()):
        return False
    clear_session_user()
    session[SESSION_IDLE_LOGOFF_KEY] = True
    session.pop(SESSION_LOGIN_AT_KEY, None)
    session.pop(SESSION_LAST_ACTIVITY_KEY, None)
    return True


def is_signed_out() -> bool:
    """True when the visitor explicitly logged out (or idle-logoff) and has not bound again."""
    return bool(session.get("signed_out"))


def resolve_user_id_with_source(
    from_body: bool = True,
    from_query: bool = True,
    param_name: str = "user_id",
    use_session: bool = True,
    use_identification: bool = True,
) -> Tuple[str, str]:
    """
    Resolve user_id and the source it came from.
    Returns (user_id, source) where source is one of:
    "session", "query", "body", "identification", "signed_out", "idle_logoff", "default".
    """
    # Idle auto-logoff before reading session identity.
    if use_session and session.get("user_id"):
        if enforce_inactivity_timeout():
            use_identification = False
            return ("default_user", "idle_logoff")

    signed_out = is_signed_out()
    if signed_out:
        # Durable logout: never ambient-identify while signed out.
        use_identification = False

    if use_session and session.get("user_id"):
        session_uid = str(session["user_id"]).strip()
        try:
            from backend.services.account_session_service import is_session_revoked
            if is_session_revoked(session_uid, request.headers.get("User-Agent", ""), request.remote_addr or ""):
                session.pop("user_id", None)
            else:
                touch_session_activity()
                return (session_uid, "session")
        except Exception:
            touch_session_activity()
            return (session_uid, "session")

    uid = None
    if from_body:
        try:
            data = request.get_json(silent=True) or {}
            uid = data.get(param_name) or data.get("user_id")
            if uid and str(uid).strip():
                return (str(uid).strip(), "body")
        except Exception:
            pass
    if from_query:
        uid = request.args.get(param_name) or request.args.get("user_id")
        if uid and str(uid).strip() and str(uid).strip().lower() != "default_user":
            return (str(uid).strip(), "query")

    if use_identification:
        try:
            from backend.services.user_identification import user_identification
            result = user_identification.identify_or_create_user(request)
            if result.get("success") and result.get("user_id"):
                return (str(result["user_id"]).strip(), "identification")
        except Exception:
            pass

    if signed_out or session.get(SESSION_IDLE_LOGOFF_KEY):
        return ("default_user", "signed_out" if signed_out else "idle_logoff")
    return ("default_user", "default")


def resolve_user_id(
    from_body: bool = True,
    from_query: bool = True,
    param_name: str = "user_id",
    use_session: bool = True,
    use_identification: bool = True,
) -> str:
    """
    Resolve user_id with priority: session > request body/query > user_identification.
    Returns 'default_user' only if all sources fail (or visitor is signed out).
    """
    uid, _source = resolve_user_id_with_source(
        from_body=from_body,
        from_query=from_query,
        param_name=param_name,
        use_session=use_session,
        use_identification=use_identification,
    )
    return uid


def set_session_user(user_id: str) -> None:
    """Store user_id in server session (call after login/create/bind). Clears signed-out."""
    if user_id and str(user_id).strip():
        now = _now_ts()
        session["user_id"] = str(user_id).strip()
        session.pop("signed_out", None)
        session.pop(SESSION_IDLE_LOGOFF_KEY, None)
        session["auth_state"] = AUTH_STATE_AUTHENTICATED
        session[SESSION_LOGIN_AT_KEY] = now
        session[SESSION_LAST_ACTIVITY_KEY] = now
        session.permanent = True


def clear_session_user() -> None:
    """Clear user from session (logout) and block fingerprint auto-rebind."""
    session.pop("user_id", None)
    session.pop(SESSION_LOGIN_AT_KEY, None)
    session.pop(SESSION_LAST_ACTIVITY_KEY, None)
    session["signed_out"] = True
    session["auth_state"] = AUTH_STATE_GUEST
    session.permanent = True


def has_valid_account(user_id: Optional[str] = None) -> bool:
    """Check if user has a non-default account (required for PayPal)."""
    if is_signed_out() and user_id is None:
        return False
    uid = user_id or resolve_user_id(use_identification=False)
    return bool(uid and uid.strip() and uid.strip().lower() != "default_user")


def _account_is_soft_deleted(user_id: str) -> bool:
    try:
        from backend.services.user_onboarding import user_onboarding
        profile = user_onboarding.get_user_profile(user_id) or {}
        prefs = profile.get("preferences") or {}
        if isinstance(prefs, str):
            prefs = json.loads(prefs) if prefs else {}
        if not isinstance(prefs, dict):
            return False
        return bool(prefs.get("account_deleted"))
    except Exception:
        return False


def resolve_money_user_id(claimed_user_id: Optional[str] = None) -> Tuple[Optional[str], str]:
    """
    Resolve user for spend/capture paths.

    Only a signed-in session counts. Fingerprint and guest claims are refused.
    If the client sends a user_id, it must match the session.
    Soft-deleted accounts cannot spend.
    Returns (user_id, reason) where reason is session | signed_out | not_authenticated |
    claim_mismatch | account_deleted.
    """
    # Idle sessions must log off before spend (same guest lock as explicit logout).
    if enforce_inactivity_timeout():
        return None, "signed_out"
    if is_signed_out():
        return None, "signed_out"

    uid, source = resolve_user_id_with_source(
        from_body=False,
        from_query=False,
        use_session=True,
        use_identification=False,
    )
    if source != "session" or not uid or uid.strip().lower() == "default_user":
        return None, "not_authenticated"

    claimed = (claimed_user_id or "").strip()
    if not claimed:
        try:
            data = request.get_json(silent=True) or {}
            claimed = str(data.get("user_id") or "").strip()
        except Exception:
            claimed = ""
        if not claimed:
            claimed = str(request.args.get("user_id") or "").strip()

    if claimed and claimed != uid:
        return None, "claim_mismatch"
    if _account_is_soft_deleted(uid):
        return None, "account_deleted"
    return uid, "session"


def money_auth_error(reason: str):
    """JSON body + HTTP status for a failed money identity check."""
    if reason == "signed_out":
        return {
            "success": False,
            "error": "You are signed out. Log in or Use this ID before spending.",
            "code": "SIGNED_OUT",
            "auth_state": "guest",
        }, 401
    if reason == "claim_mismatch":
        return {
            "success": False,
            "error": "user_id does not match the signed-in account.",
            "code": "USER_MISMATCH",
        }, 403
    if reason == "account_deleted":
        return {
            "success": False,
            "error": "This account is soft-deleted. Spending is disabled; contact support for hard-delete/retention questions.",
            "code": "ACCOUNT_DELETED",
        }, 403
    return {
        "success": False,
        "error": "Create an account or sign in before buying.",
        "code": "ACCOUNT_REQUIRED",
        "auth_state": "guest",
    }, 401


def resolve_private_read_user_id(claimed_user_id: Optional[str] = None) -> Tuple[str, str]:
    """
    Resolve identity for private (per-user) reads. Session is authoritative.

    - Signed-in session: returns (session_uid, "session"). A conflicting claimed
      user_id (arg, JSON body, or ?user_id=) yields (session_uid, "claim_mismatch").
    - No session (guest / signed out / idle logoff): the claim is ignored and
      ("default_user", "guest") is returned so callers can serve a guest-empty payload.
    """
    if enforce_inactivity_timeout() or is_signed_out():
        return "default_user", "guest"

    uid, source = resolve_user_id_with_source(
        from_body=False,
        from_query=False,
        use_session=True,
        use_identification=False,
    )
    if source != "session" or not uid or uid.strip().lower() == "default_user":
        return "default_user", "guest"

    claimed = (claimed_user_id or "").strip()
    if not claimed:
        try:
            data = request.get_json(silent=True) or {}
            claimed = str(data.get("user_id") or "").strip() if isinstance(data, dict) else ""
        except Exception:
            claimed = ""
    if not claimed:
        claimed = str(request.args.get("user_id") or "").strip()

    if claimed and claimed.lower() != "default_user" and claimed != uid:
        return uid, "claim_mismatch"
    return uid, "session"


def private_read_mismatch_response():
    """JSON body + HTTP status for a private read whose claimed user_id differs from the session."""
    return {
        "success": False,
        "error": "user_id does not match the signed-in account.",
        "code": "USER_MISMATCH",
    }, 403
