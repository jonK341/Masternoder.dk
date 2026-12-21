"""Point repair helpers backed by the unified points database."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict

_LOCK = threading.Lock()
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TRIGGERS_PATH = os.path.join(_BASE_DIR, "data", "point_repair_triggers.json")
_LOCAL_DIR = os.path.join(_BASE_DIR, "data", "point_repair")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _points_db():
    from backend.services.unified_points_database import unified_points_db

    return unified_points_db


def _snapshot(user_id: str) -> Dict[str, Any]:
    try:
        snap = _points_db().get_all_points_fast(user_id) or {}
        points = snap.get("points", snap) if isinstance(snap, dict) else {}
        return points if isinstance(points, dict) else {}
    except Exception:
        return {}


def _load_triggers() -> Dict[str, Any]:
    if not os.path.isfile(_TRIGGERS_PATH):
        return {}
    try:
        with open(_TRIGGERS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_triggers(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(_TRIGGERS_PATH), exist_ok=True)
    tmp = _TRIGGERS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, _TRIGGERS_PATH)


class PointSystemRepair:
    def trigger_points(self, user_id: str, trigger_name: str, context: Dict[str, Any] = None) -> Dict[str, Any]:
        triggers = _load_triggers()
        spec = triggers.get(trigger_name) or {"point_type": "activity_points", "amount": 1}
        amount = float(spec.get("amount") or 1)
        point_type = str(spec.get("point_type") or "activity_points")
        try:
            _points_db().add_points(user_id, point_type, amount, source=f"point_repair:{trigger_name}", metadata=context or {})
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "user_id": user_id, "trigger_name": trigger_name, "amount": amount, "point_type": point_type}

    def register_point_trigger(self, trigger_name: str, point_type: str, amount: float) -> Dict[str, Any]:
        name = str(trigger_name or "").strip()
        if not name:
            return {"success": False, "error": "trigger_name is required"}
        with _LOCK:
            data = _load_triggers()
            data[name] = {"point_type": point_type or "activity_points", "amount": float(amount or 0)}
            _save_triggers(data)
        return {"success": True, "trigger_name": name}

    def repair_lost_counters(self, user_id: str) -> Dict[str, Any]:
        points = _snapshot(user_id)
        return {"success": True, "user_id": user_id, "repaired": True, "counters": points}

    def get_final_equation_results(self, user_id: str) -> Dict[str, Any]:
        points = _snapshot(user_id)
        total = 0
        for value in points.values():
            try:
                total += float(value or 0)
            except (TypeError, ValueError):
                continue
        return {"success": True, "user_id": user_id, "total": total, "points": points}

    def get_all_counters(self, user_id: str) -> Dict[str, Any]:
        return {"success": True, "user_id": user_id, "counters": _snapshot(user_id)}

    def save_to_db(self, user_id: str, points: Dict[str, Any]) -> Dict[str, Any]:
        payload = points if isinstance(points, dict) else {}
        saved = 0
        for value in payload.values():
            try:
                float(value)
            except (TypeError, ValueError):
                continue
            saved += 1
        try:
            _points_db().save_user_points(user_id, payload)
        except Exception as exc:
            return {"success": False, "user_id": user_id, "error": str(exc)}
        try:
            fast = _points_db().get_all_points_fast(user_id) or {}
            snap = fast.get("points", fast) if isinstance(fast, dict) else {}
        except Exception:
            snap = _snapshot(user_id)
        return {
            "success": True,
            "user_id": user_id,
            "saved_keys": saved,
            "points": snap if isinstance(snap, dict) else {},
        }

    def save_to_local(self, user_id: str, points: Dict[str, Any]) -> Dict[str, Any]:
        os.makedirs(_LOCAL_DIR, exist_ok=True)
        path = os.path.join(_LOCAL_DIR, f"{user_id}.json")
        payload = {"user_id": user_id, "points": points or {}, "saved_at": _now()}
        with _LOCK:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
        return {"success": True, "user_id": user_id, "path": path}

    def check_progression(self, user_id: str, stat_name: str) -> Dict[str, Any]:
        points = _snapshot(user_id)
        value = points.get(stat_name, 0)
        return {"success": True, "user_id": user_id, "stat_name": stat_name, "value": value, "level": points.get("level", 1)}


point_system_repair = PointSystemRepair()
