"""Persistent job marketplace store for the place limb."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from mn2_limb_daemon.json_file import atomic_write_json, load_json_object


JOB_STATUSES = (
    "open",
    "funded",
    "accepted",
    "delivered",
    "disputed",
    "settled",
    "refunded",
    "cancelled",
)


class PlaceStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write({"jobs": {}})
        else:
            # Heal concatenated / corrupt dumps at configure time so head UI can boot.
            self._read()

    def _read(self) -> dict[str, Any]:
        data = load_json_object(self.path, default={"jobs": {}})
        data.setdefault("jobs", {})
        if not isinstance(data["jobs"], dict):
            data["jobs"] = {}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self.lock:
            jobs = list(self._read().get("jobs", {}).values())
        jobs.sort(key=lambda j: j.get("created_at", 0), reverse=True)
        return jobs

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self._read().get("jobs", {}).get(job_id)

    def upsert(self, job: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            data.setdefault("jobs", {})[job["job_id"]] = job
            self._write(data)
        return job

    def open_count(self) -> int:
        active = {"open", "funded", "accepted", "delivered", "disputed"}
        return sum(1 for j in self.list_jobs() if j.get("status") in active)

    def create_job(
        self,
        *,
        buyer_id: str,
        buyer_address: str,
        title: str,
        amount_mn2: float,
        description: str = "",
        milestones: list[dict[str, Any]] | None = None,
        escrow_address: str,
        mode: str,
    ) -> dict[str, Any]:
        if amount_mn2 <= 0:
            raise ValueError("amount_must_be_positive")
        if not buyer_id or not buyer_address:
            raise ValueError("buyer_required")
        if not title.strip():
            raise ValueError("title_required")
        ms = milestones or [{"id": "m1", "title": "delivery", "amount_mn2": float(amount_mn2), "status": "pending"}]
        total = round(sum(float(m.get("amount_mn2") or 0) for m in ms), 8)
        if abs(total - float(amount_mn2)) > 1e-8:
            raise ValueError("milestones_must_sum_to_amount")
        job = {
            "job_id": f"job_{uuid.uuid4().hex[:12]}",
            "title": title.strip(),
            "description": (description or "").strip(),
            "buyer_id": buyer_id.strip(),
            "buyer_address": buyer_address.strip(),
            "agent_id": None,
            "agent_address": None,
            "amount_mn2": float(amount_mn2),
            "milestones": ms,
            "escrow_address": escrow_address,
            "status": "open",
            "mode": mode,
            "fund_txid": None,
            "settle_txid": None,
            "refund_txid": None,
            "delivery_note": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        return self.upsert(job)

    def update_fields(self, job_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            job = data.get("jobs", {}).get(job_id)
            if job is None:
                raise KeyError(job_id)
            job.update(fields)
            job["updated_at"] = time.time()
            data["jobs"][job_id] = job
            self._write(data)
            return dict(job)
