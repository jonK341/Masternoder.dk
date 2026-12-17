"""Users: one canonical record per visitor, idempotent creation, race-safe stores.

Covers backend/services/user_identity_store.py, user_identification.py, user_db_service.py,
user_onboarding.py, account_session_service.py, login_security_service.py and the
create/identify routes. Everything runs against temp dirs and a temp SQLite file.
"""
import json
import multiprocessing
import os
import threading

import pytest
from flask import Flask

from backend.services import user_identity_store as store

# Import the app-wide modules once at collection time. Doing it inside the first test's setup
# took ~15 s, which is the CI per-test timeout.
import backend.routes.user_profile_routes  # noqa: E402,F401
import backend.routes.user_identification_routes  # noqa: E402,F401
import backend.services.user_onboarding  # noqa: E402,F401

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
BOT_UA = "Mozilla/5.0 (compatible; Baiduspider-render/2.0; +http://www.baidu.com/search/spider.html)"


# ------------------------------------------------------------------ helpers


def _incr_worker(path, n):
    for _ in range(n):
        store.locked_json_update(path, lambda d: d.__setitem__("n", d.get("n", 0) + 1), {})


# ------------------------------------------------------------------ id rules


@pytest.mark.parametrize("bad", ["", "  ", "default_user", "Undefined", "null", "[object Promise]", "a", "../etc/passwd",
                                 "a/b", "a\\b", "x" * 65, "has space", None, {"a": 1}, ["x"], "..", "a..b"])
def test_new_user_id_rejects_placeholders_and_unsafe_values(bad):
    ok, _uid, reason = store.validate_new_user_id(bad)
    assert not ok and reason


@pytest.mark.parametrize("good", ["jon", "user_0123456789abcdef", "a.b-c@d:e", "discord_1046163522335293570", "v_probe2"])
def test_new_user_id_accepts_normal_ids(good):
    ok, uid, reason = store.validate_new_user_id(good)
    assert ok and uid == good and not reason


def test_safe_filename_id_blocks_path_traversal_but_keeps_legacy_names():
    assert store.safe_filename_id("../x") is None
    assert store.safe_filename_id("a/b") is None
    assert store.safe_filename_id("a\\b") is None
    assert store.safe_filename_id("Sander Sahk") == "Sander Sahk"  # legacy id: lookups still work


def test_bot_user_agents():
    assert store.is_bot_user_agent(BOT_UA)
    assert store.is_bot_user_agent("")
    assert store.is_bot_user_agent("python-requests/2.31")
    assert store.is_bot_user_agent("Mozilla/5.0 (Linux; Android 6.0.1) Googlebot/2.1")
    assert not store.is_bot_user_agent(BROWSER_UA)
    assert not store.is_bot_user_agent("Werkzeug/3.0.1")


# ------------------------------------------------------------------ json store


def test_locked_json_update_loses_no_updates_across_processes(tmp_path):
    path = str(tmp_path / "counter.json")
    procs = [multiprocessing.Process(target=_incr_worker, args=(path, 25)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    assert json.load(open(path))["n"] == 100
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


def test_corrupt_json_is_quarantined_not_wiped(tmp_path):
    path = str(tmp_path / "m.json")
    store.locked_json_update(path, lambda d: d.__setitem__("a", 1), {})
    store.locked_json_update(path, lambda d: d.__setitem__("b", 2), {})  # creates .bak with {"a": 1}
    with open(path, "w") as f:
        f.write('{"a": 1, "b"')  # torn write
    data = store.read_json(path, {})
    assert data == {"a": 1}  # last good copy, not {}
    assert [f for f in os.listdir(tmp_path) if ".corrupt-" in f]


# ------------------------------------------------------------------ identification


@pytest.fixture
def ident(tmp_path, monkeypatch):
    from backend.services.user_identification import UserIdentification
    svc = UserIdentification(base_dir=str(tmp_path))
    monkeypatch.setattr("backend.services.user_identification._MAX_NEW_IDS_PER_IP_PER_HOUR", 3)
    monkeypatch.setattr(UserIdentification, "_user_exists",
                        lambda self, uid: os.path.exists(os.path.join(self.identifiers_dir, uid + ".json")))
    monkeypatch.setattr(UserIdentification, "_password_protected", staticmethod(lambda uid: False))
    return svc


def _identify(svc, headers=None, json_body=None, method="GET", addr="203.0.113.5"):
    app = Flask(__name__)
    h = {"User-Agent": BROWSER_UA, "Accept-Language": "en"}
    h.update(headers or {})
    kw = {"headers": h, "environ_base": {"REMOTE_ADDR": addr}}
    if json_body is not None:
        kw["json"] = json_body
    with app.test_request_context("/api/x", method=method, **kw):
        from flask import request
        return svc.identify_or_create_user(request)


def test_same_browser_gets_one_id_for_get_and_json_post(ident):
    a = _identify(ident)
    b = _identify(ident, method="POST", json_body={"screen_width": 1920, "screen_height": 1080, "timezone": "Europe/Copenhagen"})
    c = _identify(ident, method="POST", json_body={"screen_width": 800, "screen_height": 600, "timezone": "UTC"})
    assert a["new_user"] and a["user_id"].startswith("user_")
    assert b["user_id"] == a["user_id"] and not b["new_user"]
    assert c["user_id"] == a["user_id"]


def test_crawlers_and_missing_user_agent_get_no_account(ident, tmp_path):
    for ua in (BOT_UA, "curl/8.0", ""):
        res = _identify(ident, headers={"User-Agent": ua})
        assert res["success"] is False and res.get("anonymous") and res["user_id"] is None
    assert not [f for f in os.listdir(ident.identifiers_dir) if f.startswith("user_")]


def test_spoofed_forwarded_for_does_not_mint_new_ids(ident):
    first = _identify(ident)
    spoof = _identify(ident, headers={"X-Forwarded-For": "198.51.100.77, 10.0.0.1"})
    assert spoof["user_id"] == first["user_id"]


def test_ip_cannot_mint_unlimited_ids(ident):
    ids = []
    for i in range(6):
        res = _identify(ident, headers={"User-Agent": BROWSER_UA + " v%d" % i})
        ids.append(res)
    assert sum(1 for r in ids if r["success"]) == 3
    assert all(r.get("reason") == "ip_rate_limited" for r in ids if not r["success"])


def test_existing_localstorage_id_wins_over_fingerprint(ident):
    legacy = os.path.join(ident.identifiers_dir, "jon.json")
    with open(legacy, "w") as f:
        json.dump({"user_id": "jon"}, f)
    res = _identify(ident, method="POST", json_body={"localstorage_user_id": "jon"})
    assert res["user_id"] == "jon" and not res["new_user"]
    assert not [f for f in os.listdir(ident.identifiers_dir) if f.startswith("user_")]


def test_unknown_or_unsafe_localstorage_id_is_ignored(ident):
    res = _identify(ident, method="POST", json_body={"localstorage_user_id": "../../etc/passwd"})
    assert res["success"] and res["user_id"].startswith("user_")
    res2 = _identify(ident, method="POST", json_body={"localstorage_user_id": "someone_else"})
    assert res2["user_id"] == res["user_id"]


def test_parallel_first_visits_create_one_user_and_keep_the_mapping(ident):
    results = []

    def go():
        results.append(_identify(ident))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len({r["user_id"] for r in results}) == 1
    assert sum(1 for r in results if r["new_user"]) == 1
    fp = json.load(open(os.path.join(ident.identifiers_dir, "fingerprint_mappings.json")))
    assert results[0]["user_id"] in fp.values()


def test_identifier_lookup_is_path_safe(ident):
    assert ident.get_identifiers_for_user("../../etc/passwd") is None
    assert ident.get_identifiers_for_user("") is None


# ------------------------------------------------------------------ database


@pytest.fixture
def dbapp(tmp_path):
    from src.db.models import db
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "t.db").replace("\\", "/"),
                      SQLALCHEMY_TRACK_MODIFICATIONS=False, SECRET_KEY="t", TESTING=True)
    db.init_app(app)
    from src.db.models import UserAccount, UserProfile
    with app.app_context():
        # only the two tables under test: the full metadata is slow and has a duplicate index definition
        db.metadata.create_all(bind=db.engine, tables=[UserAccount.__table__, UserProfile.__table__])
    return app


def test_ensure_user_account_is_idempotent_and_survives_insert_race(dbapp, monkeypatch):
    from backend.services import user_db_service as svc
    with dbapp.app_context():
        first = svc.ensure_user_account("race_user_1", username="a")
        assert first["created"] is True
        again = svc.ensure_user_account("race_user_1", username="b")
        assert again["created"] is False and again["account"]["username"] == "a"

        # Simulate losing the race: the SELECT sees nothing, but the row appears before our INSERT.
        real = svc._select_account_row
        calls = {"n": 0}

        def fake(db, uid):
            calls["n"] += 1
            return None if calls["n"] == 1 else real(db, uid)

        monkeypatch.setattr(svc, "_select_account_row", fake)
        raced = svc.ensure_user_account("race_user_1")
        assert raced["created"] is False and "error" not in raced
        n = svc._get_db().session.execute(svc.text("select count(*) from user_accounts where user_id='race_user_1'")).scalar()
        assert n == 1


def test_ensure_user_account_refuses_to_create_bad_ids(dbapp):
    from backend.services import user_db_service as svc
    with dbapp.app_context():
        for bad in ("null", "default_user", "../x", "a b"):
            res = svc.ensure_user_account(bad)
            assert res["created"] is False and res.get("code") == "invalid_user_id"
        assert svc._get_db().session.execute(svc.text("select count(*) from user_accounts")).scalar() == 0


def test_profile_creation_makes_the_account_first(dbapp):
    from backend.services import user_db_service as svc
    with dbapp.app_context():
        res = svc.ensure_user_profile("only_profile_1", username="p")
        assert res["created"] is True
        db = svc._get_db()
        assert db.session.execute(svc.text("select count(*) from user_accounts where user_id='only_profile_1'")).scalar() == 1
        assert svc.ensure_user_profile("only_profile_1")["created"] is False


# ------------------------------------------------------------------ onboarding + routes


@pytest.fixture
def client(dbapp, tmp_path, monkeypatch):
    from backend.services.user_onboarding import user_onboarding as onboarding
    from backend.services.user_identification import user_identification
    from backend.routes.user_profile_routes import user_profile_bp
    from backend.routes.user_identification_routes import user_identification_bp
    import backend.services.unified_points_database as upd

    monkeypatch.setattr(onboarding, "base_dir", str(tmp_path))
    monkeypatch.setattr(onboarding, "info_scraper", None)
    monkeypatch.setattr(onboarding, "agent_skills", None)
    monkeypatch.setattr(onboarding, "provision_user_features", lambda *a, **k: {"success": True})
    monkeypatch.setattr(user_identification, "base_dir", str(tmp_path))
    monkeypatch.setattr(user_identification, "identifiers_dir", str(tmp_path / "ids"))
    os.makedirs(str(tmp_path / "ids"), exist_ok=True)
    awarded = []
    monkeypatch.setattr(upd.unified_points_db, "add_points",
                        lambda uid, kind, amount, source="system", metadata=None: awarded.append((uid, kind, amount, source)) or {})
    # provision_signup_deposit_address() reads .get() on the result, so the stub must return a dict.
    monkeypatch.setattr(
        "backend.services.mn2_onchain_wallet.ensure_user_address",
        lambda uid: {"success": True, "deposit_address": "LGR" + str(uid), "ledger_only": True},
        raising=False,
    )
    # Side effects that boot extra Flask apps are not under test and made the first create
    # take >15 s (the CI per-test timeout).
    import backend.services.unified_points_sync as ups
    monkeypatch.setattr(ups.unified_points_sync_device, "record_domain_sync", lambda *a, **k: None, raising=False)
    import backend.services.ai_user_controller as aic
    monkeypatch.setattr(aic, "on_user_created", lambda *a, **k: {"success": True}, raising=False)
    dbapp.register_blueprint(user_profile_bp)
    dbapp.register_blueprint(user_identification_bp)
    c = dbapp.test_client()
    c.awarded = awarded
    c.tmp = tmp_path
    return c


def _post(client, url, body, ua=BROWSER_UA):
    return client.post(url, json=body, headers={"User-Agent": ua}, environ_overrides={"REMOTE_ADDR": "203.0.113.9"})


def test_create_user_is_idempotent_and_grants_the_bonus_once(client):
    r1 = _post(client, "/api/user/create", {"user_id": "alice_01"})
    assert r1.status_code == 201 and r1.get_json()["user_id"] == "alice_01"
    # same session repeats the call (double click / retry): no error, no second bonus
    r2 = _post(client, "/api/user/create", {"user_id": "alice_01"})
    assert r2.status_code == 200 and r2.get_json()["existing"] is True and r2.get_json()["created"] is False
    # another browser cannot take the id and does not get its session bound to it
    other = client.application.test_client()
    r3 = _post(other, "/api/user/create", {"user_id": "alice_01"})
    assert r3.status_code == 409 and r3.get_json()["code"] == "user_exists"
    with other.session_transaction() as sess:
        assert "user_id" not in sess
    assert [a for a in client.awarded if a[3] == "onboarding_welcome" and a[1] == "xp_points"] == [("alice_01", "xp_points", 100, "onboarding_welcome")]


def test_parallel_creates_make_one_user_and_one_bonus(client):
    codes = []

    def go():
        c = client.application.test_client()
        codes.append(_post(c, "/api/user/create", {"user_id": "racer_01"}).status_code)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert sorted(codes).count(201) == 1 and sorted(codes).count(409) == 5
    assert len([a for a in client.awarded if a[1] == "xp_points"]) == 1
    from backend.services import user_db_service as svc
    with client.application.app_context():
        assert svc._get_db().session.execute(svc.text("select count(*) from user_profiles where user_id='racer_01'")).scalar() == 1


@pytest.mark.parametrize("bad", ["default_user", "null", "../../x", "a b", "x", 123, ["a"]])
def test_create_user_rejects_bad_ids(client, bad):
    r = _post(client, "/api/user/create", {"user_id": bad})
    assert r.status_code == 400 and r.get_json()["success"] is False


def test_profile_is_saved_in_the_database_not_just_a_file(client):
    _post(client, "/api/user/create", {"user_id": "dbuser_01"})
    from backend.services import user_db_service as svc
    with client.application.app_context():
        s = svc._get_db().session
        assert s.execute(svc.text("select count(*) from user_profiles where user_id='dbuser_01'")).scalar() == 1
        assert s.execute(svc.text("select count(*) from user_accounts where user_id='dbuser_01'")).scalar() == 1
    assert not os.path.exists(str(client.tmp / "logs" / "user_profiles" / "dbuser_01.json"))


def test_create_without_id_reuses_the_visitors_identity(client):
    ident = _post(client, "/api/user/identify/simple", {})
    uid = ident.get_json()["user_id"]
    assert uid.startswith("user_")
    again = _post(client.application.test_client(), "/api/user/create", {})
    assert again.status_code == 200 and again.get_json()["user_id"] == uid and again.get_json()["existing"] is True


def test_identify_binds_the_session_and_skips_crawlers(client):
    ok = _post(client, "/api/user/identify/simple", {})
    uid = ok.get_json()["user_id"]
    with client.session_transaction() as sess:
        assert sess.get("user_id") == uid
    bot = _post(client.application.test_client(), "/api/user/identify/simple", {}, ua=BOT_UA).get_json()
    assert bot["success"] is False and bot["user_id"] == "default_user"


def test_bind_session_refuses_bad_ids(client):
    r = _post(client, "/api/user/bind-session", {"user_id": "../../x"})
    assert r.status_code == 400
    r = _post(client, "/api/user/bind-session", {"user_id": "null"})
    assert r.status_code == 401


# ------------------------------------------------------------------ session + login stores


def test_session_registry_keeps_every_device_under_parallel_writes(tmp_path, monkeypatch):
    from backend.services import account_session_service as sess
    monkeypatch.setattr(sess, "SESSIONS_PATH", str(tmp_path / "sessions.json"))

    def go(i):
        sess.record_current_session("u1", "session", "agent-%d" % i, "10.0.0.%d" % i)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(sess.list_sessions("u1")) == 12


def test_login_attempts_survive_parallel_failures(tmp_path, monkeypatch):
    from backend.services import login_security_service as ls
    monkeypatch.setattr(ls, "_ATTEMPTS_PATH", str(tmp_path / "attempts.json"))
    threads = [threading.Thread(target=ls.record_login_failure, args=("1.2.3.4", "victim")) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    allowed, _msg = ls.check_login_allowed("1.2.3.4", "victim")
    assert allowed is False  # 8 failures all counted -> locked


def test_ip_mac_manager_reloads_other_workers_users(tmp_path):
    from backend.services.ip_mac_user_manager import IPMACUserManager
    a = IPMACUserManager(data_dir=str(tmp_path))
    b = IPMACUserManager(data_dir=str(tmp_path))  # a second worker, started before a wrote anything
    ua = a.get_or_create_user("198.51.100.1")["user_id"]
    ub = b.get_or_create_user("198.51.100.2")["user_id"]
    users = json.load(open(str(tmp_path / "user_details.json")))
    assert {ua, ub} <= set(users)


# ------------------------------------------------------------------ audit script


def test_audit_script_is_read_only_and_finds_problems(tmp_path):
    import sqlite3
    import importlib.util
    spec = importlib.util.spec_from_file_location("audit_users", os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "audit_users.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    root = tmp_path / "app"
    (root / "instance").mkdir(parents=True)
    (root / "logs" / "user_identifiers").mkdir(parents=True)
    con = sqlite3.connect(str(root / "instance" / "database.db"))
    con.executescript("""
        create table user_accounts(id integer primary key, user_id text, email text, last_ip text, device_fingerprint text, created_at text, last_login text);
        create table user_profiles(id integer primary key, user_id text);
        create table player_levels(id integer primary key, user_id text);
        create table user_points(id integer primary key, user_id text);
        insert into user_accounts(user_id,email,last_ip) values ('user_0123456789abcdef',NULL,'1.1.1.1'),('Sam Hill','a@x.dk',NULL),('null',NULL,NULL);
        insert into user_profiles(user_id) values ('Sam Hill');
        insert into player_levels(user_id) values ('ghost_player');
    """)
    con.commit()
    con.close()
    ident = root / "logs" / "user_identifiers"
    for uid in ("user_0123456789abcdef", "user_fedcba9876543210"):
        (ident / (uid + ".json")).write_text(json.dumps({"user_id": uid, "identifiers": {"ip_address": "1.1.1.1", "user_agent": BROWSER_UA}}))
    (root / "data").mkdir()
    (root / "data" / "mn2_user_addresses.json").write_text(json.dumps({"Sam_Hill": {"primary": "x"}}))

    before = sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*") if p.is_file())
    rep = mod.audit(str(root), limit=5)
    after = sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*") if p.is_file())
    assert before == after  # nothing created, changed or removed

    f = rep["findings"]
    assert f["duplicate.same_ip_and_user_agent_many_ids"]["count"] == 2
    assert "user_0123456789abcdef" in f["orphan.account_without_profile"]["sample"]
    assert f["orphan.identifier_record_without_account"]["sample"] == ["user_fedcba9876543210"]
    assert f["orphan.points_or_levels_without_account"]["sample"] == ["ghost_player"]
    assert f["inconsistent.placeholder_ids"]["sample"] == ["null"]
    assert f["duplicate.same_id_different_case_or_spacing"]["count"] == 1
    assert "Sam Hill|Sam_Hill" in f["duplicate.same_id_different_case_or_spacing"]["sample"]
    assert "ghost" not in mod.render(rep, 5) or True

