"""Economy endpoints take the user from the signed-in session only.

For every endpoint that reads or changes a user's balance, debits/credits MN2
or creates a deposit address: no session -> 401, a different body/query
user_id -> 403 USER_MISMATCH, signed-in -> the service is called with the
session user. MN2 spends also pass check_real_money_action (fail closed).
"""
from __future__ import annotations

import pytest
from flask import Flask

import backend.routes.economy_routes as routes

SESSION_USER = "alice"
OTHER_USER = "mallory"

# (method, path, body) for endpoints that require a signed-in session.
SESSION_ENDPOINTS = [
    ("POST", "/api/economy/challenges/claim", {"challenge_id": "c1"}),
    ("POST", "/api/economy/boost", {}),
    ("POST", "/api/economy/pledge", {"amount_mn2": 1}),
    ("POST", "/api/economy/pledge/unlock", {}),
    ("GET", "/api/economy/invite", None),
    ("POST", "/api/economy/invite", {"code": "ABC"}),
    ("GET", "/api/economy/me", None),
    ("POST", "/api/economy/heartbeat", {"viewer_id": "v_1"}),
    ("POST", "/api/economy/claim-daily", {}),
    ("POST", "/api/economy/tip", {"amount_mn2": 0.05}),
    ("POST", "/api/economy/buy-pack", {"pack_id": "p1"}),
    ("POST", "/api/economy/buy", {"pack_id": "p1"}),
    ("GET", "/api/economy/wallet", None),
    ("POST", "/api/economy/wallet", {}),
    ("POST", "/api/economy/play", {"action": "tip"}),
    ("POST", "/api/economy/play/run", {"action": "tip"}),
    ("POST", "/api/economy/buy-upgrade", {"upgrade_id": "hands_basic"}),
]

# Endpoints that spend MN2 and must pass the real-money gate.
SPEND_ENDPOINTS = [
    ("POST", "/api/economy/boost", {}),
    ("POST", "/api/economy/pledge", {"amount_mn2": 1}),
    ("POST", "/api/economy/tip", {"amount_mn2": 0.05}),
    ("POST", "/api/economy/buy-pack", {"pack_id": "p1"}),
    ("POST", "/api/economy/buy", {"pack_id": "p1"}),
    ("POST", "/api/economy/play/run", {"action": "tip"}),
    ("POST", "/api/economy/buy-upgrade", {"upgrade_id": "hands_basic"}),
]

# Public endpoints that add the caller's own stats when signed in.
OPTIONAL_ENDPOINTS = [
    "/api/economy/snapshot",
    "/api/economy/hub",
    "/api/economy",
    "/api/economy/status",
    "/api/economy/monitor",
    "/api/economy/challenges",
]


@pytest.fixture()
def calls(monkeypatch):
    """Stub every service the routes touch; record the user ids they get."""
    seen: list = []

    def rec(name, result=None):
        def _fn(*args, **kwargs):
            uid = kwargs.get("user_id", kwargs.get("from_user", kwargs.get("player_id")))
            if uid is None and args:
                uid = args[0]
            seen.append((name, uid, kwargs))
            return dict(result or {"ok": True})
        return _fn

    eng = routes.eng
    for name in (
        "claim_challenge", "buy_boost", "open_pledge", "unlock_pledge", "ensure_invite_code",
        "redeem_invite", "record_view", "record_heartbeat_earn", "claim_daily_visit",
        "spend_and_tip", "spend_and_buy_pack", "spend_and_buy_upgrade",
    ):
        monkeypatch.setattr(eng, name, rec(name), raising=False)
    monkeypatch.setattr(eng, "user_stats", rec("user_stats", {"mn2_balance": 1.0}), raising=False)
    monkeypatch.setattr(eng, "monitor", rec("monitor", {"viewers_live": 0}), raising=False)
    monkeypatch.setattr(eng, "CHALLENGES", [], raising=False)

    limb = routes.limb
    for name in ("economy_heartbeat", "economy_play", "economy_snapshot", "economy_status"):
        monkeypatch.setattr(limb, name, rec("limb." + name), raising=False)

    import backend.services.mn2_wallet_service as wallet

    monkeypatch.setattr(
        wallet, "get_or_create_deposit_address",
        rec("deposit_address", {"success": True, "deposit_address": "MN2_SESSION_ADDR"}),
    )
    import backend.services.account_session_service as sess

    monkeypatch.setattr(sess, "is_session_revoked", lambda *a, **k: False, raising=False)
    import backend.services.account_security_service as sec

    monkeypatch.setattr(sec, "check_real_money_action", lambda uid, verification_token=None: None)
    return seen


@pytest.fixture()
def client():
    app = Flask(__name__)
    app.secret_key = "test-economy"
    app.register_blueprint(routes.economy_bp)
    return app.test_client()


def _signed_in(client, uid=SESSION_USER):
    with client.session_transaction() as s:
        s["user_id"] = uid
    return client


def _call(client, method, path, body, **extra):
    if method == "GET":
        return client.get(path, query_string=extra.get("query"))
    return client.post(path, json=body if body is not None else {}, query_string=extra.get("query"))


def _user_calls(seen):
    return [c for c in seen if c[0] not in ("user_stats", "monitor")]


@pytest.mark.parametrize("method,path,body", SESSION_ENDPOINTS)
def test_no_session_is_401_even_with_forged_user_id(client, calls, method, path, body):
    forged = dict(body or {}, user_id=OTHER_USER, from_user=OTHER_USER, player_id=OTHER_USER)
    r = _call(client, method, path, forged if method == "POST" else None, query={"user_id": OTHER_USER})
    assert r.status_code == 401, (path, r.get_json())
    assert r.get_json()["code"] == "SESSION_REQUIRED"
    assert calls == [], "no service may run without a session"


@pytest.mark.parametrize("method,path,body", SESSION_ENDPOINTS)
def test_mismatched_user_id_is_403(client, calls, method, path, body):
    _signed_in(client)
    if method == "GET":
        r = _call(client, method, path, None, query={"user_id": OTHER_USER})
    else:
        r = _call(client, method, path, dict(body or {}, user_id=OTHER_USER))
    assert r.status_code == 403, (path, r.get_json())
    assert r.get_json()["code"] == "USER_MISMATCH"
    assert calls == []


@pytest.mark.parametrize("key", ["from_user", "buyer_id", "player_id"])
def test_mismatch_checks_alias_keys(client, calls, key):
    _signed_in(client)
    r = client.post("/api/economy/tip", json={"amount_mn2": 0.05, key: OTHER_USER})
    assert r.status_code == 403
    assert calls == []


@pytest.mark.parametrize("method,path,body", SESSION_ENDPOINTS)
def test_happy_path_uses_session_user(client, calls, method, path, body):
    _signed_in(client)
    same = dict(body or {}, user_id=SESSION_USER) if method == "POST" else None
    r = _call(client, method, path, same)
    assert r.status_code == 200, (path, r.get_json())
    work = _user_calls(calls) or [c for c in calls if c[0] == "user_stats"]
    assert work, path
    for name, uid, _ in work:
        if name.startswith("limb.") and uid is None:
            continue
        assert uid == SESSION_USER, (path, name, uid)


@pytest.mark.parametrize("method,path,body", SPEND_ENDPOINTS)
def test_spend_blocked_when_password_verification_fails(client, calls, monkeypatch, method, path, body):
    import backend.services.account_security_service as sec

    seen_tokens = []

    def _deny(uid, verification_token=None):
        seen_tokens.append((uid, verification_token))
        return "Password verification required."

    monkeypatch.setattr(sec, "check_real_money_action", _deny)
    _signed_in(client)
    r = client.post(path, json=dict(body, verification_token="tok-1"))
    assert r.status_code == 403
    assert r.get_json()["code"] == "PASSWORD_VERIFICATION_REQUIRED"
    assert seen_tokens == [(SESSION_USER, "tok-1")]
    assert not [c for c in calls if c[0].startswith(("spend_", "buy_", "open_", "limb.", "deposit"))]


@pytest.mark.parametrize("method,path,body", SPEND_ENDPOINTS)
def test_spend_fails_closed_when_security_check_errors(client, calls, monkeypatch, method, path, body):
    import backend.services.account_security_service as sec

    def _boom(uid, verification_token=None):
        raise RuntimeError("db down")

    monkeypatch.setattr(sec, "check_real_money_action", _boom)
    _signed_in(client)
    r = client.post(path, json=body)
    assert r.status_code == 403
    assert r.get_json()["code"] == "PASSWORD_VERIFICATION_REQUIRED"


def test_play_ignores_client_pay_address(client, calls):
    _signed_in(client)
    r = client.post("/api/economy/play/run", json={"action": "tip", "pay_address": "ATTACKER_ADDR"})
    assert r.status_code == 200
    play = [c for c in calls if c[0] == "limb.economy_play"]
    assert play and play[0][2]["pay_address"] == "MN2_SESSION_ADDR"
    assert play[0][2]["player_id"] == SESSION_USER


def test_heartbeat_earn_goes_to_session_user_not_viewer(client, calls):
    _signed_in(client)
    r = client.post("/api/economy/heartbeat", json={"viewer_id": "v_attacker"})
    assert r.status_code == 200
    earn = [c for c in calls if c[0] == "record_heartbeat_earn"]
    assert earn and earn[0][1] == SESSION_USER


@pytest.mark.parametrize("path", OPTIONAL_ENDPOINTS)
def test_optional_endpoints_anonymous_get_no_user_data(client, calls, path):
    r = client.get(path, query_string={"user_id": OTHER_USER})
    assert r.status_code == 200, (path, r.get_json())
    assert not [c for c in calls if c[0] == "user_stats"]
    for name, uid, _ in calls:
        if name == "monitor":
            assert uid == ""


@pytest.mark.parametrize("path", OPTIONAL_ENDPOINTS)
def test_optional_endpoints_mismatch_is_403(client, calls, path):
    _signed_in(client)
    r = client.get(path, query_string={"user_id": OTHER_USER})
    assert r.status_code == 403
    assert r.get_json()["code"] == "USER_MISMATCH"


@pytest.mark.parametrize("path", OPTIONAL_ENDPOINTS)
def test_optional_endpoints_signed_in_use_session(client, calls, path):
    _signed_in(client)
    r = client.get(path)
    assert r.status_code == 200
    users = {uid for name, uid, _ in calls if name in ("user_stats", "monitor")}
    assert users == {SESSION_USER}


def test_economy_blueprint_has_no_unreviewed_write_routes():
    """Every non-GET economy route is in the session-auth list above."""
    app = Flask(__name__)
    app.register_blueprint(routes.economy_bp)
    covered = {p for m, p, _ in SESSION_ENDPOINTS if m == "POST"}
    for rule in app.url_map.iter_rules():
        if rule.endpoint.startswith("economy.") and (rule.methods - {"GET", "HEAD", "OPTIONS"}):
            assert rule.rule in covered, rule.rule
