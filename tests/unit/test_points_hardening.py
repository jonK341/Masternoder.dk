"""Unified points hardening: durable idempotency, cross-process locks, atomic spend,
schema-aware SQL mirror, file-wins merge, authenticated routes, ledger fixes, read-only reconcile.

tests/unit/conftest.py replaces add_points/get_all_points with file-only copies for speed, so the real
methods are captured at import time (collection happens before that fixture runs) and put back here.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import sqlite3
import threading
import types

import pytest
from flask import Flask
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.services import unified_points_database as upd

_REAL_ADD = upd.UnifiedPointsDatabase.add_points
_REAL_GET_ALL = upd.UnifiedPointsDatabase.get_all_points

_FORK = mp.get_context("fork") if "fork" in mp.get_all_start_methods() else None
needs_fork = pytest.mark.skipif(_FORK is None, reason="needs fork")


@pytest.fixture
def pdb(tmp_path, monkeypatch):
    """A real (unpatched) points DB rooted in tmp_path with the SQL mirror switched off."""
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "add_points", _REAL_ADD)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "get_all_points", _REAL_GET_ALL)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "_mirror_to_sql", lambda *a, **k: None)
    # add_points pings the sync device, which boots the whole Flask app (~5s). Not under test here.
    fake_sync = types.ModuleType("backend.services.unified_points_sync")
    fake_sync.unified_points_sync_device = types.SimpleNamespace(record_points_activity=lambda *a, **k: None)
    monkeypatch.setitem(__import__("sys").modules, "backend.services.unified_points_sync", fake_sync)
    upd._IDEMPOTENCY_CACHE.clear()
    return upd.UnifiedPointsDatabase(base_dir=str(tmp_path))


def _balance(db, uid, key="mn2_balance"):
    return float((db._load_file_store(uid).get("systems") or {}).get(key, 0))


# ---- (2) durable idempotency, atomic write, locks -------------------------------------------

def test_durable_idempotency_survives_restart(pdb, tmp_path):
    meta = {"reference": "pay-1"}
    assert pdb.add_points("u1", "mn2_balance", 5, "t", meta)["success"]
    upd._IDEMPOTENCY_CACHE.clear()  # a restart or another worker has an empty cache
    again = upd.UnifiedPointsDatabase(base_dir=str(tmp_path)).add_points("u1", "mn2_balance", 5, "t", meta)
    assert again.get("duplicate") is True
    assert _balance(pdb, "u1") == 5
    assert "mn2_balance:pay-1" in pdb._load_file_store("u1")["refs"]


def test_non_money_type_ignores_reference(pdb):
    pdb.add_points("u1", "activity_points", 1, "t", {"reference": "x"})
    pdb.add_points("u1", "activity_points", 1, "t", {"reference": "x"})
    assert _balance(pdb, "u1", "activity_points") == 2


def test_durable_refs_are_bounded(pdb, monkeypatch):
    monkeypatch.setattr(upd, "_MAX_DURABLE_REFS", 5)
    for i in range(9):
        pdb.add_points("u1", "mn2_balance", 1, "t", {"reference": f"r{i}"})
    refs = pdb._load_file_store("u1")["refs"]
    assert len(refs) == 5 and "mn2_balance:r8" in refs and "mn2_balance:r0" not in refs


def test_atomic_write_unique_tmp_and_cleanup(tmp_path, monkeypatch):
    target = str(tmp_path / "x.json")
    upd.atomic_write_json(target, {"a": 1})
    assert json.load(open(target)) == {"a": 1}
    assert [n for n in os.listdir(tmp_path) if n.endswith(".tmp")] == []

    def boom(*a, **k):
        raise ValueError("disk")

    monkeypatch.setattr(upd.json, "dump", boom)
    with pytest.raises(ValueError):
        upd.atomic_write_json(target, {"a": 2})
    assert [n for n in os.listdir(tmp_path) if n.endswith(".tmp")] == []
    monkeypatch.undo()
    assert json.load(open(target)) == {"a": 1}


def _hammer(base_dir, n):
    db = upd.UnifiedPointsDatabase(base_dir=base_dir)
    for _ in range(n):
        db._award_points_file_fallback("shared", "activity_points", 1, "t", {})


@needs_fork
def test_no_lost_updates_across_processes(tmp_path):
    procs = [_FORK.Process(target=_hammer, args=(str(tmp_path), 25)) for _ in range(4)]
    [p.start() for p in procs]
    [p.join(60) for p in procs]
    assert all(p.exitcode == 0 for p in procs)
    db = upd.UnifiedPointsDatabase(base_dir=str(tmp_path))
    assert _balance(db, "shared", "activity_points") == 100


def test_flock_is_reentrant_in_a_thread(tmp_path):
    path = str(tmp_path / "l.lock")
    with upd._cross_process_lock(path):
        with upd._cross_process_lock(path):
            pass


# ---- (3) atomic spend_points -----------------------------------------------------------------

def test_spend_points_rejects_overdraw_and_bad_input(pdb):
    pdb.add_points("u1", "mn2_balance", 3, "t")
    res = pdb.spend_points("u1", "mn2_balance", 5, "buy")
    assert res["success"] is False and res["error"] == "insufficient_funds"
    assert res["balance"] == 3 and res["need"] == 5
    assert _balance(pdb, "u1") == 3
    assert pdb.spend_points("u1", "mn2_balance", -1)["success"] is False
    assert pdb.spend_points("u1", "xp_total", 1)["success"] is False
    ok = pdb.spend_points("u1", "mn2_balance", 2, "buy")
    assert ok["success"] and _balance(pdb, "u1") == 1


def test_concurrent_spends_never_overdraw_threads(pdb):
    pdb.add_points("u1", "mn2_balance", 10, "t")
    results = []

    def go():
        results.append(pdb.spend_points("u1", "mn2_balance", 1, "buy")["success"])

    threads = [threading.Thread(target=go) for _ in range(30)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(results) == 10 and _balance(pdb, "u1") == 0


def _spend_loop(base_dir, n, q):
    db = upd.UnifiedPointsDatabase(base_dir=base_dir)
    q.put(sum(1 for _ in range(n) if db._award_points_file_fallback(
        "u1", "mn2_balance", -1, "t", {}, _require_funds=True)["success"]))


@needs_fork
def test_concurrent_spends_never_overdraw_processes(tmp_path):
    db = upd.UnifiedPointsDatabase(base_dir=str(tmp_path))
    db._award_points_file_fallback("u1", "mn2_balance", 20, "t", {})
    q = _FORK.Queue()
    procs = [_FORK.Process(target=_spend_loop, args=(str(tmp_path), 15, q)) for _ in range(4)]
    [p.start() for p in procs]
    [p.join(60) for p in procs]
    assert sum(q.get() for _ in procs) == 20
    assert _balance(db, "u1") == 0


def test_spend_points_durable_reference(pdb):
    pdb.add_points("u1", "mn2_balance", 5, "t")
    assert pdb.spend_points("u1", "mn2_balance", 2, "buy", {"reference": "o1"})["success"]
    again = pdb.spend_points("u1", "mn2_balance", 2, "buy", {"reference": "o1"})
    assert again.get("duplicate") is True and _balance(pdb, "u1") == 3


def test_debit_mn2_uses_atomic_spend(pdb, tmp_path, monkeypatch):
    from backend.services import economy_engagement_service as eng
    from backend.services import mn2_ledger

    monkeypatch.setattr(upd, "unified_points_db", pdb)
    monkeypatch.setattr(mn2_ledger, "_data_dir", lambda: str(tmp_path / "data"))
    pdb.add_points("u1", "mn2_balance", 0.05, "t")
    short = eng.debit_mn2("u1", 0.1, source="economy_tip")
    assert short["ok"] is False and short["error"] == "insufficient_mn2"
    assert short["mn2_balance"] == pytest.approx(0.05) and short["need_mn2"] == pytest.approx(0.1)
    done = eng.debit_mn2("u1", 0.02, source="economy_tip")
    assert done["ok"] and done["debited_mn2"] == pytest.approx(0.02)
    assert _balance(pdb, "u1") == pytest.approx(0.03)
    assert [e["type"] for e in mn2_ledger._load_entries()] == ["economy_spend"]


# ---- (2) ledger append: locking + atomic write; (5) txid ------------------------------------

@pytest.fixture
def ledger(tmp_path, monkeypatch):
    from backend.services import mn2_ledger

    monkeypatch.setattr(mn2_ledger, "_data_dir", lambda: str(tmp_path / "data"))
    return mn2_ledger


def _append_many(n, tag):
    from backend.services import mn2_ledger

    for i in range(n):
        mn2_ledger.append_entry(f"{tag}", "deposit", 1.0, txid=f"{tag}-{i}")


@needs_fork
def test_ledger_concurrent_appends_keep_every_row(ledger):
    procs = [_FORK.Process(target=_append_many, args=(15, f"p{i}")) for i in range(4)]
    [p.start() for p in procs]
    [p.join(60) for p in procs]
    assert all(p.exitcode == 0 for p in procs)
    entries = ledger._load_entries()
    assert len(entries) == 60 and len({e["txid"] for e in entries}) == 60
    assert [n for n in os.listdir(ledger._data_dir()) if n.endswith(".tmp")] == []


def test_is_txid_processed_counts_chain_reward_payout(ledger):
    ledger.append_entry("u1", "chain_reward_payout", 0.01, txid="tx-reward")
    ledger.append_entry("u1", "stake", 5, txid="tx-stake")
    assert ledger.is_txid_processed("tx-reward") is True
    assert ledger.is_txid_processed("tx-stake") is False
    assert ledger.is_txid_processed("") is False


# ---- (1) schema-aware SQL mirror, file wins ---------------------------------------------------

_ORM_SNAP = "CREATE TABLE system_point_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, point_type TEXT, total FLOAT, snapshot_data TEXT, created_at TIMESTAMP)"
_LEGACY_SNAP = ("CREATE TABLE system_point_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, system_name TEXT, point_value FLOAT, "
                "previous_value FLOAT, delta FLOAT, snapshot_data TEXT, source TEXT, metadata TEXT, created_at TIMESTAMP, updated_at TIMESTAMP)")
_TXNS = ("CREATE TABLE point_transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, system_name TEXT, transaction_type TEXT, amount NUMERIC, "
         "balance_before NUMERIC, balance_after NUMERIC, source TEXT, reference_id TEXT, metadata TEXT, created_at TIMESTAMP)")
_LEVELS = "CREATE TABLE player_levels (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, level INT, total_xp INT, current_level_xp INT, xp_to_next_level INT)"


@pytest.fixture(params=["orm", "legacy"])
def sql_pdb(request, tmp_path, monkeypatch):
    import src.db.models as models
    from backend.services import points_ledger_sync_service as sync

    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with engine.begin() as c:
        for ddl in (_ORM_SNAP if request.param == "orm" else _LEGACY_SNAP, _TXNS, _LEVELS):
            c.execute(text(ddl))
    session = Session(engine)
    monkeypatch.setattr(models, "db", types.SimpleNamespace(session=session, engine=engine))
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "add_points", _REAL_ADD)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "get_all_points", _REAL_GET_ALL)
    upd.UnifiedPointsDatabase._ensured_player_levels = set()
    upd._IDEMPOTENCY_CACHE.clear()
    db = upd.UnifiedPointsDatabase(base_dir=str(tmp_path))
    yield db, session, request.param, sync
    session.close()


def _snap_rows(session, shape):
    col, val = ("point_type", "total") if shape == "orm" else ("system_name", "point_value")
    return session.execute(text(f"SELECT {col}, {val} FROM system_point_snapshots ORDER BY id")).fetchall()


def test_mirror_writes_snapshot_and_transaction_in_either_schema(sql_pdb):
    db, session, shape, _ = sql_pdb
    res = db.add_points("u1", "mn2_balance", 5, "reward", {"reference": "r1"})
    assert res["db"] == "ok"
    db.spend_points("u1", "mn2_balance", 2, "buy")
    rows = _snap_rows(session, shape)
    assert [(r[0], r[1]) for r in rows] == [("mn2_balance", 5.0), ("mn2_balance", 3.0)]
    tx = session.execute(text("SELECT transaction_type, amount, balance_before, balance_after, reference_id FROM point_transactions ORDER BY id")).fetchall()
    assert [t[0] for t in tx] == ["credit", "debit"]
    assert tx[0][4] == "r1" and tx[0][3] == 5.0 and tx[1][1] == -2.0 and tx[1][2] == 5.0 and tx[1][3] == 3.0


def test_sql_read_works_in_either_schema_and_file_wins(sql_pdb):
    db, session, shape, _ = sql_pdb
    db.add_points("u1", "mn2_balance", 5, "reward")
    assert db._points_payload_from_db("u1")["mn2_balance"] == 5.0
    db.spend_points("u1", "mn2_balance", 4, "buy")
    # an older, higher SQL snapshot (sync lag, or a failed mirror write) must not resurrect the spent balance
    col, val = ("point_type", "total") if shape == "orm" else ("system_name", "point_value")
    session.execute(text(f"INSERT INTO system_point_snapshots (user_id, {col}, {val}) VALUES ('u1','mn2_balance',99)"))
    session.commit()
    pts = db.get_all_points("u1")["points"]
    assert pts["mn2_balance"] == 1.0 and pts["systems"]["mn2_balance"] == 1.0


def test_sql_value_fills_keys_missing_from_file(sql_pdb):
    db, session, shape, _ = sql_pdb
    col, val = ("point_type", "total") if shape == "orm" else ("system_name", "point_value")
    session.execute(text(f"INSERT INTO system_point_snapshots (user_id, {col}, {val}) VALUES ('u2','battle_points',7)"))
    session.commit()
    db.add_points("u2", "activity_points", 1, "t")
    pts = db.get_all_points("u2")["points"]
    assert pts["battle_points"] == 7.0 and pts["activity_points"] == 1.0


def test_merge_keeps_max_for_xp_and_file_for_money(pdb):
    file_pts = {"xp_total": 10, "level": 1, "mn2_balance": 1.0, "systems": {"mn2_balance": 1.0}}
    db_pts = {"xp_total": 50, "level": 2, "mn2_balance": 9.0, "systems": {"mn2_balance": 9.0, "x": 3.0}}
    out = pdb._merge_points_payloads(file_pts, db_pts)  # legacy call without file_keys
    assert out["xp_total"] == 50 and out["level"] == 2 and out["mn2_balance"] == 1.0
    out = pdb._merge_points_payloads(file_pts, db_pts, file_keys={"mn2_balance"})
    assert out["mn2_balance"] == 1.0 and out["systems"]["x"] == 3.0
    assert out["crypto_points"] == 1.0


# ---- (4) routes ---------------------------------------------------------------------------------

@pytest.fixture
def client(pdb, monkeypatch):
    from backend.routes import missing_endpoints_routes as mer
    from backend.routes import points_routes as pr
    from backend.services import points_api_auth as auth

    monkeypatch.setattr(pr, "unified_points_db", pdb)
    monkeypatch.setattr(upd, "unified_points_db", pdb)
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(pr.points_bp)
    app.register_blueprint(mer.missing_endpoints_bp)
    state = {"uid": "alice"}
    monkeypatch.setattr(auth, "session_uid", lambda: state["uid"])
    for k in ("DISCORD_OPS_SECRET", "MN2_SCAN_SECRET", "ADMIN_OPS_SECRET"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("MN2_OPS_SECRET", "test-ops-secret")
    return app.test_client(), state, pdb


def test_points_add_requires_session_or_ops(client):
    c, state, db = client
    state["uid"] = ""
    r = c.post("/api/points/add", json={"user_id": "alice", "point_type": "activity_points", "amount": 5})
    assert r.status_code == 401 and _balance(db, "alice", "activity_points") == 0
    bad = c.post("/api/points/add", json={"user_id": "alice", "point_type": "activity_points", "amount": 5},
                 headers={"X-Ops-Secret": "wrong"})
    assert bad.status_code == 401


def test_points_add_session_user_only_for_self(client):
    c, state, db = client
    ok = c.post("/api/points/add", json={"point_type": "activity_points", "amount": 5})
    assert ok.status_code == 200 and _balance(db, "alice", "activity_points") == 5
    other = c.post("/api/points/add", json={"user_id": "bob", "point_type": "activity_points", "amount": 5})
    assert other.status_code == 403 and _balance(db, "bob", "activity_points") == 0


@pytest.mark.parametrize("amount", [-5, 0, "abc", "nan", "inf"])
def test_points_add_rejects_bad_amounts(client, amount):
    c, _, db = client
    r = c.post("/api/points/add", json={"point_type": "activity_points", "amount": amount})
    assert r.status_code == 400 and _balance(db, "alice", "activity_points") == 0


@pytest.mark.parametrize("ptype", ["mn2_balance", "coins", "credits", "crypto_points", "casino_fiat_balance",
                                   "mn2_staked", "shop_balance", "MN2_Balance", "my_mn2_thing", "usd_wallet"])
def test_points_add_rejects_money_and_crypto_types_even_for_ops(client, ptype):
    c, _, db = client
    assert c.post("/api/points/add", json={"point_type": ptype, "amount": 1}).status_code == 400
    r = c.post("/api/points/add", json={"user_id": "alice", "point_type": ptype, "amount": 1},
               headers={"X-Ops-Secret": "test-ops-secret"})
    assert r.status_code == 400 and r.get_json()["error"] == "point_type_not_allowed"
    assert db._load_file_store("alice") == {}


def test_points_add_ops_can_grant_noncash_to_named_user(client):
    c, _, db = client
    h = {"X-Ops-Secret": "test-ops-secret"}
    assert c.post("/api/points/add", json={"point_type": "activity_points", "amount": 1}, headers=h).status_code == 400
    r = c.post("/api/points/add", json={"user_id": "bob", "point_type": "activity_points", "amount": 3}, headers=h)
    assert r.status_code == 200 and _balance(db, "bob", "activity_points") == 3


def test_stats_activity_requires_session_and_reads_own_record(client):
    c, state, db = client
    db.add_points("alice", "activity_points", 4, "t")
    db.add_points("alice", "battle_points", 2, "t")
    db.add_points("alice", "xp_total", 1500, "t")
    db.add_points("bob", "activity_points", 99, "t")
    state["uid"] = ""
    assert c.get("/api/stats/activity?user_id=alice").status_code == 401
    state["uid"] = "alice"
    assert c.get("/api/stats/activity?user_id=bob").status_code == 403
    body = c.get("/api/stats/activity?user_id=alice").get_json()
    assert body["user_id"] == "alice" and body["level"] == 2 and body["xp_total"] == 1500
    assert body["updated_at"]
    assert body["activity"] == [{"type": "activity_points", "value": 4.0}, {"type": "battle_points", "value": 2.0}]
    assert c.get("/api/stats/activity").get_json()["user_id"] == "alice"


def test_safe_points_snapshot_reads_nested_points(monkeypatch, pdb):
    from backend.routes import missing_endpoints_routes as mer

    monkeypatch.setattr(upd, "unified_points_db", pdb)
    monkeypatch.setattr(pdb, "_load_file_store", lambda uid: {})
    monkeypatch.setattr(pdb, "get_all_points", lambda uid: {
        "success": True, "points": {"level": 4, "xp_total": 3500, "systems": {"a": 1.0}}})
    snap = mer._safe_points_snapshot("u9")
    assert snap["level"] == 4 and snap["xp_total"] == 3500 and snap["systems"] == {"a": 1.0}


# ---- read-only reconcile ----------------------------------------------------------------------

def test_reconcile_is_read_only_and_reports_findings(tmp_path):
    from backend.services.points_reconcile import reconcile

    pdir = tmp_path / "pts"
    pdir.mkdir()
    (pdir / "double.json").write_text(json.dumps({"systems": {"mn2_balance": 0.02}}))
    (pdir / "synced.json").write_text(json.dumps({"systems": {"mn2_balance": 2.0, "coins": 5}}))
    ledger = tmp_path / "mn2_ledger.json"
    ledger.write_text(json.dumps({"entries": [
        {"user_id": "double", "type": "chain_reward_payout", "amount": 0.01, "txid": "T" * 20},
        {"user_id": "double", "type": "deposit", "amount": 0.01, "txid": "T" * 20},
        {"user_id": "lost", "type": "paypal_mn2_pack", "amount": 5.0, "txid": None},
        {"user_id": "stakerr", "type": "stake", "amount": 1000.0},
        {"user_id": "synced", "type": "deposit", "amount": 2.0, "txid": "A"},
    ]}))
    dbp = tmp_path / "database.db"
    con = sqlite3.connect(dbp)
    con.execute("CREATE TABLE user_points (id INTEGER PRIMARY KEY, user_id TEXT, point_type TEXT, amount REAL)")
    con.executemany("INSERT INTO user_points (user_id, point_type, amount) VALUES (?,?,?)",
                    [("synced", "mn2_balance", 2.0), ("synced", "coins", 4.0), ("ghost", "coins", 1.0)])
    con.commit()
    con.close()
    before = {p: (os.path.getmtime(p), os.path.getsize(p)) for p in (ledger, dbp)}

    out = reconcile(str(pdir), str(ledger), str(dbp), mask=False)
    assert out["read_only"] is True
    assert [d["user"] for d in out["double_credits"]] == ["double"]
    assert [r["user"] for r in out["ledger_inflow_without_points_balance"]] == ["lost"]
    assert out["points_file_vs_user_points"] == [
        {"user": "synced", "type": "coins", "points_file": 5.0, "user_points": 4.0}]
    assert out["user_points_without_points_file"] == ["ghost"]
    assert before == {p: (os.path.getmtime(p), os.path.getsize(p)) for p in (ledger, dbp)}
    assert not any(n.endswith(("-wal", "-journal")) for n in os.listdir(tmp_path))
    masked = reconcile(str(pdir), str(ledger), str(dbp), mask=True)
    assert "double" not in json.dumps(masked["double_credits"])


def test_reconcile_script_has_no_write_mode(tmp_path, capsys):
    import importlib.util

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    spec = importlib.util.spec_from_file_location("points_ledger_reconcile", os.path.join(root, "scripts", "points_ledger_reconcile.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with pytest.raises(SystemExit):
        mod.main(["--apply"])
    (tmp_path / "pts").mkdir()
    assert mod.main(["--points-dir", str(tmp_path / "pts"), "--ledger", str(tmp_path / "none.json"),
                     "--db", str(tmp_path / "none.db"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["read_only"] is True
