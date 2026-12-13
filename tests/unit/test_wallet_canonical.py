"""Canonical wallet: one balance rule, hybrid mode, debit guard, no balance caching, references."""
from __future__ import annotations

import json
import types

import pytest
from flask import Flask

from backend.services import unified_points_database as upd

_REAL_ADD = upd.UnifiedPointsDatabase.add_points
_REAL_GET_ALL = upd.UnifiedPointsDatabase.get_all_points


@pytest.fixture
def pdb(tmp_path, monkeypatch):
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "add_points", _REAL_ADD)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "get_all_points", _REAL_GET_ALL)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "_mirror_to_sql", lambda *a, **k: None)
    fake_sync = types.ModuleType("backend.services.unified_points_sync")
    fake_sync.unified_points_sync_device = types.SimpleNamespace(record_points_activity=lambda *a, **k: None)
    monkeypatch.setitem(__import__("sys").modules, "backend.services.unified_points_sync", fake_sync)
    upd._IDEMPOTENCY_CACHE.clear()
    return upd.UnifiedPointsDatabase(base_dir=str(tmp_path))


def _write(db, uid, store):
    with open(db._points_file(uid), "w", encoding="utf-8") as fh:
        json.dump(store, fh)


def test_money_balance_reads_systems_then_legacy_top_level(pdb):
    _write(pdb, "a", {"systems": {"mn2_balance": 3.5}})
    _write(pdb, "b", {"mn2_balance": 7.25})
    assert pdb.get_money_balance("a") == 3.5
    assert pdb.get_money_balance("b") == 7.25
    assert pdb.get_money_balance("nobody") == 0.0


def test_fast_full_and_wallet_service_agree(pdb, monkeypatch):
    from backend.services import mn2_wallet_service as w

    monkeypatch.setattr("backend.services.unified_points_database.unified_points_db", pdb)
    _write(pdb, "b", {"mn2_balance": 7.25})
    assert pdb.get_all_points("b")["points"]["mn2_balance"] == 7.25
    assert w.get_balance_fast("b")["mn2_balance"] == w.get_balance("b")["mn2_balance"] == 7.25


def test_writer_seeds_missing_key_from_sql(pdb, monkeypatch):
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "_sql_seed_value", lambda self, u, p: 10.0)
    assert pdb.add_points("c", "mn2_balance", 2, "t")["success"]
    assert pdb.get_money_balance("c") == 12.0
    assert pdb.add_points("d", "mn2_balance", -4, "t")["success"]
    assert pdb.get_money_balance("d") == 6.0


def test_debit_cannot_overdraw_but_overdraft_flag_can(pdb):
    pdb.add_points("e", "coins", 5, "t")
    res = pdb.add_points("e", "coins", -9, "t")
    assert res["success"] is False and res["error"] == "insufficient_funds"
    assert pdb.get_money_balance("e", "coins") == 5
    assert pdb.add_points("e", "coins", -9, "t", {"allow_overdraft": True})["success"]
    assert pdb.get_money_balance("e", "coins") == -4
    # non-money types are not guarded
    assert pdb.add_points("e", "quest_points", -3, "t")["success"]


def test_wallet_mode_knows_hybrid():
    from backend.services.mn2_onchain_wallet import wallet_mode, settlement_mode, shows_onchain_balance

    assert wallet_mode({"wallet_mode": "hybrid"}) == "hybrid"
    assert wallet_mode({"wallet_mode": "HYBRID "}) == "hybrid"
    assert wallet_mode({"wallet_mode": "nonsense"}) == "ledger"
    assert wallet_mode({}) == "ledger"
    assert settlement_mode({"wallet_mode": "hybrid"}) == "ledger"
    assert settlement_mode({"wallet_mode": "onchain"}) == "onchain"
    assert shows_onchain_balance({"wallet_mode": "hybrid"}) is True
    assert shows_onchain_balance({"wallet_mode": "ledger"}) is False


def test_snapshot_and_formatting(pdb, monkeypatch):
    from backend.services import wallet_canonical as wc

    monkeypatch.setattr(wc, "_points_db", lambda: pdb)
    monkeypatch.setattr(wc, "_config", lambda: {"wallet_mode": "ledger", "coins_per_mn2": 100})
    monkeypatch.setattr("backend.services.mn2_onchain_wallet.load_mn2_config", lambda: {"wallet_mode": "ledger"})
    _write(pdb, "f", {"systems": {"mn2_balance": 1234.56789012, "coins": 1500, "mn2_staked": 2}})
    snap = wc.get_wallet_snapshot("f")
    assert snap["success"] and snap["wallet_mode"] == "ledger"
    assert snap["display"]["mn2"] == "1,234.5679"
    assert snap["display"]["mn2_full"] == "1,234.56789012"
    assert snap["display"]["coins"] == "1,500"
    assert snap["mn2_balance"] == snap["liquid_mn2"] == 1234.56789012
    assert wc.get_wallet_snapshot("")["success"] is False


def test_balance_endpoints_are_never_cached():
    from backend.middleware.response_cache_middleware import _is_balance_endpoint, _is_cacheable

    for path in ("/api/points/all", "/api/points/comprehensive", "/api/mn2/balance", "/api/wallet/balance"):
        assert _is_balance_endpoint(path)
    assert not _is_cacheable("/api/points/all")


def test_points_add_blocker_is_shared():
    from backend.services.points_api_auth import points_add_type_blocked

    for pt in ("mn2_balance", "coins", "mn2_staked", "wallet_x", "casino_fiat_balance"):
        assert points_add_type_blocked(pt)
    assert not points_add_type_blocked("battle_points")


def test_wallet_route_requires_user_and_is_no_store(monkeypatch):
    from backend.routes import wallet_canonical_routes as wr

    app = Flask(__name__)
    app.secret_key = "t"
    app.add_url_rule("/api/wallet/balance", "wb", wr.wallet_balance, methods=["GET"])
    monkeypatch.setattr(wr, "wallet_payload", lambda uid, enrich: {"success": True, "user_id": uid, "mn2_balance": 1.0})
    c = app.test_client()
    anon = c.get("/api/wallet/balance")
    assert anon.get_json()["error"] == "sign_in_required"
    ok = c.get("/api/wallet/balance?user_id=zed&lite=1")
    assert ok.get_json()["user_id"] == "zed"
    assert "no-store" in ok.headers["Cache-Control"]


def test_deposit_reference_dedupes(pdb):
    meta = {"reference": "deposit:tx1:addr"}
    assert pdb.add_points("g", "mn2_balance", 1, "mn2_deposit", meta)["success"]
    assert pdb.add_points("g", "mn2_balance", 1, "mn2_deposit", meta).get("duplicate")
    assert pdb.get_money_balance("g") == 1

def test_wallet_route_ignores_phantom_session_uuid(monkeypatch):
    """Legacy routes put a random uuid in any visitor's session. That id must not hide the real account's balance."""
    from backend.routes import wallet_canonical_routes as wr

    app = Flask(__name__)
    app.secret_key = "t"
    app.add_url_rule("/api/wallet/balance", "wb", wr.wallet_balance, methods=["GET"])
    monkeypatch.setattr(wr, "wallet_payload", lambda uid, enrich: {"success": True, "user_id": uid, "mn2_balance": 1.0})
    real = {"realuser", "otheruser"}
    monkeypatch.setattr(wr, "_is_phantom_session_user", lambda uid: uid not in real)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = "3f1c-phantom-uuid"
    got = c.get("/api/wallet/balance?user_id=realuser&lite=1").get_json()
    assert got["user_id"] == "realuser" and got["user_mismatch"] is False
    # a real signed-in account still wins over a different requested id
    with c.session_transaction() as s:
        s["user_id"] = "otheruser"
    got = c.get("/api/wallet/balance?user_id=realuser&lite=1").get_json()
    assert got["user_id"] == "otheruser" and got["user_mismatch"] is True
