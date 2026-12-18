"""Repeat-use regression tests for the /economy/ page and its engagement store.

Covers: the cross-process JSON store (lost updates, shared temp file, corrupt
file handling, read paths that must not write), repeated heartbeat / claim /
tip calls through the routes, the claim-failure streak restore, the
daily-cap message data, the limb-head cache, and the page script's sign-in
detection (the page must not depend on a MnUserId.get() that does not exist).
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import shutil
import subprocess
import time

import pytest
from flask import Flask

import backend.routes.economy_routes as routes
import backend.services.economy_engagement_service as eng

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JS_PATH = os.path.join(ROOT, "static", "js", "economy-machine.js")
USER_ID_JS = os.path.join(ROOT, "static", "js", "user-id.js")
HTML_PATH = os.path.join(ROOT, "economy", "index.html")


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    path = str(tmp_path / "economy_engagement.json")
    monkeypatch.setattr(eng, "_STORE", path)
    monkeypatch.setattr(eng, "get_mn2_balance", lambda uid: 1.0)
    eng.reset_head_cache()
    yield path
    eng.reset_head_cache()


def _credit_ok(monkeypatch):
    monkeypatch.setattr(eng, "credit_engagement", lambda uid, amt, **k: {"ok": True, "credit": {}})


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- store ----

def _writer(store, uid, beats, q):
    eng._STORE = store
    eng.credit_engagement = lambda u, a, **k: {"ok": True, "credit": {}}
    errs = 0
    for _ in range(beats):
        try:
            eng.record_heartbeat_earn(user_id=uid)
        except Exception:
            errs += 1
    q.put(errs)


def _reader(store, reads, q):
    eng._STORE = store
    errs = 0
    for _ in range(reads):
        try:
            eng.leaderboard(limit=10)
            eng.leaderboard(limit=5, period="weekly")
            eng.activity_feed(limit=8)
            eng.user_stats("reader_me")
        except Exception:
            errs += 1
    q.put(errs)


@pytest.mark.skipif("fork" not in mp.get_all_start_methods(), reason="needs fork")
def test_store_survives_concurrent_processes(store):
    """Writers (heartbeats) and readers (monitor polls) in separate processes lose nothing."""
    seed = {"users": {"seed%d" % i: {"user_id": "seed%d" % i, "earned_mn2": 1.0 + i} for i in range(10)},
            "views": 0, "events": []}
    with open(store, "w", encoding="utf-8") as fh:
        json.dump(seed, fh)
    ctx = mp.get_context("fork")
    q = ctx.Queue()
    beats = 60
    procs = [ctx.Process(target=_writer, args=(store, "alice", beats, q)),
             ctx.Process(target=_writer, args=(store, "bob", beats, q))]
    procs += [ctx.Process(target=_reader, args=(store, 60, q)) for _ in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
        assert p.exitcode == 0
    assert sum(q.get(timeout=5) for _ in procs) == 0, "no call may raise"
    data = _load(store)
    assert data["users"]["alice"]["heartbeats"] == beats
    assert data["users"]["bob"]["heartbeats"] == beats
    assert all("seed%d" % i in data["users"] for i in range(10))
    assert not [f for f in os.listdir(os.path.dirname(store)) if f.endswith(".tmp")]


def test_read_paths_do_not_write(store):
    eng.record_view(user_id="alice")
    eng.user_stats("alice")  # first call may legitimately settle challenge state
    before = os.stat(store).st_mtime_ns
    time.sleep(0.02)
    for _ in range(3):
        eng.leaderboard(limit=10)
        eng.leaderboard(limit=5, period="weekly")
        eng.activity_feed(limit=5)
        eng.user_stats("alice")
        eng.monitor(user_id="alice")
    assert os.stat(store).st_mtime_ns == before


def test_corrupt_store_is_quarantined_and_restored_from_bak(store):
    eng.record_view(user_id="alice")
    eng.record_view(user_id="alice")   # second write leaves a .bak of the first
    assert os.path.isfile(store + ".bak")
    with open(store, "w", encoding="utf-8") as fh:
        fh.write('{"users": {"alice": ')  # truncated JSON
    stats = eng.user_stats("alice")
    assert stats["views"] >= 1
    assert [f for f in os.listdir(os.path.dirname(store)) if ".corrupt-" in f]
    # the next write must not have wiped the restored data
    assert _load(store)["users"]["alice"]["views"] >= 1


def test_corrupt_store_without_backup_keeps_the_bad_file(store):
    with open(store, "w", encoding="utf-8") as fh:
        fh.write("not json")
    assert eng.leaderboard()["count"] == 0
    kept = [f for f in os.listdir(os.path.dirname(store)) if ".corrupt-" in f]
    assert kept, "the unreadable file must be kept for recovery, not overwritten"


# ------------------------------------------------------------ streak etc ----

def test_failed_claim_credit_restores_streak(store, monkeypatch):
    day = eng._utc_day()
    prev = eng._prev_utc_day(day)
    with open(store, "w", encoding="utf-8") as fh:
        json.dump({"users": {"alice": {"user_id": "alice", "daily_visit_claimed": prev,
                                        "streak_days": 4, "streak_best": 6}}, "views": 0, "events": []}, fh)
    monkeypatch.setattr(eng, "credit_engagement", lambda *a, **k: {"ok": False})
    out = eng.claim_daily_visit(user_id="alice")
    assert not out["ok"]
    row = _load(store)["users"]["alice"]
    assert (row["daily_visit_claimed"], row["streak_days"], row["streak_best"]) == (prev, 4, 6)
    # and the claim still works afterwards, continuing the streak
    _credit_ok(monkeypatch)
    out = eng.claim_daily_visit(user_id="alice")
    assert out["ok"] and out["streak_days"] == 5


def test_daily_cap_reached_reports_reset_time(store, monkeypatch):
    _credit_ok(monkeypatch)
    with open(store, "w", encoding="utf-8") as fh:
        json.dump({"users": {"alice": {"user_id": "alice", "last_day": eng._utc_day(),
                                        "daily_earned_mn2": eng.DAILY_EARN_CAP_MN2}}, "views": 0, "events": []}, fh)
    out = eng.claim_daily_visit(user_id="alice")
    assert out["error"] == "daily_cap_reached"
    assert 0 < out["seconds_until_reset"] <= 86401
    me = eng.user_stats("alice")
    assert me["daily_cap_reached"] is True
    assert me["daily_visit_claimed"] is False  # claim stays available for tomorrow


def test_user_stats_has_countdown_and_recent_activity(store, monkeypatch):
    _credit_ok(monkeypatch)
    eng.claim_daily_visit(user_id="alice")
    eng.record_view(user_id="alice")
    me = eng.user_stats("alice")
    assert me["daily_visit_claimed"] is True
    assert 0 < me["daily_claim_seconds_left"] <= 86401
    assert me["recent_activity"] and me["recent_activity"][0]["kind"] == "earn"
    assert all(ev["kind"] != "view" for ev in me["recent_activity"])
    other = eng.user_stats("bob")
    assert other["recent_activity"] == []


# ------------------------------------------------------------- head cache ----

def test_head_call_caches_success_and_failure():
    calls = []

    def ok():
        calls.append(1)
        return {"ok": True}

    assert eng.head_call("t", ok)["ok"] and eng.head_call("t", ok)["ok"]
    assert len(calls) == 1
    fails = []

    def bad():
        fails.append(1)
        return {"ok": False, "error": "unreachable"}

    eng.head_call("f", bad)
    eng.head_call("f", bad)
    assert len(fails) == 1
    assert eng.head_recently_down()


def test_head_state_classification():
    assert eng.head_state({"ok": True}) == "online"
    assert eng.head_state({"ok": False, "error": "http_503", "detail": ""}) == "starting"
    assert eng.head_state({"ok": False, "error": "x", "detail": "daemon_starting: loading"}) == "starting"
    assert eng.head_state({"ok": False, "error": "unreachable"}) == "offline"


# ---------------------------------------------------------- route repeats ----

@pytest.fixture()
def client(monkeypatch):
    import backend.services.account_security_service as sec
    import backend.services.account_session_service as sess

    monkeypatch.setattr(sess, "is_session_revoked", lambda *a, **k: False, raising=False)
    monkeypatch.setattr(sec, "check_real_money_action", lambda uid, verification_token=None: None)
    _credit_ok(monkeypatch)
    balance = {"v": 1.0}
    monkeypatch.setattr(eng, "get_mn2_balance", lambda uid: balance["v"])

    def fake_debit(uid, amt, **k):
        if balance["v"] + 1e-12 < amt:
            return {"ok": False, "error": "insufficient_mn2", "mn2_balance": balance["v"], "need_mn2": amt}
        balance["v"] = round(balance["v"] - amt, 8)
        return {"ok": True, "mn2_balance": balance["v"], "debited_mn2": amt}

    monkeypatch.setattr(eng, "debit_mn2", fake_debit)
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(routes.economy_bp)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = "alice"
    return c


def test_repeated_heartbeats_keep_earning(client, monkeypatch):
    monkeypatch.setattr(routes.limb, "economy_heartbeat", lambda **k: {"ok": True, "response": {}})
    earned = 0.0
    for i in range(1, 16):
        r = client.post("/api/economy/heartbeat", json={"viewer_id": "v"})
        assert r.status_code == 200
        earned += float(r.get_json()["earn"].get("earned_mn2") or 0)
        assert r.get_json()["me"]["heartbeats"] == i
    assert abs(earned - 3 * eng.HEARTBEAT_REWARD_MN2) < 1e-9


def test_heartbeat_skips_head_while_it_is_down(client, monkeypatch):
    calls = []

    def down(**k):
        calls.append(1)
        return {"ok": False, "error": "unreachable", "detail": "refused"}

    monkeypatch.setattr(routes.limb, "economy_heartbeat", down)
    for _ in range(5):
        r = client.post("/api/economy/heartbeat", json={})
        assert r.status_code == 200 and r.get_json()["head_online"] is False
    assert len(calls) == 1  # later polls do not wait on another timeout
    assert client.get("/api/economy/me").get_json()["heartbeats"] == 5


def test_claim_twice_second_is_clear_and_carries_countdown(client):
    first = client.post("/api/economy/claim-daily", json={})
    assert first.status_code == 200 and first.get_json()["ok"]
    second = client.post("/api/economy/claim-daily", json={})
    body = second.get_json()
    assert second.status_code == 400 and body["error"] == "already_claimed_today"
    assert body["me"]["daily_visit_claimed"] and body["me"]["daily_claim_seconds_left"] > 0


def test_repeated_tips_each_work_until_funds_run_out(client, monkeypatch):
    monkeypatch.setattr(routes.limb, "economy_tip", lambda **k: {"ok": True, "response": {}})
    codes = [client.post("/api/economy/tip", json={"amount_mn2": 0.4}).status_code for _ in range(4)]
    assert codes == [200, 200, 400, 400]
    assert client.post("/api/economy/tip", json={"amount_mn2": 0.4}).get_json()["error"] == "insufficient_mn2"


def test_monitor_polls_are_stable_and_report_state(client, monkeypatch):
    monkeypatch.setattr(routes.limb, "economy_status", lambda: {"ok": False, "error": "http_503", "detail": "starting"})
    client.post("/api/economy/claim-daily", json={})
    snapshots = []
    for _ in range(6):
        r = client.get("/api/economy/monitor")
        assert r.status_code == 200
        body = r.get_json()
        assert body["head_state"] == "starting" and body["me"]["user_id"] == "alice"
        snapshots.append(body["me"]["earned_mn2"])
    assert len(set(snapshots)) == 1


def test_revenue_endpoint(client, monkeypatch):
    snap = {"ok": True, "response": {"revenue_mn2": 0.27, "heartbeats": 189, "viewers_live": 0,
            "breakdown": {"tips_mn2": 0.12, "pack_volume_mn2": 0.0, "battle_volume_mn2": 0.15,
                          "treasury_volume_mn2": 0.12, "fee_bps": 100, "pack_sales": 0}}}
    monkeypatch.setattr(routes.limb, "economy_snapshot", lambda: snap)
    anon = Flask(__name__)
    anon.register_blueprint(routes.economy_bp)
    body = anon.test_client().get("/api/economy/revenue").get_json()  # public, no session
    assert body["head_online"] and [s["id"] for s in body["slices"]] == ["tips", "packs", "battles", "treasury"]
    assert body["slices"][0]["mn2"] == 0.12 and body["fee_bps"] == 100
    eng.reset_head_cache()
    monkeypatch.setattr(routes.limb, "economy_snapshot", lambda: {"ok": False, "error": "unreachable"})
    down = anon.test_client().get("/api/economy/revenue").get_json()
    assert down["head_online"] is False and down["head_state"] == "offline" and down["slices"] == []


def test_wallet_reports_daemon_starting(client, monkeypatch):
    import backend.services.mn2_wallet_service as wallet

    monkeypatch.setattr(wallet, "get_or_create_deposit_address",
                        lambda uid: {"success": False, "error": "daemon_starting: MN2 daemon is not ready (loading)"})
    body = client.post("/api/economy/wallet", json={}).get_json()
    assert body["ok"] is False and body["daemon_starting"] is True


# ------------------------------------------------------------- page script ----

def test_page_script_does_not_depend_on_missing_helpers():
    js = open(JS_PATH, encoding="utf-8").read()
    uid_js = open(USER_ID_JS, encoding="utf-8").read()
    assert "MnUserId.get" not in js and "getUserId" not in js
    assert "global.MnUserId = {" in uid_js and "get:" not in uid_js.split("global.MnUserId = {")[1].split("}")[0]
    assert "user_id:" not in js and "from_user" not in js  # identity comes from the session only
    # unload/remount harden: background polls must not flash loading chrome
    assert "opts.showLoading" in js and "deadlineResyncArmed" in js
    assert "function setText" in js and "function setHtml" in js
    assert 'pass(!1, { showLoading: !0 })' in js or 'showLoading: !0' in js
    assert "}).then(function () { schedulePoll(); });" not in js
    html = open(HTML_PATH, encoding="utf-8").read()
    for el in ("econ-status", "econ-refresh", "econ-claim-count", "econ-mine", "econ-rev-bars"):
        assert 'id="%s"' % el in html


_HARNESS = r"""
const vm = require("vm"), fs = require("fs");
const calls = [], els = {}, timers = [];
const el = () => ({ textContent: "", innerHTML: "", style: {}, hidden: false, className: "", disabled: false,
  classList: { toggle() {} }, addEventListener() {}, getAttribute() { return null; }, setAttribute() {}, removeAttribute() {}, value: "" });
const signed = process.argv[3] === "signed-in";
const win = { localStorage: { getItem: () => null, setItem() {} }, location: { search: "", origin: "https://x" }, navigator: {} };
win.window = win;
win.document = { referrer: "", hidden: false, body: el(), getElementById: id => (els[id] = els[id] || el()),
  querySelectorAll: () => [], addEventListener() {} };
win.fetch = async (url, opts) => {
  const m = (opts && opts.method) || "GET"; calls.push(m + " " + url + (opts && opts.body ? " " + opts.body : ""));
  let body = { ok: true };
  if (url.indexOf("/api/economy/monitor") === 0) body = { ok: true, head_state: "online", highscore: [], activity: [], me: signed ? { user_id: "alice", mn2_balance: 1, daily_visit_claimed: true, daily_claim_seconds_left: 3600, recent_activity: [{ kind: "earn", amount_mn2: 0.01, ts: 1 }] } : null };
  if (url.indexOf("/api/economy/revenue") === 0) body = { ok: true, head_online: true, slices: [{ id: "tips", label: "Tips", mn2: 1 }], revenue_mn2: 1, fee_bps: 100, pack_sales: 0, heartbeats: 1 };
  return { ok: true, status: 200, json: async () => body };
};
win.setTimeout = (f, ms) => { timers.push(f); return timers.length; }; win.clearTimeout = () => {};
win.setInterval = () => 0; win.clearInterval = () => {};
Object.assign(win, { URLSearchParams, console, Date, Math, Number, String, JSON, Promise, Object, Error, AbortController, Array });
const ctx = vm.createContext(win);
for (const f of ["static/js/user-id.js", "static/js/economy-machine.js"]) vm.runInContext(fs.readFileSync(process.argv[2] + "/" + f, "utf8"), ctx);
setTimeout(() => {
  console.log(JSON.stringify({ calls, banner: els["econ-status"].textContent, mine: els["econ-mine"].innerHTML, claim: els["econ-claim-daily"].textContent }));
}, 300);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("mode", ["signed-in", "guest"])
def test_page_detects_session_user_from_monitor(mode, tmp_path):
    h = tmp_path / "h.js"
    h.write_text(_HARNESS, encoding="utf-8")
    out = subprocess.run(["node", str(h), ROOT, mode], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])
    calls = res["calls"]
    assert calls[0].startswith("GET /api/economy/monitor")
    if mode == "signed-in":
        assert any(c.startswith("POST /api/economy/wallet") for c in calls), calls
        assert not any("user_id" in c for c in calls)
        assert res["claim"].startswith("Claimed - next in"), res["claim"]
        assert "earn" in res["mine"]
    else:
        assert not any(c.startswith("POST") for c in calls), calls
        assert "Sign in" in res["banner"]


_POLL_HARNESS = r"""
const vm = require("vm"), fs = require("fs");
const els = {};
const writes = { text: 0, html: 0, loadingOn: 0, loadingOff: 0 };
function el() {
  return {
    _text: "", _html: "", style: {}, hidden: !1, className: "", disabled: !1,
    classList: { toggle(name, on) { if (name === "econ-loading") { if (on) writes.loadingOn++; else writes.loadingOff++; } } },
    addEventListener() {}, getAttribute() { return null; }, setAttribute() {}, removeAttribute() {}, value: "",
    get textContent() { return this._text; },
    set textContent(v) { writes.text++; this._text = String(v); },
    get innerHTML() { return this._html; },
    set innerHTML(v) { writes.html++; this._html = String(v); },
  };
}
const win = { localStorage: { getItem: () => null, setItem() {} }, location: { search: "", origin: "https://x" }, navigator: {} };  // pragma: allowlist secret
win.window = win;
win.document = { referrer: "", hidden: !1, body: el(), getElementById: id => (els[id] = els[id] || el()),
  querySelectorAll: () => [], addEventListener() {} };
let monitors = 0;
win.fetch = async (url) => {
  let body = { ok: !0 };
  if (String(url).indexOf("/api/economy/monitor") === 0) {
    monitors += 1;
    body = { ok: !0, head_state: "online", highscore: [{ rank: 1, display_name: "a", weekly_earned_mn2: 1, streak_days: 1 }],
      activity: [{ kind: "earn", user_id: "a", amount_mn2: 0.01 }], views_total: 3,
      me: { user_id: "alice", mn2_balance: 1, earned_mn2: 1, streak_days: 2, heartbeats: 4,
        daily_visit_claimed: !0, daily_claim_seconds_left: 3600, daily_reset_seconds_left: 3600,
        daily_cap_reached: !1, recent_activity: [{ kind: "earn", amount_mn2: 0.01, ts: 1 }], invite_code: "ABC" } };
  } else if (String(url).indexOf("/api/economy/revenue") === 0) {
    body = { ok: !0, head_online: !0, slices: [{ id: "tips", label: "Tips", mn2: 1 }], revenue_mn2: 1, fee_bps: 100, pack_sales: 0, heartbeats: 1 };
  } else if (String(url).indexOf("/api/economy/wallet") === 0) {
    body = { ok: !0, deposit_address: "addr", mn2_balance: 1 };
  } else if (String(url).indexOf("/api/economy/heartbeat") === 0) {
    body = { ok: !0, head_online: !0, me: null };
  }
  return { ok: !0, status: 200, json: async () => body };
};
const timers = [];
let now = 1e12;
let nextId = 1;
win.setTimeout = (f, ms) => { const id = nextId++; timers.push({ id, f, due: now + (ms || 0), every: 0 }); return id; };
win.clearTimeout = (id) => { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); };
win.setInterval = (f, ms) => { const id = nextId++; timers.push({ id, f, due: now + (ms || 1000), every: ms || 1000 }); return id; };
win.clearInterval = (id) => win.clearTimeout(id);
win.Date = class extends Date { static now() { return now; } };
Object.assign(win, { URLSearchParams, console, Math, Number, String, JSON, Promise, Object, Error, AbortController, Array });
const ctx = vm.createContext(win);
for (const f of ["static/js/user-id.js", "static/js/economy-machine.js"]) {
  vm.runInContext(fs.readFileSync(process.argv[2] + "/" + f, "utf8"), ctx);
}
function flush() { return new Promise(r => setImmediate(r)); }
async function drain(msBudget) {
  const end = now + msBudget;
  let guard = 0;
  while (guard++ < 500) {
    await flush();
    const ready = timers.filter(t => t.due <= now).sort((a, b) => a.due - b.due);
    if (ready.length) {
      const t = ready[0];
      const idx = timers.indexOf(t);
      if (idx >= 0) timers.splice(idx, 1);
      try { await t.f(); } catch (e) {}
      if (t.every) timers.push({ id: t.id, f: t.f, due: now + t.every, every: t.every });
      continue;
    }
    if (now >= end) break;
    if (!timers.length) break;
    timers.sort((a, b) => a.due - b.due);
    now = Math.max(now, timers[0].due);
  }
}
(async () => {
  await flush(); await flush();
  await drain(1000); // boot + wallet
  const afterBoot = { monitors, loadingOn: writes.loadingOn, loadingOff: writes.loadingOff, text: writes.text, html: writes.html };
  await drain(8000 * 4 + 2000); // four background poll intervals
  console.log(JSON.stringify({
    monitors,
    loadingOn: writes.loadingOn,
    loadingOff: writes.loadingOff,
    textWrites: writes.text,
    htmlWrites: writes.html,
    afterBoot,
    textGrowth: writes.text - afterBoot.text,
    htmlGrowth: writes.html - afterBoot.html,
    claim: els["econ-claim-daily"] && els["econ-claim-daily"].textContent,
  }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_background_polls_do_not_flash_loading_chrome(tmp_path):
    """Regression: 8s polls used to toggle Refresh→Refreshing and rewrite unchanged DOM."""
    h = tmp_path / "poll.js"
    h.write_text(_POLL_HARNESS, encoding="utf-8")
    out = subprocess.run(["node", str(h), ROOT], capture_output=True, text=True, timeout=60)  # pragma: allowlist secret
    assert out.returncode == 0, out.stderr + out.stdout
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["monitors"] >= 4, res
    # Boot may show loading once; later background polls must not toggle it again.
    assert res["loadingOn"] == 1 and res["loadingOff"] == 1, res  # pragma: allowlist secret
    # Unchanged payloads should not remount list markup after boot.
    assert res["htmlGrowth"] == 0, res  # pragma: allowlist secret
    assert res["claim"].startswith("Claimed - next in"), res
