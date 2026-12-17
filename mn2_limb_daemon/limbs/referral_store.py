"""Persistent referral / affiliate ledger."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from mn2_limb_daemon.json_file import atomic_write_json, load_json_object


class ReferralStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write({"referrals": {}})
        else:
            self._read()

    def _read(self) -> dict[str, Any]:
        data = load_json_object(self.path, default={"referrals": {}})
        data.setdefault("referrals", {})
        if not isinstance(data["referrals"], dict):
            data["referrals"] = {}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    def list_referrals(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = list(self._read().get("referrals", {}).values())
        rows.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return rows

    def get(self, referral_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self._read().get("referrals", {}).get(referral_id)

    def upsert(self, row: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            data.setdefault("referrals", {})[row["referral_id"]] = row
            self._write(data)
        return row

    def pending_count(self) -> int:
        return sum(1 for r in self.list_referrals() if r.get("status") == "qualified")

    def create_referral(
        self,
        *,
        referrer_id: str,
        referrer_address: str,
        invitee_id: str,
        qualify_kind: str,
        qualify_ref: str,
        commission_mn2: float,
        mode: str,
    ) -> dict[str, Any]:
        if commission_mn2 <= 0:
            raise ValueError("commission_must_be_positive")
        if not referrer_id or not referrer_address:
            raise ValueError("referrer_required")
        if not invitee_id:
            raise ValueError("invitee_required")
        if referrer_id == invitee_id:
            raise ValueError("cannot_refer_self")
        kind = (qualify_kind or "").strip().lower()
        if kind not in ("mn2_buy", "paid_job", "mesh_pay", "manual"):
            raise ValueError("invalid_qualify_kind")
        row = {
            "referral_id": f"ref_{uuid.uuid4().hex[:12]}",
            "referrer_id": referrer_id.strip(),
            "referrer_address": referrer_address.strip(),
            "invitee_id": invitee_id.strip(),
            "qualify_kind": kind,
            "qualify_ref": (qualify_ref or "").strip(),
            "commission_mn2": float(commission_mn2),
            "status": "qualified",
            "mode": mode,
            "pay_txid": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        return self.upsert(row)

    def update_fields(self, referral_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            row = data.get("referrals", {}).get(referral_id)
            if row is None:
                raise KeyError(referral_id)
            row.update(fields)
            row["updated_at"] = time.time()
            data["referrals"][referral_id] = row
            self._write(data)
            return dict(row)
