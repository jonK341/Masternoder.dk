"""Wallet follow-ups: guarded public points routes, atomic idempotent transfer, retryable refusals, page wiring."""
from __future__ import annotations

import os
import shutil
import subprocess
import types

import pytest
from flask import Flask, g, jsonify

from backend.services import points_api_auth as auth
from backend.services import unified_points_database as upd

_REAL_ADD = upd.UnifiedPointsDatabase.add_points
_REAL_GET_ALL = upd.UnifiedPointsDatabase.get_all_points
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def pdb(tmp_path, monkeypatch):
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "add_points", _REAL_ADD)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "get_all_points", _REAL_GET_ALL)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "_mirror_to_sql", lambda *a, **k: None)
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "_sql_seed_value", lambda self, u, p: 0.0)
    fake_sync = types.ModuleType("backend.services.unified_points_sync")
    fake_sync.unified_points_sync_device = types.SimpleNamespace(record_points_activity=lambda *a, **k: None)
    monkeypatch.setitem(__import__("sys").modules, "backend.services.unified_points_sync", fake_sync)
    upd._IDEMPOTENCY_CACHE.clear()
    return upd.UnifiedPointsDatabase(base_dir=str(tmp_path))


def _bal(db, uid, pt="battle_points"):
    return db.get_money_balance(uid, pt, allow_sql=False)


# ---- transfer ---------------------------------------------------------------------------------

def test_transfer_moves_points_once_per_reference(pdb):
    pdb.add_points("alice", "battle_points", 10, "t")
    r1 = pdb.transfer_points("alice", "bob", "battle_points", 4, "gift", {"reference": "t-1"})
    r2 = pdb.transfer_points("alice", "bob", "battle_points", 4, "gift", {"reference": "t-1"})
    assert r1["success"] and not r1["duplicate"]
    assert r2["success"] and r2["duplicate"]
    assert _bal(pdb, "alice") == 6 and _bal(pdb, "bob") == 4


def test_transfer_survives_restart_between_calls(pdb, tmp_path):
    pdb.add_points("alice", "battle_points", 10, "t")
    assert pdb.transfer_points("alice", "bob", "battle_points", 3, "x", {"reference": "r9"})["success"]
    upd._IDEMPOTENCY_CACHE.clear()  # restart / another worker
    again = pdb.transfer_points("alice", "bob", "battle_points", 3, "x", {"reference": "r9"})
    assert again["duplicate"] is True
    assert _bal(pdb, "alice") == 7 and _bal(pdb, "bob") == 3


def test_transfer_refuses_bad_input(pdb):
    pdb.add_points("alice", "battle_points", 5, "t")
    assert pdb.transfer_points("alice", "bob", "battle_points", 9, "x", {"reference": "a"})["error"] == "insufficient_funds"
    assert pdb.transfer_points("alice", "bob", "battle_points", 1, "x", {})["error"] == "reference_required"
    assert pdb.transfer_points("alice", "alice", "battle_points", 1, "x", {"reference": "b"})["error"] == "cannot_transfer_to_self"
    for pt in ("mn2_balance", "coins", "credits", "xp_total", "mn2_staked"):
        assert pdb.transfer_points("alice", "bob", pt, 1, "x", {"reference": "c"})["error"] == "point_type_not_allowed"
    assert pdb.transfer_points("alice", "bob", "battle_points", -1, "x", {"reference": "d"})["success"] is False
    assert _bal(pdb, "alice") == 5 and _bal(pdb, "bob") == 0


def test_transfer_refunds_sender_when_credit_fails(pdb, monkeypatch):
    pdb.add_points("alice", "battle_points", 5, "t")
    real = pdb.add_points

    def flaky(uid, pt, amt, source="system", metadata=None):
        if source == "transfer_in":
            return {"success": False, "error": "boom"}
        return real(uid, pt, amt, source, metadata)

    monkeypatch.setattr(pdb, "add_points", flaky)
    res = pdb.transfer_points("alice", "bob", "battle_points", 2, "x", {"reference": "f1"})
    assert res["error"] == "credit_failed_refunded"
    assert _bal(pdb, "alice") == 5 and _bal(pdb, "bob") == 0


def test_refused_spend_stays_retryable(pdb):
    meta = {"reference": "buy-1"}
    first = pdb.spend_points("zed", "coins", 5, "shop", meta)
    assert first["success"] is False and first["error"] == "insufficient_funds"
    pdb.add_points("zed", "coins", 10, "t")
    second = pdb.spend_points("zed", "coins", 5, "shop", meta)
    assert second["success"] and not second.get("duplicate")
    assert pdb.get_money_balance("zed", "coins") == 5


def test_batch_rejects_money_and_applies_atomically_valid(pdb):
    bad = pdb.add_points_batch("u", [{"point_type": "quest_points", "amount": 1}, {"point_type": "coins", "amount": 5}])
    assert bad["success"] is False and _bal(pdb, "u", "quest_points") == 0
    ok = pdb.add_points_batch("u", [{"point_type": "quest_points", "amount": 2}, {"point_type": "battle_points", "amount": 3}])
    assert ok["success"] and _bal(pdb, "u", "quest_points") == 2


# ---- auth ---------------------------------------------------------------------------------------

def _app():
    app = Flask(__name__)

    @app.route("/x", methods=["POST"])
    @auth.require_points_caller
    def x():
        return jsonify({"user": g.points_user})

    return app


def test_require_points_caller(monkeypatch):
    c = _app().test_client()
    monkeypatch.setattr(auth, "session_uid", lambda: "")
    monkeypatch.setattr(auth, "ops_authorized", lambda req: False)
    assert c.post("/x", json={}).status_code == 401
    monkeypatch.setattr(auth, "session_uid", lambda: "alice")
    assert c.post("/x", json={}).get_json() == {"user": "alice"}
    assert c.post("/x", json={"user_id": "bob"}).status_code == 403
    assert c.post("/x?user_id=bob", json={}).status_code == 403
    monkeypatch.setattr(auth, "ops_authorized", lambda req: True)
    assert c.post("/x", json={"user_id": "bob"}).get_json() == {"user": "bob"}
    assert c.post("/x", json={}).status_code == 400


def test_transfer_route(pdb, monkeypatch):
    from backend.routes import unified_points as up

    monkeypatch.setattr(up, "unified_points_db", pdb)
    monkeypatch.setattr(up, "rate_limit", lambda: (lambda f: f), raising=False)
    app = Flask(__name__)
    app.secret_key = "t"
    app.add_url_rule("/api/points/transfer", "t", up.transfer_points.__wrapped__ if hasattr(up.transfer_points, "__wrapped__") else up.transfer_points, methods=["POST"])
    c = app.test_client()
    pdb.add_points("alice", "battle_points", 10, "t")
    monkeypatch.setattr(auth, "ops_authorized", lambda req: False)
    monkeypatch.setattr(auth, "session_uid", lambda: "")
    body = {"to_user_id": "bob", "point_type": "battle_points", "amount": 3, "reference": "k1"}
    assert c.post("/api/points/transfer", json=body).status_code == 401
    monkeypatch.setattr(auth, "session_uid", lambda: "alice")
    assert c.post("/api/points/transfer", json={**body, "from_user_id": "mallory"}).status_code == 403
    assert c.post("/api/points/transfer", json={**body, "point_type": "mn2_balance"}).status_code == 400
    assert c.post("/api/points/transfer", json={**body, "reference": ""}).status_code == 400
    ok = c.post("/api/points/transfer", json=body)
    again = c.post("/api/points/transfer", json=body)
    assert ok.status_code == 200 and again.get_json()["duplicate"] is True
    assert _bal(pdb, "alice") == 7 and _bal(pdb, "bob") == 3


# ---- page wiring --------------------------------------------------------------------------------

WALLET_PAGES = [
    "profile", "shop", "exchange", "casino", "economy", "nft", "wallets", "lab", "command-center", "ops",
]


@pytest.mark.parametrize("page", WALLET_PAGES)
def test_wallet_pages_load_shared_module(page):
    with open(os.path.join(ROOT, page, "index.html"), encoding="utf-8") as fh:
        assert "mn2-wallet-core.js" in fh.read()


def test_no_widget_formats_mn2_on_its_own():
    """The per-page widgets format MN2 through MnWallet (the toFixed fallbacks only run when it is absent)."""
    checks = {
        "static/js/profile-mn2-wallet.js": "MnWallet",
        "static/js/command-center-hub.js": "MnWallet",
        "static/js/casino.js": "MnWallet",
        "static/js/economy-machine.js": "MnWallet",
        "static/js/shop-profile-manager.js": "MnWallet",
        "static/js/ops-console.js": "MnWallet",
        "static/js/lab-hub-v2.js": "MnWallet",
        "static/js/profile-hub.js": "MnWallet",
        "static/js/mn2-micro-tx.js": "MnWallet",
    }
    for rel, needle in checks.items():
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            assert needle in fh.read(), rel
    with open(os.path.join(ROOT, "static/js/lab-hub-v2.js"), encoding="utf-8") as fh:
        assert "mn2R.balance != null ? mn2R.balance : (mn2R.available" not in fh.read()  # read the wrong field before


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_wallet_core_formats_like_the_server():
    from backend.services.wallet_canonical import fmt_coins, fmt_mn2

    script = (
        "global.window = global; global.document = undefined; global.localStorage = {getItem(){return ''}};"
        "global.fetch = undefined; require(%r);"
        "const f = window.MnWallet.fmt;"
        "console.log(JSON.stringify([f.mn2(1234.56789012), f.mn2Full(1234.56789012), f.coins(1500.4), f.mn2(-12.5), f.mn2(0)]));"
    ) % os.path.join(ROOT, "static/js/mn2-wallet-core.js")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    import json

    assert json.loads(out.stdout) == [
        fmt_mn2(1234.56789012), fmt_mn2(1234.56789012, 8), fmt_coins(1500.4), fmt_mn2(-12.5), fmt_mn2(0),
    ]

def test_batch_route_refuses_money_like_types(pdb, monkeypatch):
    """/api/points/batch uses the same blocker as /api/points/add (credits, crypto_points, *_balance ...)."""
    from backend.routes import unified_points as up

    monkeypatch.setattr(up, "unified_points_db", pdb)
    app = Flask(__name__)
    app.secret_key = "t"
    view = up.add_points_batch.__wrapped__ if hasattr(up.add_points_batch, "__wrapped__") else up.add_points_batch
    app.add_url_rule("/api/points/batch", "b", view, methods=["POST"])
    c = app.test_client()
    monkeypatch.setattr(auth, "ops_authorized", lambda req: False)
    monkeypatch.setattr(auth, "session_uid", lambda: "alice")
    for pt in ("credits", "crypto_points", "bonus_token", "wallet_points"):
        r = c.post("/api/points/batch", json={"points_batch": [{"point_type": "quest_points", "amount": 1}, {"point_type": pt, "amount": 5}]})
        assert r.status_code == 400 and r.get_json()["error"] == "point_type_not_allowed"
    assert _bal(pdb, "alice", "quest_points") == 0
    ok = c.post("/api/points/batch", json={"points_batch": [{"point_type": "quest_points", "amount": 2}]})
    assert ok.status_code == 200 and _bal(pdb, "alice", "quest_points") == 2
