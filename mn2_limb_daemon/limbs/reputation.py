"""Reputation limb — stake MN2 for capacity / ranking (on-chain sendtoaddress)."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

from mn2_limb_daemon.limbs.base import Limb
from mn2_limb_daemon.limbs.reputation_store import ReputationStore
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2

EventRecorder = Callable[..., None]


class ReputationLimb(Limb):
    name = "reputation"
    description = (
        "Reputation staking: agents stake MN2 for capacity and ranking; "
        "unstake or slash via sendtoaddress when mode=onchain."
    )

    def __init__(self) -> None:
        super().__init__()
        self.staked_agents = 0
        self.min_stake_mn2 = 1.0
        self.capacity_per_mn2 = 1
        self.auto_confirm_stakes = True
        self.auto_progress = True
        self.auto_amount_mn2 = 1.0
        self.mode = "onchain"
        self.store: ReputationStore | None = None
        self.rpc: Mn2RpcClient | None = None
        self._record_event: EventRecorder | None = None
        self._rpc_ok = False
        self._rpc_error: str | None = None
        self._wallet_balance: float | None = None
        self._wallet_passphrase = ""
        self._wallet_unlock_seconds = 60
        self._slash_address = ""
        self._data_dir = Path(__file__).resolve().parent.parent / "data"

    def bind_recorder(self, recorder: EventRecorder) -> None:
        self._record_event = recorder

    def configure(self, settings: dict[str, Any]) -> None:
        self.min_stake_mn2 = float(settings.get("min_stake_mn2", 1.0))
        self.capacity_per_mn2 = max(1, int(settings.get("capacity_per_mn2", 1)))
        self.auto_confirm_stakes = bool(settings.get("auto_confirm_stakes", True))
        self.auto_progress = bool(settings.get("auto_progress", True))
        self.auto_amount_mn2 = float(settings.get("auto_amount_mn2", 1.0))
        self.mode = str(settings.get("mode") or "onchain").strip().lower()
        if self.mode not in ("dry_run", "onchain"):
            self.mode = "onchain"
        data_dir = settings.get("data_dir")
        if data_dir:
            self._data_dir = Path(data_dir)
        self.store = ReputationStore(self._data_dir / "reputation_stakes.json")
        self.staked_agents = self.store.active_count()

        rpc_cfg = settings.get("rpc") or {}
        self._wallet_passphrase = str(rpc_cfg.get("wallet_passphrase") or "")
        self._wallet_unlock_seconds = int(rpc_cfg.get("wallet_unlock_seconds") or 60)
        self._slash_address = str(settings.get("slash_address") or "").strip()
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
        total = 0.0
        if self.store is not None:
            self.staked_agents = self.store.active_count()
            total = self.store.total_staked()
        return {
            "staked_agents": self.staked_agents,
            "total_staked_mn2": total,
            "min_stake_mn2": self.min_stake_mn2,
            "capacity_per_mn2": self.capacity_per_mn2,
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
        confirmed: list[dict[str, Any]] = []
        if self.auto_confirm_stakes:
            for stake in self.store.list_stakes():
                if len(confirmed) >= 1:
                    break
                if stake.get("status") != "pending":
                    continue
                try:
                    confirmed.append(self.confirm_stake(stake["stake_id"]))
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
                    confirmed.append({"ok": False, "stake_id": stake["stake_id"], "error": str(exc)})
        self.staked_agents = self.store.active_count()
        return {
            "ok": True,
            "limb": self.name,
            "action": "tick",
            "confirmed": confirmed,
            "staked_agents": self.staked_agents,
            "total_staked_mn2": self.store.total_staked(),
        }

    def progress_once(self, *, amount_mn2: float | None = None) -> dict[str, Any]:
        amount = float(amount_mn2 if amount_mn2 is not None else self.auto_amount_mn2)
        if amount + 1e-8 < self.min_stake_mn2:
            amount = self.min_stake_mn2
        return self.demo_cycle(amount_mn2=amount, wait_confirm=False)

    def list_stakes(self) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        return self.store.list_stakes()

    def open_stake(
        self,
        *,
        agent_id: str,
        agent_address: str,
        amount_mn2: float,
    ) -> dict[str, Any]:
        self._require_store()
        amount = float(amount_mn2)
        if amount + 1e-8 < self.min_stake_mn2:
            raise ValueError(f"below_min_stake:{amount}<{self.min_stake_mn2}")
        stake_address = self._allocate_stake_address(agent_id)
        capacity = max(1, int(amount * self.capacity_per_mn2))
        stake = self.store.create_stake(
            agent_id=agent_id,
            agent_address=agent_address,
            amount_mn2=amount,
            stake_address=stake_address,
            mode=self.mode,
            capacity_jobs=capacity,
        )
        self.staked_agents = self.store.active_count()
        return {"ok": True, "stake": stake}

    def confirm_stake(self, stake_id: str) -> dict[str, Any]:
        """Lock MN2 into stake address with sendtoaddress."""
        self._require_store()
        stake = self._get_stake(stake_id)
        if stake["status"] != "pending":
            raise ValueError("stake_not_pending")
        amount = float(stake["amount_mn2"])
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < amount:
                raise ValueError(f"insufficient_wallet_balance:{bal}<{amount}")
            sent = send_mn2(
                self.rpc,
                stake["stake_address"],
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            txid = f"dry-stake-{uuid.uuid4().hex[:10]}"
        stake = self.store.update_fields(stake_id, status="active", stake_txid=txid)
        self._emit(
            kind="reputation_stake",
            amount_mn2=amount,
            from_agent=stake["agent_id"],
            to_agent=f"stake:{stake_id}",
            txid=txid,
            note=f"Stake {stake_id} capacity={stake['capacity_jobs']}",
        )
        self.staked_agents = self.store.active_count()
        self.last_error = None
        return {"ok": True, "stake": stake, "txid": txid, "command": "sendtoaddress"}

    def unstake(self, stake_id: str, *, amount_mn2: float | None = None) -> dict[str, Any]:
        """Return staked MN2 to agent address."""
        self._require_store()
        stake = self._get_stake(stake_id)
        if stake["status"] != "active":
            raise ValueError("stake_not_active")
        amount = float(amount_mn2) if amount_mn2 is not None else float(stake["amount_mn2"])
        if amount <= 0 or amount - float(stake["amount_mn2"]) > 1e-8:
            raise ValueError("invalid_unstake_amount")
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            sent = send_mn2(
                self.rpc,
                stake["agent_address"],
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            txid = f"dry-unstake-{uuid.uuid4().hex[:10]}"
        original = float(stake["amount_mn2"])
        remaining = round(original - amount, 8)
        if remaining > 1e-8:
            stake = self.store.update_fields(
                stake_id,
                status="active",
                amount_mn2=remaining,
                capacity_jobs=max(1, int(remaining * self.capacity_per_mn2)),
                unstake_txid=txid,
            )
        else:
            stake = self.store.update_fields(
                stake_id,
                status="unstaked",
                amount_mn2=original,
                capacity_jobs=0,
                unstake_txid=txid,
            )
        self._emit(
            kind="reputation_unstake",
            amount_mn2=amount,
            from_agent=f"stake:{stake_id}",
            to_agent=stake["agent_id"],
            txid=txid,
            note=f"Unstake {stake_id}",
        )
        self.staked_agents = self.store.active_count()
        return {"ok": True, "stake": stake, "txid": txid, "command": "sendtoaddress"}

    def ingest_external_stake(
        self,
        *,
        agent_id: str,
        amount_mn2: float,
        txid: str,
        agent_address: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        """Record a real site stake that already settled outside the head (no vault send)."""
        self._require_store()
        amount = float(amount_mn2 or 0)
        pay_txid = str(txid or "").strip()
        aid = (agent_id or "").strip()
        if amount <= 0 or not pay_txid or not aid:
            raise ValueError("agent_amount_and_txid_required")
        addr = (agent_address or "").strip() or f"site:{aid}"
        capacity = max(1, int(amount * self.capacity_per_mn2))
        stake = self.store.create_stake(
            agent_id=aid,
            agent_address=addr,
            amount_mn2=amount,
            stake_address=f"site_stake_{uuid.uuid4().hex[:10]}",
            mode=self.mode,
            capacity_jobs=capacity,
        )
        stake_id = stake["stake_id"]
        stake = self.store.update_fields(stake_id, status="active", stake_txid=pay_txid)
        self._emit(
            kind="reputation_stake",
            amount_mn2=amount,
            from_agent=aid,
            to_agent=f"stake:{stake_id}",
            txid=pay_txid,
            note=(note or "").strip() or f"External stake {stake_id} capacity={capacity}",
        )
        self.staked_agents = self.store.active_count()
        return {"ok": True, "stake": stake, "txid": pay_txid, "command": "external_txid"}

    def ingest_external_unstake(
        self,
        *,
        agent_id: str,
        amount_mn2: float,
        txid: str,
        agent_address: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        """Record a real site unstake; prefer matching an active stake for the agent."""
        self._require_store()
        amount = float(amount_mn2 or 0)
        pay_txid = str(txid or "").strip()
        aid = (agent_id or "").strip()
        if amount <= 0 or not pay_txid or not aid:
            raise ValueError("agent_amount_and_txid_required")
        active = [
            s
            for s in self.store.list_stakes()
            if s.get("status") == "active" and str(s.get("agent_id") or "") == aid
        ]
        if active:
            stake = active[0]
            stake_id = stake["stake_id"]
            original = float(stake.get("amount_mn2") or 0)
            remaining = round(max(0.0, original - amount), 8)
            capacity = max(1, int(remaining * self.capacity_per_mn2)) if remaining > 0 else 0
            if remaining > 1e-8:
                stake = self.store.update_fields(
                    stake_id,
                    amount_mn2=remaining,
                    capacity_jobs=capacity,
                    unstake_txid=pay_txid,
                )
            else:
                stake = self.store.update_fields(
                    stake_id,
                    status="unstaked",
                    amount_mn2=0.0,
                    capacity_jobs=0,
                    unstake_txid=pay_txid,
                )
            self._emit(
                kind="reputation_unstake",
                amount_mn2=amount,
                from_agent=f"stake:{stake_id}",
                to_agent=aid,
                txid=pay_txid,
                note=(note or "").strip() or f"External unstake {stake_id}",
            )
            self.staked_agents = self.store.active_count()
            return {"ok": True, "stake": stake, "txid": pay_txid, "command": "external_txid"}

        # No matching active stake — still record the economic unstake event.
        addr = (agent_address or "").strip() or f"site:{aid}"
        stake = self.store.create_stake(
            agent_id=aid,
            agent_address=addr,
            amount_mn2=amount,
            stake_address=f"site_unstake_{uuid.uuid4().hex[:10]}",
            mode=self.mode,
            capacity_jobs=0,
        )
        stake_id = stake["stake_id"]
        stake = self.store.update_fields(
            stake_id,
            status="unstaked",
            amount_mn2=0.0,
            stake_txid=pay_txid,
            unstake_txid=pay_txid,
        )
        self._emit(
            kind="reputation_unstake",
            amount_mn2=amount,
            from_agent=f"stake:{stake_id}",
            to_agent=aid,
            txid=pay_txid,
            note=(note or "").strip() or f"External unstake {stake_id} (no prior active)",
        )
        self.staked_agents = self.store.active_count()
        return {"ok": True, "stake": stake, "txid": pay_txid, "command": "external_txid"}

    def slash(self, stake_id: str, *, amount_mn2: float, reason: str = "") -> dict[str, Any]:
        """Slash part of an active stake to slash sink (or burn address)."""
        self._require_store()
        stake = self._get_stake(stake_id)
        if stake["status"] != "active":
            raise ValueError("stake_not_active")
        amount = float(amount_mn2)
        if amount <= 0 or amount - float(stake["amount_mn2"]) > 1e-8:
            raise ValueError("invalid_slash_amount")
        sink = self._slash_address
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            if not sink:
                sink = self.rpc.getnewaddress()
                self._slash_address = sink
            sent = send_mn2(
                self.rpc,
                sink,
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            sink = sink or f"dry_slash_{uuid.uuid4().hex[:8]}"
            txid = f"dry-slash-{uuid.uuid4().hex[:10]}"
        original = float(stake["amount_mn2"])
        remaining = round(original - amount, 8)
        slashed_total = round(float(stake.get("slash_amount_mn2") or 0) + amount, 8)
        if remaining > 1e-8:
            stake = self.store.update_fields(
                stake_id,
                status="active",
                amount_mn2=remaining,
                capacity_jobs=max(1, int(remaining * self.capacity_per_mn2)),
                slash_txid=txid,
                slash_amount_mn2=slashed_total,
            )
        else:
            stake = self.store.update_fields(
                stake_id,
                status="slashed",
                amount_mn2=original,
                capacity_jobs=0,
                slash_txid=txid,
                slash_amount_mn2=slashed_total,
            )
        self._emit(
            kind="reputation_slash",
            amount_mn2=amount,
            from_agent=f"stake:{stake_id}",
            to_agent=f"slash:{sink}",
            txid=txid,
            note=f"Slash {stake_id}: {(reason or 'policy').strip()}",
        )
        self.staked_agents = self.store.active_count()
        return {"ok": True, "stake": stake, "txid": txid, "command": "sendtoaddress", "slash_address": sink}

    def demo_cycle(
        self,
        *,
        amount_mn2: float = 1.0,
        wait_confirm: bool = True,
    ) -> dict[str, Any]:
        """Stake then optionally wait for conf (onchain). Leaves stake active for ranking."""
        stamp = int(time.time())
        amount = float(amount_mn2)
        if amount + 1e-8 < self.min_stake_mn2:
            raise ValueError(f"below_min_stake:{amount}<{self.min_stake_mn2}")
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < amount:
                raise ValueError(f"insufficient_wallet_balance:{bal}<{amount}")
            agent_address = self.rpc.getnewaddress()
        else:
            agent_address = f"agent_addr_{stamp}"
        opened = self.open_stake(
            agent_id=f"agent_{stamp}",
            agent_address=agent_address,
            amount_mn2=amount,
        )
        stake_id = opened["stake"]["stake_id"]
        confirmed = self.confirm_stake(stake_id)
        if wait_confirm and self.mode == "onchain":
            self._wait_for_txid((confirmed.get("stake") or {}).get("stake_txid"), min_conf=1, timeout_sec=180)
        return {
            "ok": True,
            "mode": self.mode,
            "wait_confirm": wait_confirm,
            "steps": {
                "opened": opened,
                "confirmed": confirmed,
            },
        }

    def _allocate_stake_address(self, agent_id: str) -> str:
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            return self.rpc.getnewaddress()
        return f"dry_stake_{agent_id}_{uuid.uuid4().hex[:8]}"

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
            raise RuntimeError("reputation_store_not_configured")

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

    def _get_stake(self, stake_id: str) -> dict[str, Any]:
        assert self.store is not None
        stake = self.store.get(stake_id)
        if stake is None:
            raise KeyError(stake_id)
        return stake
