"""Place limb — job marketplace with escrow + milestone settlement."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

from mn2_limb_daemon.limbs.base import Limb
from mn2_limb_daemon.limbs.place_store import PlaceStore
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2

EventRecorder = Callable[..., None]


class PlaceLimb(Limb):
    name = "place"
    description = (
        "Job marketplace: buyers escrow MN2 for work; agents complete jobs; "
        "payment releases on-chain when mode=onchain (dry_run ledger otherwise)."
    )

    def __init__(self) -> None:
        super().__init__()
        self.open_jobs = 0
        self.max_jobs_per_tick = 1
        self.auto_settle = True
        self.auto_progress = True
        self.auto_amount_mn2 = 0.1
        self.milestones_enabled = False
        self.self_fund = True
        self.mode = "onchain"  # dry_run | onchain
        self.store: PlaceStore | None = None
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
        self.max_jobs_per_tick = int(settings.get("max_jobs_per_tick", 1))
        self.auto_settle = bool(settings.get("auto_settle", True))
        self.auto_progress = bool(settings.get("auto_progress", True))
        self.auto_amount_mn2 = float(settings.get("auto_amount_mn2", 0.1))
        self.milestones_enabled = bool(settings.get("milestones", False))
        self.self_fund = bool(settings.get("self_fund", True))
        self.mode = str(settings.get("mode") or "onchain").strip().lower()
        if self.mode not in ("dry_run", "onchain"):
            self.mode = "onchain"
        data_dir = settings.get("data_dir")
        if data_dir:
            self._data_dir = Path(data_dir)
        self.store = PlaceStore(self._data_dir / "place_jobs.json")
        self.open_jobs = self.store.open_count()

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
            self.open_jobs = self.store.open_count()
        return {
            "open_jobs": self.open_jobs,
            "max_jobs_per_tick": self.max_jobs_per_tick,
            "auto_amount_mn2": self.auto_amount_mn2,
            "milestones_enabled": self.milestones_enabled,
            "auto_settle": self.auto_settle,
            "self_fund": self.self_fund,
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
        advanced: list[dict[str, Any]] = []
        settled: list[dict[str, Any]] = []
        # Advance pipeline first so delivered jobs can settle in the same tick.
        if self.auto_progress:
            for job in self.store.list_jobs():
                if len(advanced) >= self.max_jobs_per_tick:
                    break
                status = job.get("status")
                try:
                    if status == "accepted":
                        advanced.append(
                            self.deliver_job(job["job_id"], note="auto_progress delivery")
                        )
                    elif status == "funded":
                        stamp = int(time.time())
                        if self.mode == "onchain":
                            self._require_rpc()
                            assert self.rpc is not None
                            agent_address = self.rpc.getnewaddress()
                        else:
                            agent_address = f"auto_agent_addr_{stamp}"
                        advanced.append(
                            self.accept_job(
                                job["job_id"],
                                agent_id=f"auto_agent_{stamp}",
                                agent_address=agent_address,
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
                    advanced.append({"ok": False, "job_id": job["job_id"], "error": str(exc)})
        if self.auto_settle:
            for job in self.store.list_jobs():
                if len(settled) >= self.max_jobs_per_tick:
                    break
                if job.get("status") != "delivered":
                    continue
                try:
                    settled.append(self.settle_job(job["job_id"]))
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
                    settled.append({"ok": False, "job_id": job["job_id"], "error": str(exc)})
        self.open_jobs = self.store.open_count()
        return {
            "ok": True,
            "limb": self.name,
            "action": "tick",
            "advanced": advanced,
            "settled": settled,
            "open_jobs": self.open_jobs,
        }

    def progress_once(self, *, amount_mn2: float | None = None) -> dict[str, Any]:
        """Seed one job cycle without blocking on confirmations (for auto_tick)."""
        return self.demo_cycle(
            amount_mn2=float(amount_mn2 if amount_mn2 is not None else self.auto_amount_mn2),
            title="Auto progress job",
            wait_confirm=False,
        )

    def list_jobs(self) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        return self.store.list_jobs()

    def create_job(
        self,
        *,
        buyer_id: str,
        buyer_address: str,
        title: str,
        amount_mn2: float,
        description: str = "",
        milestones: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._require_store()
        if milestones and len(milestones) > 1 and not self.milestones_enabled:
            raise ValueError("milestones_upgrade_required")
        escrow = self._allocate_escrow(buyer_id)
        job = self.store.create_job(
            buyer_id=buyer_id,
            buyer_address=buyer_address,
            title=title,
            amount_mn2=amount_mn2,
            description=description,
            milestones=milestones,
            escrow_address=escrow,
            mode=self.mode,
        )
        self.open_jobs = self.store.open_count()
        return {"ok": True, "job": job}

    def fund_job(
        self,
        job_id: str,
        *,
        fund_txid: str | None = None,
        self_fund: bool | None = None,
    ) -> dict[str, Any]:
        """Mark escrow funded. onchain: optional wallet self-fund then require received amount."""
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] not in ("open",):
            raise ValueError("job_not_open_for_funding")
        txid = fund_txid
        do_self_fund = self.self_fund if self_fund is None else bool(self_fund)
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            amount = float(job["amount_mn2"])
            received = self.rpc.getreceivedbyaddress(job["escrow_address"], minconf=0)
            if received + 1e-8 < amount:
                if not do_self_fund:
                    raise ValueError(f"escrow_underfunded:{received}<{amount}")
                sent = send_mn2(
                    self.rpc,
                    job["escrow_address"],
                    amount,
                    wallet_passphrase=self._wallet_passphrase,
                    unlock_seconds=self._wallet_unlock_seconds,
                )
                txid = sent["txid"]
                received = self.rpc.getreceivedbyaddress(job["escrow_address"], minconf=0)
                if received + 1e-8 < amount:
                    raise ValueError(f"escrow_underfunded_after_self_fund:{received}<{amount}")
            txid = txid or f"onchain-received:{received}"
        else:
            txid = txid or f"dry-fund-{uuid.uuid4().hex[:10]}"
        job = self.store.update_fields(job_id, status="funded", fund_txid=txid)
        self._emit(
            kind="job_fund",
            amount_mn2=float(job["amount_mn2"]),
            from_agent=job["buyer_id"],
            to_agent=f"escrow:{job_id}",
            txid=txid,
            note=f"Funded job {job_id}: {job['title']}",
        )
        self.open_jobs = self.store.open_count()
        return {"ok": True, "job": job}

    def accept_job(self, job_id: str, *, agent_id: str, agent_address: str) -> dict[str, Any]:
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] not in ("funded", "open"):
            raise ValueError("job_not_acceptible")
        if job["status"] == "open":
            raise ValueError("job_must_be_funded_first")
        if not agent_id or not agent_address:
            raise ValueError("agent_required")
        if agent_id == job["buyer_id"]:
            raise ValueError("agent_cannot_be_buyer")
        if agent_address == job["buyer_address"]:
            raise ValueError("agent_address_cannot_match_buyer")
        job = self.store.update_fields(
            job_id,
            status="accepted",
            agent_id=agent_id.strip(),
            agent_address=agent_address.strip(),
        )
        self.open_jobs = self.store.open_count()
        return {"ok": True, "job": job}

    def deliver_job(self, job_id: str, *, note: str = "") -> dict[str, Any]:
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] != "accepted":
            raise ValueError("job_not_accepted")
        job = self.store.update_fields(
            job_id,
            status="delivered",
            delivery_note=(note or "").strip() or "delivered",
        )
        self.open_jobs = self.store.open_count()
        return {"ok": True, "job": job}

    def settle_job(self, job_id: str) -> dict[str, Any]:
        """Release escrow to agent. Counts as a real economic event."""
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] != "delivered":
            raise ValueError("job_not_delivered")
        agent_id = job.get("agent_id")
        agent_address = job.get("agent_address")
        if not agent_id or not agent_address:
            raise ValueError("agent_missing")
        amount = float(job["amount_mn2"])
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            sent = send_mn2(
                self.rpc,
                agent_address,
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            txid = f"dry-settle-{uuid.uuid4().hex[:10]}"
        milestones = list(job.get("milestones") or [])
        for ms in milestones:
            ms["status"] = "paid"
        job = self.store.update_fields(
            job_id,
            status="settled",
            settle_txid=txid,
            milestones=milestones,
        )
        self._emit(
            kind="job_settle",
            amount_mn2=amount,
            from_agent=f"escrow:{job_id}",
            to_agent=agent_id,
            txid=txid,
            note=f"Settled job {job_id} → {agent_id}",
        )
        self.open_jobs = self.store.open_count()
        self.last_error = None
        return {"ok": True, "job": job, "txid": txid, "command": "sendtoaddress"}

    def refund_job(self, job_id: str) -> dict[str, Any]:
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] not in ("funded", "accepted", "delivered", "disputed"):
            raise ValueError("job_not_refundable")
        amount = float(job["amount_mn2"])
        buyer_address = job["buyer_address"]
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            sent = send_mn2(
                self.rpc,
                buyer_address,
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            txid = f"dry-refund-{uuid.uuid4().hex[:10]}"
        job = self.store.update_fields(job_id, status="refunded", refund_txid=txid)
        self._emit(
            kind="job_refund",
            amount_mn2=amount,
            from_agent=f"escrow:{job_id}",
            to_agent=job["buyer_id"],
            txid=txid,
            note=f"Refunded job {job_id}",
        )
        self.open_jobs = self.store.open_count()
        return {"ok": True, "job": job, "txid": txid, "command": "sendtoaddress"}

    def dispute_job(self, job_id: str, *, reason: str = "") -> dict[str, Any]:
        """Buyer/agent opens a dispute before final settlement."""
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] not in ("accepted", "delivered"):
            raise ValueError("job_not_disputable")
        job = self.store.update_fields(
            job_id,
            status="disputed",
            dispute_reason=(reason or "").strip() or "disputed",
        )
        self.open_jobs = self.store.open_count()
        return {"ok": True, "job": job}

    def ingest_external_job(
        self,
        *,
        buyer_id: str,
        agent_id: str,
        title: str,
        amount_mn2: float,
        txid: str,
        description: str = "",
        buyer_address: str = "",
        agent_address: str = "",
    ) -> dict[str, Any]:
        """Record a real site job that already paid outside the head (no vault send)."""
        self._require_store()
        amount = float(amount_mn2 or 0)
        pay_txid = str(txid or "").strip()
        if amount <= 0 or not pay_txid:
            raise ValueError("amount_and_txid_required")
        buyer = (buyer_id or "").strip()
        agent = (agent_id or "").strip()
        if not buyer or not agent or buyer == agent:
            raise ValueError("buyer_and_agent_required")
        b_addr = (buyer_address or "").strip() or f"site:{buyer}"
        a_addr = (agent_address or "").strip() or f"site:{agent}"
        if b_addr == a_addr:
            a_addr = f"site:{agent}:recv"
        escrow = f"site_escrow_{uuid.uuid4().hex[:10]}"
        job = self.store.create_job(
            buyer_id=buyer,
            buyer_address=b_addr,
            title=(title or "site job").strip() or "site job",
            amount_mn2=amount,
            description=(description or "").strip(),
            milestones=None,
            escrow_address=escrow,
            mode=self.mode,
        )
        job_id = job["job_id"]
        job = self.store.update_fields(job_id, status="funded", fund_txid=pay_txid)
        self._emit(
            kind="job_fund",
            amount_mn2=amount,
            from_agent=buyer,
            to_agent=f"escrow:{job_id}",
            txid=pay_txid,
            note=f"External fund {job_id}: {job.get('title')}",
        )
        job = self.store.update_fields(
            job_id,
            status="accepted",
            agent_id=agent,
            agent_address=a_addr,
        )
        job = self.store.update_fields(
            job_id,
            status="delivered",
            delivery_note="external_ingest",
        )
        job = self.store.update_fields(
            job_id,
            status="settled",
            settle_txid=pay_txid,
        )
        self._emit(
            kind="job_settle",
            amount_mn2=amount,
            from_agent=f"escrow:{job_id}",
            to_agent=agent,
            txid=pay_txid,
            note=f"External settle {job_id} → {agent}",
        )
        self.open_jobs = self.store.open_count()
        return {"ok": True, "job": job, "txid": pay_txid, "command": "external_txid"}

    def resolve_dispute(self, job_id: str, *, outcome: str) -> dict[str, Any]:
        """Resolve dispute: release (pay agent) or refund (return buyer)."""
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] != "disputed":
            raise ValueError("job_not_disputed")
        decision = (outcome or "").strip().lower()
        if decision == "release":
            # settle_job expects delivered; flip then settle.
            self.store.update_fields(job_id, status="delivered")
            result = self.settle_job(job_id)
            result["dispute_outcome"] = "release"
            return result
        if decision == "refund":
            result = self.refund_job(job_id)
            result["dispute_outcome"] = "refund"
            return result
        raise ValueError("outcome_must_be_release_or_refund")

    def release_milestone(self, job_id: str, milestone_id: str) -> dict[str, Any]:
        """Release one escrow milestone to the agent (partial on-chain payout)."""
        self._require_store()
        job = self._get_job(job_id)
        if job["status"] not in ("accepted", "delivered"):
            raise ValueError("job_not_ready_for_milestone")
        agent_id = job.get("agent_id")
        agent_address = job.get("agent_address")
        if not agent_id or not agent_address:
            raise ValueError("agent_missing")
        milestones = list(job.get("milestones") or [])
        target = None
        for ms in milestones:
            if str(ms.get("id")) == str(milestone_id):
                target = ms
                break
        if target is None:
            raise ValueError("milestone_not_found")
        if target.get("status") == "paid":
            raise ValueError("milestone_already_paid")
        amount = float(target.get("amount_mn2") or 0)
        if amount <= 0:
            raise ValueError("milestone_amount_invalid")
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            sent = send_mn2(
                self.rpc,
                agent_address,
                amount,
                wallet_passphrase=self._wallet_passphrase,
                unlock_seconds=self._wallet_unlock_seconds,
            )
            txid = sent["txid"]
        else:
            txid = f"dry-milestone-{uuid.uuid4().hex[:10]}"
        target["status"] = "paid"
        target["pay_txid"] = txid
        all_paid = all(m.get("status") == "paid" for m in milestones)
        fields: dict[str, Any] = {"milestones": milestones}
        if all_paid:
            fields["status"] = "settled"
            fields["settle_txid"] = txid
        job = self.store.update_fields(job_id, **fields)
        self._emit(
            kind="job_milestone",
            amount_mn2=amount,
            from_agent=f"escrow:{job_id}",
            to_agent=agent_id,
            txid=txid,
            note=f"Milestone {milestone_id} on {job_id}",
        )
        self.open_jobs = self.store.open_count()
        return {
            "ok": True,
            "job": job,
            "txid": txid,
            "command": "sendtoaddress",
            "milestone_id": milestone_id,
            "fully_settled": all_paid,
        }

    def demo_cycle(
        self,
        *,
        amount_mn2: float = 1.0,
        title: str = "Demo video clip",
        wait_confirm: bool = True,
    ) -> dict[str, Any]:
        """Full job cycle. onchain uses real wallet addresses + self-fund escrow."""
        stamp = int(time.time())
        if self.mode == "onchain":
            self._require_rpc()
            assert self.rpc is not None
            self._refresh_rpc()
            bal = float(self._wallet_balance or 0)
            if bal + 1e-8 < float(amount_mn2):
                raise ValueError(f"insufficient_wallet_balance:{bal}<{amount_mn2}")
            buyer_address = self.rpc.getnewaddress()
            agent_address = self.rpc.getnewaddress()
        else:
            buyer_address = f"buyer_addr_{stamp}"
            agent_address = f"agent_addr_{stamp}"
        created = self.create_job(
            buyer_id=f"buyer_{stamp}",
            buyer_address=buyer_address,
            title=title,
            amount_mn2=amount_mn2,
            description="Auto demo job from head controller",
        )
        job_id = created["job"]["job_id"]
        funded = self.fund_job(job_id, self_fund=True)
        if wait_confirm and self.mode == "onchain":
            fund_txid = (funded.get("job") or {}).get("fund_txid")
            self._wait_for_txid(fund_txid, min_conf=1, timeout_sec=180)
        accepted = self.accept_job(
            job_id,
            agent_id=f"agent_{stamp}",
            agent_address=agent_address,
        )
        delivered = self.deliver_job(job_id, note="demo delivery complete")
        settled: dict[str, Any] | None = None
        settle_error: str | None = None
        try:
            settled = self.settle_job(job_id)
        except Exception as exc:  # noqa: BLE001
            # Unconfirmed fund/spend race — leave job delivered for a later tick.
            settle_error = str(exc)
            self.last_error = settle_error
        return {
            "ok": True,
            "mode": self.mode,
            "wait_confirm": wait_confirm,
            "steps": {
                "created": created,
                "funded": funded,
                "accepted": accepted,
                "delivered": delivered,
                "settled": settled,
                "settle_error": settle_error,
            },
        }

    def _wait_for_txid(
        self,
        txid: str | None,
        *,
        min_conf: int = 1,
        timeout_sec: float = 180,
    ) -> None:
        """Block until fund/settle tx has confirmations so the next sendtoaddress can spend."""
        if not txid or self.mode != "onchain" or self.rpc is None:
            return
        if str(txid).startswith("dry-") or str(txid).startswith("onchain-received:"):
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

    def _unlock_wallet_for_send(self) -> None:
        if not self._wallet_passphrase or self.rpc is None:
            return
        try:
            self.rpc.walletpassphrase(
                self._wallet_passphrase,
                self._wallet_unlock_seconds,
                staking_only=False,
            )
        except RpcError as exc:
            # Unencrypted wallets reject passphrase; ignore that class of error.
            msg = str(exc).lower()
            if "unencrypted" in msg or "not encrypted" in msg:
                return
            raise RuntimeError(f"wallet_unlock_failed:{exc}") from exc

    def _allocate_escrow(self, buyer_id: str) -> str:
        if self.mode == "onchain":
            self._require_rpc()
            return self.rpc.getnewaddress()
        return f"dry_escrow_{buyer_id}_{uuid.uuid4().hex[:8]}"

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
            raise RuntimeError("place_store_not_configured")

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

    def _get_job(self, job_id: str) -> dict[str, Any]:
        assert self.store is not None
        job = self.store.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job
