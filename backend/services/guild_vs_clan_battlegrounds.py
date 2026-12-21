"""JSON-backed guild vs clan battlegrounds and champions-league season entries."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict

from backend.services.champions_league_system import champions_league

_LOCK = threading.Lock()
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STORE_PATH = os.path.join(_BASE_DIR, "data", "battlegrounds.json")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load() -> Dict[str, Any]:
    if not os.path.isfile(_STORE_PATH):
        return {"battlegrounds": {}, "tickets": {}}
    try:
        with open(_STORE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            data.setdefault("battlegrounds", {})
            data.setdefault("tickets", {})
            return data
    except Exception:
        pass
    return {"battlegrounds": {}, "tickets": {}}


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(_STORE_PATH), exist_ok=True)
    tmp = _STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, _STORE_PATH)


def _ensure(data: Dict[str, Any], battleground_id: str) -> Dict[str, Any]:
    row = data["battlegrounds"].get(battleground_id)
    if row:
        return row
    row = {
        "battleground_id": battleground_id,
        "name": battleground_id,
        "guild_id": "",
        "clan_id": "",
        "guild_score": 0,
        "clan_score": 0,
        "online": {},
        "locations": {},
        "items": {"guild": [], "clan": []},
        "stats": {"guild": {}, "clan": {}},
        "updated_at": _now(),
    }
    data["battlegrounds"][battleground_id] = row
    return row


class GuildVsClanBattlegrounds:
    def create_battleground(
        self,
        battleground_id: str,
        name: str,
        guild_id: str,
        clan_id: str,
        scenario_type: str = "standard",
        theme: str = "",
    ) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _ensure(data, battleground_id)
            row.update({
                "name": name,
                "guild_id": guild_id,
                "clan_id": clan_id,
                "scenario_type": scenario_type,
                "theme": theme,
                "updated_at": _now(),
            })
            _save(data)
        return {"success": True, "battleground": row}

    def award_points(self, battleground_id: str, team: str, points: int, point_type: str = "battle") -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _ensure(data, battleground_id)
            key = "guild_score" if team != "clan" else "clan_score"
            row[key] = int(row.get(key) or 0) + int(points or 0)
            row["updated_at"] = _now()
            _save(data)
        return {"success": True, "battleground_id": battleground_id, "team": team, "points": points, "point_type": point_type}

    def add_item(self, battleground_id: str, team: str, item_id: str, item_data: Dict[str, Any]) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _ensure(data, battleground_id)
            bucket = "clan" if team == "clan" else "guild"
            row.setdefault("items", {}).setdefault(bucket, []).append({"item_id": item_id, "item_data": item_data or {}})
            row["updated_at"] = _now()
            _save(data)
        return {"success": True, "battleground_id": battleground_id, "item_id": item_id}

    def update_stats(self, battleground_id: str, team: str, stats_update: Dict[str, Any]) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _ensure(data, battleground_id)
            bucket = "clan" if team == "clan" else "guild"
            current = row.setdefault("stats", {}).setdefault(bucket, {})
            current.update(stats_update or {})
            row["updated_at"] = _now()
            _save(data)
        return {"success": True, "battleground_id": battleground_id, "stats": current}

    def update_player_location(self, battleground_id: str, user_id: str, lat: float, lng: float, team: str) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _ensure(data, battleground_id)
            row.setdefault("locations", {})[user_id] = {
                "user_id": user_id,
                "lat": lat,
                "lng": lng,
                "team": team,
                "updated_at": _now(),
            }
            _save(data)
        return {"success": True, "battleground_id": battleground_id, "user_id": user_id}

    def update_online_counter(self, battleground_id: str, user_id: str, team: str, is_online: bool) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _ensure(data, battleground_id)
            online = row.setdefault("online", {})
            if is_online:
                online[user_id] = {"team": team, "updated_at": _now()}
            else:
                online.pop(user_id, None)
            row["updated_at"] = _now()
            _save(data)
        return {"success": True, "battleground_id": battleground_id, "online": self._online_counts(row)}

    def _online_counts(self, row: Dict[str, Any]) -> Dict[str, int]:
        guild = clan = 0
        for info in (row.get("online") or {}).values():
            if (info or {}).get("team") == "clan":
                clan += 1
            else:
                guild += 1
        return {"guild": guild, "clan": clan, "total": guild + clan}

    def get_live_data(self, battleground_id: str) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            row = _ensure(data, battleground_id)
            _save(data)
        return {
            "success": True,
            "battleground": row,
            "online_players": self._online_counts(row),
            "locations": list((row.get("locations") or {}).values()),
        }

    def create_payment_ticket(
        self,
        ticket_id: str,
        user_id: str,
        amount: float,
        currency: str,
        ticket_type: str,
    ) -> Dict[str, Any]:
        ticket = {
            "ticket_id": ticket_id,
            "user_id": user_id,
            "amount": amount,
            "currency": currency,
            "type": ticket_type,
            "status": "pending",
            "created_at": _now(),
        }
        with _LOCK:
            data = _load()
            data["tickets"][ticket_id] = ticket
            _save(data)
        return {
            "success": True,
            "ticket": ticket,
            "payment_url": f"/battlegrounds?ticket={ticket_id}",
        }

    def process_payment(self, ticket_id: str, payment_data: Dict[str, Any]) -> Dict[str, Any]:
        with _LOCK:
            data = _load()
            ticket = data["tickets"].get(ticket_id)
            if not ticket:
                return {"success": False, "error": "ticket not found"}
            ticket["status"] = "paid"
            ticket["payment_data"] = payment_data or {}
            ticket["paid_at"] = _now()
            _save(data)
        return {"success": True, "ticket": ticket}

    def add_champions_league_entry(
        self,
        season: str,
        user_id: str,
        guild_id: str,
        clan_id: str,
        points: int,
        rank: int,
    ) -> Dict[str, Any]:
        return champions_league.add_entry(season, user_id, guild_id, clan_id, points, rank)

    def get_champions_league_top10(self, season: str = None) -> Dict[str, Any]:
        return champions_league.get_top10(season)


guild_vs_clan_battlegrounds = GuildVsClanBattlegrounds()
