"""Unit tests for site → limb head shop/casino/referral bridge helpers."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from backend.services import mn2_limb_head_bridge as bridge


def test_notify_casino_sink_posts_casino_source(tmp_path, monkeypatch):
    captured = {}

    def fake_post(path, body, timeout=8.0):
        captured["path"] = path
        captured["body"] = body
        return {"ok": True, "status": 200, "response": {"ok": True}}

    monkeypatch.setattr(bridge, "_post_json", fake_post)
    out = bridge.notify_casino_sink(
        user_id="u1",
        amount_mn2=1.25,
        sku="pack_a",
        txid="ledger:x",
    )
    assert out["ok"] is True
    assert captured["path"] == "/api/sinks/spend"
    assert captured["body"]["source"] == "casino"
    assert captured["body"]["amount_mn2"] == 1.25
    assert captured["body"]["sku"] == "pack_a"


def test_lookup_referrer_prefers_casino(tmp_path, monkeypatch):
    casino = tmp_path / "casino_referrals.json"
    casino.write_text(
        json.dumps(
            {
                "signups": [
                    {"referred_user_id": "invitee", "referrer_user_id": "host_casino"},
                ]
            }
        ),
        encoding="utf-8",
    )
    social = tmp_path / "social_structure.json"
    social.write_text(
        json.dumps(
            {
                "referrals": {
                    "signups": [
                        {"referred_user_id": "invitee", "referrer_user_id": "host_social"},
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(bridge, "_CASINO_REFERRALS", casino)
    monkeypatch.setattr(bridge, "_SOCIAL_STRUCTURE", social)
    assert bridge.lookup_referrer_user_id("invitee") == "host_casino"


def test_maybe_notify_referral_for_spend(monkeypatch):
    monkeypatch.setattr(bridge, "lookup_referrer_user_id", lambda uid: "host1")
    monkeypatch.setattr(bridge, "_referrer_deposit_address", lambda rid: "Jreferreraddr111")
    captured = {}

    def fake_qualify(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "status": 200, "response": {"ok": True}}

    monkeypatch.setattr(bridge, "notify_referral_qualify", fake_qualify)
    out = bridge.maybe_notify_referral_for_spend(
        invitee_id="invitee",
        amount_mn2=2.0,
        qualify_kind="casino_buyin",
        qualify_ref="ledger:1",
    )
    assert out["ok"] is True
    assert captured["referrer_id"] == "host1"
    assert captured["invitee_id"] == "invitee"
    assert captured["qualify_kind"] == "casino_buyin"
    assert captured["commission_mn2"] == 0.05  # capped


def test_notify_mesh_and_place(monkeypatch):
    captured = []

    def fake_post(path, body, timeout=8.0):
        captured.append((path, body))
        return {"ok": True, "status": 200, "response": {"ok": True}}

    monkeypatch.setattr(bridge, "_post_json", fake_post)
    mesh = bridge.notify_mesh_hire(
        caller_id="a1",
        provider_id="a2",
        amount_mn2=0.01,
        txid="t1",
        service="agent_peer_mesh",
    )
    place = bridge.notify_place_job(
        buyer_id="platform",
        agent_id="battle_agent",
        amount_mn2=0.02,
        title="battle",
        txid="ledger:b1",
    )
    assert mesh["ok"] and place["ok"]
    assert captured[0][0] == "/api/mesh/ingest"
    assert captured[1][0] == "/api/place/ingest"


def test_notify_reputation_stake(monkeypatch):
    captured = {}

    def fake_post(path, body, timeout=8.0):
        captured["path"] = path
        captured["body"] = body
        return {"ok": True, "status": 200, "response": {"ok": True}}

    monkeypatch.setattr(bridge, "_post_json", fake_post)
    out = bridge.notify_reputation_stake(
        agent_id="u1",
        amount_mn2=10,
        txid="ledger:stake",
        action="stake",
    )
    assert out["ok"] is True
    assert captured["path"] == "/api/reputation/ingest"
    assert captured["body"]["action"] == "stake"


def test_notify_spend_and_referral_pair(monkeypatch):
    monkeypatch.setattr(
        bridge,
        "notify_sink",
        lambda **kw: {"ok": True, "source": kw.get("source")},
    )
    monkeypatch.setattr(
        bridge,
        "maybe_notify_referral_for_spend",
        lambda **kw: {"ok": True, "skipped": True, "reason": "no_referrer"},
    )
    sink, ref = bridge.notify_spend_and_referral(
        user_id="u",
        amount_mn2=0.5,
        source="casino",
        sku="p1",
        txid="ledger:p1",
    )
    assert sink["source"] == "casino"
    assert ref["reason"] == "no_referrer"
