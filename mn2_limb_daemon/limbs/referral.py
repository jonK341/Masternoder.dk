"""Referral limb — on-chain affiliate commission for real acquisition events."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

from mn2_limb_daemon.limbs.base import Limb
from mn2_limb_daemon.limbs.referral_store import ReferralStore
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2

EventRecorder = Callable[..., None]


class ReferralLimb(Limb):
    name = "referral"
    description = (
        "Referral / affiliate: pay on-chain commission when an invitee buys MN2 "
        "or completes a paid job — never wash loops."
    )

    def __init__(self) -> None:
        super().__init__()
        self.pending = 0
        self.default_commission_mn2 = 0.5
        self.auto_pay = True
        self.auto_progress = True
        self.auto_amount_mn2 = 0.05
        self.max_pays_per_tick = 1
        self.mode = "onchain"
        self.store: ReferralStore | None = None
        self.rpc: Mn2RpcClient | None = None
        self._record_event: EventRecorder | None = None
        self._rpc_ok = False
        self._rpc_error: str | None = None
        self._wallet_balance: float | None = None
        self._wallet_passphrase = ""
        self._wallet_unlock_seconds = 60
        self._data_dir = Path(__file__).resolve().parent.parent / "data"

    def bind_recorder(self, recorder: EventRecorder) -> None:
        self._record_event = recorder

    def configure(self, settings: dict[str, Any]) -> None:
        self.default_commission_mn2 = float(settings.get("default_commission_mn2", 0.5))
        self.auto_pay = bool(settings.get("auto_pay", True))
        self.auto_progress = bool(settings.get("auto_progress", True))
        self.auto_amount_mn2 = float(settings.get("auto_amount_mn2", 0.05))
        self.max_pays_per_tick = int(settings.get("max_pays_per_tick", 1))
        self.mode = str(settings.get("mode") or "onchain").strip().lower()
        if self.mode not in ("dry_run", "onchain"):
            self.mode = "onchain"
        data_dir = settings.get("data_dir")
        if data_dir:
            self._data_dir = Path(data_dir)
        self.store = ReferralStore(self._data_dir / "referral_ledger.json")
        self.pending = self.store.pending_count()
        rpc_cfg = settings.get("rpc") or {}
        self._wallet_passphrase = str(rpc_cfg.get("wallet_passphrase") or "")
        self._wallet_unlock_seconds = int(rpc_cfg.get("wallet_unlock_seconds") or 60)
        self.rpc = Mn2RpcClient(
            url=str(rpc_cfg.get("url") or "http://127.0.0.1:9332"),
            user=str(rpc_cfg.get("user") or ""),
            password=str(rpc_cfg.get("password") or ""),
        )
        self._refresh_rpc()
        if settings.get("enabled") is True:
            self.enabled = True
        elif settings.get("enabled") is False:
            self.enabled = False

    def _refresh_rpc(self) -> None:
        self._rpc_ok = False
        self._rpc_error = None
        self._wallet_balance = None
        if self.rpc is None:
            self._rpc_error = "rpc_client_missing"
            return
        try:
            self.rpc.ping()
            self._wallet_balance = self.rpc.getbalance()
            self._rpc_ok = True
            self.last_error = None
        except RpcError as exc:
            self._rpc_error = str(exc)
            self.last_error = str(exc)
            self._rpc_ok = False

    def is_ready(self) -> bool:
        if self.store is None:
            return False
        return True if self.mode == "dry_run" else self._rpc_ok

    def detail(self) -> dict[str, Any]:
        if self.store is not None:
            self.pending = self.store.pending_count()
        return {
            "pending": self.pending,
            "default_commission_mn2": self.default_commission_mn2,
            "max_pays_per_tick": self.max_pays_per_tick,
            "auto_pay": self.auto_pay,
            "mode": self.mode,
            "rpc_ok": self._rpc_ok,
            "rpc_error": self._rpc_error,
            "wallet_balance": self._wallet_balance,
            "phase": "live" if self.is_ready() else "blocked",
        }

    def rpc_status(self) -> dict[str, Any]:
        self._refresh_rpc()
        return {
            "ok": self._rpc_ok,
            "mode": self.mode,
            "rpc_error": self._rpc_error,
            "wallet_balance": self._wallet_balance,
            "ready": self.is_ready(),
        }

    def run_tick(self) -> dict[str, Any]:
        if self.store is None:
            return {"ok": False, "limb": self.name, "error": "store_not_configured"}
        paid: list[dict[str, Any]] = []
        if self.auto_pay:
            for row in self.store.list_referrals():
                if len(paid) >= self.max_pays_per_tick:
                    break
                if row.get("status") != "qualified":
                    continue
                try:
                    paid.append(self.pay_referral(row["referral_id"]))
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
                    paid.append({"ok": False, "referral_id": row["referral_id"], "error": str(exc)})
        self.pending = self.store.pending_count()
        return {"ok": True, "limb": self.name, "action": "tick", "paid": paid, "pending": self.pending}

    def progress_once(self, *, amount_mn2: float | None = None) -> dict[str, Any]:
        return self.demo_cycle(
            commission_mn2=float(amount_mn2 if amount_mn2 is not None else self.auto_amount_mn2),
            wait_confirm=False,
        )

    def list_referrals(self) -> list[dict[str, Any]]:
        return [] if self.store is None else self.store.list_referrals()

    def qualify(
        self,
        *,
        referrer_id: str,
        referrer_address: str,
        invitee_id: str,
        qualify_kind: str,
        qualify_ref: str = "",
        commission_mn2: float | None = None,
    ) -> dict[str, Any]:
        self._require_store()
        amount = float(commission_mn2) if commission_mn2 is not None else self.default_commission_mn2
        row = self.store.create_referral(
            referrer_id=referrer_id,
            referrer_address=referrer_address,
            invitee_id=invitee_id,
            qualify_kind=qualify_kind,
            qualify_ref=qualify_ref,
            commission_mn2=amount,
            mode=self.mode,
        )
        self.pending = self.store.pending_count()
        return {"ok": True, "referral": row}

    def pay_referral(self, referral_id: str) -> dict[str, Any]:
        self._require_store()
        row = self._get(referral_id)
        if row["status"] != "qualified":
            raise ValueError("referral_not_qualified")
        amount = float(row["commission_mn2"])
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < amount:
                raise ValueError(f"insufficient_wallet_balance:{bal}<{amount}")
            sent = send_mn2(
                self.rpc,
                row["referrer_address"],
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            txid = f"dry-ref-{uuid.uuid4().hex[:10]}"
        row = self.store.update_fields(referral_id, status="paid", pay_txid=txid)
        self._emit(
            kind="referral_pay",
            amount_mn2=amount,
            from_agent=f"invitee:{row['invitee_id']}",
            to_agent=row["referrer_id"],
            txid=txid,
            note=f"Referral {referral_id} ({row['qualify_kind']})",
        )
        self.pending = self.store.pending_count()
        return {"ok": True, "referral": row, "txid": txid, "command": "sendtoaddress"}

    def demo_cycle(
        self,
        *,
        commission_mn2: float = 0.5,
        wait_confirm: bool = True,
    ) -> dict[str, Any]:
        stamp = int(time.time())
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < float(commission_mn2):
                raise ValueError(f"insufficient_wallet_balance:{bal}<{commission_mn2}")
            referrer_address = self.rpc.getnewaddress()
        else:
            referrer_address = f"referrer_addr_{stamp}"
        qualified = self.qualify(
            referrer_id=f"referrer_{stamp}",
            referrer_address=referrer_address,
            invitee_id=f"invitee_{stamp}",
            qualify_kind="paid_job",
            qualify_ref=f"job_demo_{stamp}",
            commission_mn2=commission_mn2,
        )
        paid = self.pay_referral(qualified["referral"]["referral_id"])
        if wait_confirm and self.mode == "onchain":
            self._wait_for_txid(paid.get("txid"), min_conf=1, timeout_sec=180)
        return {
            "ok": True,
            "mode": self.mode,
            "wait_confirm": wait_confirm,
            "steps": {"qualified": qualified, "paid": paid},
        }

    def _wait_for_txid(self, txid: str | None, *, min_conf: int = 1, timeout_sec: float = 180) -> None:
        if not txid or self.mode != "onchain" or self.rpc is None:
            return
        if str(txid).startswith("dry-"):
            return
        deadline = time.time() + float(timeout_sec)
        while time.time() < deadline:
            try:
                tx = self.rpc.call("gettransaction", [txid])
                if int((tx or {}).get("confirmations") or 0) >= min_conf:
                    return
            except RpcError:
                pass
            time.sleep(5)
        raise RuntimeError(f"txid_not_confirmed:{txid}")

    def _emit(self, **kwargs: Any) -> None:
        if self._record_event is None:
            return
        self._record_event(limb=self.name, **kwargs)

    def _require_store(self) -> None:
        if self.store is None:
            raise RuntimeError("referral_store_not_configured")

    def _require_rpc(self) -> None:
        if self.rpc is None or not self._rpc_ok:
            if self.rpc is not None:
                try:
                    self.rpc.ping()
                    self._rpc_ok = True
                except RpcError as exc:
                    self._rpc_ok = False
                    raise RuntimeError(f"mn2_rpc_unavailable:{exc}") from exc
            if not self._rpc_ok:
                raise RuntimeError("mn2_rpc_unavailable")

    def _get(self, referral_id: str) -> dict[str, Any]:
        assert self.store is not None
        row = self.store.get(referral_id)
        if row is None:
            raise KeyError(referral_id)
        return row
