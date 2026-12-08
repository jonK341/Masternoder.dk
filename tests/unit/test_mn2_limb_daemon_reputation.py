"""Reputation limb: stake / unstake (dry_run + API)."""

from __future__ import annotations

import json
import threading
import urllib.request

from mn2_limb_daemon.head.config import DEFAULT_CONFIG, save_config
from mn2_limb_daemon.head.controller import ControllerApp
from mn2_limb_daemon.head.state import HeadState
from mn2_limb_daemon.limbs.reputation import ReputationLimb


def test_reputation_demo_cycle_records_stake(tmp_path):
    state = HeadState()
    rep = state.limbs.get("reputation")
    assert isinstance(rep, ReputationLimb)
    rep.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path),
            "min_stake_mn2": 1.0,
            "auto_confirm_stakes": False,
        }
    )
    rep.bind_recorder(state.record_limb_event)
    rep.enable()

    result = rep.demo_cycle(amount_mn2=2.0)
    assert result["ok"] is True
    stake = result["steps"]["confirmed"]["stake"]
    assert stake["status"] == "active"
    assert stake["stake_txid"].startswith("dry-stake-")
    assert stake["capacity_jobs"] == 2
    assert any(e.kind == "reputation_stake" for e in state.events)
    assert rep.is_ready() is True


def test_reputation_rejects_below_min(tmp_path):
    rep = ReputationLimb()
    rep.configure({"mode": "dry_run", "data_dir": str(tmp_path), "min_stake_mn2": 1.0})
    try:
        rep.open_stake(agent_id="a1", agent_address="addr1", amount_mn2=0.5)
        assert False, "expected below_min_stake"
    except ValueError as exc:
        assert "below_min_stake" in str(exc)


def test_reputation_ingest_external_stake_and_unstake(tmp_path):
    rep = ReputationLimb()
    rep.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path),
            "min_stake_mn2": 1.0,
            "rpc": {},
        }
    )
    events: list[dict] = []
    rep.bind_recorder(lambda **kw: events.append(kw))
    staked = rep.ingest_external_stake(
        agent_id="trader_1",
        amount_mn2=0.25,
        txid="ledger:stake1",
    )
    assert staked["ok"] is True
    assert staked["stake"]["status"] == "active"
    unstaked = rep.ingest_external_unstake(
        agent_id="trader_1",
        amount_mn2=0.25,
        txid="ledger:unstake1",
    )
    assert unstaked["ok"] is True
    assert unstaked["stake"]["status"] == "unstaked"
    kinds = {e["kind"] for e in events}
    assert "reputation_stake" in kinds
    assert "reputation_unstake" in kinds


def test_reputation_api_demo_via_controller(tmp_path, monkeypatch):
    cfg = dict(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18768
    # Head fails closed without an ops secret; tests send one on every request.
    cfg["ops_secret"] = "test-ops-secret"
    import urllib.request as _ur
    _opener = _ur.build_opener()
    _opener.addheaders = [("X-Ops-Secret", "test-ops-secret")]
    monkeypatch.setattr(_ur, "_opener", _opener)
    cfg["auto_tick"] = False
    cfg["limbs"] = {
        "place": {"enabled": False, "mode": "dry_run"},
        "mesh": {"enabled": False, "mode": "dry_run"},
        "reputation": {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path / "rep-data"),
            "min_stake_mn2": 1.0,
        },
    }
    save_config(cfg, tmp_path / "config.json")

    app = ControllerApp(cfg)
    rep = app._reputation()
    assert rep is not None
    rep.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path / "rep-data"),
            "min_stake_mn2": 1.0,
            "rpc": {},
        }
    )
    rep.bind_recorder(app.state.record_limb_event)
    rep.enable()

    thread = threading.Thread(target=app.serve_forever, daemon=True)
    thread.start()
    import socket as _s, time as _t
    for _ in range(50):
        try:
            _s.create_connection(("127.0.0.1", int(cfg["bind_port"])), timeout=0.2).close()
            break
        except OSError:
            _t.sleep(0.1)
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:18768/api/reputation/demo",
            data=json.dumps({"amount_mn2": 1.5}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["ok"] is True
        assert payload["steps"]["confirmed"]["txid"].startswith("dry-stake-")

        with urllib.request.urlopen("http://127.0.0.1:18768/api/status", timeout=5) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        rep_status = next(l for l in status["limbs"] if l["name"] == "reputation")
        assert rep_status["ready"] is True
        assert status["real_event_count"] >= 1
    finally:
        stop = urllib.request.Request(
            "http://127.0.0.1:18768/api/stop",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(stop, timeout=3).read()
        except Exception:
            pass
        thread.join(timeout=3)
