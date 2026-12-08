"""Tests for MN2 limb daemon head + limb registry (no wash volume)."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from copy import deepcopy

import pytest

from mn2_limb_daemon.head.config import DEFAULT_CONFIG, save_config
from mn2_limb_daemon.head.controller import ControllerApp
from mn2_limb_daemon.head.state import EconomicEvent, HeadState
from mn2_limb_daemon.limbs.registry import LimbRegistry


_ALL_LIMBS = {"place", "mesh", "reputation", "referral", "sinks"}


def test_limb_registry_has_five_vital_mechanics():
    reg = LimbRegistry()
    assert set(reg.names()) == _ALL_LIMBS
    for name in _ALL_LIMBS:
        limb = reg.get(name)
        limb.configure({"mode": "dry_run", "enabled": False})
        assert limb.status().ready is True
        assert limb.status().enabled is False




def test_head_rejects_wash_and_self_transfer():
    state = HeadState()
    with pytest.raises(ValueError, match="wash_or_self_transfer_forbidden"):
        state.record_event(
            EconomicEvent(
                kind="wash",
                limb="place",
                amount_mn2=1.0,
                from_agent="a1",
                to_agent="a2",
                txid=None,
                note="nope",
            )
        )
    with pytest.raises(ValueError, match="wash_or_self_transfer_forbidden"):
        state.record_event(
            EconomicEvent(
                kind="job_settle",
                limb="place",
                amount_mn2=1.0,
                from_agent="a1",
                to_agent="a1",
                txid="x",
                note="self",
            )
        )


def test_head_records_real_event():
    state = HeadState()
    state.record_event(
        EconomicEvent(
            kind="job_settle",
            limb="place",
            amount_mn2=2.5,
            from_agent="buyer",
            to_agent="agent_7",
            txid="txid-demo",
            note="job done",
        )
    )
    assert len(state.events) == 1
    assert state.limbs.get("place").events == 1


def test_controller_localhost_status(tmp_path, monkeypatch):
    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18765
    # Head fails closed without an ops secret; tests send one on every request.
    cfg["ops_secret"] = "test-ops-secret"
    cfg["persist_events"] = False
    import urllib.request as _ur
    _opener = _ur.build_opener()
    _opener.addheaders = [("X-Ops-Secret", "test-ops-secret")]
    monkeypatch.setattr(_ur, "_opener", _opener)
    cfg["auto_tick"] = False
    cfg["auto_progress"] = False
    for name in _ALL_LIMBS:
        cfg.setdefault("limbs", {}).setdefault(name, {})["mode"] = "dry_run"
        cfg["limbs"][name]["auto_progress"] = False
    save_config(cfg, tmp_path / "config.json")

    app = ControllerApp(cfg)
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
        with urllib.request.urlopen("http://127.0.0.1:18765/api/health", timeout=3) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["status"] == "healthy"

        with urllib.request.urlopen("http://127.0.0.1:18765/api/status", timeout=3) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        assert status["real_event_count"] == 0
        assert {l["name"] for l in status["limbs"]} == _ALL_LIMBS
        assert status["mechanics"]["isolation"] == "daemon_only"
        assert "network_health" in status

        with urllib.request.urlopen("http://127.0.0.1:18765/api/mechanics", timeout=3) as resp:
            catalog = json.loads(resp.read().decode("utf-8"))
        assert catalog["control_plane"].startswith("head@")
        assert "referral_affiliate" in catalog["mechanics"]

        with urllib.request.urlopen("http://127.0.0.1:18765/api/health/network", timeout=3) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert "meaningful_tx_count" in health

        req = urllib.request.Request(
            "http://127.0.0.1:18765/api/tick",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            tick = json.loads(resp.read().decode("utf-8"))
        assert tick["ok"] is True
        assert tick["tick_count"] == 1

        # Enable auto-progress in dry_run and ensure Run tick seeds one limb.
        app.config["auto_progress"] = True
        for name in _ALL_LIMBS:
            limb = app.state.limbs.get(name)
            limb.configure(
                {
                    **cfg["limbs"][name],
                    "mode": "dry_run",
                    "enabled": True,
                    "auto_progress": True,
                    "data_dir": str(tmp_path / name),
                    "rpc": {},
                }
            )
            limb.enable()
            if hasattr(limb, "bind_recorder"):
                limb.bind_recorder(app.state.record_limb_event)
        req2 = urllib.request.Request(
            "http://127.0.0.1:18765/api/tick",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req2, timeout=10) as resp:
            tick2 = json.loads(resp.read().decode("utf-8"))
        assert tick2["ok"] is True
        assert tick2.get("progress", {}).get("ok") is True
        assert tick2["progress"]["limb"] in _ALL_LIMBS
    finally:
        try:
            stop = urllib.request.Request(
                "http://127.0.0.1:18765/api/stop",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(stop, timeout=3).read()
        except urllib.error.URLError:
            pass
        thread.join(timeout=3)



def test_controller_fails_closed_without_ops_secret(tmp_path, monkeypatch):
    import time

    monkeypatch.delenv("MN2_LIMB_OPS_SECRET", raising=False)
    monkeypatch.delenv("LIMB_OPS_SECRET", raising=False)
    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18769
    cfg["ops_secret"] = ""
    cfg["persist_events"] = False
    cfg["auto_tick"] = False
    cfg["auto_progress"] = False
    for name in _ALL_LIMBS:
        cfg.setdefault("limbs", {}).setdefault(name, {})["mode"] = "dry_run"
        cfg["limbs"][name]["auto_progress"] = False
    save_config(cfg, tmp_path / "config.json")
    app = ControllerApp(cfg)
    thread = threading.Thread(target=app.serve_forever, daemon=True)
    thread.start()
    import socket as _s, time as _t
    for _ in range(50):
        try:
            _s.create_connection(("127.0.0.1", int(cfg["bind_port"])), timeout=0.2).close()
            break
        except OSError:
            _t.sleep(0.1)
    time.sleep(0.3)
    base = "http://127.0.0.1:18769"
    try:
        with urllib.request.urlopen(base + "/api/health", timeout=3) as resp:
            assert resp.status == 200
        for path in ("/api/status", "/api/config"):
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(base + path, timeout=3)
            assert exc.value.code == 403
        for path in ("/api/tick", "/api/stop"):
            req = urllib.request.Request(base + path, data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json"})
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=3)
            assert exc.value.code == 403
    finally:
        if getattr(app, "_server", None):
            app._server.shutdown()
        thread.join(timeout=3)
