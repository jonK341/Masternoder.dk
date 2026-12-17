"""Persistent shop/casino sink ledger (real economic spends only)."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from mn2_limb_daemon.json_file import atomic_write_json, load_json_object


class SinksStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write({"sinks": {}})
        else:
            self._read()

    def _read(self) -> dict[str, Any]:
        data = load_json_object(self.path, default={"sinks": {}})
        data.setdefault("sinks", {})
        if not isinstance(data["sinks"], dict):
            data["sinks"] = {}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    def list_sinks(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = list(self._read().get("sinks", {}).values())
        rows.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return rows

    def get(self, sink_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self._read().get("sinks", {}).get(sink_id)

    def upsert(self, row: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            data.setdefault("sinks", {})[row["sink_id"]] = row
            self._write(data)
        return row

    def create_sink(
        self,
        *,
        source: str,
        user_id: str,
        amount_mn2: float,
        sink_address: str,
        sku: str,
        mode: str,
    ) -> dict[str, Any]:
        if amount_mn2 <= 0:
            raise ValueError("amount_must_be_positive")
        src = (source or "").strip().lower()
        if src not in ("shop", "casino"):
            raise ValueError("source_must_be_shop_or_casino")
        if not user_id:
            raise ValueError("user_required")
        if not sink_address:
            raise ValueError("sink_address_required")
        row = {
            "sink_id": f"sink_{uuid.uuid4().hex[:12]}",
            "source": src,
            "user_id": user_id.strip(),
            "amount_mn2": float(amount_mn2),
            "sink_address": sink_address.strip(),
            "sku": (sku or "").strip() or src,
            "status": "pending",
            "mode": mode,
            "txid": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        return self.upsert(row)

    def update_fields(self, sink_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            row = data.get("sinks", {}).get(sink_id)
            if row is None:
                raise KeyError(sink_id)
            row.update(fields)
            row["updated_at"] = time.time()
            data["sinks"][sink_id] = row
            self._write(data)
            return dict(row)
