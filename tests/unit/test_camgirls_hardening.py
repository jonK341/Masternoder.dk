"""Camgirls hardening — crash-safe stores, paging, signed-in spending, studio JS, explorer fallback."""
import json
import os
import shutil
import subprocess
import threading

import pytest
from flask import Flask

from tests.unit.test_camgirls_social import SocialTestBase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def env():
    t = SocialTestBase()
    t.setUp()
    # five extra performers so paging / search have something to chew on
    with open(t._perf, "r", encoding="utf-8") as f:
        data = json.load(f)
    for i in range(5):
        data["performers"].append({
            "id": "extra%d" % i, "display_name": "Extra %d" % i, "tagline": "night owl" if i % 2 else "early bird",
            "unlock_price_mn2": 10, "tip_min_mn2": 5, "active": True,
        })
    with open(t._perf, "w", encoding="utf-8") as f:
        json.dump(data, f)
    yield t
    t.tearDown()


def _balance(t, uid):
    return float((t.fake.get_all_points(uid).get("points") or {}).get("mn2_balance") or 0)


def _client(session_user=None):
    from backend.routes.camgirls_routes import camgirls_bp

    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(camgirls_bp)
    c = app.test_client()
    if session_user:
        with c.session_transaction() as s:
            s["user_id"] = session_user
    return c


# ---------------------------------------------------------------- store

def test_store_update_json_is_lossless_under_threads(tmp_path):
    from backend.services import camgirls_store as store

    path = str(tmp_path / "counts.json")

    def bump():
        for _ in range(25):
            store.update_json(path, {}, lambda d: d.__setitem__("n", d.get("n", 0) + 1))

    threads = [threading.Thread(target=bump) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert store.read_json(path, {})["n"] == 200


def test_store_corrupt_file_is_quarantined_and_backup_used(tmp_path):
    from backend.services import camgirls_store as store

    path = str(tmp_path / "unlocks.json")
    store.write_json(path, {"u1": ["p1"]})
    store.write_json(path, {"u1": ["p1", "p2"]})  # creates .bak holding the first version
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"u1": ["p1", ')  # half-written
    data = store.read_json(path, {})
    assert data == {"u1": ["p1"]}  # recovered from .bak, not wiped to {}
    assert any(n.startswith("unlocks.json.corrupt-") for n in os.listdir(tmp_path))


def test_store_jsonl_skips_partial_lines(tmp_path):
    from backend.services import camgirls_store as store

    path = str(tmp_path / "tips.jsonl")
    store.append_jsonl(path, {"a": 1})
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"broken": \n')
    store.append_jsonl(path, {"a": 2})
    assert [r["a"] for r in store.iter_jsonl(path)] == [1, 2]


def test_store_write_leaves_no_temp_files(tmp_path):
    from backend.services import camgirls_store as store

    path = str(tmp_path / "x.json")
    store.write_json(path, {"a": 1})
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".tmp")]


# ---------------------------------------------------------------- service

def test_catalog_paging_search_and_ids(env):
    from backend.services.camgirls_service import list_performers_catalog

    page = list_performers_catalog("u1", lite=True, limit=2, offset=0)
    assert page["returned"] == 2 and page["count"] == 6 and page["total"] == 6 and page["has_more"] is True
    last = list_performers_catalog("u1", lite=True, limit=2, offset=4)
    assert last["returned"] == 2 and last["has_more"] is False
    owl = list_performers_catalog("u1", lite=True, query="night owl")
    assert owl["count"] == 2 and all("Extra" in p["display_name"] for p in owl["performers"])
    picked = list_performers_catalog("u1", lite=True, ids=["p1", "extra3"])
    assert sorted(p["id"] for p in picked["performers"]) == ["extra3", "p1"]


def test_catalog_rows_carry_goal_progress(env):
    from backend.services.camgirls_service import list_performers_catalog
    from backend.services.camgirls_social_service import goal_progress_map

    env._credit("buyer", 100.0)
    from backend.services.camgirls_service import record_age_verification, tip_performer, unlock_performer

    record_age_verification("buyer", 1990)
    unlock_performer("buyer", "p1")
    assert tip_performer("buyer", "p1", 10)["success"] is True
    assert goal_progress_map()["p1"] == 10
    row = [p for p in list_performers_catalog("buyer", lite=True)["performers"] if p["id"] == "p1"][0]
    assert row["goal_raised_mn2"] == 10 and row["goal_percent"] == 10 and row["unlocked"] is True


def test_age_verification_validates_input(env):
    from backend.services.camgirls_service import record_age_verification

    assert record_age_verification("u1", "abc")["code"] == "invalid_birth_year"
    assert record_age_verification("u1", None)["code"] == "invalid_birth_year"
    assert record_age_verification("u1", 1800)["code"] == "invalid_birth_year"
    assert record_age_verification("u1", 2999)["code"] == "invalid_birth_year"
    assert record_age_verification("u1", 2020)["code"] == "under_18"
    assert record_age_verification("default_user", 1990)["code"] == "login_required"
    assert record_age_verification("u1", 1990)["success"] is True


def test_guest_user_is_never_age_verified(env):
    from backend.services.camgirls_service import _is_age_verified

    with open(env._age, "w", encoding="utf-8") as f:
        json.dump({"default_user": {"birth_year": 1990}}, f)
    assert _is_age_verified("default_user") is False


def test_double_click_unlock_charges_once(env):
    from backend.services.camgirls_service import record_age_verification, unlock_performer

    env._credit("buyer", 100.0)
    record_age_verification("buyer", 1990)
    results = []

    def go():
        results.append(unlock_performer("buyer", "p1"))

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(r.get("success") for r in results)
    assert _balance(env, "buyer") == 90.0  # one 10 MN2 charge, not six


def test_unlock_refunds_when_grant_fails(env, monkeypatch):
    import backend.services.camgirls_service as cg

    env._credit("buyer", 100.0)
    cg.record_age_verification("buyer", 1990)

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(cg, "_grant_unlock", boom)
    out = cg.unlock_performer("buyer", "p1")
    assert out["success"] is False and out["code"] == "unlock_failed"
    assert _balance(env, "buyer") == 100.0


def test_gift_is_not_blocked_by_tip_minimum(env):
    import backend.services.camgirls_service as cg

    env._credit("buyer", 100.0)
    cg.record_age_verification("buyer", 1990)
    cg.unlock_performer("buyer", "p1")
    assert cg.tip_performer("buyer", "p1", 2)["error"] == "below_minimum"
    assert cg.tip_performer("buyer", "p1", 2, gift_id="rose")["success"] is True
    assert cg.tip_performer("buyer", "p1", "nan")["code"] == "invalid_amount"
    assert cg.tip_performer("buyer", "p1", -5)["code"] == "invalid_amount"


def test_empty_chat_message_is_not_charged(env):
    import backend.services.camgirls_service as cg

    env._credit("buyer", 100.0)
    cg.record_age_verification("buyer", 1990)
    cg.unlock_performer("buyer", "p1")
    before = _balance(env, "buyer")
    out = cg.chat_with_performer("buyer", "p1", "   ")
    assert out["code"] == "message_required"
    assert _balance(env, "buyer") == before


def test_leaderboard_masks_user_ids_and_toggle_favorite_is_thread_safe(env):
    import backend.services.camgirls_service as cg
    import backend.services.camgirls_social_service as soc

    env._credit("alice-long-id", 100.0)
    cg.record_age_verification("alice-long-id", 1990)
    cg.unlock_performer("alice-long-id", "p1")
    cg.tip_performer("alice-long-id", "p1", 6)
    board = soc.get_leaderboard("p1")["leaderboard"]
    assert board and "alice-long-id" not in json.dumps(board)

    def fav(pid):
        soc.toggle_favorite("fan", pid)

    threads = [threading.Thread(target=fav, args=("extra%d" % i,)) for i in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(soc.list_favorites("fan")["favorites"]) == 5


def test_agent_tip_uses_amount_mn2_from_the_route(env):
    from backend.services.camgirls_agents_service import execute_agent_action
    import backend.services.camgirls_service as cg

    env._credit("buyer", 100.0)
    cg.record_age_verification("buyer", 1990)
    out = execute_agent_action("tip", "buyer", approved=True, performer_id="p1", amount_mn2=7)
    assert out["success"] is True and out["amount_mn2"] == 7


def test_agent_actions_advertised_are_handled(env):
    from backend.services.camgirls_agents_service import AGENT_TOOLS, execute_agent_action

    for tool in AGENT_TOOLS:
        out = execute_agent_action(tool["action"], "buyer", approved=True, performer_id="p1")
        assert not str(out.get("error") or "").startswith("unknown_action"), tool["action"]


# ---------------------------------------------------------------- routes

def test_age_verify_needs_session_and_confirm(env):
    anon = _client()
    r = anon.post("/api/camgirls/age-verify", json={"birth_year": 1990, "confirm": True})
    assert r.status_code == 401 and r.get_json()["code"] == "SESSION_REQUIRED"

    c = _client("alice")
    assert c.post("/api/camgirls/age-verify", json={"birth_year": 1990}).status_code == 400
    ok = c.post("/api/camgirls/age-verify", json={"birth_year": 1990, "confirm": True})
    assert ok.status_code == 200 and ok.get_json()["success"] is True
    bad = c.post("/api/camgirls/age-verify", json={"birth_year": "abc", "confirm": True})
    assert bad.status_code == 400


def test_spending_routes_reject_other_users_and_guests(env):
    env._credit("alice", 100.0)
    c = _client("alice")
    c.post("/api/camgirls/age-verify", json={"birth_year": 1990, "confirm": True})
    other = c.post("/api/camgirls/performers/p1/unlock", json={"user_id": "bob"})
    assert other.status_code == 403 and other.get_json()["code"] == "USER_MISMATCH"
    guest = _client().post("/api/camgirls/performers/p1/unlock", json={"user_id": "alice"})
    assert guest.status_code == 401
    assert _balance(env, "alice") == 100.0
    ok = c.post("/api/camgirls/performers/p1/unlock", json={})
    assert ok.status_code == 200 and _balance(env, "alice") == 90.0


def test_bad_numbers_give_400_not_500(env):
    env._credit("alice", 100.0)
    c = _client("alice")
    c.post("/api/camgirls/age-verify", json={"birth_year": 1990, "confirm": True})
    c.post("/api/camgirls/performers/p1/unlock", json={})
    assert c.post("/api/camgirls/performers/p1/tip", json={"amount": "lots"}).status_code == 400
    assert c.post("/api/camgirls/performers/p1/gift", json={"amount": "x"}).status_code < 500
    assert c.post("/api/camgirls/performers/p1/private-show", json={"minutes": "soon"}).status_code < 500
    assert c.get("/api/camgirls/performers/p1/leaderboard?limit=abc").status_code == 200
    assert c.get("/api/camgirls/performers/p1/chat/history?limit=abc").status_code == 200


def test_list_route_pages_and_reports_viewer(env):
    anon = _client().get("/api/camgirls/performers?limit=2&user_id=u1").get_json()
    assert anon["returned"] == 2 and anon["has_more"] is True
    assert anon["viewer"] == {"signed_in": False, "user_id": ""}
    signed = _client("alice").get("/api/camgirls/performers?limit=3&user_id=someone-else").get_json()
    assert signed["viewer"] == {"signed_in": True, "user_id": "alice"}
    q = _client().get("/api/camgirls/performers?q=early&lite=1").get_json()
    assert q["count"] == 3


def test_session_user_wins_over_query_user_for_unlock_state(env):
    env._credit("alice", 100.0)
    import backend.services.camgirls_service as cg

    cg.record_age_verification("alice", 1990)
    cg.unlock_performer("alice", "p1")
    rows = _client("alice").get("/api/camgirls/performers?user_id=bob&lite=1").get_json()["performers"]
    assert [p for p in rows if p["id"] == "p1"][0]["unlocked"] is True


def test_status_compact_and_agents_limit(env):
    c = _client()
    full = c.get("/api/camgirls/status").get_json()
    compact = c.get("/api/camgirls/status?compact=1").get_json()
    assert full["performers"] and compact["performers"] == []
    assert compact["performers_count"] == full["performers_count"]
    agents = c.get("/api/camgirls/agents?limit=3").get_json()
    assert agents["returned"] == 3 and agents["count"] >= 5


def test_performer_landing_page_renders_from_new_template(env):
    r = _client().get("/camgirls/p/p1/")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "Test — Camgirls Studio" in body and "{{" not in body
    assert 'id="cg-age-gate"' in body  # the page used to have no way to pass the age check


def test_performer_template_is_not_served_as_static_page():
    assert not os.path.exists(os.path.join(ROOT, "camgirls", "performer.html"))
    assert os.path.isfile(os.path.join(ROOT, "backend", "templates", "camgirls", "performer.html"))


# ---------------------------------------------------------------- explorer fallback

def test_explorer_falls_back_when_self_hosted_explorer_is_down(monkeypatch):
    import backend.services.camgirls_status_service as st

    cfg = {
        "explorer_base_url": "https://camgirls.example.test/",
        "explorer_fallback_base_url": "https://chainz.cryptoid.info/mn2/",
        "explorer_kind": "iquidus",
    }
    monkeypatch.setattr(st, "load_explorer_config", lambda: cfg)
    monkeypatch.setattr(st, "_probe_explorer", lambda url: False)
    down = st.explorer_info()
    assert down["degraded"] is True and down["url"].startswith("https://chainz.cryptoid.info")
    # Chainz Cryptoid expects address.dws?<addr>.htm (not ?addr=).
    assert down["address_url"].endswith("address.dws?{q}.htm")
    monkeypatch.setattr(st, "_probe_explorer", lambda url: True)
    up = st.explorer_info()
    assert up["degraded"] is False and up["url"] == "https://camgirls.example.test/"
    assert up["address_url"] == "https://camgirls.example.test/address/{q}"


def test_explorer_probe_treats_502_as_down(monkeypatch):
    import urllib.error

    import backend.services.camgirls_status_service as st

    def fake_open(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, None)

    monkeypatch.setattr(st.urllib.request, "urlopen", fake_open)
    st._explorer_probe_cache.update({"at": 0.0, "url": "", "ok": None})
    assert st._probe_explorer("https://down.example.test/") is False
    monkeypatch.setenv("CAMGIRLS_EXPLORER_PROBE", "0")
    assert st._probe_explorer("https://other.example.test/") is None


# ---------------------------------------------------------------- frontend

JS_FILES = ["camgirls.js", "camgirls-studio.js", "camgirls-api-base.js", "camgirls-livekit-voice.js", "camgirls-nav-fix.js"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("name", JS_FILES)
def test_camgirls_scripts_parse(name):
    path = os.path.join(ROOT, "static", "js", name)
    out = subprocess.run(["node", "--check", path], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr


def _read(*parts):
    with open(os.path.join(ROOT, *parts), "r", encoding="utf-8") as f:
        return f.read()


def test_studio_script_has_balanced_fetch_calls():
    src = _read("static", "js", "camgirls-studio.js")
    assert "fetch(apiUrl(" not in src
    assert "cgFetchJson" in src
    assert "global.CamgirlsStudio = {" in src


def test_page_sends_age_confirmation_and_never_user_mismatch_bodies():
    src = _read("static", "js", "camgirls.js")
    assert "confirm: true" in src
    # spending bodies must not carry a localStorage id that could differ from the session user
    assert "body: { user_id: uid()" not in src
    assert "MnUserId.get(" not in src


def test_pages_load_the_current_script_versions():
    index = _read("camgirls", "index.html")
    perf = _read("backend", "templates", "camgirls", "performer.html")
    # The index page ships a newer camgirls.js cache buster (b) than the performer template (a).
    assert "camgirls.js?v=20261213b" in index and "camgirls-studio.js?v=20261213a" in index
    assert "camgirls.js?v=20261213a" in perf and "camgirls-studio.js?v=20261213a" in perf
    assert 'id="cg-search"' in index and 'id="cg-more"' in index
    assert "data-base=\"https://camgirls.masternoder.dk\"" not in index


def test_ci_list_and_gitignore_cover_new_files():
    assert "tests/unit/test_camgirls_hardening.py" in _read("tests", "ci_unit_tests.txt")
    assert "data/camgirls_locks/" in _read(".gitignore")
