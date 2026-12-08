"""Concurrency + startup-guard tests for the MN2 limb daemon job runner."""

from __future__ import annotations

import threading
import time
from copy import deepcopy

import pytest

from mn2_limb_daemon.head.config import DEFAULT_CONFIG
from mn2_limb_daemon.head.controller import ControllerApp
from mn2_limb_daemon.head.jobs import Job, JobRunner
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError


def _wait_for(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def _runner(jobs):
    runner = JobRunner(log_ticks=False)
    for job in jobs:
        runner.add(job)
    return runner


def test_jobs_run_concurrently():
    # Each job blocks until all three are inside fn at the same moment.
    barrier = threading.Barrier(3, timeout=3)
    hits = []

    def make(name):
        def fn():
            barrier.wait()
            hits.append(name)

        return Job(name=name, fn=fn, interval=1.0)

    runner = _runner([make("a"), make("b"), make("c")])
    runner.start()
    try:
        assert _wait_for(lambda: len(hits) >= 3)
        assert set(hits[:3]) == {"a", "b", "c"}
    finally:
        runner.stop(timeout=3)


def test_failing_job_does_not_stop_others_or_itself():
    good = []
    calls = {"bad": 0}

    def bad():
        calls["bad"] += 1
        raise RuntimeError("boom")

    runner = _runner(
        [
            Job(name="bad", fn=bad, interval=1.0),
            Job(name="good", fn=lambda: good.append(1), interval=1.0),
        ]
    )
    runner.start()
    try:
        assert _wait_for(lambda: len(good) >= 2 and calls["bad"] >= 2, timeout=6)
        rows = {r["name"]: r for r in runner.status()}
        assert rows["bad"]["errors"] >= 2 and "boom" in rows["bad"]["last_error"]
        assert rows["bad"]["alive"] and rows["good"]["alive"]
        assert rows["good"]["errors"] == 0
    finally:
        runner.stop(timeout=3)


def test_hanging_job_does_not_block_others_and_stop_is_bounded():
    release = threading.Event()
    good = []
    runner = _runner(
        [
            Job(name="hang", fn=lambda: release.wait(30), interval=1.0),
            Job(name="good", fn=lambda: good.append(1), interval=1.0),
        ]
    )
    runner.start()
    try:
        assert _wait_for(lambda: len(good) >= 3, timeout=6)
        rows = {r["name"]: r for r in runner.status()}
        assert rows["hang"]["state"] == "running"
        t0 = time.monotonic()
        runner.stop(timeout=1.0)
        assert time.monotonic() - t0 < 3.0  # does not wait for the hung job
    finally:
        release.set()


def test_job_skipped_when_disabled_and_waits_when_daemon_not_ready():
    ran = []
    ready = {"v": False}
    runner = _runner(
        [
            Job(name="off", fn=lambda: ran.append("off"), interval=1.0, enabled=lambda: False),
            Job(
                name="wait",
                fn=lambda: ran.append("wait"),
                interval=30.0,
                ready=lambda: ready["v"],
                retry_interval=1.0,
            ),
        ]
    )
    runner.start()
    try:
        assert _wait_for(lambda: {r["name"]: r for r in runner.status()}["wait"]["skipped"] >= 1)
        assert ran == []
        ready["v"] = True
        assert _wait_for(lambda: "wait" in ran, timeout=4)  # retried at 1s, not 30s
        assert "off" not in ran
    finally:
        runner.stop(timeout=3)


def test_ping_refuses_negative_height(monkeypatch):
    client = Mn2RpcClient(url="http://127.0.0.1:1")
    monkeypatch.setattr(client, "call", lambda method, params=None: -1)
    with pytest.raises(RpcError, match="daemon_starting:block height not available"):
        client.ping()


@pytest.mark.parametrize("bad", [None, True, False, "12", 1.5, -5])
def test_ping_refuses_non_int_or_bool_heights(monkeypatch, bad):
    client = Mn2RpcClient(url="http://127.0.0.1:1")
    monkeypatch.setattr(client, "call", lambda method, params=None: bad)
    with pytest.raises(RpcError, match="daemon_starting"):
        client.ping()


def test_ping_accepts_valid_height(monkeypatch):
    client = Mn2RpcClient(url="http://127.0.0.1:1")
    monkeypatch.setattr(client, "call", lambda method, params=None: 0)
    assert client.ping() == {"ok": True, "blockcount": 0}


def _app(tmp_path, monkeypatch, *, limbs_enabled, rpc_height):
    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["persist_events"] = False
    cfg["auto_tick"] = True
    cfg["auto_progress"] = False
    cfg["tick_interval_seconds"] = 5
    cfg["rpc_watchdog"] = {"enabled": False}
    cfg["limbs"] = {
        n: {"enabled": n in limbs_enabled, "mode": "dry_run"}
        for n in ("place", "mesh", "reputation", "referral", "sinks")
    }
    monkeypatch.setattr(Mn2RpcClient, "call", lambda self, method, params=None: rpc_height["v"])
    return ControllerApp(cfg)


def test_controller_jobs_follow_enabled_flags_and_wait_for_daemon(tmp_path, monkeypatch):
    height = {"v": -1}
    app = _app(tmp_path, monkeypatch, limbs_enabled={"place", "mesh"}, rpc_height=height)
    assert app.state.rpc_ok is False  # daemon_starting
    assert app.state.rpc_fail_streak == 0  # warming up is not a watchdog failure
    ticked = []
    for name in ("place", "mesh", "reputation", "referral", "sinks"):
        limb = app.state.limbs.get(name)
        monkeypatch.setattr(limb, "run_tick", lambda n=name: ticked.append(n) or {"ok": True, "limb": n})
    runner = app.build_jobs()
    try:
        by_name = {j: runner._jobs[j] for j in runner.names()}
        assert set(by_name) >= {
            "rpc_check", "limb_place", "limb_mesh", "limb_reputation",
            "limb_referral", "limb_sinks", "progress", "scheduler",
        }
        runner.run_once(by_name["limb_place"])
        assert ticked == []  # waits while the daemon is starting
        height["v"] = 100
        runner.run_once(by_name["rpc_check"])
        assert app.state.rpc_ok is True
        for name in list(by_name):
            runner.run_once(by_name[name])
        # disabled limbs and auto_progress=false stay off
        assert sorted(ticked) == ["mesh", "place"]
        assert by_name["progress"].runs == 0 and by_name["limb_sinks"].runs == 0
    finally:
        runner.stop(timeout=1)


def test_manual_tick_still_works_and_slow_limb_does_not_block_other_limb_job(tmp_path, monkeypatch):
    height = {"v": 5}
    app = _app(tmp_path, monkeypatch, limbs_enabled={"place", "mesh"}, rpc_height=height)
    release = threading.Event()
    mesh_runs = []
    monkeypatch.setattr(app.state.limbs.get("place"), "run_tick", lambda: release.wait(20) or {"ok": True})
    monkeypatch.setattr(app.state.limbs.get("mesh"), "run_tick", lambda: mesh_runs.append(1) or {"ok": True})
    runner = app.build_jobs()
    # drive run_once from threads directly (build_jobs intervals have a 5s floor)
    threads = [
        threading.Thread(target=runner.run_once, args=(runner._jobs["limb_place"],), daemon=True),
        threading.Thread(target=lambda: [runner.run_once(runner._jobs["limb_mesh"]) for _ in range(3)], daemon=True),
    ]
    try:
        for t in threads:
            t.start()
        assert _wait_for(lambda: len(mesh_runs) == 3, timeout=5)  # mesh unaffected by hung place
        out = app.run_tick()  # manual tick: place is busy -> reported busy, no hang
        assert out["ok"] is True
        assert any(r.get("limb") == "place" and r.get("action") == "busy" for r in out["results"])
    finally:
        release.set()
