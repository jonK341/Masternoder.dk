"""Sinks limb — shop / casino MN2 spends as real economic sinks (not wash volume)."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

from mn2_limb_daemon.limbs.base import Limb
from mn2_limb_daemon.limbs.sinks_store import SinksStore
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2

EventRecorder = Callable[..., None]


class SinksLimb(Limb):
    name = "sinks"
    description = (
        "Shop + casino sinks: record real MN2 spend into treasury addresses. "
        "Honest volume from purchases/buy-ins — never synthetic churn."
    )

    def __init__(self) -> None:
        super().__init__()
        self.recorded = 0
        self.mode = "onchain"
        self.auto_progress = True
        self.auto_amount_mn2 = 0.05
        self.multi_treasury = False
        self.casino_routing = False
        self._auto_source_rr = 0
        self.shop_address = ""
        self.casino_address = ""
        self.store: SinksStore | None = None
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
        self.mode = str(settings.get("mode") or "onchain").strip().lower()
        if self.mode not in ("dry_run", "onchain"):
            self.mode = "onchain"
        self.auto_progress = bool(settings.get("auto_progress", True))
        self.auto_amount_mn2 = float(settings.get("auto_amount_mn2", 0.05))
        self.multi_treasury = bool(settings.get("multi_treasury", False))
        self.casino_routing = bool(settings.get("casino_routing", False))
        self.shop_address = str(settings.get("shop_address") or "").strip()
        self.casino_address = str(settings.get("casino_address") or "").strip()
        data_dir = settings.get("data_dir")
        if data_dir:
            self._data_dir = Path(data_dir)
        self.store = SinksStore(self._data_dir / "sinks_ledger.json")
        self.recorded = len([s for s in self.store.list_sinks() if s.get("status") == "confirmed"])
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
            self.recorded = len([s for s in self.store.list_sinks() if s.get("status") == "confirmed"])
        return {
            "recorded": self.recorded,
            "shop_address": self.shop_address or None,
            "casino_address": self.casino_address or None,
            "multi_treasury": self.multi_treasury,
            "casino_routing": self.casino_routing,
            "auto_amount_mn2": self.auto_amount_mn2,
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
        return {
            "ok": True,
            "limb": self.name,
            "action": "idle",
            "recorded": self.recorded,
            "auto_progress": self.auto_progress,
            "message": "Sinks wait for spend or head auto_progress seed.",
        }

    def progress_once(self, *, amount_mn2: float | None = None) -> dict[str, Any]:
        # Vault upgrade unlocks shop↔casino auto routing; otherwise shop-only.
        if self.casino_routing or self.multi_treasury:
            source = "shop" if self._auto_source_rr % 2 == 0 else "casino"
            self._auto_source_rr += 1
        else:
            source = "shop"
        return self.demo_cycle(
            amount_mn2=float(amount_mn2 if amount_mn2 is not None else self.auto_amount_mn2),
            source=source,
            wait_confirm=False,
        )

    def list_sinks(self) -> list[dict[str, Any]]:
        return [] if self.store is None else self.store.list_sinks()

    def ensure_sink_addresses(self) -> dict[str, str]:
        """Create durable shop/casino treasury addresses when missing."""
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            if not self.shop_address:
                self.shop_address = self.rpc.getnewaddress()
            if not self.casino_address:
                self.casino_address = self.rpc.getnewaddress()
        else:
            if not self.shop_address:
                self.shop_address = f"dry_shop_{uuid.uuid4().hex[:8]}"
            if not self.casino_address:
                self.casino_address = f"dry_casino_{uuid.uuid4().hex[:8]}"
        return {"shop_address": self.shop_address, "casino_address": self.casino_address}

    def spend(
        self,
        *,
        source: str,
        user_id: str,
        amount_mn2: float,
        sku: str = "",
        txid: str | None = None,
    ) -> dict[str, Any]:
        """
        Record a real sink spend.
        onchain: sendtoaddress into shop/casino treasury (or accept external txid).
        """
        self._require_store()
        addrs = self.ensure_sink_addresses()
        src = (source or "").strip().lower()
        if src not in ("shop", "casino"):
            raise ValueError("invalid_sink_source")
        sink_address = addrs["shop_address"] if src == "shop" else addrs["casino_address"]
        row = self.store.create_sink(
            source=src,
            user_id=user_id,
            amount_mn2=amount_mn2,
            sink_address=sink_address,
            sku=sku,
            mode=self.mode,
        )
        amount = float(amount_mn2)
        if txid:
            # External verified spend — trust caller only when ops-authenticated at API layer.
            pay_txid = str(txid)
        elif self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < amount:
                raise ValueError(f"insufficient_wallet_balance:{bal}<{amount}")
            sent = send_mn2(
                self.rpc,
                sink_address,
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            pay_txid = sent["txid"]
        else:
            pay_txid = f"dry-sink-{uuid.uuid4().hex[:10]}"
        row = self.store.update_fields(row["sink_id"], status="confirmed", txid=pay_txid)
        kind = "shop_spend" if src == "shop" else "casino_buyin"
        self._emit(
            kind=kind,
            amount_mn2=amount,
            from_agent=user_id,
            to_agent=f"{src}:{sink_address}",
            txid=pay_txid,
            note=f"{src} sink {row['sink_id']} sku={row['sku']}",
        )
        self.recorded = len([s for s in self.store.list_sinks() if s.get("status") == "confirmed"])
        return {"ok": True, "sink": row, "txid": pay_txid, "command": "sendtoaddress"}

    def demo_cycle(
        self,
        *,
        amount_mn2: float = 0.25,
        source: str = "shop",
        wait_confirm: bool = True,
    ) -> dict[str, Any]:
        stamp = int(time.time())
        spent = self.spend(
            source=source,
            user_id=f"buyer_{stamp}",
            amount_mn2=amount_mn2,
            sku=f"{source}_demo_item",
        )
        if wait_confirm and self.mode == "onchain":
            self._wait_for_txid(spent.get("txid"), min_conf=1, timeout_sec=180)
        return {
            "ok": True,
            "mode": self.mode,
            "wait_confirm": wait_confirm,
            "steps": {"spent": spent},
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
            raise RuntimeError("sinks_store_not_configured")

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
