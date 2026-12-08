"""Watchtower — register watcher, attest, recommend, resolve case."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.store import JsonStore
from mn2_limb_daemon.tools.watchtower import Watchtower, evidence_hash


def test_attest_recommend_resolve(tmp_path):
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

    wt = Watchtower(
        JsonStore(tmp_path / "watchtower.json"),
        {
            "enabled": True,
            "attest_fee_mn2": 0.01,
            "min_attestations_for_recommend": 1,
            "require_secret": True,
        },
        fee_fn=fee_fn,
    )
    reg = wt.register_watcher(name="Eye", watcher_id="wch_eye", secret="watcher-secret-1")
    assert reg["secret"] == "watcher-secret-1"

    case = wt.open_case(subject_id="job_abc", subject_kind="place_job", opener_id="buyer")
    assert case["ok"] is True
    cid = case["case"]["case_id"]

    att = wt.attest(
        watcher_id="wch_eye",
        secret="watcher-secret-1",
        subject_id="job_abc",
        verdict="delivered",
        note="saw delivery",
        uri="https://example/proof",
    )
    assert att["ok"] is True
    assert att["attestation"]["evidence_hash"]
    assert att["recommendation"]["dispute_outcome"] == "release"
    assert fees and fees[0]["kind"] == "watchtower_attest"

    # Case picked up attestation
    refreshed = wt.get_case(cid)
    assert att["attestation"]["attestation_id"] in (refreshed.get("attestation_ids") or [])

    resolved = wt.resolve_case(cid, follow_recommendation=True)
    assert resolved["case"]["status"] == "resolved"
    assert resolved["case"]["resolved_outcome"] == "release"
    assert resolved["forward"]["dispute_outcome"] == "release"

    h = evidence_hash(att["attestation"])
    assert h == att["attestation"]["evidence_hash"]


def test_tools_api_watchtower(tmp_path):
    from mn2_limb_daemon.head import tools_api
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp

    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "tools": {
            "fee": {"enabled": True, "fee_bps": 100, "min_fee_mn2": 0.0001},
            "watchtower": {"enabled": True, "min_attestations_for_recommend": 1},
            "scheduler": {"enabled": True, "seed_defaults": True, "run_on_tick": False},
            "rate_limit": {"enabled": True, "max_per_minute": 100},
        },
    }
    core = ToolsCore(tmp_path / "tools", cfg)
    ids = {t["id"] for t in core.catalog()["installed"]}
    assert "watchtower" in ids
    assert "scheduler_cron" in ids

    app_cfg = deepcopy(DEFAULT_CONFIG)
    app_cfg["bind_host"] = "127.0.0.1"
    app_cfg["bind_port"] = 18783
    app_cfg["auto_tick"] = False
    app_cfg["persist_events"] = False
    app_cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(app_cfg)
    app.tools = ToolsCore(tmp_path / "tools_api", cfg)

    code, reg = tools_api.handle_post(
        app,
        "/api/tools/watchtower/register",
        {"name": "API Eye", "watcher_id": "wch_api", "secret": "api-watch-secret"},
    )
    assert code == 200

    code, opened = tools_api.handle_post(
        app,
        "/api/tools/watchtower/open",
        {"subject_id": "job_api_1", "subject_kind": "place_job", "reason": "late"},
    )
    assert code == 200
    case_id = opened["case"]["case_id"]

    code, att = tools_api.handle_post(
        app,
        "/api/tools/watchtower/attest",
        {
            "watcher_id": "wch_api",
            "secret": "api-watch-secret",
            "subject_id": "job_api_1",
            "verdict": "not_delivered",
            "note": "no goods",
        },
    )
    assert code == 200
    assert (att.get("contract") or {}).get("kind") == "service"
    assert att["recommendation"]["dispute_outcome"] == "refund"

    code, resolved = tools_api.handle_post(
        app,
        "/api/tools/watchtower/resolve",
        {"case_id": case_id},
    )
    assert code == 200
    assert resolved["case"]["resolved_outcome"] == "refund"

    code, status = tools_api.handle_get(app, "/api/tools/watchtower")
    assert code == 200
    assert status["attestations"] >= 1
