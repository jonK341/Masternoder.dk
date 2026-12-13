"""
Central account session/device registry.

This is intentionally file-backed so it works before a formal auth/session DB exists.
It tracks sanitized device entries and lets account UI revoke non-current devices.
"""
import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List

from backend.services.user_identity_store import atomic_write_json, file_lock, read_json


BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SESSIONS_PATH = os.path.join(BASE_DIR, "data", "account_sessions.json")


def _load() -> Dict[str, Any]:
    data = read_json(SESSIONS_PATH, {"users": {}})
    return data if isinstance(data, dict) else {"users": {}}


def _save(data: Dict[str, Any]) -> None:
    # unique temp file + os.replace: a reader never sees a half-written file
    atomic_write_json(SESSIONS_PATH, data)


def current_session_id(user_id: str, user_agent: str = "", remote_addr: str = "") -> str:
    ip_hash = hashlib.sha256((remote_addr or "").encode("utf-8")).hexdigest()[:10] if remote_addr else ""
    device_hash = hashlib.sha256(f"{user_id}|{user_agent}|{ip_hash}".encode("utf-8")).hexdigest()[:12]
    return f"device-{device_hash}"


def build_current_session(user_id: str, resolution_source: str, user_agent: str = "", remote_addr: str = "") -> Dict[str, Any]:
    ip_hash = hashlib.sha256((remote_addr or "").encode("utf-8")).hexdigest()[:10] if remote_addr else ""
    return {
        "id": current_session_id(user_id, user_agent, remote_addr),
        "current": True,
        "revoked": False,
        "resolution_source": resolution_source,
        "device": (user_agent or "")[:90],
        "ip_hash": ip_hash,
        "last_seen_at": datetime.now(timezone.utc).isoformat(),
    }


def record_current_session(user_id: str, resolution_source: str, user_agent: str = "", remote_addr: str = "") -> List[Dict[str, Any]]:
    # read-modify-write under a cross-process lock: with 7 workers, two devices recording at
    # once used to overwrite each other's entry (and a revoke could be undone).
    with file_lock(SESSIONS_PATH):
        return _record_current_session_locked(user_id, resolution_source, user_agent, remote_addr)


def _record_current_session_locked(user_id: str, resolution_source: str, user_agent: str, remote_addr: str) -> List[Dict[str, Any]]:
    data = _load()
    users = data.setdefault("users", {})
    sessions = users.get(user_id)
    if not isinstance(sessions, list):
        sessions = []

    current = build_current_session(user_id, resolution_source, user_agent, remote_addr)
    next_sessions: List[Dict[str, Any]] = []
    replaced = False
    for item in sessions:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        item["current"] = False
        if item.get("id") == current["id"]:
            next_sessions.append({**item, **current})
            replaced = True
        else:
            next_sessions.append(item)
    if not replaced:
        next_sessions.insert(0, current)
    next_sessions = sorted(next_sessions, key=lambda s: s.get("last_seen_at", ""), reverse=True)[:20]
    users[user_id] = next_sessions
    _save(data)
    return next_sessions


def list_sessions(user_id: str) -> List[Dict[str, Any]]:
    data = _load()
    sessions = data.get("users", {}).get(user_id, [])
    return sessions if isinstance(sessions, list) else []


def revoke_session(user_id: str, session_id: str, current_id: str | None = None) -> Dict[str, Any]:
    if current_id and session_id == current_id:
        return {"success": False, "error": "cannot revoke current session from this device"}
    with file_lock(SESSIONS_PATH):
        return _revoke_session_locked(user_id, session_id)


def _revoke_session_locked(user_id: str, session_id: str) -> Dict[str, Any]:
    data = _load()
    users = data.setdefault("users", {})
    sessions = users.get(user_id)
    if not isinstance(sessions, list):
        return {"success": False, "error": "session not found"}
    changed = False
    for item in sessions:
        if not isinstance(item, dict) or item.get("id") != session_id:
            continue
        item["revoked"] = True
        item["current"] = False
        item["revoked_at"] = datetime.now(timezone.utc).isoformat()
        changed = True
    if not changed:
        return {"success": False, "error": "session not found"}
    users[user_id] = sessions
    _save(data)
    return {"success": True, "user_id": user_id, "sessions": sessions}


def is_session_revoked(user_id: str, user_agent: str = "", remote_addr: str = "") -> bool:
    sid = current_session_id(user_id, user_agent, remote_addr)
    for item in list_sessions(user_id):
        if isinstance(item, dict) and item.get("id") == sid:
            return bool(item.get("revoked"))
    return False


def mark_logout_current_session(user_id: str, user_agent: str = "", remote_addr: str = "") -> Dict[str, Any]:
    """
    Logout (this browser): mark the current device entry as logged out.
    Different from revoke_session, which ends another device while staying signed in here.
    """
    if not user_id or str(user_id).strip().lower() == "default_user":
        return {"success": True, "skipped": True}
    sid = current_session_id(user_id, user_agent, remote_addr)
    with file_lock(SESSIONS_PATH):
        data = _load()
        users = data.setdefault("users", {})
        sessions = users.get(user_id)
        if not isinstance(sessions, list):
            return {"success": True, "session_id": sid, "logged_out": True}
        now = datetime.now(timezone.utc).isoformat()
        for item in sessions:
            if not isinstance(item, dict) or item.get("id") != sid:
                continue
            item["current"] = False
            item["logged_out"] = True
            item["logged_out_at"] = now
            item["revoked"] = False
        users[user_id] = sessions
        _save(data)
        return {"success": True, "session_id": sid, "logged_out": True}
