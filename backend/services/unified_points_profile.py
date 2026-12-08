"""
Curated unified-points panel for Profile / Ops.

Keeps the useful counters visible; leaves niche system keys out of the default strip.
"""
from __future__ import annotations

from typing import Any, Dict, List

# Primary strip — always show when present
CORE_STATS: List[Dict[str, str]] = [
    {"key": "level", "label": "Level"},
    {"key": "xp_total", "label": "XP"},
    {"key": "mn2_balance", "label": "MN2"},
    {"key": "coins", "label": "Coins"},
    {"key": "game_points", "label": "Game"},
    {"key": "battle_points", "label": "Battle"},
]

# Secondary — useful, but denser detail
USEFUL_STATS: List[Dict[str, str]] = [
    {"key": "trophy_points", "label": "Trophy pts"},
    {"key": "trophies_collected", "label": "Trophies"},
    {"key": "activity_points", "label": "Activity"},
    {"key": "quest_points", "label": "Quests"},
    {"key": "social_points", "label": "Social"},
    {"key": "knowledge_points", "label": "Knowledge"},
    {"key": "generation_points", "label": "Generation"},
    {"key": "compendium_points", "label": "Compendium"},
    {"key": "communication_psychology_points", "label": "Comm psych"},
    {"key": "credits", "label": "Credits"},
    {"key": "mn2_staked", "label": "MN2 staked"},
    {"key": "game_time_remaining_minutes", "label": "Game time (min)"},
]

# Noise for default profile UI (still available via systems dump / debug)
NOISE_KEYS = {
    "accuracy_grade",
    "stats_points_available",
    "stats_points_total",
    "achievements_earned",
    "milestones_reached",
    "dna_manipulation_points",
    "dna_cloning_points",
    "crypto_points",  # usually mirrors mn2_balance
}


def _num(points: Dict[str, Any], key: str) -> Any:
    if key in points and points.get(key) is not None:
        return points.get(key)
    systems = points.get("systems") if isinstance(points.get("systems"), dict) else {}
    return systems.get(key)


def get_profile_points_panel(user_id: str) -> Dict[str, Any]:
    """File-fast curated points for profile glance + progress panel."""
    from backend.services.unified_points_database import unified_points_db

    raw = unified_points_db.get_all_points_fast(user_id) or {}
    points = raw.get("points") if isinstance(raw.get("points"), dict) else {}

    def pack(defs: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        out = []
        for item in defs:
            val = _num(points, item["key"])
            out.append({"key": item["key"], "label": item["label"], "value": val if val is not None else 0})
        return out

    systems = points.get("systems") if isinstance(points.get("systems"), dict) else {}
    extra = []
    for k, v in sorted(systems.items()):
        if k in NOISE_KEYS:
            continue
        if any(d["key"] == k for d in CORE_STATS + USEFUL_STATS):
            continue
        try:
            fv = float(v or 0)
        except (TypeError, ValueError):
            continue
        if fv == 0:
            continue
        extra.append({"key": k, "label": k.replace("_", " "), "value": fv})

    return {
        "success": True,
        "user_id": user_id,
        "core": pack(CORE_STATS),
        "useful": pack(USEFUL_STATS),
        "extra_nonzero": extra[:20],
        "boosters": points.get("active_boosters") if isinstance(points.get("active_boosters"), list) else [],
        "fast": True,
    }
