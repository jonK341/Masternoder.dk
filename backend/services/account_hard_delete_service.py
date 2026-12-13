"""Soft-delete retention + hard-delete ops for expired accounts.

Hard-delete purges profile/session/oauth identity surfaces. Ledgers and wallets
are retained by default (money safety).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_RETENTION_DAYS = 90


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str) -> Optional[datetime]:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None


def retention_days() -> int:
    raw = (os.getenv("ACCOUNT_SOFT_DELETE_RETENTION_DAYS") or "").strip()
    try:
        days = int(raw) if raw else DEFAULT_RETENTION_DAYS
    except Exception:
        days = DEFAULT_RETENTION_DAYS
    return max(1, min(days, 3650))


def _prefs_from_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    prefs = profile.get("preferences") or {}
    if isinstance(prefs, str):
        try:
            prefs = json.loads(prefs) if prefs else {}
        except Exception:
            prefs = {}
    return prefs if isinstance(prefs, dict) else {}


def list_expired_soft_deletes(limit: int = 200) -> Dict[str, Any]:
    """Scan onboarding profiles for soft-deleted accounts older than retention_days."""
    from backend.services.user_onboarding import user_onboarding

    cutoff = _utcnow() - timedelta(days=retention_days())
    expired: List[Dict[str, Any]] = []
    candidates: List[str] = []
    root = os.path.join(BASE_DIR, "logs", "user_profiles")
    onboarding_root = None
    try:
        onboarding_root = os.path.join(str(getattr(user_onboarding, "base_dir", "") or ""), "logs", "user_profiles")
    except Exception:
        onboarding_root = None
    for path in (root, onboarding_root):
        if not path or not os.path.isdir(path):
            continue
        for name in os.listdir(path):
            if name.endswith(".json"):
                candidates.append(name[:-5])
    seen = set()
    uniq = []
    for uid in candidates:
        if uid in seen:
            continue
        seen.add(uid)
        uniq.append(uid)
    candidates = uniq

    for uid in candidates:
        if len(expired) >= limit:
            break
        try:
            profile = user_onboarding.get_user_profile(uid) or {}
        except Exception:
            continue
        prefs = _prefs_from_profile(profile)
        if not prefs.get("account_deleted"):
            continue
        deleted_at = _parse_iso(str(prefs.get("deleted_at") or ""))
        if not deleted_at:
            continue
        if deleted_at.tzinfo is None:
            deleted_at = deleted_at.replace(tzinfo=timezone.utc)
        if deleted_at > cutoff:
            continue
        expired.append({
            "user_id": uid,
            "deleted_at": deleted_at.isoformat(),
            "eligible_for_hard_delete": True,
            "hard_delete_status": prefs.get("hard_delete_status") or "eligible",
            "ledgers_retained": True,
        })

    return {
        "success": True,
        "retention_days": retention_days(),
        "cutoff": cutoff.isoformat(),
        "count": len(expired),
        "accounts": expired,
        "hard_delete": "ops_available",
        "note": "Ledgers/wallets are retained. Call mark then execute hard-delete ops to purge identity surfaces.",
    }


def mark_hard_delete_candidates(user_ids: Optional[List[str]] = None, limit: int = 50) -> Dict[str, Any]:
    """Stamp expired soft-deletes with hard_delete_eligible."""
    from backend.services.user_onboarding import user_onboarding

    listing = list_expired_soft_deletes(limit=limit)
    targets = user_ids or [a["user_id"] for a in listing.get("accounts") or []]
    marked = []
    errors = []
    now = _utcnow().isoformat()
    for uid in targets:
        try:
            profile = user_onboarding.get_user_profile(uid) or {}
            prefs = _prefs_from_profile(profile)
            if not prefs.get("account_deleted"):
                continue
            prefs["hard_delete_eligible"] = True
            prefs["hard_delete_eligible_at"] = now
            prefs["hard_delete_status"] = "pending_ops"
            result = user_onboarding.update_user_profile(uid, {"preferences": prefs})
            if result.get("success"):
                marked.append(uid)
            else:
                errors.append({"user_id": uid, "error": result.get("error") or "update failed"})
        except Exception as e:
            errors.append({"user_id": uid, "error": str(e)})
    return {
        "success": len(errors) == 0,
        "marked": marked,
        "errors": errors,
        "retention_days": retention_days(),
        "note": "Preferences marked — run execute_hard_delete to purge profile/oauth identity (ledgers kept).",
    }


def _purge_oauth_tokens_for_user(user_id: str) -> bool:
    path = os.path.join(BASE_DIR, "data", "oauth_tokens.json")
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        users = data.get("users") or {}
        if user_id not in users:
            return False
        users.pop(user_id, None)
        data["users"] = users
        from backend.services.user_identity_store import atomic_write_json
        atomic_write_json(path, data)
        return True
    except Exception:
        return False


def _purge_profile_file(user_id: str) -> bool:
    removed = False
    roots = [os.path.join(BASE_DIR, "logs", "user_profiles")]
    try:
        from backend.services.user_onboarding import user_onboarding
        roots.append(os.path.join(str(getattr(user_onboarding, "base_dir", "") or ""), "logs", "user_profiles"))
    except Exception:
        pass
    for root in roots:
        path = os.path.join(root, f"{user_id}.json")
        if os.path.isfile(path):
            try:
                os.remove(path)
                removed = True
            except Exception:
                pass
    return removed


def _scrub_profile_preferences(user_id: str) -> Dict[str, Any]:
    from backend.services.user_onboarding import user_onboarding

    profile = user_onboarding.get_user_profile(user_id) or {}
    if not profile:
        return {"success": True, "skipped": True, "reason": "no_profile"}
    prefs = _prefs_from_profile(profile)
    now = _utcnow().isoformat()
    scrubbed = {
        "account_deleted": True,
        "hard_delete_status": "completed",
        "hard_deleted_at": now,
        "profile_visibility": "private",
        "notifications_enabled": False,
        "email_notifications": False,
        "linked_providers": [],
        "social_auth": None,
        "display_name": "deleted",
        "deleted_at": prefs.get("deleted_at") or now,
        "hard_delete_eligible": True,
    }
    return user_onboarding.update_user_profile(user_id, {
        "username": f"deleted_{user_id[:12]}",
        "preferences": scrubbed,
    })


def execute_hard_delete(
    user_ids: Optional[List[str]] = None,
    *,
    limit: int = 50,
    dry_run: bool = False,
    require_eligible: bool = True,
) -> Dict[str, Any]:
    """Purge identity surfaces for expired soft-deletes. Ledgers/wallets retained."""
    from backend.services.user_onboarding import user_onboarding

    listing = list_expired_soft_deletes(limit=max(limit, 200))
    eligible = {a["user_id"] for a in listing.get("accounts") or []}
    targets = user_ids or list(eligible)[:limit]
    results = []
    errors = []

    for uid in targets[:limit]:
        try:
            profile = user_onboarding.get_user_profile(uid) or {}
            prefs = _prefs_from_profile(profile)
            if require_eligible and uid not in eligible and not prefs.get("hard_delete_eligible"):
                errors.append({"user_id": uid, "error": "not_eligible_for_hard_delete"})
                continue
            if not prefs.get("account_deleted"):
                errors.append({"user_id": uid, "error": "account_not_soft_deleted"})
                continue
            if dry_run:
                results.append({
                    "user_id": uid,
                    "dry_run": True,
                    "would_purge": ["profile_file", "oauth_tokens", "preferences_scrub"],
                })
                continue
            oauth_purged = _purge_oauth_tokens_for_user(uid)
            profile_removed = _purge_profile_file(uid)
            scrub = _scrub_profile_preferences(uid)
            # Best-effort: also stamp hard_delete on engagement settings.
            try:
                from backend.services.user_engagement import update_settings
                update_settings(uid, {"privacy": "private", "notifications_enabled": False})
            except Exception:
                pass
            results.append({
                "user_id": uid,
                "oauth_tokens_purged": oauth_purged,
                "profile_file_removed": profile_removed,
                "preferences_scrubbed": bool(scrub.get("success")),
                "ledgers_retained": True,
                "wallets_retained": True,
            })
        except Exception as e:
            errors.append({"user_id": uid, "error": str(e)})

    return {
        "success": len(errors) == 0,
        "dry_run": dry_run,
        "purged": results,
        "errors": errors,
        "retention_days": retention_days(),
        "note": "Identity surfaces purged. Points ledgers and MN2 wallets were not wiped.",
    }


def run_hard_delete_cron(*, limit: int = 50, dry_run: bool = False) -> Dict[str, Any]:
    """Mark expired soft-deletes then execute purge (ops/cron)."""
    marked = mark_hard_delete_candidates(limit=limit)
    executed = execute_hard_delete(limit=limit, dry_run=dry_run, require_eligible=True)
    return {
        "success": bool(marked.get("success")) and bool(executed.get("success")),
        "retention_days": retention_days(),
        "mark": marked,
        "execute": executed,
    }
