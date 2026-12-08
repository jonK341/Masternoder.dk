"""Mesh limb: agent-to-agent micropayments (dry_run + API)."""

from __future__ import annotations

import json
import threading
import urllib.request

from mn2_limb_daemon.head.config import DEFAULT_CONFIG, save_config
from mn2_limb_daemon.head.controller import ControllerApp
from mn2_limb_daemon.head.state import HeadState
from mn2_limb_daemon.limbs.mesh import MeshLimb


def test_mesh_demo_cycle_records_pay(tmp_path):
    state = HeadState()
    mesh = state.limbs.get("mesh")
    assert isinstance(mesh, MeshLimb)
    mesh.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path),
            "auto_pay": False,
        }
    )
    mesh.bind_recorder(state.record_limb_event)
    mesh.enable()

    result = mesh.demo_cycle(amount_mn2=0.25, service="writer_hire")
    assert result["ok"] is True
    paid = result["steps"]["paid"]["call"]
    assert paid["status"] == "paid"
    assert paid["pay_txid"].startswith("dry-mesh-")
    assert result["steps"]["completed"]["call"]["status"] == "completed"
    assert any(e.kind == "mesh_pay" for e in state.events)
    assert mesh.is_ready() is True


def test_mesh_rejects_same_agent(tmp_path):
    mesh = MeshLimb()
    mesh.configure({"mode": "dry_run", "data_dir": str(tmp_path)})
    try:
        mesh.create_call(
            caller_id="a1",
            caller_address="addr1",
            provider_id="a1",
            provider_address="addr2",
            amount_mn2=1.0,
            service="x",
        )
        assert False, "expected caller_cannot_be_provider"
    except ValueError as exc:
        assert "provider" in str(exc)


def test_mesh_api_demo_via_controller(tmp_path, monkeypatch):
    cfg = dict(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18767
    # Head fails closed without an ops secret; tests send one on every request.
    cfg["ops_secret"] = "test-ops-secret"
    import urllib.request as _ur
    _opener = _ur.build_opener()
    _opener.addheaders = [("X-Ops-Secret", "test-ops-secret")]
    monkeypatch.setattr(_ur, "_opener", _opener)
    cfg["auto_tick"] = False
    cfg["limbs"] = {
        "place": {"enabled": False, "mode": "dry_run"},
        "mesh": {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path / "mesh-data"),
            "auto_pay": True,
        },
        "reputation": {"enabled": False},
    }
    save_config(cfg, tmp_path / "config.json")

    app = ControllerApp(cfg)
    mesh = app._mesh()
    assert mesh is not None
    mesh.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path / "mesh-data"),
            "auto_pay": True,
            "rpc": {},
        }
    )
    mesh.bind_recorder(app.state.record_limb_event)
    mesh.enable()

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
            "http://127.0.0.1:18767/api/mesh/demo",
            data=json.dumps({"amount_mn2": 0.4, "service": "api_demo"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["ok"] is True
        assert payload["steps"]["paid"]["txid"].startswith("dry-mesh-")

        with urllib.request.urlopen("http://127.0.0.1:18767/api/status", timeout=5) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        mesh_status = next(l for l in status["limbs"] if l["name"] == "mesh")
        assert mesh_status["ready"] is True
        assert status["real_event_count"] >= 1
    finally:
        stop = urllib.request.Request(
            "http://127.0.0.1:18767/api/stop",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(stop, timeout=3).read()
        except Exception:
            pass
        thread.join(timeout=3)
