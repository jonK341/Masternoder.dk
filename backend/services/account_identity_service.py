"""Account display identity: wallet address as name until the user customizes it."""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _prefs(profile: Dict[str, Any]) -> Dict[str, Any]:
    prefs = profile.get("preferences") or {}
    if isinstance(prefs, str):
        try:
            prefs = json.loads(prefs) if prefs else {}
        except Exception:
            prefs = {}
    return prefs if isinstance(prefs, dict) else {}


def is_username_customized(user_id: str) -> bool:
    """True only after an explicit username/display-name change (not wallet default)."""
    try:
        from backend.services.user_onboarding import user_onboarding
        profile = user_onboarding.get_user_profile(user_id) or {}
        prefs = _prefs(profile)
        return bool(prefs.get("username_customized") or prefs.get("display_name_customized"))
    except Exception:
        return False


def resolve_wallet_address(user_id: str) -> Optional[str]:
    uid = (user_id or "").strip()
    if not uid or uid.lower() == "default_user":
        return None
    try:
        from backend.services.mn2_onchain_wallet import provision_signup_deposit_address
        result = provision_signup_deposit_address(uid, attempts=3)
        addr = str((result or {}).get("deposit_address") or "").strip()
        if addr:
            return addr
    except Exception:
        pass
    try:
        from backend.services.mn2_wallet_service import get_or_create_deposit_address
        result = get_or_create_deposit_address(uid)
        addr = str((result or {}).get("deposit_address") or "").strip()
        return addr or None
    except Exception:
        return None


def apply_wallet_as_display_name(user_id: str, *, force: bool = False) -> Dict[str, Any]:
    """
    Until the user changes their username/display name, use their MN2 deposit
    address as the account display name.
    """
    uid = (user_id or "").strip()
    if not uid or uid.lower() == "default_user":
        return {"success": False, "error": "invalid user_id"}
    if not force and is_username_customized(uid):
        return {"success": True, "skipped": True, "reason": "username_customized"}

    address = resolve_wallet_address(uid)
    if not address:
        return {
            "success": True,
            "pending": True,
            "reason": "wallet_address_unavailable",
            "note": "Wallet address not ready yet; display name stays on user_id until address exists.",
        }

    try:
        from backend.services.user_onboarding import user_onboarding
        profile = user_onboarding.get_user_profile(uid) or {}
        prefs = _prefs(profile)
        prefs["wallet_display_name"] = address
        prefs["display_name"] = address
        # Do not set username_customized — wallet default until they change it.
        update = {"preferences": prefs}
        if force or not is_username_customized(uid):
            update["username"] = address
        result = user_onboarding.update_user_profile(uid, update)
        try:
            from backend.services.user_db_service import ensure_user_account, ensure_user_profile
            ensure_user_account(uid, username=address)
            ensure_user_profile(uid, username=address, preferences=prefs)
        except Exception:
            pass
        return {
            "success": bool(result.get("success", True)),
            "user_id": uid,
            "display_name": address,
            "wallet_address": address,
            "profile_result": result,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def mark_username_customized(user_id: str, new_display_name: str) -> Dict[str, Any]:
    """Record an explicit username/display-name change (unlocks Name Claimed achievement)."""
    uid = (user_id or "").strip()
    name = (new_display_name or "").strip()
    if not uid or not name:
        return {"success": False, "error": "user_id and display_name required"}
    try:
        from backend.services.user_onboarding import user_onboarding
        profile = user_onboarding.get_user_profile(uid) or {}
        prefs = _prefs(profile)
        previous = (prefs.get("display_name") or profile.get("username") or "").strip()
        prefs["display_name"] = name
        prefs["username_customized"] = True
        prefs["display_name_customized"] = True
        prefs["username_customized_at"] = datetime.utcnow().isoformat() + "Z"
        result = user_onboarding.update_user_profile(uid, {"username": name, "preferences": prefs})
        achievement = None
        if name != previous:
            try:
                from backend.services.user_engagement import award_event_achievement
                achievement = award_event_achievement(uid, "username_changed")
            except Exception as ach_err:
                achievement = {"success": False, "error": str(ach_err)}
        return {
            "success": bool(result.get("success", True)),
            "user_id": uid,
            "display_name": name,
            "previous": previous,
            "achievement": achievement,
            "profile_result": result,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def _iter_profile_user_ids(limit: int = 500) -> List[str]:
    from backend.services.user_onboarding import user_onboarding

    candidates: List[str] = []
    roots = [os.path.join(_BASE, "logs", "user_profiles")]
    try:
        roots.append(os.path.join(str(getattr(user_onboarding, "base_dir", "") or ""), "logs", "user_profiles"))
    except Exception:
        pass
    seen = set()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for name in os.listdir(root):
            if not name.endswith(".json"):
                continue
            uid = name[:-5]
            if uid in seen or uid.lower() == "default_user":
                continue
            seen.add(uid)
            candidates.append(uid)
            if len(candidates) >= limit:
                return candidates
    return candidates


def backfill_wallet_display_names(*, limit: int = 200, dry_run: bool = False) -> Dict[str, Any]:
    """Apply wallet-as-display-name for users who have not customized their username."""
    applied = []
    skipped = []
    pending = []
    errors = []
    for uid in _iter_profile_user_ids(limit=max(limit, 1)):
        if len(applied) + len(skipped) + len(pending) + len(errors) >= limit:
            break
        try:
            if is_username_customized(uid):
                skipped.append({"user_id": uid, "reason": "username_customized"})
                continue
            if dry_run:
                addr = resolve_wallet_address(uid)
                if addr:
                    applied.append({"user_id": uid, "dry_run": True, "wallet_address": addr})
                else:
                    pending.append({"user_id": uid, "reason": "wallet_address_unavailable"})
                continue
            result = apply_wallet_as_display_name(uid)
            if result.get("skipped"):
                skipped.append({"user_id": uid, "reason": result.get("reason")})
            elif result.get("pending"):
                pending.append({"user_id": uid, "reason": result.get("reason")})
            elif result.get("success"):
                applied.append({
                    "user_id": uid,
                    "display_name": result.get("display_name"),
                    "wallet_address": result.get("wallet_address"),
                })
            else:
                errors.append({"user_id": uid, "error": result.get("error") or "apply failed"})
        except Exception as e:
            errors.append({"user_id": uid, "error": str(e)})
    return {
        "success": len(errors) == 0,
        "dry_run": dry_run,
        "applied_count": len(applied),
        "skipped_count": len(skipped),
        "pending_count": len(pending),
        "error_count": len(errors),
        "applied": applied[:50],
        "skipped": skipped[:50],
        "pending": pending[:50],
        "errors": errors[:50],
    }
