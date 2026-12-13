"""Soft-delete retention: list accounts past the keep window; optional preference purge.

Hard-delete of ledgers/wallets is not performed here — only marks / clears profile
preferences for expired soft-deletes when explicitly requested.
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
    profiles_dir = getattr(user_onboarding, "base_dir", None)
    # Prefer DB enumeration when available; fall back to file profiles under logs/user_profiles.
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
    # Unique preserve order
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
            "eligible_for_hard_delete_mark": True,
            "ledgers_retained": True,
        })

    return {
        "success": True,
        "retention_days": retention_days(),
        "cutoff": cutoff.isoformat(),
        "count": len(expired),
        "accounts": expired,
        "hard_delete": "mark_only",
        "note": "Ledgers/wallets are retained. Call mark_hard_delete_candidates to stamp preferences.",
    }


def mark_hard_delete_candidates(user_ids: Optional[List[str]] = None, limit: int = 50) -> Dict[str, Any]:
    """Stamp expired soft-deletes with hard_delete_eligible; does not wipe ledgers."""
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
        "note": "Preferences marked only — no ledger wipe. Ops must run a separate hard-delete job.",
    }
