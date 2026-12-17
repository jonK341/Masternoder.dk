"""Persistent stake ledger for the reputation limb."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from mn2_limb_daemon.json_file import atomic_write_json, load_json_object


class ReputationStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write({"stakes": {}})
        else:
            self._read()

    def _read(self) -> dict[str, Any]:
        data = load_json_object(self.path, default={"stakes": {}})
        data.setdefault("stakes", {})
        if not isinstance(data["stakes"], dict):
            data["stakes"] = {}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    def list_stakes(self) -> list[dict[str, Any]]:
        with self.lock:
            stakes = list(self._read().get("stakes", {}).values())
        stakes.sort(key=lambda s: s.get("created_at", 0), reverse=True)
        return stakes

    def get(self, stake_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self._read().get("stakes", {}).get(stake_id)

    def upsert(self, stake: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            data.setdefault("stakes", {})[stake["stake_id"]] = stake
            self._write(data)
        return stake

    def active_count(self) -> int:
        return sum(1 for s in self.list_stakes() if s.get("status") == "active")

    def total_staked(self) -> float:
        return round(
            sum(float(s.get("amount_mn2") or 0) for s in self.list_stakes() if s.get("status") == "active"),
            8,
        )

    def create_stake(
        self,
        *,
        agent_id: str,
        agent_address: str,
        amount_mn2: float,
        stake_address: str,
        mode: str,
        capacity_jobs: int,
    ) -> dict[str, Any]:
        if amount_mn2 <= 0:
            raise ValueError("amount_must_be_positive")
        if not agent_id or not agent_address:
            raise ValueError("agent_required")
        if not stake_address:
            raise ValueError("stake_address_required")
        stake = {
            "stake_id": f"stake_{uuid.uuid4().hex[:12]}",
            "agent_id": agent_id.strip(),
            "agent_address": agent_address.strip(),
            "stake_address": stake_address.strip(),
            "amount_mn2": float(amount_mn2),
            "capacity_jobs": int(capacity_jobs),
            "status": "pending",
            "mode": mode,
            "stake_txid": None,
            "unstake_txid": None,
            "slash_txid": None,
            "slash_amount_mn2": 0.0,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        return self.upsert(stake)

    def update_fields(self, stake_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            stake = data.get("stakes", {}).get(stake_id)
            if stake is None:
                raise KeyError(stake_id)
            stake.update(fields)
            stake["updated_at"] = time.time()
            data["stakes"][stake_id] = stake
            self._write(data)
            return dict(stake)
