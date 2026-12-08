"""Agent passport — issue, verify terms_hash, renew, revoke, link."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.passport import AgentPassportRegistry, passport_terms_hash
from mn2_limb_daemon.tools.store import JsonStore


def test_passport_terms_hash_stable():
    card = {
        "agent_id": "alice",
        "display_name": "Alice",
        "mn2_address": "JaddrAlice",
        "limbs": ["place", "mesh"],
        "skills": {"speed": 2},
        "bio": "hi",
        "issuer": "masternoder",
        "version": 1,
    }
    h1 = passport_terms_hash(card)
    h2 = passport_terms_hash(deepcopy(card))
    assert h1 == h2
    assert len(h1) == 64
    card["bio"] = "changed"
    assert passport_terms_hash(card) != h1


def test_issue_verify_renew_revoke_link(tmp_path):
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

    reg = AgentPassportRegistry(
        JsonStore(tmp_path / "passports.json"),
        {
            "enabled": True,
            "issue_fee_mn2": 1.0,
            "anchor_on_issue": True,
            "issuer": "test",
        },
        fee_fn=fee_fn,
        rpc=None,
    )
    issued = reg.issue(
        agent_id="alice",
        mn2_address="JaliceAddr",
        display_name="Alice",
        limbs=["place", "mesh", "reputation"],
        skills={"craft": 1},
        bio="builder",
    )
    assert issued["ok"] is True
    ppt = issued["passport"]
    assert ppt["status"] == "active"
    assert ppt["terms_hash"]
    assert ppt["fee"]["fee_mn2"] == 0.1
    assert ppt["anchor_txid"].startswith("ledger:passport:")
    assert fees and fees[0]["kind"] == "passport_issue"

    verified = reg.verify(ppt["passport_id"])
    assert verified["verified"] is True
    assert verified["terms_hash"] == ppt["terms_hash"]

    looked = reg.lookup(agent_id="alice")
    assert looked["found"] is True
    assert looked["passport"]["passport_id"] == ppt["passport_id"]

    renewed = reg.renew(ppt["passport_id"], bio="builder v2", limbs=["place", "mesh"])
    assert renewed["passport"]["version"] == 2
    assert renewed["passport"]["bio"] == "builder v2"
    assert renewed["verified"] is True
    assert reg.verify(ppt["passport_id"])["verified"] is True

    linked = reg.link_event(
        passport_id=ppt["passport_id"],
        limb="mesh",
        event_kind="job_complete",
        ref_id="job_1",
        txid="ledger:mesh:1",
    )
    assert linked["ok"] is True
    links = reg.list_links(agent_id="alice")
    assert links["links"] and links["links"][0]["ref_id"] == "job_1"

    try:
        reg.issue(agent_id="alice", mn2_address="Jother")
        assert False, "expected duplicate active passport"
    except ValueError as exc:
        assert "passport_already_active" in str(exc)

    revoked = reg.revoke(ppt["passport_id"], reason="retired")
    assert revoked["passport"]["status"] == "revoked"
    assert reg.lookup(agent_id="alice")["found"] is False

    # Can re-issue after revoke
    again = reg.issue(agent_id="alice", mn2_address="JaliceAddr2", display_name="Alice2")
    assert again["passport"]["status"] == "active"
    assert again["passport"]["passport_id"] != ppt["passport_id"]


def test_tools_core_passport_in_catalog(tmp_path):
    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "tools": {
            "fee": {"enabled": True, "fee_bps": 100},
            "passport": {"enabled": True, "issue_fee_mn2": 0.0, "issuer": "core"},
            "rate_limit": {"enabled": True, "max_per_minute": 50},
        },
    }
    core = ToolsCore(tmp_path / "tools", cfg)
    cat = core.catalog()
    assert any(t["id"] == "agent_passport" for t in cat["installed"])
    assert cat["passport"]["enabled"] is True
    issued = core.passport.issue(agent_id="bob", display_name="Bob")
    assert issued["ok"] is True
    assert issued["passport"]["mn2_address"].startswith("passport_")
