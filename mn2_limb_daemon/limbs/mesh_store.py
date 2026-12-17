"""Persistent agent service-call store for the mesh limb."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from mn2_limb_daemon.json_file import atomic_write_json, load_json_object


class MeshStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write({"calls": {}})
        else:
            self._read()

    def _read(self) -> dict[str, Any]:
        data = load_json_object(self.path, default={"calls": {}})
        data.setdefault("calls", {})
        if not isinstance(data["calls"], dict):
            data["calls"] = {}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    def list_calls(self) -> list[dict[str, Any]]:
        with self.lock:
            calls = list(self._read().get("calls", {}).values())
        calls.sort(key=lambda c: c.get("created_at", 0), reverse=True)
        return calls

    def get(self, call_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self._read().get("calls", {}).get(call_id)

    def upsert(self, call: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            data.setdefault("calls", {})[call["call_id"]] = call
            self._write(data)
        return call

    def pending_count(self) -> int:
        active = {"open", "paid"}
        return sum(1 for c in self.list_calls() if c.get("status") in active)

    def create_call(
        self,
        *,
        caller_id: str,
        caller_address: str,
        provider_id: str,
        provider_address: str,
        amount_mn2: float,
        service: str,
        payload: str = "",
        mode: str,
    ) -> dict[str, Any]:
        if amount_mn2 <= 0:
            raise ValueError("amount_must_be_positive")
        if not caller_id or not caller_address:
            raise ValueError("caller_required")
        if not provider_id or not provider_address:
            raise ValueError("provider_required")
        if caller_id == provider_id:
            raise ValueError("caller_cannot_be_provider")
        if caller_address == provider_address:
            raise ValueError("caller_address_cannot_match_provider")
        if not (service or "").strip():
            raise ValueError("service_required")
        call = {
            "call_id": f"call_{uuid.uuid4().hex[:12]}",
            "service": service.strip(),
            "payload": (payload or "").strip(),
            "caller_id": caller_id.strip(),
            "caller_address": caller_address.strip(),
            "provider_id": provider_id.strip(),
            "provider_address": provider_address.strip(),
            "amount_mn2": float(amount_mn2),
            "status": "open",
            "mode": mode,
            "pay_txid": None,
            "result_note": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        return self.upsert(call)

    def update_fields(self, call_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            call = data.get("calls", {}).get(call_id)
            if call is None:
                raise KeyError(call_id)
            call.update(fields)
            call["updated_at"] = time.time()
            data["calls"][call_id] = call
            self._write(data)
            return dict(call)
