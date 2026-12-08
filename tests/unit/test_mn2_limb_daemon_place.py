"""Place limb: job marketplace escrow flow (dry_run)."""

from __future__ import annotations

import json
import threading
import urllib.request

from mn2_limb_daemon.head.config import DEFAULT_CONFIG, save_config
from mn2_limb_daemon.head.controller import ControllerApp
from mn2_limb_daemon.head.state import HeadState
from mn2_limb_daemon.limbs.place import PlaceLimb


def test_place_demo_cycle_records_fund_and_settle(tmp_path):
    state = HeadState()
    place = state.limbs.get("place")
    assert isinstance(place, PlaceLimb)
    place.configure(
        {
            "enabled": True,
            "mode": "dry_run",  # unit test stays offline
            "data_dir": str(tmp_path),
            "auto_settle": False,
        }
    )
    place.bind_recorder(state.record_limb_event)
    place.enable()

    result = place.demo_cycle(amount_mn2=2.5, title="Clip for client")
    assert result["ok"] is True
    settled = result["steps"]["settled"]["job"]
    assert settled["status"] == "settled"
    assert settled["settle_txid"].startswith("dry-settle-")

    kinds = [e.kind for e in state.events]
    assert "job_fund" in kinds
    assert "job_settle" in kinds
    assert state.limbs.get("place").events == 2
    assert place.is_ready() is True


def test_place_requires_fund_before_accept(tmp_path):
    place = PlaceLimb()
    place.configure({"mode": "dry_run", "data_dir": str(tmp_path)})
    created = place.create_job(
        buyer_id="b1",
        buyer_address="baddr",
        title="Need moderation",
        amount_mn2=1.0,
    )
    job_id = created["job"]["job_id"]
    try:
        place.accept_job(job_id, agent_id="a1", agent_address="aaddr")
        assert False, "expected fund-first error"
    except ValueError as exc:
        assert "funded" in str(exc)


def test_place_api_demo_via_controller(tmp_path, monkeypatch):
    cfg = dict(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18766
    # Head fails closed without an ops secret; tests send one on every request.
    cfg["ops_secret"] = "test-ops-secret"
    import urllib.request as _ur
    _opener = _ur.build_opener()
    _opener.addheaders = [("X-Ops-Secret", "test-ops-secret")]
    monkeypatch.setattr(_ur, "_opener", _opener)
    cfg["auto_tick"] = False
    cfg["limbs"] = {
        "place": {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path / "place-data"),
            "auto_settle": True,
        },
        "mesh": {"enabled": False},
        "reputation": {"enabled": False},
    }
    save_config(cfg, tmp_path / "config.json")

    app = ControllerApp(cfg)
    # Re-bind data_dir after ControllerApp may have overwritten via _wire_limbs
    place = app._place()
    assert place is not None
    place.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path / "place-data"),
            "auto_settle": True,
            "rpc": {},
        }
    )
    place.bind_recorder(app.state.record_limb_event)
    place.enable()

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
            "http://127.0.0.1:18766/api/place/demo",
            data=json.dumps({"amount_mn2": 1.25, "title": "API demo"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["ok"] is True
        assert payload["steps"]["settled"]["job"]["status"] == "settled"

        with urllib.request.urlopen("http://127.0.0.1:18766/api/status", timeout=5) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        assert status["real_event_count"] >= 2
        place_status = next(l for l in status["limbs"] if l["name"] == "place")
        assert place_status["ready"] is True
        assert place_status["detail"]["mode"] == "dry_run"
    finally:
        stop = urllib.request.Request(
            "http://127.0.0.1:18766/api/stop",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(stop, timeout=3).read()
        except Exception:
            pass
        thread.join(timeout=3)
