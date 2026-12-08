"""Dry-run tests for referral + sinks vital mechanics."""

from __future__ import annotations

from mn2_limb_daemon.head.health import network_health
from mn2_limb_daemon.limbs.referral import ReferralLimb
from mn2_limb_daemon.limbs.sinks import SinksLimb
from mn2_limb_daemon.mechanics import MECHANICS, mechanics_catalog


def test_mechanics_catalog_isolates_daemon():
    cat = mechanics_catalog()
    assert cat["isolation"] == "daemon_only"
    assert cat["website_front_pages"] == "not_coupled"
    assert set(MECHANICS) >= {
        "job_marketplace",
        "agent_service_mesh",
        "escrow_milestones",
        "reputation_staking",
        "referral_affiliate",
        "shop_casino_sinks",
        "network_health",
    }


def test_referral_demo_dry_run(tmp_path):
    limb = ReferralLimb()
    limb.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path),
            "rpc": {},
        }
    )
    events: list[dict] = []
    limb.bind_recorder(lambda **kw: events.append(kw))
    result = limb.demo_cycle(commission_mn2=0.5)
    assert result["ok"] is True
    assert result["mode"] == "dry_run"
    assert result["steps"]["paid"]["txid"].startswith("dry-ref-")
    assert any(e["kind"] == "referral_pay" for e in events)


def test_sinks_demo_dry_run(tmp_path):
    limb = SinksLimb()
    limb.configure(
        {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path),
            "rpc": {},
        }
    )
    events: list[dict] = []
    limb.bind_recorder(lambda **kw: events.append(kw))
    shop = limb.demo_cycle(amount_mn2=0.25, source="shop")
    casino = limb.demo_cycle(amount_mn2=0.25, source="casino")
    assert shop["steps"]["spent"]["txid"].startswith("dry-sink-")
    assert casino["steps"]["spent"]["txid"].startswith("dry-sink-")
    kinds = {e["kind"] for e in events}
    assert "shop_spend" in kinds
    assert "casino_buyin" in kinds


def test_place_ingest_external_job(tmp_path):
    from mn2_limb_daemon.limbs.place import PlaceLimb

    limb = PlaceLimb()
    limb.configure({"enabled": True, "mode": "dry_run", "data_dir": str(tmp_path), "rpc": {}})
    events: list[dict] = []
    limb.bind_recorder(lambda **kw: events.append(kw))
    out = limb.ingest_external_job(
        buyer_id="buyer1",
        agent_id="agent1",
        title="battle claim",
        amount_mn2=0.02,
        txid="ledger:battle1",
    )
    assert out["ok"] is True
    assert out["job"]["status"] == "settled"
    kinds = {e["kind"] for e in events}
    assert "job_fund" in kinds
    assert "job_settle" in kinds


def test_mesh_ingest_external_call(tmp_path):
    from mn2_limb_daemon.limbs.mesh import MeshLimb

    limb = MeshLimb()
    limb.configure({"enabled": True, "mode": "dry_run", "data_dir": str(tmp_path), "rpc": {}})
    events: list[dict] = []
    limb.bind_recorder(lambda **kw: events.append(kw))
    out = limb.ingest_external_call(
        caller_id="a1",
        provider_id="a2",
        amount_mn2=0.01,
        service="agent_peer_mesh",
        txid="txid_peer_1",
    )
    assert out["ok"] is True
    assert out["call"]["status"] == "completed"
    assert any(e["kind"] == "mesh_pay" for e in events)


def test_network_health_labels_referral_and_sinks():
    payload = network_health(
        [
            {"kind": "referral_pay", "amount_mn2": 0.5, "limb": "referral"},
            {"kind": "shop_spend", "amount_mn2": 0.25, "limb": "sinks"},
            {"kind": "casino_buyin", "amount_mn2": 0.25, "limb": "sinks"},
            {"kind": "wash", "amount_mn2": 100.0, "limb": "x"},
            {"kind": "job_settle", "amount_mn2": 0.00001, "limb": "place"},
        ]
    )
    assert payload["meaningful_tx_count"] == 3
    assert payload["dust_filtered"] == 1
    assert payload["ignored_kinds"] == 1
    assert payload["by_label"]["referral_commission"] == 1
    assert payload["by_label"]["shop_sink"] == 1
    assert payload["by_label"]["casino_sink"] == 1
