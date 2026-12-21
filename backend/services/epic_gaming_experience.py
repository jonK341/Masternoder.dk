"""Epic gaming progression used by /game and /battle."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List

_LOCK = threading.Lock()
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STORE_PATH = os.path.join(_BASE_DIR, "data", "epic_gaming.json")

_XP = {
    "generate_video": 25,
    "watch_video": 5,
    "like_video": 3,
    "share_video": 8,
    "comment": 6,
    "battle_participate": 20,
    "quest_complete": 30,
    "daily_login": 10,
    "click": 1,
}

_LEVEL_NAMES = {
    1: "Spark",
    2: "Runner",
    3: "Scout",
    4: "Veteran",
    5: "Champion",
    6: "Legend",
}

_CHAPTERS = (
    {"id": 1, "title": "First Signal", "description": "Start generating and exploring.", "xp_reward": 50, "level_required": 1},
    {"id": 2, "title": "Arena Call", "description": "Join a battle and keep a streak.", "xp_reward": 80, "level_required": 2},
    {"id": 3, "title": "Quest Line", "description": "Finish quests and share the run.", "xp_reward": 120, "level_required": 3},
    {"id": 4, "title": "Master Node", "description": "Hold champion level across the hub.", "xp_reward": 200, "level_required": 5},
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load() -> Dict[str, Any]:
    if not os.path.isfile(_STORE_PATH):
        return {"users": {}}
    try:
        with open(_STORE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("users"), dict):
            return data
    except Exception:
        pass
    return {"users": {}}


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(_STORE_PATH), exist_ok=True)
    tmp = _STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, _STORE_PATH)


def _level_for(total_xp: int) -> int:
    level = 1
    needed = 100
    remaining = max(0, int(total_xp or 0))
    while remaining >= needed and level < 50:
        remaining -= needed
        level += 1
        needed = 100 + (level - 1) * 40
    return level


def _level_info(total_xp: int) -> Dict[str, Any]:
    level = 1
    needed = 100
    remaining = max(0, int(total_xp or 0))
    while remaining >= needed and level < 50:
        remaining -= needed
        level += 1
        needed = 100 + (level - 1) * 40
    percent = int(round(100.0 * remaining / needed)) if needed else 0
    return {
        "current_level": level,
        "xp_progress": remaining,
        "xp_needed": needed,
        "progress_percent": max(0, min(100, percent)),
    }


def _user(data: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    row = data["users"].get(user_id)
    if row:
        row.setdefault("timeline", [])
        return row
    row = {"user_id": user_id, "total_xp": 0, "timeline": []}
    data["users"][user_id] = row
    return row


class EpicGamingExperience:
    def get_user_progress(self, user_id: str) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _user(data, user_id)
            total_xp = int(row.get("total_xp") or 0)
        info = _level_info(total_xp)
        level = info["current_level"]
        return {
            "success": True,
            "user_id": user_id,
            "total_xp": total_xp,
            "current_level": level,
            "level": level,
            "xp": total_xp,
            "level_name": _LEVEL_NAMES.get(level, f"Level {level}"),
            "level_info": info,
            "story_chapter": min(level, len(_CHAPTERS)),
        }

    def track_activity(self, user_id: str, activity_type: str, metadata: Dict[str, Any] = None) -> Dict[str, Any]:
        xp = int(_XP.get(activity_type, 4))
        with _LOCK:
            data = _load()
            row = _user(data, user_id)
            before = _level_for(int(row.get("total_xp") or 0))
            row["total_xp"] = int(row.get("total_xp") or 0) + xp
            after = _level_for(row["total_xp"])
            event = {
                "activity": activity_type,
                "xp_awarded": xp,
                "level": after,
                "timestamp": _now(),
                "metadata": metadata or {},
            }
            row.setdefault("timeline", []).insert(0, event)
            row["timeline"] = row["timeline"][:100]
            _save(data)
            total_xp = row["total_xp"]
        info = _level_info(total_xp)
        return {
            "success": True,
            "user_id": user_id,
            "activity_type": activity_type,
            "xp_gained": xp,
            "total_xp": total_xp,
            "new_level": after,
            "level_up": after > before,
            "level_name": _LEVEL_NAMES.get(after, f"Level {after}"),
            "level_info": info,
        }

    def get_timeline(self, user_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        with _LOCK:
            row = _user(_load(), user_id)
            timeline = list(row.get("timeline") or [])
        return timeline[: max(1, int(limit or 100))]

    def get_story(self, user_id: str) -> Dict[str, Any]:
        progress = self.get_user_progress(user_id)
        level = int(progress.get("current_level") or 1)
        chapters = []
        current = None
        for chapter in _CHAPTERS:
            item = dict(chapter)
            item["unlocked"] = level >= int(chapter["level_required"])
            item["completed"] = level > int(chapter["level_required"])
            chapters.append(item)
            if item["unlocked"] and not item["completed"]:
                current = item
        if current is None and chapters and chapters[-1]["completed"]:
            current = None
        elif current is None:
            current = chapters[0]
        return {"current_chapter": current, "chapters": chapters, "level": level}


epic_gaming_experience = EpicGamingExperience()
