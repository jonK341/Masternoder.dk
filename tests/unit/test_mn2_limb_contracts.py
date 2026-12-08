"""Limb contracts store + on-chain settlement meta + auto-open on ingest."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.contracts import (
    ContractStore,
    canonical_terms_hash,
    contract_kinds,
    proof_kind_for_txid,
)


def test_contract_kinds_cover_limbs():
    kinds = set(contract_kinds())
    assert kinds >= {"job", "service", "bond", "commission", "sink_terms"}


def test_terms_hash_stable_and_proof_kinds():
    h1 = canonical_terms_hash(
        kind="sink_terms",
        limb="sinks",
        parties=[{"role": "payer", "id": "u1"}],
        amount_mn2=0.02,
        terms={"source": "casino"},
    )
    h2 = canonical_terms_hash(
        kind="sink_terms",
        limb="sinks",
        parties=[{"role": "payer", "id": "u1"}],
        amount_mn2=0.02,
        terms={"source": "casino"},
    )
    assert h1 == h2
    assert len(h1) == 64
    assert proof_kind_for_txid("ledger:casino_buyin:x") == "ledger"
    assert proof_kind_for_txid("a" * 64) == "chain"
    assert proof_kind_for_txid("") == "none"


def test_contract_store_open_and_list(tmp_path):
    store = ContractStore(tmp_path / "contracts.json")
    row = store.open_contract(
        kind="job",
        limb="place",
        parties=[{"role": "buyer", "id": "u1"}, {"role": "agent", "id": "a1"}],
        amount_mn2=0.05,
        terms={"title": "test"},
        linked={"job_id": "job_x"},
        status="settled",
        txid="ledger:x",
    )
    assert row["contract_id"].startswith("ctr_")
    assert row["kind"] == "job"
    assert row["terms_hash"]
    assert row["onchain"]["proof_kind"] == "ledger"
    listed = store.list_contracts(limb="place")
    assert len(listed) == 1
    assert listed[0]["txid"] == "ledger:x"


def test_place_ingest_opens_contract_via_controller(tmp_path):
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp

    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18771
    cfg["auto_tick"] = False
    cfg["persist_events"] = False
    cfg["contracts"] = {
        "enabled": True,
        "auto_open_on_ingest": True,
        "onchain": {"enabled": True, "mode": "settlement"},
    }
    cfg["limbs"] = {
        "place": {"enabled": True, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False},
        "mesh": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
        "reputation": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
        "referral": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
        "sinks": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
    }
    app = ControllerApp(cfg)
    place = app._place()
    assert place is not None
    place.configure(cfg["limbs"]["place"])
    result = place.ingest_external_job(
        buyer_id="b1",
        agent_id="a1",
        title="t",
        amount_mn2=0.02,
        txid="ledger:ctr_test",
    )
    ctr = app.maybe_open_contract(
        kind="job",
        limb="place",
        parties=[{"role": "buyer", "id": "b1"}, {"role": "agent", "id": "a1"}],
        amount_mn2=0.02,
        linked={"job_id": result["job"]["job_id"]},
        txid="ledger:ctr_test",
        status="settled",
    )
    assert ctr is not None
    assert ctr["kind"] == "job"
    assert ctr["terms_hash"]
    assert ctr["onchain"]["mode"] == "settlement"
    assert app.contracts.list_contracts()


def test_casino_sink_spend_opens_sink_terms_contract(tmp_path):
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp
    from mn2_limb_daemon.head import mechanics_api

    cfg = deepcopy(DEFAULT_CONFIG)
    cfg["bind_host"] = "127.0.0.1"
    cfg["bind_port"] = 18772
    cfg["auto_tick"] = False
    cfg["persist_events"] = False
    cfg["auto_progress"] = False
    cfg["contracts"] = {
        "enabled": True,
        "auto_open_on_ingest": True,
        "onchain": {"enabled": True, "mode": "settlement"},
    }
    cfg["limbs"] = {
        "place": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
        "mesh": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
        "reputation": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
        "referral": {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path)},
        "sinks": {
            "enabled": True,
            "mode": "dry_run",
            "data_dir": str(tmp_path),
            "auto_progress": False,
            "casino_address": "dry_casino_test",
            "shop_address": "dry_shop_test",
        },
    }
    app = ControllerApp(cfg)
    sinks = app.state.limbs.get("sinks")
    assert sinks is not None
    sinks.configure(cfg["limbs"]["sinks"])

    code, payload = mechanics_api.handle_post(
        app,
        "/api/sinks/spend",
        {
            "source": "casino",
            "user_id": "player1",
            "amount_mn2": 0.25,
            "sku": "casino_mn2_starter",
            "txid": "ledger:casino_buyin:player1:casino_mn2_starter",
        },
    )
    assert code == 200
    assert payload["ok"] is True
    ctr = payload.get("contract")
    assert ctr is not None
    assert ctr["kind"] == "sink_terms"
    assert ctr["limb"] == "sinks"
    assert ctr["terms"]["source"] == "casino"
    assert ctr["onchain"]["proof_kind"] == "ledger"
    assert ctr["terms_hash"]
