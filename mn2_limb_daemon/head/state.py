"""In-memory head state: real economic event ledger + limb registry."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mn2_limb_daemon.head.event_store import EventStore
from mn2_limb_daemon.head.health import network_health
from mn2_limb_daemon.limbs.registry import LimbRegistry


@dataclass
class EconomicEvent:
    """A counted on-chain (or pending) real economic event — never synthetic wash."""

    kind: str
    limb: str
    amount_mn2: float
    from_agent: str
    to_agent: str
    txid: str | None
    note: str
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "limb": self.limb,
            "amount_mn2": self.amount_mn2,
            "from_agent": self.from_agent,
            "to_agent": self.to_agent,
            "txid": self.txid,
            "note": self.note,
            "ts": self.ts,
        }

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "EconomicEvent":
        return cls(
            kind=str(row.get("kind") or ""),
            limb=str(row.get("limb") or ""),
            amount_mn2=float(row.get("amount_mn2") or 0),
            from_agent=str(row.get("from_agent") or ""),
            to_agent=str(row.get("to_agent") or ""),
            txid=row.get("txid"),
            note=str(row.get("note") or ""),
            ts=float(row.get("ts") or time.time()),
        )


class HeadState:
    def __init__(self, *, persist_path: Path | None = None) -> None:
        self.lock = threading.RLock()
        self.started_at = time.time()
        self.limbs = LimbRegistry()
        self.events: deque[EconomicEvent] = deque(maxlen=5000)
        self.tick_count = 0
        self.last_tick_at: float | None = None
        self.last_tick_results: list[dict[str, Any]] = []
        self.running = True
        self.rpc_ok: bool | None = None
        self.rpc_error: str | None = None
        self.last_rpc_check_at: float | None = None
        self.rpc_fail_streak: int = 0
        self.rpc_watchdog_last_recovery_at: float | None = None
        self.rpc_watchdog_last_action: str | None = None
        self._store: EventStore | None = None
        if persist_path is not None:
            self._store = EventStore(Path(persist_path))
            self._hydrate_from_store()

    def _hydrate_from_store(self) -> None:
        if self._store is None:
            return
        rows = self._store.load_recent(5000)
        # load_recent is newest-first; appendleft oldest→newest so left stays newest.
        for row in reversed(rows):
            try:
                ev = EconomicEvent.from_dict(row)
            except Exception:  # noqa: BLE001
                continue
            self.events.appendleft(ev)
            limb = self.limbs.get(ev.limb)
            if limb is not None:
                limb.events += 1

    def record_event(self, event: EconomicEvent) -> None:
        """Record only real economic activity. Callers must not invent wash txs."""
        with self.lock:
            if event.kind == "wash" or event.from_agent == event.to_agent:
                raise ValueError("wash_or_self_transfer_forbidden")
            self.events.appendleft(event)
            limb = self.limbs.get(event.limb)
            if limb is not None:
                limb.events += 1
            if self._store is not None:
                try:
                    self._store.append(event.to_dict())
                except Exception:  # noqa: BLE001
                    pass

    def record_limb_event(
        self,
        *,
        kind: str,
        limb: str,
        amount_mn2: float,
        from_agent: str,
        to_agent: str,
        txid: str | None,
        note: str,
    ) -> None:
        self.record_event(
            EconomicEvent(
                kind=kind,
                limb=limb,
                amount_mn2=amount_mn2,
                from_agent=from_agent,
                to_agent=to_agent,
                txid=txid,
                note=note,
            )
        )

    def summary(self) -> dict[str, Any]:
        with self.lock:
            return {
                "started_at": self.started_at,
                "uptime_seconds": round(time.time() - self.started_at, 1),
                "tick_count": self.tick_count,
                "last_tick_at": self.last_tick_at,
                "real_event_count": len(self.events),
                "limb_event_totals": self.limbs.total_events(),
                "limbs": self.limbs.status_all(),
                "running": self.running,
                "rpc_ok": self.rpc_ok,
                "rpc_error": self.rpc_error,
                "last_rpc_check_at": self.last_rpc_check_at,
                "rpc_fail_streak": self.rpc_fail_streak,
                "rpc_watchdog_last_recovery_at": self.rpc_watchdog_last_recovery_at,
                "rpc_watchdog_last_action": self.rpc_watchdog_last_action,
                "events_persisted": self._store is not None,
            }

    def recent_events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.lock:
            return [e.to_dict() for e in list(self.events)[: max(1, min(limit, 500))]]

    def health(self, *, dust_mn2: float = 0.0001) -> dict[str, Any]:
        with self.lock:
            events = [e.to_dict() for e in self.events]
        payload = network_health(events, dust_mn2=dust_mn2)
        payload["uptime_seconds"] = round(time.time() - self.started_at, 1)
        payload["limb_event_totals"] = self.limbs.total_events()
        return payload
