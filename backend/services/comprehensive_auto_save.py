"""File-backed auto-save snapshots for points, energy, progress, and UI state."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict

_LOCK = threading.Lock()
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STORE_DIR = os.path.join(_BASE_DIR, "data", "auto_save")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _path(user_id: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(user_id or "default_user"))
    return os.path.join(_STORE_DIR, f"{safe}.json")


def _load(user_id: str) -> Dict[str, Any]:
    path = _path(user_id)
    if not os.path.isfile(path):
        return {"user_id": user_id, "saves": {}, "updated_at": None}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            data.setdefault("saves", {})
            return data
    except Exception:
        pass
    return {"user_id": user_id, "saves": {}, "updated_at": None}


def _write(user_id: str, save_type: str, payload: Any) -> Dict[str, Any]:
    os.makedirs(_STORE_DIR, exist_ok=True)
    with _LOCK:
        data = _load(user_id)
        data["saves"][save_type] = {"payload": payload, "saved_at": _now()}
        data["updated_at"] = _now()
        path = _path(user_id)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        os.replace(tmp, path)
    return {"success": True, "user_id": user_id, "save_type": save_type, "saved_at": data["updated_at"]}


class ComprehensiveAutoSave:
    def auto_save_points(self, user_id: str, points: Any) -> Dict[str, Any]:
        return _write(user_id, "points", points)

    def auto_save_energy(self, user_id: str, energy: Any) -> Dict[str, Any]:
        return _write(user_id, "energy", energy)

    def auto_save_progress(self, user_id: str, progress: Any) -> Dict[str, Any]:
        return _write(user_id, "progress", progress)

    def auto_save_full(self, user_id: str, all_data: Any) -> Dict[str, Any]:
        return _write(user_id, "full", all_data)

    def auto_save_state(self, user_id: str, state_data: Any) -> Dict[str, Any]:
        return _write(user_id, "state", state_data)

    def get_save_status(self, user_id: str) -> Dict[str, Any]:
        data = _load(user_id)
        return {
            "success": True,
            "user_id": user_id,
            "status": "ready",
            "last_save_time": data.get("updated_at"),
            "save_types": sorted((data.get("saves") or {}).keys()),
        }

    def load_auto_save(self, user_id: str, save_type: str = "full") -> Dict[str, Any]:
        data = _load(user_id)
        saved = (data.get("saves") or {}).get(save_type) or {}
        return {
            "success": True,
            "user_id": user_id,
            "save_type": save_type,
            "data": saved.get("payload"),
            "saved_at": saved.get("saved_at"),
        }


comprehensive_auto_save = ComprehensiveAutoSave()
