"""Mesh limb — agent-to-agent paid service calls (MN2 micropayments)."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

from mn2_limb_daemon.limbs.base import Limb
from mn2_limb_daemon.limbs.mesh_store import MeshStore
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2

EventRecorder = Callable[..., None]


class MeshLimb(Limb):
    name = "mesh"
    description = (
        "Agent service mesh: agents hire other agents with MN2 micropayments "
        "via sendtoaddress when mode=onchain."
    )

    def __init__(self) -> None:
        super().__init__()
        self.pending_calls = 0
        self.max_calls_per_tick = 1
        self.auto_pay = True
        self.auto_progress = True
        self.auto_amount_mn2 = 0.05
        self.peer_directory = False
        self.mode = "onchain"
        self.store: MeshStore | None = None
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
        self.max_calls_per_tick = int(settings.get("max_calls_per_tick", 1))
        self.auto_pay = bool(settings.get("auto_pay", True))
        self.auto_progress = bool(settings.get("auto_progress", True))
        self.auto_amount_mn2 = float(settings.get("auto_amount_mn2", 0.05))
        self.peer_directory = bool(settings.get("peer_directory", False))
        self.mode = str(settings.get("mode") or "onchain").strip().lower()
        if self.mode not in ("dry_run", "onchain"):
            self.mode = "onchain"
        data_dir = settings.get("data_dir")
        if data_dir:
            self._data_dir = Path(data_dir)
        self.store = MeshStore(self._data_dir / "mesh_calls.json")
        self.pending_calls = self.store.pending_count()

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
        if self.mode == "dry_run":
            return True
        return self._rpc_ok

    def detail(self) -> dict[str, Any]:
        if self.store is not None:
            self.pending_calls = self.store.pending_count()
        return {
            "pending_calls": self.pending_calls,
            "max_calls_per_tick": self.max_calls_per_tick,
            "auto_amount_mn2": self.auto_amount_mn2,
            "peer_directory": self.peer_directory,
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
            for call in self.store.list_calls():
                if len(paid) >= self.max_calls_per_tick:
                    break
                if call.get("status") != "open":
                    continue
                try:
                    paid.append(self.pay_call(call["call_id"]))
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
                    paid.append({"ok": False, "call_id": call["call_id"], "error": str(exc)})
        self.pending_calls = self.store.pending_count()
        return {
            "ok": True,
            "limb": self.name,
            "action": "tick",
            "paid": paid,
            "pending_calls": self.pending_calls,
        }

    def progress_once(self, *, amount_mn2: float | None = None) -> dict[str, Any]:
        return self.demo_cycle(
            amount_mn2=float(amount_mn2 if amount_mn2 is not None else self.auto_amount_mn2),
            service="auto_progress_mesh",
            wait_confirm=False,
        )

    def list_calls(self) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        return self.store.list_calls()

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
    ) -> dict[str, Any]:
        self._require_store()
        call = self.store.create_call(
            caller_id=caller_id,
            caller_address=caller_address,
            provider_id=provider_id,
            provider_address=provider_address,
            amount_mn2=amount_mn2,
            service=service,
            payload=payload,
            mode=self.mode,
        )
        self.pending_calls = self.store.pending_count()
        return {"ok": True, "call": call}

    def pay_call(self, call_id: str) -> dict[str, Any]:
        """Caller pays provider with sendtoaddress (same command as place/server fund)."""
        self._require_store()
        call = self._get_call(call_id)
        if call["status"] != "open":
            raise ValueError("call_not_open_for_payment")
        amount = float(call["amount_mn2"])
        provider_address = call["provider_address"]
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < amount:
                raise ValueError(f"insufficient_wallet_balance:{bal}<{amount}")
            sent = send_mn2(
                self.rpc,
                provider_address,
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            txid = f"dry-mesh-{uuid.uuid4().hex[:10]}"
        call = self.store.update_fields(call_id, status="paid", pay_txid=txid)
        self._emit(
            kind="mesh_pay",
            amount_mn2=amount,
            from_agent=call["caller_id"],
            to_agent=call["provider_id"],
            txid=txid,
            note=f"Mesh pay {call_id}: {call['service']}",
        )
        self.pending_calls = self.store.pending_count()
        self.last_error = None
        return {"ok": True, "call": call, "txid": txid, "command": "sendtoaddress"}

    def complete_call(self, call_id: str, *, result_note: str = "") -> dict[str, Any]:
        self._require_store()
        call = self._get_call(call_id)
        if call["status"] != "paid":
            raise ValueError("call_must_be_paid_first")
        call = self.store.update_fields(
            call_id,
            status="completed",
            result_note=(result_note or "").strip() or "completed",
        )
        self.pending_calls = self.store.pending_count()
        return {"ok": True, "call": call}

    def ingest_external_call(
        self,
        *,
        caller_id: str,
        provider_id: str,
        amount_mn2: float,
        service: str,
        txid: str,
        caller_address: str = "",
        provider_address: str = "",
        payload: str = "",
        result_note: str = "",
    ) -> dict[str, Any]:
        """Record a real site/agent mesh pay that already settled outside the head (no vault send)."""
        self._require_store()
        amount = float(amount_mn2 or 0)
        pay_txid = str(txid or "").strip()
        if amount <= 0 or not pay_txid:
            raise ValueError("amount_and_txid_required")
        caller = (caller_id or "").strip()
        provider = (provider_id or "").strip()
        if not caller or not provider or caller == provider:
            raise ValueError("caller_and_provider_required")
        c_addr = (caller_address or "").strip() or f"site:{caller}"
        p_addr = (provider_address or "").strip() or f"site:{provider}"
        if c_addr == p_addr:
            p_addr = f"site:{provider}:recv"
        created = self.create_call(
            caller_id=caller,
            caller_address=c_addr,
            provider_id=provider,
            provider_address=p_addr,
            amount_mn2=amount,
            service=(service or "agent_peer").strip() or "agent_peer",
            payload=payload,
        )
        call_id = created["call"]["call_id"]
        call = self.store.update_fields(call_id, status="paid", pay_txid=pay_txid)
        self._emit(
            kind="mesh_pay",
            amount_mn2=amount,
            from_agent=caller,
            to_agent=provider,
            txid=pay_txid,
            note=f"External mesh pay {call_id}: {call.get('service')}",
        )
        completed = self.complete_call(
            call_id,
            result_note=(result_note or "").strip() or "external_ingest",
        )
        self.pending_calls = self.store.pending_count()
        return {
            "ok": True,
            "call": completed.get("call") or call,
            "txid": pay_txid,
            "command": "external_txid",
        }

    def demo_cycle(
        self,
        *,
        amount_mn2: float = 0.5,
        service: str = "research_to_writer",
        wait_confirm: bool = True,
    ) -> dict[str, Any]:
        """Caller agent pays provider agent (onchain uses real addresses + sendtoaddress)."""
        stamp = int(time.time())
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < float(amount_mn2):
                raise ValueError(f"insufficient_wallet_balance:{bal}<{amount_mn2}")
            caller_address = self.rpc.getnewaddress()
            provider_address = self.rpc.getnewaddress()
        else:
            caller_address = f"caller_addr_{stamp}"
            provider_address = f"provider_addr_{stamp}"
        created = self.create_call(
            caller_id=f"caller_{stamp}",
            caller_address=caller_address,
            provider_id=f"provider_{stamp}",
            provider_address=provider_address,
            amount_mn2=amount_mn2,
            service=service,
            payload="mesh demo work unit",
        )
        call_id = created["call"]["call_id"]
        paid = self.pay_call(call_id)
        if wait_confirm and self.mode == "onchain":
            self._wait_for_txid((paid.get("call") or {}).get("pay_txid"), min_conf=1, timeout_sec=180)
        completed = self.complete_call(call_id, result_note="mesh demo delivery ok")
        return {
            "ok": True,
            "mode": self.mode,
            "wait_confirm": wait_confirm,
            "steps": {
                "created": created,
                "paid": paid,
                "completed": completed,
            },
        }

    def _wait_for_txid(
        self,
        txid: str | None,
        *,
        min_conf: int = 1,
        timeout_sec: float = 180,
    ) -> None:
        if not txid or self.mode != "onchain" or self.rpc is None:
            return
        if str(txid).startswith("dry-"):
            return
        deadline = time.time() + float(timeout_sec)
        while time.time() < deadline:
            try:
                tx = self.rpc.call("gettransaction", [txid])
                conf = int((tx or {}).get("confirmations") or 0)
                if conf >= min_conf:
                    return
            except RpcError:
                pass
            time.sleep(5)
        raise RuntimeError(f"txid_not_confirmed:{txid}")

    def _emit(
        self,
        *,
        kind: str,
        amount_mn2: float,
        from_agent: str,
        to_agent: str,
        txid: str | None,
        note: str,
    ) -> None:
        if self._record_event is None:
            return
        self._record_event(
            kind=kind,
            limb=self.name,
            amount_mn2=amount_mn2,
            from_agent=from_agent,
            to_agent=to_agent,
            txid=txid,
            note=note,
        )

    def _require_store(self) -> None:
        if self.store is None:
            raise RuntimeError("mesh_store_not_configured")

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

    def _get_call(self, call_id: str) -> dict[str, Any]:
        assert self.store is not None
        call = self.store.get(call_id)
        if call is None:
            raise KeyError(call_id)
        return call
