"""Cron / interval scheduler — paid time-boxed auto jobs.

Presets (daily stake heartbeat, weekly referral flush) plus custom schedules.
`run_due()` is invoked from the head tick loop; action handlers execute against
limbs when the controller supplies them.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]
ActionHandler = Callable[[dict[str, Any]], dict[str, Any]]

EVERY_SECONDS: dict[str, int] = {
    "minute": 60,
    "hourly": 3600,
    "daily": 86400,
    "weekly": 604800,
}

ALLOWED_ACTIONS = frozenset(
    {
        "heartbeat",
        "referral_flush",
        "stake_topup",
        "mission_nudge",
        "custom",
    }
)

DEFAULT_SCHEDULES: dict[str, dict[str, Any]] = {
    "weekly_referral_flush": {
        "title": "Weekly referral flush",
        "action": "referral_flush",
        "every": "weekly",
        "limb": "referral",
        "price_mn2": 0.0,
        "enabled": True,
        "params": {"max_pays": 50},
        "note": "Pay pending referral commissions on the referral limb.",
    },
    "daily_stake_heartbeat": {
        "title": "Daily stake heartbeat",
        "action": "stake_topup",
        "every": "daily",
        "limb": "reputation",
        "price_mn2": 0.0,
        "enabled": True,
        "params": {"amount_mn2": 0.0, "mode": "heartbeat"},
        "note": "Ledger heartbeat for reputation capacity (no vault spend by default).",
    },
}


def _interval_seconds(every: str = "", interval_seconds: float | int | None = None) -> int:
    if interval_seconds is not None:
        sec = int(interval_seconds)
        if sec < 30:
            raise ValueError("interval_seconds_min_30")
        return sec
    key = (every or "").strip().lower()
    if key not in EVERY_SECONDS:
        raise ValueError(f"every_not_allowed:{every or 'missing'}")
    return EVERY_SECONDS[key]


class CronScheduler:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        *,
        fee_fn: FeeFn | None = None,
    ) -> None:
        self.store = store
        self.fee_fn = fee_fn
        self._handlers: dict[str, ActionHandler] = {}
        self.configure(settings or {})
        data = self.store.get()
        schedules_raw = data.get("schedules")
        needs_init = "schedules" not in data or not isinstance(schedules_raw, dict)
        empty = isinstance(schedules_raw, dict) and len(schedules_raw) == 0
        if needs_init or (empty and self.seed_defaults):
            now = time.time()
            schedules: dict[str, Any] = {}
            if self.seed_defaults:
                for sid, meta in DEFAULT_SCHEDULES.items():
                    schedules[sid] = self._row_from_meta(sid, meta, now=now, owner_id="system")
            patch: dict[str, Any] = {"schedules": schedules}
            if "runs" not in data:
                patch["runs"] = []
            if "stats" not in data:
                patch["stats"] = {}
            self.store.update(patch)

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.max_schedules = max(1, int(settings.get("max_schedules") or 100))
        self.max_runs_kept = max(50, int(settings.get("max_runs_kept") or 500))
        self.create_fee_mn2 = float(settings.get("create_fee_mn2") or 0.01)
        self.run_on_tick = bool(settings.get("run_on_tick", True))
        self.seed_defaults = bool(settings.get("seed_defaults", True))

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def bind_handler(self, action: str, handler: ActionHandler) -> None:
        act = (action or "").strip().lower()
        if act not in ALLOWED_ACTIONS:
            raise ValueError(f"action_not_allowed:{act}")
        self._handlers[act] = handler

    def status(self) -> dict[str, Any]:
        data = self.store.get()
        rows = list((data.get("schedules") or {}).values())
        active = sum(1 for r in rows if r.get("status") == "active")
        stats = dict(data.get("stats") or {})
        return {
            "enabled": self.enabled,
            "schedules": len(rows),
            "active": active,
            "runs": len(data.get("runs") or []),
            "run_on_tick": self.run_on_tick,
            "create_fee_mn2": self.create_fee_mn2,
            "stats": stats,
            "note": "Paid interval jobs: referral flush, stake heartbeat, custom.",
        }

    def list_schedules(self, *, status: str | None = None) -> dict[str, Any]:
        rows = list((self.store.get().get("schedules") or {}).values())
        if status:
            st = status.strip().lower()
            rows = [r for r in rows if r.get("status") == st]
        rows.sort(key=lambda r: float(r.get("next_run_at") or 0))
        st = self.status()
        return {
            "ok": True,
            "schedules": rows[: self.max_schedules],
            "enabled": st.get("enabled"),
            "active": st.get("active"),
            "runs": st.get("runs"),
            "run_on_tick": st.get("run_on_tick"),
        }

    def list_runs(self, *, schedule_id: str = "", limit: int = 100) -> dict[str, Any]:
        rows = list(self.store.get().get("runs") or [])
        if schedule_id:
            sid = schedule_id.strip()
            rows = [r for r in rows if r.get("schedule_id") == sid]
        return {"ok": True, "runs": rows[: max(1, min(500, int(limit)))]}

    def get(self, schedule_id: str) -> dict[str, Any] | None:
        return (self.store.get().get("schedules") or {}).get((schedule_id or "").strip())

    def _row_from_meta(
        self,
        schedule_id: str,
        meta: dict[str, Any],
        *,
        now: float,
        owner_id: str,
    ) -> dict[str, Any]:
        every = str(meta.get("every") or "")
        interval = meta.get("interval_seconds")
        sec = _interval_seconds(every=every, interval_seconds=interval)
        action = str(meta.get("action") or "heartbeat").strip().lower()
        if action not in ALLOWED_ACTIONS:
            action = "heartbeat"
        return {
            "schedule_id": schedule_id,
            "title": str(meta.get("title") or schedule_id),
            "action": action,
            "every": every or None,
            "interval_seconds": sec,
            "limb": str(meta.get("limb") or "") or None,
            "params": dict(meta.get("params") or {}),
            "note": str(meta.get("note") or "") or None,
            "owner_id": owner_id,
            "status": "active" if meta.get("enabled", True) else "paused",
            "price_mn2": float(meta.get("price_mn2") or 0),
            "fee": {"fee_mn2": 0.0, "waived": True},
            "run_count": 0,
            "last_run_at": None,
            "last_status": None,
            "next_run_at": now + sec,
            "created_at": now,
            "updated_at": now,
        }

    def create(
        self,
        *,
        title: str,
        action: str,
        every: str = "",
        interval_seconds: int | None = None,
        limb: str = "",
        params: dict[str, Any] | None = None,
        owner_id: str = "local",
        schedule_id: str = "",
        note: str = "",
        run_immediately: bool = False,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("scheduler_disabled")
        act = (action or "").strip().lower()
        if act not in ALLOWED_ACTIONS:
            raise ValueError(f"action_not_allowed:{act}")
        sec = _interval_seconds(every=every, interval_seconds=interval_seconds)
        data = self.store.get()
        schedules = dict(data.get("schedules") or {})
        if len(schedules) >= self.max_schedules:
            raise ValueError("max_schedules_reached")

        fee = {"fee_mn2": 0.0, "waived": True, "kind": "scheduler_create"}
        if self.create_fee_mn2 > 0 and self.fee_fn is not None:
            fee = self.fee_fn(self.create_fee_mn2, "scheduler_create")
        elif self.create_fee_mn2 > 0:
            fee = {
                "fee_mn2": self.create_fee_mn2,
                "net_mn2": 0.0,
                "waived": False,
                "kind": "scheduler_create",
            }

        now = time.time()
        sid = (schedule_id or "").strip() or f"sch_{uuid.uuid4().hex[:10]}"
        if sid in schedules:
            raise ValueError(f"schedule_exists:{sid}")
        row = {
            "schedule_id": sid,
            "title": (title or "").strip() or sid,
            "action": act,
            "every": (every or "").strip().lower() or None,
            "interval_seconds": sec,
            "limb": (limb or "").strip() or None,
            "params": dict(params or {}),
            "note": (note or "").strip() or None,
            "owner_id": (owner_id or "").strip() or "local",
            "status": "active",
            "price_mn2": self.create_fee_mn2,
            "fee": fee,
            "run_count": 0,
            "last_run_at": None,
            "last_status": None,
            "next_run_at": now if run_immediately else now + sec,
            "created_at": now,
            "updated_at": now,
        }

        def _mut(data_in: dict[str, Any]) -> None:
            cur = dict(data_in.get("schedules") or {})
            cur[sid] = row
            data_in["schedules"] = cur

        self.store.mutate(_mut)
        return {"ok": True, "schedule": row}

    def pause(self, schedule_id: str) -> dict[str, Any]:
        return self._set_status(schedule_id, "paused")

    def resume(self, schedule_id: str) -> dict[str, Any]:
        row = self.get(schedule_id)
        if row is None:
            raise KeyError(schedule_id)
        now = time.time()
        sec = int(row.get("interval_seconds") or 3600)

        def _mut(data: dict[str, Any]) -> None:
            schedules = dict(data.get("schedules") or {})
            cur = schedules.get(schedule_id)
            if cur is None:
                raise KeyError(schedule_id)
            cur["status"] = "active"
            cur["next_run_at"] = now + sec
            cur["updated_at"] = now
            schedules[schedule_id] = cur
            data["schedules"] = schedules

        self.store.mutate(_mut)
        return {"ok": True, "schedule": self.get(schedule_id)}

    def cancel(self, schedule_id: str) -> dict[str, Any]:
        return self._set_status(schedule_id, "cancelled")

    def _set_status(self, schedule_id: str, status: str) -> dict[str, Any]:
        sid = (schedule_id or "").strip()
        if not sid:
            raise ValueError("schedule_id_required")

        def _mut(data: dict[str, Any]) -> None:
            schedules = dict(data.get("schedules") or {})
            cur = schedules.get(sid)
            if cur is None:
                raise KeyError(sid)
            cur["status"] = status
            cur["updated_at"] = time.time()
            schedules[sid] = cur
            data["schedules"] = schedules

        try:
            self.store.mutate(_mut)
        except KeyError:
            raise
        return {"ok": True, "schedule": self.get(sid)}

    def due(self, *, now: float | None = None) -> list[dict[str, Any]]:
        ts = float(now if now is not None else time.time())
        rows = []
        for row in (self.store.get().get("schedules") or {}).values():
            if row.get("status") != "active":
                continue
            if float(row.get("next_run_at") or 0) <= ts:
                rows.append(row)
        rows.sort(key=lambda r: float(r.get("next_run_at") or 0))
        return rows

    def run_one(
        self,
        schedule_id: str,
        *,
        handler: ActionHandler | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("scheduler_disabled")
        row = self.get(schedule_id)
        if row is None:
            raise KeyError(schedule_id)
        if row.get("status") != "active" and not force:
            raise ValueError("schedule_not_active")
        now = time.time()
        if not force and float(row.get("next_run_at") or 0) > now:
            raise ValueError("schedule_not_due")

        action = str(row.get("action") or "heartbeat")
        result: dict[str, Any] = {"ok": True, "action": action, "handled": False}
        fn = handler or self._handlers.get(action)
        try:
            if fn is not None:
                result = dict(fn(row) or {})
                result.setdefault("ok", True)
                result["handled"] = True
            elif action == "heartbeat":
                result = {
                    "ok": True,
                    "handled": True,
                    "action": "heartbeat",
                    "note": "scheduler heartbeat",
                    "txid": f"ledger:cron:{row.get('schedule_id')}:{int(now)}",
                }
            elif action == "custom":
                result = {
                    "ok": True,
                    "handled": True,
                    "action": "custom",
                    "params": row.get("params") or {},
                    "txid": f"ledger:cron_custom:{row.get('schedule_id')}:{int(now)}",
                }
            else:
                result = {
                    "ok": True,
                    "handled": False,
                    "action": action,
                    "pending_handler": True,
                    "note": f"no_handler_bound:{action}",
                    "txid": f"ledger:cron:{action}:{row.get('schedule_id')}:{int(now)}",
                }
            status = "ok" if result.get("ok", True) else "error"
            error = None
        except Exception as exc:  # noqa: BLE001
            status = "error"
            error = str(exc)[:300]
            result = {"ok": False, "handled": False, "error": error}

        sec = int(row.get("interval_seconds") or 3600)
        run_id = f"run_{uuid.uuid4().hex[:10]}"
        run_row = {
            "run_id": run_id,
            "schedule_id": row.get("schedule_id"),
            "action": action,
            "status": status,
            "error": error,
            "result": result,
            "ran_at": now,
            "txid": result.get("txid"),
        }

        def _mut(data: dict[str, Any]) -> None:
            schedules = dict(data.get("schedules") or {})
            cur = schedules.get(str(row.get("schedule_id")))
            if cur is None:
                raise KeyError(schedule_id)
            cur["run_count"] = int(cur.get("run_count") or 0) + 1
            cur["last_run_at"] = now
            cur["last_status"] = status
            cur["next_run_at"] = now + sec
            cur["updated_at"] = now
            schedules[str(row.get("schedule_id"))] = cur
            data["schedules"] = schedules
            runs = list(data.get("runs") or [])
            runs.insert(0, run_row)
            data["runs"] = runs[: self.max_runs_kept]
            stats = dict(data.get("stats") or {})
            stats["runs_total"] = int(stats.get("runs_total") or 0) + 1
            stats[f"action_{action}"] = int(stats.get(f"action_{action}") or 0) + 1
            if status == "error":
                stats["errors"] = int(stats.get("errors") or 0) + 1
            data["stats"] = stats

        self.store.mutate(_mut)
        return {"ok": status == "ok", "run": run_row, "schedule": self.get(str(row.get("schedule_id")))}

    def run_due(
        self,
        *,
        handlers: dict[str, ActionHandler] | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        if not self.enabled or not self.run_on_tick:
            return {"ok": True, "ran": [], "skipped": True}
        due = self.due()[: max(1, min(100, int(limit)))]
        ran = []
        for row in due:
            sid = str(row.get("schedule_id") or "")
            action = str(row.get("action") or "")
            handler = None
            if handlers and action in handlers:
                handler = handlers[action]
            try:
                ran.append(self.run_one(sid, handler=handler))
            except Exception as exc:  # noqa: BLE001
                ran.append({"ok": False, "schedule_id": sid, "error": str(exc)[:200]})
        return {"ok": True, "ran": ran, "count": len(ran)}
