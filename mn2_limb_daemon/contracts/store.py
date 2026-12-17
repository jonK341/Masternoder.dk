"""Persistent contract ledger for limb-backed agreements."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from mn2_limb_daemon.contracts.onchain import canonical_terms_hash, proof_kind_for_txid
from mn2_limb_daemon.json_file import atomic_write_json, load_json_object


CONTRACT_KINDS = ("job", "service", "bond", "commission", "sink_terms")
CONTRACT_STATUSES = (
    "draft",
    "offered",
    "accepted",
    "active",
    "fulfilled",
    "breached",
    "settled",
    "cancelled",
)


def contract_kinds() -> tuple[str, ...]:
    return CONTRACT_KINDS


def contract_statuses() -> tuple[str, ...]:
    return CONTRACT_STATUSES


class ContractStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write({"contracts": {}})
        else:
            self._read()

    def _read(self) -> dict[str, Any]:
        data = load_json_object(self.path, default={"contracts": {}})
        data.setdefault("contracts", {})
        if not isinstance(data["contracts"], dict):
            data["contracts"] = {}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    def list_contracts(self, *, status: str | None = None, limb: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            rows = list(self._read().get("contracts", {}).values())
        if status:
            rows = [r for r in rows if r.get("status") == status]
        if limb:
            rows = [r for r in rows if r.get("limb") == limb]
        rows.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return rows

    def get(self, contract_id: str) -> dict[str, Any] | None:
        with self.lock:
            return self._read().get("contracts", {}).get(contract_id)

    def upsert(self, row: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            data.setdefault("contracts", {})[row["contract_id"]] = row
            self._write(data)
        return row

    def open_contract(
        self,
        *,
        kind: str,
        limb: str,
        parties: list[dict[str, str]],
        amount_mn2: float,
        terms: dict[str, Any] | None = None,
        linked: dict[str, str] | None = None,
        status: str = "active",
        txid: str | None = None,
        onchain: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kind_n = (kind or "").strip().lower()
        if kind_n not in CONTRACT_KINDS:
            raise ValueError(f"invalid_contract_kind:{kind_n}")
        status_n = (status or "active").strip().lower()
        if status_n not in CONTRACT_STATUSES:
            raise ValueError(f"invalid_contract_status:{status_n}")
        amount = float(amount_mn2 or 0)
        if amount <= 0:
            raise ValueError("amount_must_be_positive")
        if not parties:
            raise ValueError("parties_required")
        terms_n = dict(terms or {})
        linked_n = dict(linked or {})
        txid_n = (txid or "").strip() or None
        terms_hash = canonical_terms_hash(
            kind=kind_n,
            limb=(limb or "").strip(),
            parties=parties,
            amount_mn2=amount,
            terms=terms_n,
        )
        onchain_n = dict(onchain or {})
        if "mode" not in onchain_n:
            onchain_n["mode"] = "settlement" if txid_n else "offchain"
        if "terms_hash" not in onchain_n:
            onchain_n["terms_hash"] = terms_hash
        if txid_n and "proof_kind" not in onchain_n:
            onchain_n["proof_kind"] = proof_kind_for_txid(txid_n)
        if txid_n and "txid" not in onchain_n:
            onchain_n["txid"] = txid_n
        now = time.time()
        row = {
            "contract_id": f"ctr_{uuid.uuid4().hex[:12]}",
            "kind": kind_n,
            "limb": (limb or "").strip(),
            "parties": parties,
            "amount_mn2": amount,
            "terms": terms_n,
            "terms_hash": terms_hash,
            "linked": linked_n,
            "status": status_n,
            "txid": txid_n,
            "onchain": onchain_n,
            "created_at": now,
            "updated_at": now,
        }
        return self.upsert(row)

    def update_status(
        self,
        contract_id: str,
        *,
        status: str,
        txid: str | None = None,
        linked: dict[str, str] | None = None,
        onchain: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        status_n = (status or "").strip().lower()
        if status_n not in CONTRACT_STATUSES:
            raise ValueError(f"invalid_contract_status:{status_n}")
        with self.lock:
            data = self._read()
            row = data.get("contracts", {}).get(contract_id)
            if row is None:
                raise KeyError(contract_id)
            row["status"] = status_n
            row["updated_at"] = time.time()
            if txid:
                row["txid"] = str(txid)
                oc = dict(row.get("onchain") or {})
                oc["txid"] = str(txid)
                oc["proof_kind"] = proof_kind_for_txid(str(txid))
                row["onchain"] = oc
            if linked:
                merged = dict(row.get("linked") or {})
                merged.update(linked)
                row["linked"] = merged
            if onchain:
                merged_oc = dict(row.get("onchain") or {})
                merged_oc.update(onchain)
                row["onchain"] = merged_oc
            data["contracts"][contract_id] = row
            self._write(data)
            return dict(row)
