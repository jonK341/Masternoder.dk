"""Champions League rankings derived from unified points plus stored season entries."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_LOCK = threading.Lock()
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STORE_PATH = os.path.join(_BASE_DIR, "data", "champions_league.json")

_LEAGUES = (
    ("bronze", 0),
    ("silver", 500),
    ("gold", 2000),
    ("platinum", 5000),
    ("diamond", 10000),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load() -> Dict[str, Any]:
    if not os.path.isfile(_STORE_PATH):
        return {"entries": {}, "rankings": {}}
    try:
        with open(_STORE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            data.setdefault("entries", {})
            data.setdefault("rankings", {})
            return data
    except Exception:
        pass
    return {"entries": {}, "rankings": {}}


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(_STORE_PATH), exist_ok=True)
    tmp = _STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, _STORE_PATH)


def _points_for(user_id: str) -> int:
    try:
        from backend.services.unified_points_database import unified_points_db

        snap = unified_points_db.get_all_points_fast(user_id) or {}
        points = snap.get("points", snap) if isinstance(snap, dict) else {}
        if not isinstance(points, dict):
            return 0
        total = 0
        for key, value in points.items():
            if key in {"level", "xp_total", "total_xp"}:
                continue
            try:
                total += int(float(value or 0))
            except (TypeError, ValueError):
                continue
        total += int(points.get("xp_total") or points.get("total_xp") or 0)
        return max(0, total)
    except Exception:
        return 0


def _league_for(points: int) -> str:
    current = "bronze"
    for name, threshold in _LEAGUES:
        if points >= threshold:
            current = name
    return current


class ChampionsLeagueSystem:
    def calculate_user_total_points(self, user_id: str) -> Dict[str, Any]:
        points = _points_for(user_id)
        return {"user_id": user_id, "total_points": points, "league": _league_for(points)}

    def get_user_league(self, user_id: str) -> Dict[str, Any]:
        payload = self.calculate_user_total_points(user_id)
        return {
            "user_id": user_id,
            "league": payload["league"],
            "total_points": payload["total_points"],
        }

    def update_user_ranking(self, user_id: str) -> Dict[str, Any]:
        payload = self.calculate_user_total_points(user_id)
        ranking = {
            "user_id": user_id,
            "league": payload["league"],
            "points": payload["total_points"],
            "updated_at": _now(),
        }
        with _LOCK:
            data = _load()
            data["rankings"][user_id] = ranking
            _save(data)
        return ranking

    def get_user_ranking(self, user_id: str) -> Dict[str, Any]:
        with _LOCK:
            stored = _load()["rankings"].get(user_id)
        return stored or self.update_user_ranking(user_id)

    def get_global_rankings(self, limit: int = 100) -> List[Dict[str, Any]]:
        with _LOCK:
            rankings = list(_load()["rankings"].values())
        if not rankings:
            return []
        rankings.sort(key=lambda row: int(row.get("points") or 0), reverse=True)
        out = []
        for index, row in enumerate(rankings[: max(1, int(limit or 100))], start=1):
            item = dict(row)
            item["rank"] = index
            out.append(item)
        return out

    def get_league_rankings(self, league: str, limit: int = 50) -> List[Dict[str, Any]]:
        league = str(league or "").lower()
        return [row for row in self.get_global_rankings(limit=500) if row.get("league") == league][: max(1, int(limit or 50))]

    def get_top_players(self, category: str = "total", limit: int = 10) -> List[Dict[str, Any]]:
        return self.get_global_rankings(limit=limit)

    def get_league_statistics(self) -> Dict[str, Any]:
        counts = {name: 0 for name, _threshold in _LEAGUES}
        for row in self.get_global_rankings(limit=1000):
            league = row.get("league") or "bronze"
            counts[league] = counts.get(league, 0) + 1
        return {"leagues": counts, "players": sum(counts.values())}

    def add_entry(
        self,
        season: str,
        user_id: str,
        guild_id: str = "",
        clan_id: str = "",
        points: int = 0,
        rank: int = 0,
    ) -> Dict[str, Any]:
        season = str(season or "2024")
        entry = {
            "user_id": user_id,
            "guild_id": guild_id,
            "clan_id": clan_id,
            "points": int(points or 0),
            "rank": int(rank or 0),
            "updated_at": _now(),
        }
        with _LOCK:
            data = _load()
            season_rows = data["entries"].setdefault(season, [])
            season_rows = [row for row in season_rows if row.get("user_id") != user_id]
            season_rows.append(entry)
            season_rows.sort(key=lambda row: int(row.get("points") or 0), reverse=True)
            data["entries"][season] = season_rows[:50]
            _save(data)
        return {"success": True, "season": season, "entry": entry}

    def get_top10(self, season: Optional[str] = None) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            history = {key: list(rows) for key, rows in (data.get("entries") or {}).items()}
        seasons = sorted(history.keys()) or ["2024"]
        chosen = str(season or seasons[-1])
        rows = list(history.get(chosen) or [])
        if not rows:
            for ranking in self.get_global_rankings(limit=10):
                rows.append({
                    "user_id": ranking.get("user_id"),
                    "guild_id": "",
                    "clan_id": "",
                    "points": ranking.get("points") or 0,
                })
        top_10 = rows[:10]
        return {
            "success": True,
            "season": chosen,
            "top_10": top_10,
            "history": history or {chosen: top_10},
        }


champions_league = ChampionsLeagueSystem()
