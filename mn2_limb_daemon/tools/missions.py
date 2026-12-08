"""Mission board — public quests that pay MN2 when completed."""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2
from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]

DEFAULT_MISSIONS: dict[str, dict[str, Any]] = {
    "welcome_mesh": {
        "title": "First mesh hop",
        "description": "Run one agent↔agent mesh call (demo or real) and submit the call_id as proof.",
        "reward_mn2": 0.05,
        "limb": "mesh",
        "difficulty": "easy",
        "proof_hint": "call_id or mesh txid",
        "max_claims": 1000,
        "active": True,
    },
    "welcome_place": {
        "title": "First job settled",
        "description": "Complete a place job (demo or ingest) and submit the job_id as proof.",
        "reward_mn2": 0.08,
        "limb": "place",
        "difficulty": "easy",
        "proof_hint": "job_id or settle txid",
        "max_claims": 1000,
        "active": True,
    },
    "welcome_stake": {
        "title": "Stake your reputation",
        "description": "Stake at least 1 MN2 on the reputation limb and submit stake_id as proof.",
        "reward_mn2": 0.1,
        "limb": "reputation",
        "difficulty": "medium",
        "proof_hint": "stake_id",
        "max_claims": 500,
        "active": True,
    },
    "casino_buyin_scout": {
        "title": "Casino sink scout",
        "description": "Record a casino MN2 buy-in sink and submit sink_id or ledger txid as proof.",
        "reward_mn2": 0.06,
        "limb": "sinks",
        "difficulty": "easy",
        "proof_hint": "sink_id or ledger:casino_buyin:…",
        "max_claims": 2000,
        "active": True,
    },
    "referral_spark": {
        "title": "Spark a referral",
        "description": "Qualify one referral commission for an invitee spend; submit referral_id as proof.",
        "reward_mn2": 0.12,
        "limb": "referral",
        "difficulty": "medium",
        "proof_hint": "referral_id",
        "max_claims": 500,
        "active": True,
    },
    "contract_keeper": {
        "title": "Contract keeper",
        "description": "Open any limb contract (job/service/bond/sink_terms) and submit contract_id as proof.",
        "reward_mn2": 0.04,
        "limb": "contracts",
        "difficulty": "easy",
        "proof_hint": "contract_id (ctr_…)",
        "max_claims": 2000,
        "active": True,
    },
}

STATUSES = ("open", "claimed", "submitted", "paid", "cancelled", "rejected")


class MissionBoard:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        *,
        fee_fn: FeeFn | None = None,
        rpc: Mn2RpcClient | None = None,
    ) -> None:
        self.store = store
        self.fee_fn = fee_fn
        self.rpc = rpc
        self._wallet_passphrase = ""
        self._wallet_unlock_seconds = 60
        self.configure(settings or {})
        data = self.store.get()
        existing = data.get("missions")
        if not isinstance(existing, dict) or not existing:
            missions = dict(DEFAULT_MISSIONS)
            extra = (settings or {}).get("catalog") if isinstance((settings or {}).get("catalog"), dict) else {}
            if extra:
                missions.update(extra)
            self.store.update(
                {
                    "missions": missions,
                    "assignments": data.get("assignments")
                    if isinstance(data.get("assignments"), dict)
                    else {},
                }
            )
        elif "assignments" not in data:
            self.store.update({"assignments": {}})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.pay_mode = str(settings.get("pay_mode") or "ledger").strip().lower() or "ledger"
        if self.pay_mode not in ("ledger", "onchain"):
            self.pay_mode = "ledger"
        self.auto_pay_on_approve = bool(settings.get("auto_pay_on_approve", True))
        self.require_pay_address = bool(settings.get("require_pay_address", True))
        self._wallet_passphrase = str(settings.get("wallet_passphrase") or "")
        self._wallet_unlock_seconds = int(settings.get("wallet_unlock_seconds") or 60)
        extra = settings.get("catalog") if isinstance(settings.get("catalog"), dict) else None
        if extra:

            def _mut(data: dict[str, Any]) -> None:
                missions = dict(data.get("missions") or DEFAULT_MISSIONS)
                missions.update(extra)
                data["missions"] = missions

            self.store.mutate(_mut)

    def bind_rpc(self, rpc: Mn2RpcClient | None) -> None:
        self.rpc = rpc

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def list_board(self, *, include_inactive: bool = False) -> dict[str, Any]:
        data = self.store.get()
        missions = data.get("missions") or {}
        assignments = list((data.get("assignments") or {}).values())
        rows = []
        for mid, meta in missions.items():
            if not include_inactive and not bool(meta.get("active", True)):
                continue
            claimed = sum(1 for a in assignments if a.get("mission_id") == mid and a.get("status") != "cancelled")
            rows.append(
                {
                    "mission_id": mid,
                    **meta,
                    "claims": claimed,
                    "spots_left": max(0, int(meta.get("max_claims") or 0) - claimed)
                    if meta.get("max_claims")
                    else None,
                }
            )
        rows.sort(key=lambda r: (r.get("difficulty") or "", float(r.get("reward_mn2") or 0)))
        open_assignments = [a for a in assignments if a.get("status") in ("claimed", "submitted")]
        return {
            "ok": True,
            "enabled": self.enabled,
            "pay_mode": self.pay_mode,
            "missions": rows,
            "open_assignments": len(open_assignments),
            "paid_count": sum(1 for a in assignments if a.get("status") == "paid"),
        }

    def list_assignments(
        self,
        *,
        agent_id: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        rows = list((self.store.get().get("assignments") or {}).values())
        if agent_id:
            aid = agent_id.strip()
            rows = [r for r in rows if r.get("agent_id") == aid]
        if status:
            st = status.strip().lower()
            rows = [r for r in rows if r.get("status") == st]
        rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
        return {"ok": True, "assignments": rows[:200]}

    def create_mission(
        self,
        *,
        mission_id: str | None = None,
        title: str,
        description: str = "",
        reward_mn2: float,
        limb: str = "place",
        difficulty: str = "custom",
        proof_hint: str = "",
        max_claims: int = 100,
        poster_id: str = "operator",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("missions_disabled")
        mid = (mission_id or "").strip() or f"m_{uuid.uuid4().hex[:10]}"
        reward = float(reward_mn2 or 0)
        if reward <= 0:
            raise ValueError("reward_must_be_positive")
        title_n = (title or "").strip()
        if not title_n:
            raise ValueError("title_required")
        row = {
            "title": title_n,
            "description": (description or "").strip(),
            "reward_mn2": reward,
            "limb": (limb or "place").strip() or "place",
            "difficulty": (difficulty or "custom").strip() or "custom",
            "proof_hint": (proof_hint or "").strip() or "proof note",
            "max_claims": max(1, int(max_claims or 100)),
            "active": True,
            "poster_id": (poster_id or "operator").strip() or "operator",
            "created_at": time.time(),
        }

        def _mut(data: dict[str, Any]) -> None:
            missions = dict(data.get("missions") or {})
            if mid in missions:
                raise ValueError("mission_exists")
            missions[mid] = row
            data["missions"] = missions

        self.store.mutate(_mut)
        return {"ok": True, "mission_id": mid, "mission": {"mission_id": mid, **row}}

    def claim(
        self,
        mission_id: str,
        *,
        agent_id: str,
        pay_address: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("missions_disabled")
        mid = (mission_id or "").strip()
        aid = (agent_id or "").strip()
        if not mid or not aid:
            raise ValueError("mission_id_and_agent_id_required")
        addr = (pay_address or "").strip()
        if self.require_pay_address and self.pay_mode == "onchain" and not addr:
            raise ValueError("pay_address_required")

        now = time.time()
        assignment_id = f"asg_{uuid.uuid4().hex[:12]}"

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            missions = data.get("missions") or {}
            meta = missions.get(mid)
            if meta is None:
                raise KeyError(mid)
            if not bool(meta.get("active", True)):
                raise ValueError("mission_inactive")
            assignments = dict(data.get("assignments") or {})
            active_for_agent = [
                a
                for a in assignments.values()
                if a.get("mission_id") == mid
                and a.get("agent_id") == aid
                and a.get("status") in ("claimed", "submitted")
            ]
            if active_for_agent:
                raise ValueError("already_claimed")
            claimed = sum(
                1
                for a in assignments.values()
                if a.get("mission_id") == mid and a.get("status") != "cancelled"
            )
            max_claims = int(meta.get("max_claims") or 0)
            if max_claims and claimed >= max_claims:
                raise ValueError("mission_full")
            row = {
                "assignment_id": assignment_id,
                "mission_id": mid,
                "title": meta.get("title"),
                "limb": meta.get("limb"),
                "agent_id": aid,
                "pay_address": addr or None,
                "reward_mn2": float(meta.get("reward_mn2") or 0),
                "status": "claimed",
                "proof": None,
                "fee": None,
                "payout_txid": None,
                "contract_id": None,
                "claimed_at": now,
                "submitted_at": None,
                "paid_at": None,
                "updated_at": now,
            }
            assignments[assignment_id] = row
            data["assignments"] = assignments
            return row

        with self.store.lock:
            data = self.store._read()
            try:
                row = _mut(data)
            except (KeyError, ValueError):
                raise
            self.store._write(data)
        return {"ok": True, "assignment": row}

    def submit(self, assignment_id: str, *, proof: str, note: str = "") -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("missions_disabled")
        aid = (assignment_id or "").strip()
        proof_n = (proof or "").strip()
        if not aid or not proof_n:
            raise ValueError("assignment_id_and_proof_required")
        now = time.time()

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            assignments = dict(data.get("assignments") or {})
            row = assignments.get(aid)
            if row is None:
                raise KeyError(aid)
            if row.get("status") not in ("claimed", "submitted"):
                raise ValueError(f"invalid_status:{row.get('status')}")
            row["proof"] = proof_n
            row["submit_note"] = (note or "").strip() or None
            row["status"] = "submitted"
            row["submitted_at"] = now
            row["updated_at"] = now
            assignments[aid] = row
            data["assignments"] = assignments
            return dict(row)

        with self.store.lock:
            data = self.store._read()
            row = _mut(data)
            self.store._write(data)
        return {"ok": True, "assignment": row}

    def reject(self, assignment_id: str, *, reason: str = "") -> dict[str, Any]:
        aid = (assignment_id or "").strip()
        now = time.time()

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            assignments = dict(data.get("assignments") or {})
            row = assignments.get(aid)
            if row is None:
                raise KeyError(aid)
            if row.get("status") not in ("claimed", "submitted"):
                raise ValueError(f"invalid_status:{row.get('status')}")
            row["status"] = "rejected"
            row["reject_reason"] = (reason or "").strip() or None
            row["updated_at"] = now
            assignments[aid] = row
            data["assignments"] = assignments
            return dict(row)

        with self.store.lock:
            data = self.store._read()
            row = _mut(data)
            self.store._write(data)
        return {"ok": True, "assignment": row}

    def approve(
        self,
        assignment_id: str,
        *,
        reviewer_id: str = "operator",
        txid: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("missions_disabled")
        aid = (assignment_id or "").strip()
        if not aid:
            raise ValueError("assignment_id_required")

        data = self.store.get()
        row = (data.get("assignments") or {}).get(aid)
        if row is None:
            raise KeyError(aid)
        if row.get("status") not in ("submitted", "claimed"):
            raise ValueError(f"invalid_status:{row.get('status')}")
        if row.get("status") == "claimed" and not row.get("proof"):
            raise ValueError("proof_required_before_pay")

        reward = float(row.get("reward_mn2") or 0)
        fee = {"fee_mn2": 0.0, "net_mn2": reward, "waived": True}
        if self.fee_fn is not None:
            fee = self.fee_fn(reward, "mission_reward")
        net = float(fee.get("net_mn2") if fee.get("net_mn2") is not None else reward)

        pay_txid = (txid or "").strip() or None
        if self.auto_pay_on_approve and not pay_txid:
            if self.pay_mode == "onchain":
                addr = str(row.get("pay_address") or "").strip()
                if not addr:
                    raise ValueError("pay_address_required")
                if self.rpc is None:
                    raise ValueError("rpc_unavailable")
                sent = send_mn2(
                    self.rpc,
                    addr,
                    net,
                    wallet_passphrase=self._wallet_passphrase,
                    unlock_seconds=self._wallet_unlock_seconds,
                )
                pay_txid = str(sent["txid"])
            else:
                pay_txid = f"ledger:mission:{aid}:{uuid.uuid4().hex[:8]}"

        now = time.time()

        def _mut(data2: dict[str, Any]) -> dict[str, Any]:
            assignments = dict(data2.get("assignments") or {})
            cur = assignments.get(aid)
            if cur is None:
                raise KeyError(aid)
            if cur.get("status") == "paid":
                raise ValueError("already_paid")
            cur["status"] = "paid"
            cur["fee"] = fee
            cur["payout_net_mn2"] = net
            cur["payout_txid"] = pay_txid
            cur["reviewer_id"] = (reviewer_id or "operator").strip() or "operator"
            cur["paid_at"] = now
            cur["updated_at"] = now
            assignments[aid] = cur
            data2["assignments"] = assignments
            return dict(cur)

        with self.store.lock:
            data2 = self.store._read()
            paid = _mut(data2)
            self.store._write(data2)

        return {
            "ok": True,
            "assignment": paid,
            "payout": {
                "mode": self.pay_mode,
                "txid": pay_txid,
                "gross_mn2": reward,
                "fee_mn2": fee.get("fee_mn2"),
                "net_mn2": net,
                "treasury_address": fee.get("treasury_address"),
            },
        }

    def cancel(self, assignment_id: str, *, reason: str = "") -> dict[str, Any]:
        aid = (assignment_id or "").strip()
        now = time.time()

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            assignments = dict(data.get("assignments") or {})
            row = assignments.get(aid)
            if row is None:
                raise KeyError(aid)
            if row.get("status") in ("paid", "cancelled"):
                raise ValueError(f"invalid_status:{row.get('status')}")
            row["status"] = "cancelled"
            row["cancel_reason"] = (reason or "").strip() or None
            row["updated_at"] = now
            assignments[aid] = row
            data["assignments"] = assignments
            return dict(row)

        with self.store.lock:
            data = self.store._read()
            row = _mut(data)
            self.store._write(data)
        return {"ok": True, "assignment": row}

    def attach_contract(self, assignment_id: str, contract_id: str) -> dict[str, Any]:
        aid = (assignment_id or "").strip()
        cid = (contract_id or "").strip()
        if not aid or not cid:
            raise ValueError("assignment_and_contract_required")

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            assignments = dict(data.get("assignments") or {})
            row = assignments.get(aid)
            if row is None:
                raise KeyError(aid)
            row["contract_id"] = cid
            row["updated_at"] = time.time()
            assignments[aid] = row
            data["assignments"] = assignments
            return dict(row)

        with self.store.lock:
            data = self.store._read()
            row = _mut(data)
            self.store._write(data)
        return {"ok": True, "assignment": row}

    def status(self) -> dict[str, Any]:
        board = self.list_board(include_inactive=True)
        return {
            "enabled": self.enabled,
            "pay_mode": self.pay_mode,
            "mission_count": len(board.get("missions") or []),
            "open_assignments": board.get("open_assignments"),
            "paid_count": board.get("paid_count"),
        }
