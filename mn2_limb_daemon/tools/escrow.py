"""2-key escrow — buyer + agent dual-approval release/refund.

MN2 may lack true on-chain 2-of-2 multisig. This tool implements an honest
**dual-approval custodial escrow**:

1. Head allocates a dedicated escrow address (vault-controlled).
2. Buyer funds it (external txid or optional self-fund).
3. Release requires both buyer + agent approvals (or operator resolve).
4. Refund requires both approvals (or operator resolve after dispute).

Optional: if RPC exposes createmultisig/addmultisigaddress, we record a
`multisig_attempt` for future hardening — payouts still go through the vault
until true multi-key spend is verified on this chain build.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2
from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]

STATUSES = (
    "open",
    "funded",
    "release_pending",
    "refund_pending",
    "released",
    "refunded",
    "disputed",
    "cancelled",
)


class EscrowVault:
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
        if "escrows" not in data:
            self.store.update({"escrows": {}})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.pay_mode = str(settings.get("pay_mode") or "ledger").strip().lower() or "ledger"
        if self.pay_mode not in ("ledger", "onchain"):
            self.pay_mode = "ledger"
        self.require_both_approvals = bool(settings.get("require_both_approvals", True))
        self.allow_operator_force = bool(settings.get("allow_operator_force", True))
        self.try_multisig = bool(settings.get("try_multisig", True))
        self._wallet_passphrase = str(settings.get("wallet_passphrase") or "")
        self._wallet_unlock_seconds = int(settings.get("wallet_unlock_seconds") or 60)

    def bind_rpc(self, rpc: Mn2RpcClient | None) -> None:
        self.rpc = rpc

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def status(self) -> dict[str, Any]:
        rows = list((self.store.get().get("escrows") or {}).values())
        by = {}
        for row in rows:
            st = str(row.get("status") or "unknown")
            by[st] = by.get(st, 0) + 1
        return {
            "enabled": self.enabled,
            "pay_mode": self.pay_mode,
            "require_both_approvals": self.require_both_approvals,
            "model": "dual_approval_custodial",
            "note": (
                "Buyer+agent must both approve release/refund. Vault holds escrow "
                "address keys; not cryptographic 2-of-2 unless multisig RPC is proven."
            ),
            "counts": by,
            "total": len(rows),
        }

    def list_escrows(self, *, status: str | None = None) -> dict[str, Any]:
        rows = list((self.store.get().get("escrows") or {}).values())
        if status:
            st = status.strip().lower()
            rows = [r for r in rows if r.get("status") == st]
        rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
        return {"ok": True, "escrows": rows[:200], **self.status()}

    def get(self, escrow_id: str) -> dict[str, Any] | None:
        return (self.store.get().get("escrows") or {}).get((escrow_id or "").strip())

    def _allocate_address(
        self,
        *,
        buyer_address: str = "",
        agent_address: str = "",
    ) -> dict[str, Any]:
        """Allocate spendable custodial pot + optional 2-of-2 commitment address."""
        meta: dict[str, Any] = {
            "mode": "dual_approval_custodial",
            "multisig": None,
            "multisig_available": False,
        }
        buyer_addr = (buyer_address or "").strip()
        agent_addr = (agent_address or "").strip()

        if self.pay_mode != "onchain":
            meta["escrow_address"] = f"dry_escrow_{uuid.uuid4().hex[:10]}"
            if buyer_addr and agent_addr:
                meta["multisig"] = {
                    "nrequired": 2,
                    "keys": [buyer_addr, agent_addr],
                    "address": f"dry_msig_{uuid.uuid4().hex[:10]}",
                    "redeemScript": None,
                    "note": "dry_run commitment only",
                }
                meta["multisig_available"] = True
                meta["mode"] = "dual_approval_plus_multisig_commitment"
            return meta

        if self.rpc is None:
            raise ValueError("rpc_unavailable")
        # Spendable pot — vault can release/refund after dual approval.
        meta["escrow_address"] = self.rpc.getnewaddress()

        if self.try_multisig and buyer_addr and agent_addr:
            # Cryptographic commitment linking buyer+agent. Funds stay in custodial
            # pot so release/refund remains operable without both private keys online.
            try:
                created = self.rpc.call("createmultisig", [2, [buyer_addr, agent_addr]])
                if isinstance(created, dict) and created.get("address"):
                    meta["multisig"] = {
                        "nrequired": 2,
                        "keys": [buyer_addr, agent_addr],
                        "address": created.get("address"),
                        "redeemScript": created.get("redeemScript"),
                        "note": "2-of-2 commitment; spendable pot is escrow_address",
                    }
                    meta["multisig_available"] = True
                    meta["mode"] = "dual_approval_plus_multisig_commitment"
                else:
                    meta["multisig_error"] = "createmultisig_unexpected_result"
            except (RpcError, Exception) as exc:  # noqa: BLE001
                meta["multisig_error"] = str(exc)[:200]
                meta["multisig_available"] = False
        return meta

    def open(
        self,
        *,
        buyer_id: str,
        agent_id: str,
        amount_mn2: float,
        buyer_address: str = "",
        agent_address: str = "",
        title: str = "",
        job_id: str = "",
        memo: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("escrow_disabled")
        buyer = (buyer_id or "").strip()
        agent = (agent_id or "").strip()
        amount = float(amount_mn2 or 0)
        if not buyer or not agent:
            raise ValueError("buyer_and_agent_required")
        if buyer == agent:
            raise ValueError("buyer_agent_must_differ")
        if amount <= 0:
            raise ValueError("amount_must_be_positive")

        buyer_addr = (buyer_address or "").strip()
        agent_addr = (agent_address or "").strip()
        addr_meta = self._allocate_address(buyer_address=buyer_addr, agent_address=agent_addr)
        now = time.time()
        escrow_id = f"esc_{uuid.uuid4().hex[:12]}"
        row = {
            "escrow_id": escrow_id,
            "title": (title or "").strip() or f"Escrow {escrow_id}",
            "buyer_id": buyer,
            "agent_id": agent,
            "buyer_address": buyer_addr or None,
            "agent_address": agent_addr or None,
            "amount_mn2": amount,
            "escrow_address": addr_meta.get("escrow_address"),
            "model": addr_meta.get("mode") or "dual_approval_custodial",
            "multisig": addr_meta.get("multisig"),
            "multisig_available": bool(addr_meta.get("multisig_available")),
            "multisig_error": addr_meta.get("multisig_error"),
            "status": "open",
            "fund_txid": None,
            "approvals": {"release": {}, "refund": {}},
            "job_id": (job_id or "").strip() or None,
            "memo": (memo or "").strip() or None,
            "fee": None,
            "settle_txid": None,
            "contract_id": None,
            "dispute_reason": None,
            "created_at": now,
            "updated_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            escrows = dict(data.get("escrows") or {})
            escrows[escrow_id] = row
            data["escrows"] = escrows

        self.store.mutate(_mut)
        return {"ok": True, "escrow": row}

    def fund(self, escrow_id: str, *, txid: str | None = None, self_fund: bool = False) -> dict[str, Any]:
        eid = (escrow_id or "").strip()
        row = self.get(eid)
        if row is None:
            raise KeyError(eid)
        if row.get("status") not in ("open", "funded"):
            raise ValueError(f"invalid_status:{row.get('status')}")

        pay_txid = (txid or "").strip() or None
        if self_fund and not pay_txid:
            if self.pay_mode == "onchain":
                if self.rpc is None:
                    raise ValueError("rpc_unavailable")
                sent = send_mn2(
                    self.rpc,
                    str(row["escrow_address"]),
                    float(row["amount_mn2"]),
                    wallet_passphrase=self._wallet_passphrase,
                    unlock_seconds=self._wallet_unlock_seconds,
                )
                pay_txid = str(sent["txid"])
            else:
                pay_txid = f"ledger:escrow_fund:{eid}:{uuid.uuid4().hex[:8]}"
        if not pay_txid:
            raise ValueError("txid_or_self_fund_required")

        now = time.time()

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            escrows = dict(data.get("escrows") or {})
            cur = escrows.get(eid)
            if cur is None:
                raise KeyError(eid)
            cur["fund_txid"] = pay_txid
            cur["status"] = "funded"
            cur["updated_at"] = now
            escrows[eid] = cur
            data["escrows"] = escrows
            return dict(cur)

        with self.store.lock:
            data = self.store._read()
            funded = _mut(data)
            self.store._write(data)
        return {"ok": True, "escrow": funded}

    def approve(
        self,
        escrow_id: str,
        *,
        party: str,
        action: str,
        party_id: str = "",
    ) -> dict[str, Any]:
        eid = (escrow_id or "").strip()
        act = (action or "").strip().lower()
        who = (party or "").strip().lower()
        if act not in ("release", "refund"):
            raise ValueError("action_must_be_release_or_refund")
        if who not in ("buyer", "agent", "operator"):
            raise ValueError("party_must_be_buyer_agent_or_operator")

        row = self.get(eid)
        if row is None:
            raise KeyError(eid)
        if row.get("status") not in ("funded", "release_pending", "refund_pending", "disputed"):
            raise ValueError(f"invalid_status:{row.get('status')}")

        # Identity check when party_id provided
        pid = (party_id or "").strip()
        if who == "buyer" and pid and pid != row.get("buyer_id"):
            raise ValueError("party_id_mismatch_buyer")
        if who == "agent" and pid and pid != row.get("agent_id"):
            raise ValueError("party_id_mismatch_agent")

        now = time.time()

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            escrows = dict(data.get("escrows") or {})
            cur = escrows.get(eid)
            if cur is None:
                raise KeyError(eid)
            approvals = dict(cur.get("approvals") or {})
            bucket = dict(approvals.get(act) or {})
            bucket[who] = {"at": now, "party_id": pid or cur.get(f"{who}_id")}
            approvals[act] = bucket
            cur["approvals"] = approvals
            if act == "release":
                cur["status"] = "release_pending"
            else:
                cur["status"] = "refund_pending"
            cur["updated_at"] = now
            escrows[eid] = cur
            data["escrows"] = escrows
            return dict(cur)

        with self.store.lock:
            data = self.store._read()
            updated = _mut(data)
            self.store._write(data)

        ready = self._approvals_satisfied(updated, act)
        return {
            "ok": True,
            "escrow": updated,
            "action": act,
            "approvals_satisfied": ready,
            "can_settle": ready or (who == "operator" and self.allow_operator_force),
        }

    def _approvals_satisfied(self, row: dict[str, Any], action: str) -> bool:
        bucket = ((row.get("approvals") or {}).get(action) or {})
        if not self.require_both_approvals:
            return bool(bucket)
        return "buyer" in bucket and "agent" in bucket

    def release(
        self,
        escrow_id: str,
        *,
        operator_force: bool = False,
        txid: str | None = None,
    ) -> dict[str, Any]:
        return self._settle(
            escrow_id,
            action="release",
            operator_force=operator_force,
            txid=txid,
        )

    def refund(
        self,
        escrow_id: str,
        *,
        operator_force: bool = False,
        txid: str | None = None,
    ) -> dict[str, Any]:
        return self._settle(
            escrow_id,
            action="refund",
            operator_force=operator_force,
            txid=txid,
        )

    def _settle(
        self,
        escrow_id: str,
        *,
        action: str,
        operator_force: bool,
        txid: str | None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("escrow_disabled")
        eid = (escrow_id or "").strip()
        row = self.get(eid)
        if row is None:
            raise KeyError(eid)
        if row.get("status") in ("released", "refunded", "cancelled"):
            raise ValueError(f"invalid_status:{row.get('status')}")
        if row.get("status") == "open":
            raise ValueError("escrow_not_funded")

        satisfied = self._approvals_satisfied(row, action)
        if not satisfied:
            if not (operator_force and self.allow_operator_force):
                raise ValueError("approvals_incomplete")

        amount = float(row.get("amount_mn2") or 0)
        fee = {"fee_mn2": 0.0, "net_mn2": amount, "waived": True}
        if self.fee_fn is not None:
            fee = self.fee_fn(amount, "escrow_settle")
        net = float(fee.get("net_mn2") if fee.get("net_mn2") is not None else amount)

        if action == "release":
            dest = str(row.get("agent_address") or "").strip()
            if self.pay_mode == "onchain" and not dest:
                raise ValueError("agent_address_required")
        else:
            dest = str(row.get("buyer_address") or "").strip()
            if self.pay_mode == "onchain" and not dest:
                raise ValueError("buyer_address_required")

        pay_txid = (txid or "").strip() or None
        if not pay_txid:
            if self.pay_mode == "onchain":
                if self.rpc is None:
                    raise ValueError("rpc_unavailable")
                sent = send_mn2(
                    self.rpc,
                    dest,
                    net,
                    wallet_passphrase=self._wallet_passphrase,
                    unlock_seconds=self._wallet_unlock_seconds,
                )
                pay_txid = str(sent["txid"])
            else:
                pay_txid = f"ledger:escrow_{action}:{eid}:{uuid.uuid4().hex[:8]}"

        now = time.time()
        final_status = "released" if action == "release" else "refunded"

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            escrows = dict(data.get("escrows") or {})
            cur = escrows.get(eid)
            if cur is None:
                raise KeyError(eid)
            if cur.get("status") in ("released", "refunded"):
                raise ValueError("already_settled")
            cur["status"] = final_status
            cur["fee"] = fee
            cur["settle_net_mn2"] = net
            cur["settle_txid"] = pay_txid
            cur["settle_action"] = action
            cur["settle_destination"] = dest or None
            cur["operator_force"] = bool(operator_force and not satisfied)
            cur["updated_at"] = now
            escrows[eid] = cur
            data["escrows"] = escrows
            return dict(cur)

        with self.store.lock:
            data = self.store._read()
            settled = _mut(data)
            self.store._write(data)

        return {
            "ok": True,
            "escrow": settled,
            "settlement": {
                "action": action,
                "mode": self.pay_mode,
                "txid": pay_txid,
                "gross_mn2": amount,
                "fee_mn2": fee.get("fee_mn2"),
                "net_mn2": net,
                "destination": dest or None,
                "approvals_satisfied": satisfied,
                "operator_force": bool(operator_force and not satisfied),
            },
        }

    def dispute(self, escrow_id: str, *, reason: str = "", party: str = "") -> dict[str, Any]:
        eid = (escrow_id or "").strip()
        row = self.get(eid)
        if row is None:
            raise KeyError(eid)
        if row.get("status") in ("released", "refunded", "cancelled"):
            raise ValueError(f"invalid_status:{row.get('status')}")
        now = time.time()

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            escrows = dict(data.get("escrows") or {})
            cur = escrows.get(eid)
            if cur is None:
                raise KeyError(eid)
            cur["status"] = "disputed"
            cur["dispute_reason"] = (reason or "").strip() or None
            cur["dispute_party"] = (party or "").strip() or None
            cur["updated_at"] = now
            escrows[eid] = cur
            data["escrows"] = escrows
            return dict(cur)

        with self.store.lock:
            data = self.store._read()
            updated = _mut(data)
            self.store._write(data)
        return {"ok": True, "escrow": updated}

    def cancel(self, escrow_id: str, *, reason: str = "") -> dict[str, Any]:
        eid = (escrow_id or "").strip()
        row = self.get(eid)
        if row is None:
            raise KeyError(eid)
        if row.get("status") not in ("open",):
            raise ValueError("only_open_escrow_cancellable")
        now = time.time()

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            escrows = dict(data.get("escrows") or {})
            cur = escrows.get(eid)
            if cur is None:
                raise KeyError(eid)
            cur["status"] = "cancelled"
            cur["cancel_reason"] = (reason or "").strip() or None
            cur["updated_at"] = now
            escrows[eid] = cur
            data["escrows"] = escrows
            return dict(cur)

        with self.store.lock:
            data = self.store._read()
            updated = _mut(data)
            self.store._write(data)
        return {"ok": True, "escrow": updated}

    def attach_contract(self, escrow_id: str, contract_id: str) -> dict[str, Any]:
        eid = (escrow_id or "").strip()
        cid = (contract_id or "").strip()
        if not eid or not cid:
            raise ValueError("escrow_and_contract_required")

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            escrows = dict(data.get("escrows") or {})
            cur = escrows.get(eid)
            if cur is None:
                raise KeyError(eid)
            cur["contract_id"] = cid
            cur["updated_at"] = time.time()
            escrows[eid] = cur
            data["escrows"] = escrows
            return dict(cur)

        with self.store.lock:
            data = self.store._read()
            updated = _mut(data)
            self.store._write(data)
        return {"ok": True, "escrow": updated}
