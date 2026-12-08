"""Signed pack marketplace — register, publish HMAC pack, buy with fee cut."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.packs import PackMarketplace, sign_manifest, verify_manifest
from mn2_limb_daemon.tools.store import JsonStore


def test_sign_verify_roundtrip():
    manifest = {"pack_id": "p1", "title": "t", "price_mn2": 1.0, "grants": {"x": 1}}
    sig = sign_manifest(manifest, "secret-secret")
    assert verify_manifest(manifest, sig, "secret-secret")
    assert not verify_manifest(manifest, sig, "wrong-secret")


def test_publish_and_buy_with_fee(tmp_path):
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

    grants_applied = []

    def grant_fn(buyer_id: str, grants: dict, pack_id: str):
        grants_applied.append((buyer_id, grants, pack_id))

    market = PackMarketplace(
        JsonStore(tmp_path / "packs.json"),
        {"pay_mode": "ledger", "require_signature": True},
        fee_fn=fee_fn,
        grant_fn=grant_fn,
    )
    pub = market.register_publisher(
        name="Studio",
        pay_address="JsellerAddr",
        secret="publisher-secret-1",
    )
    pid = pub["publisher"]["publisher_id"]
    published = market.publish(
        publisher_id=pid,
        secret="publisher-secret-1",
        title="Hands Boost",
        price_mn2=2.0,
        grants={"max_jobs_per_tick": 4},
        limbs=["place"],
        pack_id="hands_boost",
    )
    assert published["verified"] is True
    assert published["pack"]["signature"]

    bad = market.publish
    try:
        bad(
            publisher_id=pid,
            secret="wrong-secret-xx",
            title="Nope",
            price_mn2=1.0,
            grants={"a": 1},
        )
        assert False, "expected invalid secret"
    except ValueError as exc:
        assert "invalid_publisher_secret" in str(exc)

    bought = market.buy("hands_boost", buyer_id="alice")
    assert bought["ok"] is True
    assert bought["sale"]["fee"]["fee_mn2"] == 0.2
    assert bought["sale"]["seller_net_mn2"] == 1.8
    assert bought["sale"]["txid"].startswith("ledger:pack_buy:")
    assert grants_applied and grants_applied[0][0] == "alice"
    assert market.verify_pack("hands_boost")["verified"] is True


def test_tools_core_pack_grants_land_in_upgrades(tmp_path):
    core = ToolsCore(
        tmp_path / "tools",
        {
            "tools": {
                "packs": {"enabled": True, "pay_mode": "ledger"},
                "fee": {"enabled": True, "fee_bps": 100},
                "upgrades": {"enabled": True},
            }
        },
    )
    assert "pack_marketplace" in {t["id"] for t in core.catalog()["installed"]}
    pub = core.packs.register_publisher(name="P", secret="abcdefghijkl", pay_address="Jp")
    pid = pub["publisher"]["publisher_id"]
    core.packs.publish(
        publisher_id=pid,
        secret="abcdefghijkl",
        title="Mesh Pack",
        price_mn2=1.0,
        grants={"max_calls_per_tick": 3},
        pack_id="mesh_pack",
    )
    core.packs.buy("mesh_pack", buyer_id="bob")
    owned = core.upgrades.owned_ids()
    assert "pack:mesh_pack" in owned


def test_packs_api_register_publish_buy(tmp_path):
    from mn2_limb_daemon.contracts.store import ContractStore
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp
    from mn2_limb_daemon.head import tools_api

    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18783
    cfg["auto_tick"] = False
    cfg["persist_events"] = False
    cfg["tools"]["packs"] = {"enabled": True, "pay_mode": "ledger", "require_signature": True}
    cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(cfg)
    app.tools = ToolsCore(tmp_path / "tools", cfg)
    app.contracts = ContractStore(tmp_path / "contracts.json")

    code, reg = tools_api.handle_post(
        app,
        "/api/tools/packs/register",
        {"name": "Neon", "secret": "neon-secret-99", "pay_address": "Jneon"},
    )
    assert code == 200
    pid = reg["publisher"]["publisher_id"]

    code, pub = tools_api.handle_post(
        app,
        "/api/tools/packs/publish",
        {
            "publisher_id": pid,
            "secret": "neon-secret-99",
            "title": "Neon Feet",
            "price_mn2": 1.5,
            "grants": {"max_calls_per_tick": 5},
            "pack_id": "neon_feet",
            "limbs": ["mesh"],
        },
    )
    assert code == 200
    assert pub["pack"]["signature"]

    code, bought = tools_api.handle_post(
        app,
        "/api/tools/packs/buy",
        {"pack_id": "neon_feet", "buyer_id": "buyer1"},
    )
    assert code == 200
    assert bought["sale"]["seller_net_mn2"] < 1.5
    assert bought.get("contract") is not None
    assert bought["contract"]["kind"] == "sink_terms"

def test_list_packs_returns_list_not_count(tmp_path):
    """status() has "packs": <int count>; it must not overwrite the pack list."""
    core = ToolsCore(tmp_path / "tools", {"tools": {"packs": {"enabled": True, "pay_mode": "ledger"}}})
    pub = core.packs.register_publisher(name="P", secret="abcdefghijkl", pay_address="Jp")
    pid = pub["publisher"]["publisher_id"]
    core.packs.publish(
        publisher_id=pid,
        secret="abcdefghijkl",
        title="Mesh Pack",
        price_mn2=1.0,
        grants={"max_calls_per_tick": 3},
        pack_id="mesh_pack",
    )
    listed = core.packs.list_packs()
    assert isinstance(listed["packs"], list)
    assert "mesh_pack" in [p["pack_id"] for p in listed["packs"]]


def test_money_machine_snapshot_builds_offers(tmp_path):
    core = ToolsCore(
        tmp_path / "tools",
        {"tools": {"packs": {"enabled": True, "pay_mode": "ledger"}, "machine": {"enabled": True}}},
    )
    pub = core.packs.register_publisher(name="P", secret="abcdefghijkl", pay_address="Jp")
    pid = pub["publisher"]["publisher_id"]
    core.packs.publish(
        publisher_id=pid,
        secret="abcdefghijkl",
        title="Mesh Pack",
        price_mn2=1.0,
        grants={"max_calls_per_tick": 3},
        pack_id="mesh_pack",
    )
    snap = core.machine.snapshot()
    assert snap["ok"] is True
    assert isinstance(snap["offers"], list)
    assert any(p.get("pack_id") == "mesh_pack" for p in snap["offers"])