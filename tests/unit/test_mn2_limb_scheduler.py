"""Cron scheduler — create, due, run, pause."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools.scheduler import CronScheduler
from mn2_limb_daemon.tools.store import JsonStore


def test_create_run_due_and_pause(tmp_path):
    fees = []

    def fee_fn(amount: float, kind: str):
        q = {
            "ok": True,
            "fee_mn2": round(amount * 0.1, 8),
            "net_mn2": round(amount * 0.9, 8),
            "kind": kind,
            "waived": False,
        }
        fees.append(q)
        return q

    sched = CronScheduler(
        JsonStore(tmp_path / "scheduler.json"),
        {
            "enabled": True,
            "seed_defaults": False,
            "create_fee_mn2": 0.05,
            "run_on_tick": True,
        },
        fee_fn=fee_fn,
    )
    created = sched.create(
        title="Fast ping",
        action="heartbeat",
        interval_seconds=30,
        owner_id="ops",
        run_immediately=True,
    )
    assert created["ok"] is True
    assert created["schedule"]["fee"]["fee_mn2"] == 0.005
    sid = created["schedule"]["schedule_id"]

    due = sched.run_due()
    assert due["count"] >= 1
    assert any((r.get("run") or {}).get("schedule_id") == sid or (r.get("schedule") or {}).get("schedule_id") == sid for r in due["ran"])

    paused = sched.pause(sid)
    assert paused["schedule"]["status"] == "paused"
    empty = sched.run_due()
    assert empty["count"] == 0

    sched.resume(sid)
    forced = sched.run_one(sid, force=True)
    assert forced["ok"] is True
    assert forced["run"]["action"] == "heartbeat"


def test_default_seeds_and_controller_tick(tmp_path):
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp
    from mn2_limb_daemon.tools import ToolsCore

    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18784
    cfg["auto_tick"] = False
    cfg["persist_events"] = False
    cfg["tools"] = dict(cfg.get("tools") or {})
    cfg["tools"]["scheduler"] = {
        "enabled": True,
        "seed_defaults": True,
        "run_on_tick": True,
        "create_fee_mn2": 0.0,
    }
    cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path / name), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(cfg)
    app.tools = ToolsCore(tmp_path / "tools", cfg)
    listed = app.tools.scheduler.list_schedules()
    assert listed["active"] >= 2
    # Force due by zeroing next_run_at
    for row in listed["schedules"]:
        sid = row["schedule_id"]

        def _mut(data, schedule_id=sid):
            schedules = dict(data.get("schedules") or {})
            cur = schedules.get(schedule_id)
            if cur:
                cur["next_run_at"] = 0
                schedules[schedule_id] = cur
                data["schedules"] = schedules

        app.tools.scheduler.store.mutate(_mut)
    tick = app.run_tick()
    assert tick["ok"] is True
    assert tick.get("scheduler", {}).get("count", 0) >= 1
