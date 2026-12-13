"""Exchange hardening: atomic money paths, deposit attribution, session auth on money routes,
public feed anonymisation, price-feed guard.

Everything runs against tmp_path copies of the exchange data; nothing touches data/ or the network.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

pytestmark = pytest.mark.usefixtures("paper_exchange_liquidity")

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def ex(tmp_path, monkeypatch):
    from backend.services import crypto_exchange_service as svc
    from backend.services import unified_points_database as upd

    data = tmp_path / "crypto_exchange"
    (data / "wallets").mkdir(parents=True)
    cfg = tmp_path / "crypto_exchange_config.json"
    cfg.write_text(open(os.path.join(_REPO, "data", "crypto_exchange_config.json"), encoding="utf-8").read(), encoding="utf-8")

    monkeypatch.setattr(svc, "_BASE", str(tmp_path))
    monkeypatch.setattr(svc, "_CONFIG_PATH", str(cfg))
    monkeypatch.setattr(svc, "_DATA_DIR", str(data))
    monkeypatch.setattr(svc, "_WALLETS_DIR", str(data / "wallets"))
    for name, fname in (
        ("_ORDERS_PATH", "orders.json"), ("_TRADES_PATH", "trades.jsonl"), ("_TAX_PATH", "tax_ledger.jsonl"),
        ("_BONUS_PATH", "bonus_claims.json"), ("_TREASURY_PATH", "fee_treasury.json"),
        ("_PRICE_CACHE_PATH", "price_cache.json"), ("_AUDIT_PATH", "audit_log.jsonl"),
        ("_PAYPAL_CRYPTO_ORDERS_PATH", "paypal_crypto_orders.json"), ("_PAYPAL_MN2_ORDERS_PATH", "paypal_mn2_orders.json"),
    ):
        monkeypatch.setattr(svc, name, str(data / fname))
    monkeypatch.setattr(svc, "_mn2_usd", lambda: 0.05)
    monkeypatch.setattr("backend.services.activity_events_service.emit", lambda *a, **k: {"success": True})

    db = upd.UnifiedPointsDatabase(base_dir=str(tmp_path))
    monkeypatch.setattr(upd, "unified_points_db", db)
    # spend_points pings the sync device / SQL mirror after the file write; neither is under test here.
    monkeypatch.setattr(upd.UnifiedPointsDatabase, "_after_file_write", lambda *a, **k: None)
    upd._IDEMPOTENCY_CACHE.clear()
    svc._points_db = db
    return svc


def _mn2(ex, uid):
    return float(ex._points_db.get_all_points(uid)["points"].get("mn2_balance") or 0)


def _fund(ex, uid, mn2=0.0, **coins):
    if mn2:
        ex._points_db.add_points(uid, "mn2_balance", mn2, source="test")
    for sym, amt in coins.items():
        ex._adjust_balance(uid, sym, amt)


def _bal(ex, uid, sym):
    return ex._get_balance(uid, sym)


# ---- amounts, rounding --------------------------------------------------------------------

@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, 0, "abc", None])
def test_quote_and_swap_reject_bad_amounts(ex, bad):
    _fund(ex, "u1", mn2=1000)
    assert ex.quote_swap("u1", "XRP", "buy", bad, "MN2")["success"] is False
    res = ex.execute_swap("u1", "q", "XRP", "buy", bad, "MN2")
    assert res["success"] is False
    assert _mn2(ex, "u1") == 1000
    assert _bal(ex, "u1", "XRP") == 0


def test_rounding_never_favours_trader(ex, monkeypatch):
    monkeypatch.setattr(ex, "_price_in_quote", lambda s, q, cfg=None: 1e-9)
    buy = ex.quote_swap("u1", "XRP", "buy", 1, "MN2")
    assert buy["success"] and buy["quote_cost"] >= 1e-8  # cost rounds up, never to 0
    sell = ex.quote_swap("u1", "XRP", "sell", 1, "MN2")
    assert sell == {"success": False, "error": "amount_too_small"}  # proceeds would round down to 0


def test_swap_buy_and_sell_move_exact_amounts(ex):
    _fund(ex, "u1", mn2=1000)
    q = ex.quote_swap("u1", "XRP", "buy", 2, "MN2")
    res = ex.execute_swap("u1", q["quote_id"], "XRP", "buy", 2, "MN2")
    assert res["success"], res
    assert _bal(ex, "u1", "XRP") == pytest.approx(2)
    assert _mn2(ex, "u1") == pytest.approx(1000 - q["quote_cost"])
    s = ex.quote_swap("u1", "XRP", "sell", 2, "MN2")
    assert ex.execute_swap("u1", s["quote_id"], "XRP", "sell", 2, "MN2")["success"]
    assert _bal(ex, "u1", "XRP") == 0
    assert _mn2(ex, "u1") == pytest.approx(1000 - q["quote_cost"] + s["quote_received"])


def test_swap_insufficient_funds_changes_nothing(ex):
    _fund(ex, "u1", mn2=1)
    res = ex.execute_swap("u1", "q1", "XRP", "buy", 5, "MN2")
    assert res == {"success": False, "error": "insufficient_mn2"}
    assert _mn2(ex, "u1") == 1 and _bal(ex, "u1", "XRP") == 0
    assert ex.execute_swap("u1", "q2", "XRP", "sell", 1, "MN2")["error"] == "insufficient_xrp"


def test_swap_quote_id_is_idempotent(ex):
    _fund(ex, "u1", mn2=1000)
    first = ex.execute_swap("u1", "same-quote", "XRP", "buy", 1, "MN2")
    again = ex.execute_swap("u1", "same-quote", "XRP", "buy", 1, "MN2")
    assert first["success"] and again["success"] and again.get("duplicate") is True
    assert _bal(ex, "u1", "XRP") == pytest.approx(1)
    assert again["trade"]["trade_id"] == first["trade"]["trade_id"]


def test_swap_rolls_back_when_a_later_leg_fails(ex, monkeypatch):
    import backend.services.exchange_mn2_pool_service as pool

    _fund(ex, "u1", mn2=1000)
    monkeypatch.setattr(pool, "apply_pool_leg", lambda *a, **k: {"success": False, "error": "pool_boom"})
    res = ex.execute_swap("u1", "q-rb", "XRP", "buy", 1, "MN2")
    assert res["success"] is False and res["error"] == "pool_boom"
    assert _mn2(ex, "u1") == pytest.approx(1000)
    assert _bal(ex, "u1", "XRP") == 0
    # the failed attempt must not burn the quote id
    monkeypatch.undo()


def test_concurrent_sells_cannot_overdraw(ex):
    _fund(ex, "u1", XRP=3)
    results = []

    def sell():
        results.append(ex.execute_swap("u1", "", "XRP", "sell", 1, "MN2")["success"])

    threads = [threading.Thread(target=sell) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(results) == 3
    assert _bal(ex, "u1", "XRP") == 0


def test_concurrent_mn2_buys_cannot_overdraw(ex):
    cost = ex.quote_swap("u1", "XRP", "buy", 1, "MN2")["quote_cost"]
    _fund(ex, "u1", mn2=cost * 1.5)
    results = []
    threads = [threading.Thread(target=lambda: results.append(ex.execute_swap("u1", "", "XRP", "buy", 1, "MN2")["success"])) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(results) == 1
    assert _mn2(ex, "u1") >= 0
    assert _bal(ex, "u1", "XRP") == pytest.approx(1)


# ---- wallet file safety ---------------------------------------------------------------------

def test_corrupt_wallet_is_never_overwritten(ex):
    path = ex._wallet_path("u1")
    open(path, "w").write("{not json")
    assert ex.get_wallet("u1")["success"] is False
    with pytest.raises(RuntimeError):
        ex._adjust_balance("u1", "XRP", 1)
    assert open(path).read() == "{not json"


def test_concurrent_adjusts_do_not_lose_updates(ex):
    threads = [threading.Thread(target=lambda: [ex._adjust_balance("u1", "XRP", 1) for _ in range(10)]) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert _bal(ex, "u1", "XRP") == 60
    assert [n for n in os.listdir(os.path.dirname(ex._wallet_path("u1"))) if n.endswith(".tmp")] == []


def test_rolling_volume_decays(ex):
    ex._add_volume("u1", 100)
    path = ex._wallet_path("u1")
    data = json.load(open(path))
    data["volume_events"] = [[time.time() - 31 * 86400, 900.0], [time.time(), 100.0]]
    json.dump(data, open(path, "w"))
    assert ex._wallet_volume_30d("u1") == 100.0


# ---- limit orders ---------------------------------------------------------------------------

def test_limit_order_fills_at_maker_price_and_refunds_improvement(ex):
    _fund(ex, "seller", XRP=10)
    _fund(ex, "buyer", mn2=1000)
    ask = ex.create_limit_order("seller", "XRP", "sell", 10, 20.0, "MN2")
    assert ask["success"]
    bid = ex.create_limit_order("buyer", "XRP", "buy", 10, 25.0, "MN2")
    assert bid["success"]
    assert _bal(ex, "buyer", "XRP") == pytest.approx(10)
    # buyer pays the maker price (20), not the 25 it locked
    assert _mn2(ex, "buyer") == pytest.approx(1000 - 10 * 20.0)
    assert _mn2(ex, "seller") == pytest.approx(10 * 20.0 * (1 - ex._fee_bps("buy", True, ex.load_config(), "buyer") / 10000), rel=1e-6)
    assert ex.list_orders()["orders"] == []


def test_no_self_trade(ex):
    _fund(ex, "u1", mn2=1000, XRP=5)
    assert ex.create_limit_order("u1", "XRP", "sell", 5, 10.0, "MN2")["success"]
    bid = ex.create_limit_order("u1", "XRP", "buy", 5, 10.0, "MN2")
    assert bid["order"]["status"] == "open" and bid["order"]["remaining"] == 5
    assert ex.list_trades()["trades"] == []


def test_mn2_symbol_order_lock_and_cancel_use_points_store(ex):
    _fund(ex, "u1", mn2=100)
    res = ex.create_limit_order("u1", "MN2", "sell", 40, 0.02, "USDT")
    assert res["success"], res
    assert _mn2(ex, "u1") == pytest.approx(60)
    ex.cancel_order("u1", res["order"]["order_id"])
    assert _mn2(ex, "u1") == pytest.approx(100)
    assert _bal(ex, "u1", "MN2") == 0  # nothing leaked into the wallet-file MN2 slot


def test_cancel_twice_refunds_once_and_only_owner(ex):
    _fund(ex, "u1", mn2=1000)
    oid = ex.create_limit_order("u1", "XRP", "buy", 5, 10.0, "MN2")["order"]["order_id"]
    assert _mn2(ex, "u1") == pytest.approx(950)
    assert ex.cancel_order("u2", oid)["error"] == "not_owner"
    assert ex.cancel_order("u1", oid)["success"]
    assert ex.cancel_order("u1", oid)["error"] == "order_not_found"
    assert _mn2(ex, "u1") == pytest.approx(1000)


@pytest.mark.parametrize("amount,price", [(float("nan"), 1), (1, float("inf")), (-1, 1), (1, 0), (0.0001, 1)])
def test_limit_order_validation(ex, amount, price):
    _fund(ex, "u1", mn2=1000, XRP=10)
    assert ex.create_limit_order("u1", "XRP", "buy", amount, price, "MN2")["success"] is False
    assert _mn2(ex, "u1") == 1000


def test_open_order_cap(ex, monkeypatch):
    monkeypatch.setattr(ex, "_MAX_OPEN_ORDERS_PER_USER", 2)
    _fund(ex, "u1", mn2=1000)
    assert ex.create_limit_order("u1", "XRP", "buy", 1, 1.0, "MN2")["success"]
    assert ex.create_limit_order("u1", "XRP", "buy", 1, 1.0, "MN2")["success"]
    assert ex.create_limit_order("u1", "XRP", "buy", 1, 1.0, "MN2")["error"] == "too_many_open_orders"


def test_public_feeds_hide_account_ids_and_sort_by_price(ex):
    _fund(ex, "seller", XRP=10, mn2=0)
    _fund(ex, "buyer", mn2=1000)
    ex.create_limit_order("seller", "XRP", "sell", 2, 30.0, "MN2")
    ex.create_limit_order("seller", "XRP", "sell", 2, 20.0, "MN2")
    ex.create_limit_order("buyer", "XRP", "buy", 1, 15.0, "MN2")
    pub = ex.list_orders(public=True, viewer="buyer")["orders"]
    assert all("user_id" not in o and "lock_ref" not in o for o in pub)
    assert [o["limit_price"] for o in pub if o["side"] == "sell"] == [20.0, 30.0]
    assert [o["mine"] for o in pub if o["side"] == "buy"] == [True]
    assert ex.list_orders(viewer="buyer", mine_only=True)["orders"][0]["user_id"] == "buyer"
    assert ex.list_orders(limit="garbage")["success"] is True
    ex.create_limit_order("buyer", "XRP", "buy", 1, 20.0, "MN2")  # trades against seller
    trades = ex.list_trades(public=True, viewer="buyer")["trades"]
    assert trades and all(t["buyer"].startswith("u_") and t["seller"].startswith("u_") for t in trades)
    assert '"buyer": "buyer"' not in json.dumps(trades) and '"seller": "seller"' not in json.dumps(trades)
    assert trades[0]["mine"] is True


# ---- bonus and staking ----------------------------------------------------------------------

def test_welcome_bonus_pays_once_even_in_parallel(ex):
    terms = ex.load_config()["lawful_bonus"]["terms_version"]
    results = []
    threads = [threading.Thread(target=lambda: results.append(ex.claim_welcome_bonus("u1", terms, True))) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(1 for r in results if r["success"]) == 1
    assert _mn2(ex, "u1") == pytest.approx(ex.load_config()["lawful_bonus"]["mn2_amount"])


def test_staking_claim_credits_reward_once_per_day(ex):
    cfg = ex.load_config()
    sym = next(a["symbol"] for a in cfg["assets"] if int(a.get("staking_apy_bps") or 0) > 0 and a["symbol"] != "MN2")
    _fund(ex, "u1", **{sym: 100})
    res = ex.claim_staking_rewards("u1", sym)
    assert res["success"], res
    assert _bal(ex, "u1", sym) == pytest.approx(100 + res["reward"])  # the reward is not lost
    assert ex.claim_staking_rewards("u1", sym)["error"] == "claim_once_per_day"


# ---- price feed -----------------------------------------------------------------------------

def test_stale_price_cache_blocks_non_stable_swaps(ex):
    _fund(ex, "u1", mn2=1000)
    json.dump({"XRP": 1.0}, open(ex._PRICE_CACHE_PATH, "w"))
    old = time.time() - 8 * 3600
    os.utime(ex._PRICE_CACHE_PATH, (old, old))
    assert ex.quote_swap("u1", "XRP", "buy", 1, "MN2")["error"] == "price_feed_stale"
    assert ex.get_all_tickers()["price_feed"]["stale"] is True
    now = time.time()
    os.utime(ex._PRICE_CACHE_PATH, (now, now))
    assert ex.quote_swap("u1", "XRP", "buy", 1, "MN2")["success"] is True


def test_live_price_refresh_merges_instead_of_overwriting(ex, monkeypatch):
    from backend.services import exchange_live_price_service as live

    json.dump({"ETH": 0.5, "XRP": 0.9}, open(ex._PRICE_CACHE_PATH, "w"))
    monkeypatch.setattr(live, "ex", ex)
    live._update_price_drift({"XRP": ex._asset_map()["XRP"]["base_price_usd"] * 1.1})
    cache = json.load(open(ex._PRICE_CACHE_PATH))
    assert cache["ETH"] == 0.5 and cache["XRP"] == pytest.approx(1.1)


def test_ticker_volume_comes_from_trades(ex):
    _fund(ex, "u1", mn2=1000)
    assert ex.execute_swap("u1", "", "XRP", "buy", 2, "MN2")["success"]
    tick = [t for t in ex.get_all_tickers()["tickers"] if t["symbol"] == "XRP"][0]
    assert tick["volume_24h_usd"] > 0


# ---- deposits -------------------------------------------------------------------------------

@pytest.fixture
def mw(ex, tmp_path, monkeypatch):
    from backend.services import exchange_multi_wallet_service as svc

    data = ex._DATA_DIR
    monkeypatch.setattr(svc, "_INTENTS_PATH", os.path.join(data, "intents.json"))
    monkeypatch.setattr(svc, "_CREDITED_PATH", os.path.join(data, "credited.json"))
    monkeypatch.setattr(svc, "_DEPOSIT_LEDGER", os.path.join(data, "deposits.jsonl"))
    monkeypatch.setattr(svc, "_WITHDRAW_LEDGER", os.path.join(data, "withdrawals.jsonl"))
    monkeypatch.delenv("EXCHANGE_DEV_PAPER", raising=False)
    state = {"deposits": [], "simulated": False}

    def hist(coin=None, status=None, start_ms=None, end_ms=None, limit=100, dry_run=None, skip_live_gate=True):
        out = {"success": True, "deposits": [d for d in state["deposits"] if not coin or d["coin"] == coin]}
        if state["simulated"]:
            out = {"success": True, "simulated": True, "deposits": []}
        return out

    monkeypatch.setattr(svc, "list_deposit_history", hist)
    svc._state = state
    return svc


def _dep(tx, amount, coin="BTC", when=None):
    return {"txId": tx, "amount": amount, "coin": coin, "status": 1, "insertTime": int((when or time.time() + 5) * 1000)}


def test_confirm_requires_own_open_intent(ex, mw):
    mw._state["deposits"].append(_dep("tx1", 0.02))
    res = mw.confirm_deposit_txid("u1", "BTC", "tx1")
    assert res["error"] == "no_open_deposit_intent"
    assert _bal(ex, "u1", "BTC") == 0


def test_confirm_credits_matching_intent_once(ex, mw):
    intent = mw.create_deposit_intent("u1", "BTC", 0.02)["intent"]
    mw._state["deposits"].append(_dep("tx1", 0.02))
    res = mw.confirm_deposit_txid("u1", "BTC", "tx1", intent_id=intent["intent_id"])
    assert res["success"], res
    assert _bal(ex, "u1", "BTC") == pytest.approx(0.02)
    again = mw.confirm_deposit_txid("u1", "BTC", "tx1")
    assert again["error"] == "already_credited"
    assert _bal(ex, "u1", "BTC") == pytest.approx(0.02)


def test_other_user_cannot_claim_a_txid(ex, mw):
    mw.create_deposit_intent("victim", "BTC", 0.05)
    mw._state["deposits"].append(_dep("tx-v", 0.05))
    mw.create_deposit_intent("attacker", "BTC", 0.5)
    res = mw.confirm_deposit_txid("attacker", "BTC", "tx-v")
    assert res["success"] is False and res["error"] == "deposit_amount_mismatch"
    assert _bal(ex, "attacker", "BTC") == 0


def test_same_amount_rival_intent_goes_to_manual_review(ex, mw):
    mw.create_deposit_intent("victim", "BTC", 0.05)
    mw.create_deposit_intent("attacker", "BTC", 0.05)
    mw._state["deposits"].append(_dep("tx-v", 0.05))
    res = mw.confirm_deposit_txid("attacker", "BTC", "tx-v")
    assert res["error"] == "ambiguous_deposit"
    assert _bal(ex, "attacker", "BTC") == 0
    assert mw.scan_open_intents()["credited"] == 0


def test_deposit_older_than_intent_is_refused(ex, mw):
    mw._state["deposits"].append(_dep("old-tx", 0.02, when=time.time() - 3600))
    mw.create_deposit_intent("u1", "BTC", 0.02)
    assert mw.confirm_deposit_txid("u1", "BTC", "old-tx")["error"] == "deposit_predates_intent"
    assert mw.scan_open_intents()["credited"] == 0
    assert _bal(ex, "u1", "BTC") == 0


def test_no_credit_without_venue_evidence_unless_dev_flag(ex, mw, monkeypatch):
    mw._state["simulated"] = True
    mw.create_deposit_intent("u1", "BTC", 0.02)
    res = mw.confirm_deposit_txid("u1", "BTC", "made-up", amount=0.02)
    assert res["error"] == "deposit_verification_unavailable"
    assert _bal(ex, "u1", "BTC") == 0
    monkeypatch.setenv("EXCHANGE_DEV_PAPER", "1")
    assert mw.confirm_deposit_txid("u1", "BTC", "made-up", amount=0.02)["success"] is True


def test_parallel_confirms_credit_once(ex, mw):
    mw.create_deposit_intent("u1", "BTC", 0.02)
    mw._state["deposits"].append(_dep("tx-p", 0.02))
    out = []
    threads = [threading.Thread(target=lambda: out.append(mw.confirm_deposit_txid("u1", "BTC", "tx-p")["success"])) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(out) == 1
    assert _bal(ex, "u1", "BTC") == pytest.approx(0.02)


def test_scan_credits_matching_intent_and_intent_cap(ex, mw):
    mw.create_deposit_intent("u1", "BTC", 0.03)
    mw._state["deposits"].append(_dep("tx-s", 0.03))
    assert mw.scan_open_intents()["credited"] == 1
    assert _bal(ex, "u1", "BTC") == pytest.approx(0.03)
    for i in range(mw._MAX_OPEN_INTENTS_PER_USER):
        assert mw.create_deposit_intent("u2", "BTC", 0.01 + i)["success"]
    assert mw.create_deposit_intent("u2", "BTC", 9)["error"] == "too_many_open_intents"
    assert mw.create_deposit_intent("u2", "BTC", float("nan"))["error"] == "invalid_amount"


# ---- withdraw -------------------------------------------------------------------------------

@pytest.fixture
def live_wd(ex, mw, monkeypatch):
    monkeypatch.setattr(mw, "venue_credentials_ok", lambda: True)
    monkeypatch.setattr(mw, "binance_withdraw_live_enabled", lambda: True)
    monkeypatch.setattr(mw, "get_spot_asset_free", lambda *a, **k: {"success": True, "free": 1e9})
    monkeypatch.setattr(mw, "preflight_withdraw_asset", lambda *a, **k: {"ready": True})
    monkeypatch.setattr(mw, "min_withdraw", lambda sym: 0.0)
    monkeypatch.setattr("backend.services.exchange_stable_markets_service.paper_mode_enabled", lambda: False)
    monkeypatch.setattr("backend.services.exchange_stable_markets_service.withdraw_enabled", lambda: True)
    return mw


def test_parallel_withdrawals_cannot_overdraw(ex, live_wd, monkeypatch):
    sent = []
    monkeypatch.setattr(live_wd, "withdraw_asset", lambda sym, amt, addr, net, **k: (sent.append(amt) or {"success": True, "withdraw_id": "w"}))
    _fund(ex, "u1", BTC=1.0)
    out = []
    threads = [threading.Thread(target=lambda: out.append(live_wd.withdraw_user_asset("u1", "BTC", 0.4, "bc1qxxxxxxxxxxxx")["success"])) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(out) == 2 and len(sent) == 2
    assert _bal(ex, "u1", "BTC") == pytest.approx(0.2)


def test_withdraw_failure_refunds_but_exception_does_not(ex, live_wd, monkeypatch):
    _fund(ex, "u1", BTC=1.0)
    monkeypatch.setattr(live_wd, "withdraw_asset", lambda *a, **k: {"success": False, "error": "binance_no"})
    assert live_wd.withdraw_user_asset("u1", "BTC", 0.5, "bc1qxxxxxxxxxxxx")["error"] == "binance_no"
    assert _bal(ex, "u1", "BTC") == pytest.approx(1.0)

    def boom(*a, **k):
        raise TimeoutError("venue timeout")

    monkeypatch.setattr(live_wd, "withdraw_asset", boom)
    res = live_wd.withdraw_user_asset("u1", "BTC", 0.5, "bc1qxxxxxxxxxxxx")
    assert res["error"] == "withdraw_outcome_unknown"
    assert _bal(ex, "u1", "BTC") == pytest.approx(0.5)  # not refunded: the venue may have paid
    assert any(json.loads(l)["action"] == "multi_wallet_withdraw_unknown_outcome" for l in open(ex._AUDIT_PATH))


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -5, 0])
def test_withdraw_rejects_bad_amounts(ex, live_wd, bad):
    _fund(ex, "u1", BTC=1.0)
    assert live_wd.withdraw_user_asset("u1", "BTC", bad, "bc1qxxxxxxxxxxxx")["success"] is False
    assert _bal(ex, "u1", "BTC") == 1.0


# ---- routes ---------------------------------------------------------------------------------

@pytest.fixture
def client(ex, mw, monkeypatch):
    from backend.routes import crypto_exchange_routes as routes

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "t"
    app.register_blueprint(routes.crypto_exchange_bp)
    state = {"uid": ""}
    monkeypatch.setattr("backend.services.points_api_auth.session_uid", lambda: state["uid"])
    c = app.test_client()
    c.state = state
    return c


MONEY_POSTS = [
    ("/api/exchange/swap", {"symbol": "XRP", "side": "buy", "amount": 1}),
    ("/api/exchange/orders", {"symbol": "XRP", "side": "buy", "amount": 1, "limit_price": 1}),
    ("/api/exchange/orders/cancel", {"order_id": "x"}),
    ("/api/exchange/bonus/claim", {"accepted": True, "terms_version": "x"}),
    ("/api/exchange/staking/claim", {"symbol": "ETH"}),
    ("/api/exchange/deposit/intent", {"asset": "BTC", "amount": 1}),
    ("/api/exchange/deposit/confirm", {"asset": "BTC", "txid": "t"}),
]


@pytest.mark.parametrize("path,body", MONEY_POSTS)
def test_money_routes_need_a_session(client, path, body):
    res = client.post(path, json={**body, "user_id": "victim"})
    assert res.status_code == 401 and res.get_json()["code"] == "SESSION_REQUIRED"


@pytest.mark.parametrize("path,body", MONEY_POSTS)
def test_money_routes_reject_a_different_user_id(client, path, body):
    client.state["uid"] = "alice"
    res = client.post(path, json={**body, "user_id": "victim"})
    assert res.status_code == 403 and res.get_json()["code"] == "USER_MISMATCH"


def test_swap_route_uses_the_session_user(ex, client):
    _fund(ex, "alice", mn2=1000)
    client.state["uid"] = "alice"
    res = client.post("/api/exchange/swap", json={"symbol": "XRP", "side": "buy", "amount": 1, "quote": "MN2", "user_id": "alice", "quote_id": "r1"})
    assert res.status_code == 200 and res.get_json()["success"] is True
    assert _bal(ex, "alice", "XRP") == pytest.approx(1)
    # no body user_id at all is fine too
    res = client.post("/api/exchange/swap", json={"symbol": "XRP", "side": "buy", "amount": 1, "quote": "MN2"})
    assert res.get_json()["success"] is True


@pytest.mark.parametrize("amount", ["abc", "nan", "inf", -1, 0, None])
def test_routes_reject_unparseable_amounts(ex, client, amount):
    client.state["uid"] = "alice"
    res = client.post("/api/exchange/swap", json={"symbol": "XRP", "side": "buy", "amount": amount, "quote": "MN2"})
    assert res.status_code == 400
    res = client.post("/api/exchange/orders", json={"symbol": "XRP", "side": "buy", "amount": amount, "limit_price": 1})
    assert res.status_code == 400


def test_read_routes_keep_working_and_feeds_are_public_and_safe(ex, client):
    _fund(ex, "seller", XRP=5)
    ex.create_limit_order("seller", "XRP", "sell", 5, 20.0, "MN2")
    for url in ("/api/exchange/orders?limit=abc", "/api/exchange/orders?limit=-4", "/api/exchange/trades?limit=zzz", "/api/exchange/tickers", "/api/exchange/catalog"):
        assert client.get(url).status_code == 200, url
    body = client.get("/api/exchange/orders").get_json()
    assert "seller" not in json.dumps(body)
    # Balance reads are owner-only now (anonymous -> 401, see test_balance_owner_only.py).
    assert client.get("/api/exchange/wallet?user_id=someone").status_code == 401
    cat = client.get("/api/exchange/catalog").get_json()
    assert "price_feed" in cat


def test_mine_filter_needs_the_session(ex, client):
    _fund(ex, "alice", mn2=100)
    ex.create_limit_order("alice", "XRP", "buy", 1, 1.0, "MN2")
    assert client.get("/api/exchange/orders?mine=1").get_json()["orders"] == []
    client.state["uid"] = "alice"
    mine = client.get("/api/exchange/orders?mine=1").get_json()["orders"]
    assert len(mine) == 1 and mine[0]["mine"] is True


def test_ops_routes_are_gated(client, monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.setenv("EXCHANGE_OPS_SECRET", "s3cret")
    monkeypatch.setenv("EXCHANGE_ADMIN_KEY", "adm")
    assert client.post("/api/exchange/stable-markets/sync", json={"dry_run": True}).status_code == 403
    assert client.post("/api/exchange/profit-path/critical-top25/check", json={"id": "x", "checked": True}).status_code == 403
    assert client.get("/api/exchange/admin/board", headers={"X-Exchange-Admin-Key": "wrong"}).status_code in (401, 403)


def test_calculators_survive_garbage_and_cap_work(client):
    res = client.post("/api/exchange/profit-tools/simulate", json={"capital_usd": "abc", "runs": 10**9, "cycles": 10**9})
    assert res.status_code == 200
    assert client.post("/api/exchange/calculator/cross-trade", json={"capital_usd": "nan", "volatility": "x"}).status_code == 200


def test_wallet_adjusts_are_safe_across_processes(ex):
    import multiprocessing as mp

    if "fork" not in mp.get_all_start_methods():
        pytest.skip("needs fork")

    def work():
        for _ in range(20):
            ex._adjust_balance("u1", "XRP", 1)

    ctx = mp.get_context("fork")
    procs = [ctx.Process(target=work) for _ in range(5)]
    [p.start() for p in procs]
    [p.join(60) for p in procs]
    assert all(p.exitcode == 0 for p in procs)
    assert _bal(ex, "u1", "XRP") == 100
