"""Camgirls social — favorites, fan club, goals, private show, offline."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Set

from backend.services import camgirls_store as store

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_FAVORITES_FILE = os.path.join(_ROOT, "data", "camgirls_favorites.json")
_FANCLUB_FILE = os.path.join(_ROOT, "data", "camgirls_fanclub.json")
_OFFLINE_FILE = os.path.join(_ROOT, "data", "camgirls_offline.jsonl")
_PRIVATE_FILE = os.path.join(_ROOT, "data", "camgirls_private.json")
_TIPS_FILE = os.path.join(_ROOT, "data", "camgirls_tips.jsonl")

_MOOD_LINGO = {
    "cozy": "Dim lights, slow chat — perfect cozy mode.",
    "party": "Energy up — tips and gifts light the room.",
    "flirty": "Playful banter unlocked — keep it fun.",
    "vip": "VIP tone — you have the spotlight.",
}


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: str, default: Any) -> Any:
    return store.read_json(path, default)


def _write_json(path: str, data: Any) -> None:
    store.write_json(path, data)


def _append_jsonl(path: str, row: dict) -> None:
    store.append_jsonl(path, row)


def _lock_dir() -> str:
    return os.path.dirname(_FANCLUB_FILE) or "."


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def mask_user_id(user_id: str) -> str:
    """Public leaderboards must not expose account ids."""
    uid = str(user_id or "").strip()
    if not uid or uid == "anonymous":
        return "anonymous"
    return (uid[:2] + "…" + uid[-1:]) if len(uid) > 4 else (uid[:1] + "…")


def _catalog_pricing() -> Dict[str, Any]:
    from backend.services.camgirls_studio_service import studio_catalog

    cat = studio_catalog()
    if not cat.get("success"):
        return {}
    return cat


def fan_club_price_mn2() -> float:
    cat = _catalog_pricing()
    fc = cat.get("fan_club") if isinstance(cat.get("fan_club"), dict) else {}
    return float(fc.get("price_mn2") or 25)


def private_show_price_mn2(minutes: int) -> float:
    cat = _catalog_pricing()
    ps = cat.get("private_show") if isinstance(cat.get("private_show"), dict) else {}
    per_min = float(ps.get("mn2_per_minute") or 5)
    max_m = int(ps.get("max_minutes") or 60)
    mins = max(1, min(_as_int(minutes, 5) or 5, max_m))
    return per_min * mins


def is_favorite(user_id: str, performer_id: str) -> bool:
    data = _read_json(_FAVORITES_FILE, {})
    return performer_id in (data.get(user_id) or [])


def list_favorites(user_id: str) -> Dict[str, Any]:
    data = _read_json(_FAVORITES_FILE, {})
    return {"success": True, "favorites": list(data.get(user_id) or [])}


def toggle_favorite(user_id: str, performer_id: str) -> Dict[str, Any]:
    state = {"on": False}

    def _mut(data: Any) -> Any:
        if not isinstance(data, dict):
            data = {}
        favs = set(data.get(user_id) or [])
        if performer_id in favs:
            favs.remove(performer_id)
            state["on"] = False
        else:
            favs.add(performer_id)
            state["on"] = True
        data[user_id] = sorted(favs)
        return data

    store.update_json(_FAVORITES_FILE, {}, _mut)
    return {"success": True, "favorite": state["on"]}


def is_fan_club_member(user_id: str, performer_id: str) -> bool:
    data = _read_json(_FANCLUB_FILE, {})
    return isinstance(data, dict) and user_id in (data.get(performer_id) or [])


def fan_club_ids_for_user(user_id: str) -> Set[str]:
    """Every performer whose fan club `user_id` is in, from a single file read."""
    data = _read_json(_FANCLUB_FILE, {})
    if not isinstance(data, dict):
        return set()
    return {str(pid) for pid, members in data.items() if user_id in (members or [])}


def _add_fan_club_member(user_id: str, performer_id: str) -> Dict[str, Any]:
    state = {"already": False}

    def _mut(data: Any) -> Any:
        if not isinstance(data, dict):
            data = {}
        members = set(data.get(performer_id) or [])
        if user_id in members:
            state["already"] = True
            return data
        members.add(user_id)
        data[performer_id] = sorted(members)
        return data

    store.update_json(_FANCLUB_FILE, {}, _mut)
    if state["already"]:
        return {"success": True, "already_member": True}
    return {"success": True}


def grant_fan_club(user_id: str, performer_id: str) -> Dict[str, Any]:
    """Fan club after external payment (no MN2 debit)."""
    from backend.services.camgirls_service import _is_age_verified, _is_unlocked

    if not _is_age_verified(user_id):
        return {"success": False, "code": "age_verification_required"}
    if not _is_unlocked(user_id, performer_id):
        return {"success": False, "code": "unlock_required"}
    out = _add_fan_club_member(user_id, performer_id)
    out["action"] = "fan_club"
    out["performer_id"] = performer_id
    return out


def join_fan_club(user_id: str, performer_id: str) -> Dict[str, Any]:
    from backend.services.camgirls_service import _debit_mn2, _is_unlocked, _is_age_verified

    if not _is_age_verified(user_id):
        return {"success": False, "code": "age_verification_required"}
    if not _is_unlocked(user_id, performer_id):
        return {"success": False, "code": "unlock_required"}
    price = fan_club_price_mn2()
    with store.money_lock(user_id, _lock_dir()):
        if is_fan_club_member(user_id, performer_id):
            return {"success": True, "already_member": True}
        debit = _debit_mn2(user_id, price, "camgirls_fan_club", {"performer_id": performer_id})
        if debit.get("error"):
            return debit
        try:
            out = _add_fan_club_member(user_id, performer_id)
        except Exception:
            from backend.services.camgirls_service import _refund_mn2

            _refund_mn2(user_id, price, "camgirls_fan_club_refund", {"performer_id": performer_id})
            return {"success": False, "error": "fan_club_failed", "code": "fan_club_failed"}
    out["amount_mn2"] = price
    return out


def grant_private_show(user_id: str, performer_id: str, minutes: int) -> Dict[str, Any]:
    return _activate_private_show(user_id, performer_id, minutes, payment_method="paypal")


def start_private_show(user_id: str, performer_id: str, minutes: int) -> Dict[str, Any]:
    from backend.services.camgirls_service import _debit_mn2, _is_unlocked, _is_age_verified

    if not _is_age_verified(user_id):
        return {"success": False, "code": "age_verification_required"}
    if not _is_unlocked(user_id, performer_id):
        return {"success": False, "code": "unlock_required"}
    price = private_show_price_mn2(minutes)
    with store.money_lock(user_id, _lock_dir()):
        debit = _debit_mn2(user_id, price, "camgirls_private_show", {"performer_id": performer_id, "minutes": minutes})
        if debit.get("error"):
            return debit
        try:
            return _activate_private_show(user_id, performer_id, minutes, amount_mn2=price, payment_method="mn2")
        except Exception:
            from backend.services.camgirls_service import _refund_mn2

            _refund_mn2(user_id, price, "camgirls_private_show_refund", {"performer_id": performer_id})
            return {"success": False, "error": "private_show_failed", "code": "private_show_failed"}


def _activate_private_show(
    user_id: str,
    performer_id: str,
    minutes: int,
    *,
    amount_mn2: float = 0,
    payment_method: str = "mn2",
) -> Dict[str, Any]:
    cat = _catalog_pricing()
    ps = cat.get("private_show") if isinstance(cat.get("private_show"), dict) else {}
    max_m = int(ps.get("max_minutes") or 60)
    mins = max(1, min(_as_int(minutes, 5) or 5, max_m))
    if amount_mn2 <= 0:
        amount_mn2 = private_show_price_mn2(mins)
    ends = datetime.now(timezone.utc) + timedelta(minutes=mins)
    key = f"{user_id}:{performer_id}"
    row = {
        "user_id": user_id,
        "performer_id": performer_id,
        "minutes": mins,
        "started_at": _iso(),
        "ends_at": ends.isoformat().replace("+00:00", "Z"),
        "amount_mn2": amount_mn2,
        "payment_method": payment_method,
    }

    def _mut(data: Any) -> Any:
        if not isinstance(data, dict):
            data = {}
        data[key] = row
        # Drop shows that ended more than a day ago so the file does not grow forever.
        cutoff = datetime.now(timezone.utc) - timedelta(days=1)
        for k in [k for k, v in data.items() if isinstance(v, dict) and _ended_before(v, cutoff)]:
            if k != key:
                del data[k]
        return data

    store.update_json(_PRIVATE_FILE, {}, _mut)
    return {
        "success": True,
        "action": "private_show",
        "performer_id": performer_id,
        "minutes": mins,
        "ends_at": row["ends_at"],
        "amount_mn2": amount_mn2,
    }


def _ended_before(row: Dict[str, Any], cutoff: datetime) -> bool:
    try:
        ends = datetime.fromisoformat(str(row.get("ends_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return True
    return ends < cutoff


def get_private_show_status(user_id: str, performer_id: str) -> Dict[str, Any]:
    data = _read_json(_PRIVATE_FILE, {})
    key = f"{user_id}:{performer_id}"
    row = data.get(key) if isinstance(data, dict) else None
    if not isinstance(row, dict):
        return {"success": True, "active": False}
    ends_raw = row.get("ends_at") or ""
    active = False
    try:
        ends = datetime.fromisoformat(ends_raw.replace("Z", "+00:00"))
        active = ends > datetime.now(timezone.utc)
    except Exception:
        active = False
    if not active:
        return {"success": True, "active": False}
    return {"success": True, "active": True, **row}


def send_offline_message(user_id: str, performer_id: str, message: str) -> Dict[str, Any]:
    from backend.services.camgirls_service import _debit_mn2, _is_age_verified

    if not _is_age_verified(user_id):
        return {"success": False, "code": "age_verification_required"}
    text = (message or "").strip()
    if not text:
        return {"success": False, "error": "message_required"}
    cat = _catalog_pricing()
    off = cat.get("offline_message") if isinstance(cat.get("offline_message"), dict) else {}
    price = float(off.get("price_mn2") or 3)
    debit = _debit_mn2(user_id, price, "camgirls_offline", {"performer_id": performer_id})
    if debit.get("error"):
        return debit
    _append_jsonl(_OFFLINE_FILE, {
        "user_id": user_id,
        "performer_id": performer_id,
        "message": text[:2000],
        "amount_mn2": price,
        "created_at": _iso(),
    })
    return {"success": True, "amount_mn2": price}


def _tip_totals() -> Dict[str, Dict[str, float]]:
    """{performer_id: {user_id: total_mn2}} from one pass over the tips log."""
    out: Dict[str, Dict[str, float]] = {}
    for row in store.iter_jsonl(_TIPS_FILE):
        pid = str(row.get("performer_id") or "")
        if not pid:
            continue
        try:
            amt = float(row.get("amount_mn2") or 0)
        except (TypeError, ValueError):
            continue
        uid = str(row.get("user_id") or "anonymous")
        bucket = out.setdefault(pid, {})
        bucket[uid] = bucket.get(uid, 0.0) + amt
    return out


def goal_progress_map() -> Dict[str, float]:
    """MN2 raised per performer (single pass, used by the catalog and goal bars)."""
    return {pid: sum(users.values()) for pid, users in _tip_totals().items()}


def get_leaderboard(performer_id: str, limit: Any = 10) -> Dict[str, Any]:
    totals = _tip_totals().get(performer_id, {})
    n = max(1, min(_as_int(limit, 10), 50))
    ranked = sorted(totals.items(), key=lambda x: x[1], reverse=True)[:n]
    rows: List[Dict[str, Any]] = [
        {"user_id": mask_user_id(u), "amount_mn2": round(a, 2)} for u, a in ranked
    ]
    return {"success": True, "leaderboard": rows}


def pick_mood_lingo(performer_row: Dict[str, Any], mood_id: str) -> str:
    mood = (mood_id or "cozy").strip().lower()
    base = _MOOD_LINGO.get(mood) or _MOOD_LINGO["cozy"]
    name = performer_row.get("display_name") or performer_row.get("id") or "Host"
    return f"{name}: {base}"


def get_goal_status(performer_id: str) -> Dict[str, Any]:
    from backend.services.camgirls_service import _get_performer

    p = _get_performer(performer_id) or {}
    goal = float(p.get("goal_mn2") or 100)
    raised = float(goal_progress_map().get(performer_id, 0.0))
    percent = min(100, int((raised / goal) * 100)) if goal > 0 else 0
    return {"success": True, "raised_mn2": raised, "goal_mn2": goal, "percent": percent}
