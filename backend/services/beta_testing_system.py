"""JSON-backed beta testing store used by /api/beta-testing/*."""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

_LOCK = threading.Lock()
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STORE_PATH = os.path.join(_BASE_DIR, "data", "beta_testing.json")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _empty() -> Dict[str, Any]:
    return {"tests": {}}


def _load() -> Dict[str, Any]:
    if not os.path.isfile(_STORE_PATH):
        return _empty()
    try:
        with open(_STORE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("tests"), dict):
            return data
    except Exception:
        pass
    return _empty()


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(_STORE_PATH), exist_ok=True)
    tmp = _STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, _STORE_PATH)


def _public_test(row: Dict[str, Any]) -> Dict[str, Any]:
    testers = row.get("testers") or []
    feedback = row.get("feedback") or []
    return {
        "test_id": row.get("test_id"),
        "test_name": row.get("test_name") or "",
        "description": row.get("description") or "",
        "features": list(row.get("features") or []),
        "status": row.get("status") or "active",
        "start_date": row.get("start_date"),
        "end_date": row.get("end_date"),
        "max_testers": int(row.get("max_testers") or 0),
        "current_testers": len(testers),
        "testers": list(testers),
        "statistics": {
            "feedback_count": len(feedback),
            "result_count": len(row.get("results") or []),
        },
    }


class BetaTestingSystem:
    def create_beta_test(
        self,
        test_name: str,
        description: str,
        features: List[str],
        duration_days: int = 30,
        max_testers: int = 100,
    ) -> Dict[str, Any]:
        name = str(test_name or "").strip()
        if not name:
            return {"success": False, "error": "test_name is required"}
        start = _now()
        end = start + timedelta(days=max(1, int(duration_days or 30)))
        test_id = uuid.uuid4().hex[:12]
        row = {
            "test_id": test_id,
            "test_name": name,
            "description": str(description or ""),
            "features": [str(item).strip() for item in (features or []) if str(item).strip()],
            "status": "active",
            "start_date": _iso(start),
            "end_date": _iso(end),
            "max_testers": max(1, int(max_testers or 100)),
            "testers": [],
            "feedback": [],
            "results": [],
        }
        with _LOCK:
            data = _load()
            data["tests"][test_id] = row
            _save(data)
        return {"success": True, "test_id": test_id, "beta_test": _public_test(row)}

    def register_tester(self, test_id: str, user_id: str) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = data["tests"].get(str(test_id))
            if not row:
                return {"success": False, "error": "test not found"}
            testers = row.setdefault("testers", [])
            if user_id in testers:
                return {"success": True, "already_registered": True, "test_id": test_id}
            if len(testers) >= int(row.get("max_testers") or 100):
                return {"success": False, "error": "test is full"}
            testers.append(user_id)
            _save(data)
        return {"success": True, "test_id": test_id, "user_id": user_id}

    def submit_feedback(
        self,
        test_id: str,
        user_id: str,
        feedback_type: str,
        content: str,
        rating: Any = None,
    ) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = data["tests"].get(str(test_id))
            if not row:
                return {"success": False, "error": "test not found"}
            row.setdefault("feedback", []).append({
                "user_id": user_id,
                "feedback_type": feedback_type or "general",
                "content": content or "",
                "rating": rating,
                "created_at": _iso(_now()),
            })
            _save(data)
        return {"success": True, "test_id": test_id}

    def submit_test_result(self, test_id: str, user_id: str, result_data: Dict[str, Any]) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = data["tests"].get(str(test_id))
            if not row:
                return {"success": False, "error": "test not found"}
            row.setdefault("results", []).append({
                "user_id": user_id,
                "result_data": result_data or {},
                "created_at": _iso(_now()),
            })
            _save(data)
        return {"success": True, "test_id": test_id}

    def get_all_beta_tests(self) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            tests = [_public_test(row) for row in data["tests"].values()]
        tests.sort(key=lambda item: item.get("start_date") or "", reverse=True)
        return {"success": True, "beta_tests": tests, "count": len(tests)}

    def get_beta_test(self, test_id: str) -> Dict[str, Any]:
        with _LOCK:
            row = _load()["tests"].get(str(test_id))
        if not row:
            return {"success": False, "error": "test not found"}
        return {"success": True, "beta_test": _public_test(row)}

    def get_tester_tests(self, user_id: str) -> Dict[str, Any]:
        with _LOCK:
            tests = [
                _public_test(row)
                for row in _load()["tests"].values()
                if user_id in (row.get("testers") or [])
            ]
        return {"success": True, "beta_tests": tests, "count": len(tests)}

    def get_test_feedback(self, test_id: str) -> Dict[str, Any]:
        with _LOCK:
            row = _load()["tests"].get(str(test_id))
        if not row:
            return {"success": False, "error": "test not found"}
        feedback = list(row.get("feedback") or [])
        return {"success": True, "test_id": test_id, "feedback": feedback, "count": len(feedback)}


beta_testing_system = BetaTestingSystem()
