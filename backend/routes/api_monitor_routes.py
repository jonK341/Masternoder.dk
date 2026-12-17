"""
API monitor: GET /api/ serves a table dashboard of all API endpoints (status, response times).
Endpoints list from Flask url_map; probes run client-side in batches to avoid slow load.
Rows are categorized the same way as API Lab (path prefix → category).

Also exposes a focused unit-test runner (user create/login/accounting) and a
create-test-user action so ops can mint coherent profiles from /api/.
"""
from collections import defaultdict
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from flask import Blueprint, current_app, jsonify, render_template_string, request

from backend.routes.api_lab_routes import (
    build_catalog,
    category_for,
    is_try_safe,
    label_for,
    normalize_category,
)
from backend.services import ops_auth
from backend.services.website_benchmark_service import (
    benchmark_urls,
    default_urls,
    load_standards,
    merge_unit_tests_into_site_report,
    run_unit_suites_from_standards,
    score_html,
)

api_monitor_bp = Blueprint("api_monitor", __name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Allowlisted unit suites exposed on the monitor (paths relative to repo root).
MONITOR_UNIT_TEST_MODULES = [
    {
        "id": "user_create_login",
        "name": "User create → login cycle",
        "path": "tests/unit/test_user_create_login_cycle.py",
        "description": "Create, logout, login; no reminted Player_* usernames",
    },
    {
        "id": "user_inactivity",
        "name": "User inactivity auto-logoff",
        "path": "tests/unit/test_user_inactivity_autologoff.py",
        "description": "1h idle session stamps log the user off",
    },
    {
        "id": "user_logout_wallet",
        "name": "Logout / profile / wallet username",
        "path": "tests/unit/test_user_logout_profile_wallet.py",
        "description": "Durable logout, profile edits, wallet default display names",
    },
    {
        "id": "user_accounting",
        "name": "User accounting attributes",
        "path": "tests/unit/test_user_accounting_attributes.py",
        "description": "Soft-delete, privacy, sessions, export, summary",
    },
    {
        "id": "api_monitor_categories",
        "name": "API Monitor categories",
        "path": "tests/unit/test_api_monitor_categories.py",
        "description": "Endpoint categorization + category counts",
    },
    {
        "id": "website_benchmarks",
        "name": "Website benchmarks (CWV / news)",
        "path": "tests/unit/test_website_benchmarks.py",
        "description": "International-standard website / news-readiness scoring",
    },
]

_MONITOR_OPS_ENV = ("MN2_OPS_SECRET", "MN2_SCAN_SECRET", "T_OPS_SECRET")


def _monitor_ops_ok() -> bool:
    tokens = [
        request.headers.get("X-Ops-Token"),
        request.headers.get("X-Scanner-Token"),
        request.args.get("token"),
        (request.get_json(silent=True) or {}).get("token"),
    ]
    return ops_auth.secret_ok(tokens, _MONITOR_OPS_ENV)


def _module_by_id(module_id: str):
    for mod in MONITOR_UNIT_TEST_MODULES:
        if mod["id"] == module_id:
            return mod
    return None


def _resolve_unit_paths(module_ids=None):
    """Return absolute allowlisted pytest paths. Empty ids → all monitor modules."""
    selected = []
    if module_ids:
        for mid in module_ids:
            mod = _module_by_id(str(mid).strip())
            if mod:
                selected.append(mod)
    else:
        selected = list(MONITOR_UNIT_TEST_MODULES)
    paths = []
    for mod in selected:
        abs_path = os.path.join(BASE_DIR, mod["path"].replace("/", os.sep))
        if os.path.isfile(abs_path):
            paths.append(abs_path)
    return selected, paths


def _parse_pytest_counts(output: str) -> dict:
    passed = failed = skipped = 0
    # e.g. "12 passed, 1 failed, 2 skipped in 3.2s"
    m = re.search(
        r"(?:(\d+)\s+passed)?(?:,\s*)?(?:(\d+)\s+failed)?(?:,\s*)?(?:(\d+)\s+skipped)?",
        output or "",
    )
    if m:
        if m.group(1):
            passed = int(m.group(1))
        if m.group(2):
            failed = int(m.group(2))
        if m.group(3):
            skipped = int(m.group(3))
    # Prefer the summary line near the end
    for line in reversed((output or "").splitlines()):
        if " passed" in line or " failed" in line:
            pm = re.search(r"(\d+)\s+passed", line)
            fm = re.search(r"(\d+)\s+failed", line)
            sm = re.search(r"(\d+)\s+skipped", line)
            if pm or fm or sm:
                passed = int(pm.group(1)) if pm else 0
                failed = int(fm.group(1)) if fm else 0
                skipped = int(sm.group(1)) if sm else 0
                break
    return {"passed": passed, "failed": failed, "skipped": skipped}


def run_monitor_unit_tests(module_ids=None, timeout_sec: int = 180) -> dict:
    """Run allowlisted monitor unit tests via pytest. Returns a JSON-ready dict."""
    selected, paths = _resolve_unit_paths(module_ids)
    if not paths:
        return {
            "success": False,
            "run": True,
            "error": "No allowlisted unit-test files found",
            "modules": selected,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "output": "",
        }
    cmd = [sys.executable, "-m", "pytest", *paths, "-q", "--tb=line"]
    try:
        result = subprocess.run(
            cmd,
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        out = ((result.stdout or "") + (result.stderr or ""))[-12000:]
        counts = _parse_pytest_counts(out)
        return {
            "success": result.returncode == 0,
            "run": True,
            "returncode": result.returncode,
            "modules": selected,
            "paths": [os.path.relpath(p, BASE_DIR).replace("\\", "/") for p in paths],
            "output": out,
            **counts,
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "run": True,
            "error": f"Tests timed out ({timeout_sec}s)",
            "modules": selected,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "output": "Timeout.",
        }
    except Exception as exc:
        return {
            "success": False,
            "run": True,
            "error": str(exc),
            "modules": selected,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "output": str(exc),
        }


def create_monitor_test_user(
    user_id: str = None,
    username: str = None,
    ip_address: str = None,
    user_agent: str = None,
) -> dict:
    """Create a coherent test user through onboarding + DB profile (same contract as unit tests)."""
    from backend.services.user_identity_store import (
        normalize_user_id,
        validate_new_user_id,
    )
    from backend.services.user_onboarding import user_onboarding

    stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    raw_id = (user_id or f"mon_test_{stamp}").strip()
    uid = normalize_user_id(raw_id) or f"mon_test_{stamp}"
    ok, uid, why = validate_new_user_id(uid)
    if not ok:
        return {"success": False, "error": why or "invalid_user_id", "code": "invalid_user_id"}

    display = (username or f"MonitorTest_{stamp[-6:]}").strip() or f"MonitorTest_{stamp[-6:]}"
    request_data = {
        "user_agent": user_agent or "API-Monitor/unit-create",
        "ip_address": ip_address or "127.0.0.1",
        "language": "en",
        "referral_source": "api_monitor",
        "landing_page": "/api/",
        "preferences": {"username": display},
    }
    result = user_onboarding.create_new_user(request_data, uid)
    if not result.get("success"):
        return {
            "success": False,
            "error": result.get("error") or "create_failed",
            "code": result.get("code") or ("user_exists" if result.get("existing") else "create_failed"),
            "user_id": uid,
            "existing": bool(result.get("existing")),
            "result": result,
        }

    created_uid = result.get("user_id") or uid
    profile_uname = ((result.get("profile") or {}).get("username") or "").strip()
    uname = display or profile_uname
    db_account = None
    try:
        from backend.services.user_db_service import ensure_user_account, ensure_user_profile

        db_account = ensure_user_account(
            created_uid,
            username=uname or None,
            ip_address=ip_address or "127.0.0.1",
        )
        ensure_user_profile(
            created_uid,
            username=uname or None,
            preferences={"username": uname} if uname else None,
        )
    except Exception as exc:
        db_account = {"error": str(exc)}

    return {
        "success": True,
        "created": True,
        "user_id": created_uid,
        "username": uname,
        "display_name": uname,
        "profile": result.get("profile"),
        "db_account": db_account,
        "source": "api_monitor",
    }

# Fallback if url_map not available
MONITOR_ENDPOINTS_FALLBACK = [
    "/api/health", "/api/version", "/api/points/all", "/api/stats/summary",
    "/api/trophies/list", "/api/frontpage/init", "/api/battle/stats", "/api/mn2/balance",
    "/api/mn2/health", "/api/mn2/network-overview", "/api/mn2/explorer/status",
    "/api/game/hunters/battle-bridge-snapshot",
    "/api/game/epic/progress", "/api/game/crypto/level-rewards",
    "/api/lab/chapter2-research",
    "/api/lab/technologies",
    "/api/lab/progression",
    "/api/lab/v2/status",
    "/api/lab/explore",
    "/api/agents/status",
    "/api/compendium/access",
    "/api/trophies/level",
    "/api/system/log-check",
]


def _probe(url: str, timeout: float = 8) -> dict:
    """Probe one URL; return {ok, status_code, time_ms, error, body_preview}."""
    start = time.perf_counter()
    try:
        req = urllib.request.Request(url, method="GET", headers={"User-Agent": "API-Monitor/1"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            elapsed_ms = (time.perf_counter() - start) * 1000
            body = r.read()
            try:
                preview = json.dumps(json.loads(body.decode())[:1])[:120] if body else ""
            except Exception:
                preview = (body[:80].decode(errors="replace") + "…") if body else ""
            return {
                "ok": True,
                "status_code": r.status,
                "time_ms": round(elapsed_ms, 1),
                "error": None,
                "body_preview": preview,
            }
    except urllib.error.HTTPError as e:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return {
            "ok": False,
            "status_code": e.code,
            "time_ms": round(elapsed_ms, 1),
            "error": str(e.reason) if e.reason else str(e),
            "body_preview": None,
        }
    except Exception as e:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return {
            "ok": False,
            "status_code": None,
            "time_ms": round(elapsed_ms, 1),
            "error": str(e),
            "body_preview": None,
        }


MONITOR_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>API Monitor — MasterNoder</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=Outfit:wght@400;600;700&display=swap" rel="stylesheet">
  <style>
    :root {
      --bg: #061018; --card: rgba(10, 22, 34, 0.92); --text: #e8f1f8; --muted: #8aa0b6;
      --ok: #2ad4a2; --err: #ef6b78; --accent: #2ad4a2; --border: #1e3348; --ink: #041018;
    }
    * { box-sizing: border-box; }
    body {
      font-family: "Outfit", system-ui, sans-serif;
      background:
        radial-gradient(900px 420px at 8% -8%, rgba(42, 212, 162, 0.16), transparent 55%),
        radial-gradient(700px 380px at 92% 0%, rgba(56, 140, 210, 0.14), transparent 50%),
        var(--bg);
      color: var(--text); margin: 0; padding: 1.25rem; line-height: 1.45; font-size: 14px;
    }
    .header { display: flex; align-items: flex-end; justify-content: space-between; flex-wrap: wrap; gap: 0.75rem; margin-bottom: 1rem; max-width: 1200px; margin-left: auto; margin-right: auto; }
    .brand { font-size: 0.72rem; letter-spacing: 0.16em; text-transform: uppercase; color: var(--accent); margin: 0 0 0.35rem; font-weight: 600; }
    h1 { font-size: 1.7rem; font-weight: 700; margin: 0; letter-spacing: -0.03em; }
    .sub { color: var(--muted); font-size: 0.9rem; margin: 0.35rem 0 0; max-width: 40rem; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap: 0.7rem; margin: 0 auto 1rem; max-width: 1200px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 0.85rem 0.9rem; text-align: center; }
    .card .val { font-size: 1.35rem; font-weight: 700; line-height: 1.2; font-variant-numeric: tabular-nums; }
    .card .lbl { font-size: 0.7rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; margin-top: 0.2rem; }
    .card.ok .val { color: var(--ok); }
    .card.fail .val { color: var(--err); }
    .card.skip .val, .card.ts .val { color: var(--muted); }
    .actions { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
    .btn { padding: 0.5rem 1rem; background: var(--accent); color: var(--ink); border: none; border-radius: 10px; cursor: pointer; font-size: 0.875rem; font-weight: 700; font-family: inherit; }
    .btn:hover { filter: brightness(1.06); }
    .btn:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn.ghost { background: transparent; color: var(--muted); border: 1px solid var(--border); font-weight: 600; }
    .toolbar { display: flex; gap: 0.6rem; flex-wrap: wrap; max-width: 1200px; margin: 0 auto 0.85rem; }
    input[type="search"], select {
      background: #081522; color: var(--text); border: 1px solid var(--border); border-radius: 10px;
      padding: 0.55rem 0.75rem; font: inherit; min-width: 180px;
    }
    .wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 12px; background: var(--card); max-width: 1200px; margin: 0 auto; }
    table { width: 100%; border-collapse: collapse; min-width: 640px; }
    th { text-align: left; padding: 0.6rem 0.85rem; background: #0a1824; color: var(--muted); font-weight: 600; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.04em; border-bottom: 1px solid var(--border); }
    td { padding: 0.5rem 0.85rem; border-bottom: 1px solid var(--border); font-size: 0.875rem; }
    tr:last-child td { border-bottom: none; }
    tr:hover { background: rgba(255,255,255,0.02); }
    tr.hidden { display: none; }
    .path { word-break: break-all; font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: 0.78rem; }
    .cat { color: var(--muted); font-size: 0.78rem; }
    .badge { display: inline-block; padding: 0.18rem 0.5rem; border-radius: 6px; font-size: 0.72rem; font-weight: 600; }
    .badge.ok { background: rgba(42,212,162,0.14); color: var(--ok); }
    .badge.fail { background: rgba(239,107,120,0.14); color: var(--err); }
    .badge.pending, .badge.skip { background: rgba(138,160,182,0.15); color: var(--muted); }
    .code-ok { color: var(--ok); font-variant-numeric: tabular-nums; }
    .code-fail { color: var(--err); font-variant-numeric: tabular-nums; }
    .time { font-variant-numeric: tabular-nums; color: var(--muted); }
    #loading { color: var(--muted); font-size: 0.875rem; padding: 0.85rem 0; max-width: 1200px; margin: 0.6rem auto 0; }
    .method { font-family: "IBM Plex Mono", monospace; font-size: 0.68rem; font-weight: 600; color: var(--muted); }
    .try-link { color: var(--accent); font-size: 0.78rem; font-weight: 600; white-space: nowrap; }
    .try-link:hover { text-decoration: underline; }
    a.btn { display: inline-flex; align-items: center; text-decoration: none; }
  </style>
</head>
<body>
  <div class="header">
    <div>
      <p class="brand">MasterNoder</p>
      <h1>API Monitor</h1>
      <p class="sub">Probe live <code>/api</code> routes. Use <strong>Try</strong> on any row to open that endpoint in API Lab.</p>
    </div>
    <div class="actions">
      <a class="btn" href="/api-lab/">Open API Lab</a>
      <button class="btn ghost" id="btn-other" type="button">Show other</button>
      <button class="btn ghost" id="btn-run" onclick="runProbes()">Probe visible</button>
    </div>
  </div>
  <div class="cards">
    <div class="card ok"><div class="val" id="ok-count">0</div><div class="lbl">OK</div></div>
    <div class="card fail"><div class="val" id="fail-count">0</div><div class="lbl">Fail</div></div>
    <div class="card skip"><div class="val" id="skip-count">0</div><div class="lbl">Skip</div></div>
    <div class="card total"><div class="val" id="total-count">0</div><div class="lbl">Visible</div></div>
    <div class="card ts"><div class="val" id="ts">—</div><div class="lbl">Last check</div></div>
  </div>
  <div class="toolbar">
    <input id="q" type="search" placeholder="Filter path or category" autocomplete="off">
    <select id="cat"><option value="all">All categories</option></select>
  </div>
  <div class="wrap">
    <table>
      <thead><tr><th>Method</th><th>Endpoint</th><th>Category</th><th>Lab</th><th>Status</th><th>Code</th><th>Time</th></tr></thead>
      <tbody id="tbody"></tbody>
    </table>
  </div>
  <p id="loading">Loading endpoints…</p>
  <script>
    var base = window.location.origin || '';
    var BATCH = 6;
    var allRows = [];
    var showOther = false;
    function el(id) { return document.getElementById(id); }
    var FALLBACK_ENDPOINTS = ['/api/health','/api/version','/api/points/all','/api/stats/summary','/api/trophies/list','/api/frontpage/init','/api/battle/stats','/api/mn2/balance','/api/lab/v2/status'];
    function fetchEndpoints() {
      return fetch(base + '/api/monitor/endpoints?internal=' + (showOther ? '1' : '0'), { headers: { 'Accept': 'application/json' } })
        .then(function(r) {
          if (!r.ok) throw new Error('Endpoints request failed: ' + r.status);
          return r.json();
        })
        .then(function(data) {
          var eps = (data && data.endpoints) ? data.endpoints : [];
          if (eps.length === 0) eps = FALLBACK_ENDPOINTS.map(function(p) { return { path: p, methods: ['GET'], probe: true, category: 'health', label: 'Health', internal: false }; });
          return { endpoints: eps, categories: (data && data.categories) || [] };
        });
    }
    function fillCategories(categories) {
      var sel = el('cat');
      var current = sel.value || 'all';
      sel.innerHTML = '<option value="all">All categories</option>';
      categories.forEach(function(c) {
        var opt = document.createElement('option');
        opt.value = c.id;
        opt.textContent = c.label + ' (' + c.count + ')';
        sel.appendChild(opt);
      });
      sel.value = current;
      if (![].some.call(sel.options, function(o) { return o.value === current; })) sel.value = 'all';
    }
    function applyFilter() {
      var q = (el('q').value || '').trim().toLowerCase();
      var cat = el('cat').value || 'all';
      var visible = 0, skip = 0;
      allRows.forEach(function(r) {
        var matchCat = cat === 'all' || r.category === cat;
        var matchQ = !q || r.path.toLowerCase().indexOf(q) >= 0 || (r.category || '').indexOf(q) >= 0 || (r.label || '').toLowerCase().indexOf(q) >= 0;
        var show = matchCat && matchQ;
        r.tr.classList.toggle('hidden', !show);
        if (show) {
          visible++;
          if (!r.probe) skip++;
        }
      });
      el('total-count').textContent = visible;
      el('skip-count').textContent = skip;
    }
    function labHref(path, methods) {
      var method = 'GET';
      var list = methods || [];
      if (list.indexOf('GET') >= 0) method = 'GET';
      else if (list.length) method = list[0];
      return '/api-lab/?path=' + encodeURIComponent(path) + '&method=' + encodeURIComponent(method);
    }
    function renderTable(endpoints, categories) {
      var tbody = el('tbody');
      tbody.innerHTML = '';
      allRows = endpoints.map(function(ep) {
        var tr = document.createElement('tr');
        var methods = (ep.methods || ['GET']).join(',');
        var href = labHref(ep.path, ep.methods || ['GET']);
        tr.innerHTML =
          '<td class="method">' + methods + '</td>' +
          '<td class="path"><a class="try-link" href="' + href + '" title="Open in API Lab">' + ep.path + '</a></td>' +
          '<td class="cat">' + (ep.label || ep.category || '') + '</td>' +
          '<td><a class="try-link" href="' + href + '">Try →</a></td>' +
          '<td><span class="badge ' + (ep.probe ? 'pending' : 'skip') + '" data-status>' + (ep.probe ? '—' : 'Skip') + '</span></td>' +
          '<td class="time" data-code>—</td>' +
          '<td class="time" data-time>—</td>';
        tbody.appendChild(tr);
        return { tr: tr, path: ep.path, probe: !!ep.probe, category: ep.category || '', label: ep.label || '' };
      });
      fillCategories(categories);
      applyFilter();
      el('loading').textContent = endpoints.length + ' endpoints loaded. Click “Probe visible” when you want live checks (avoids flooding the server).';
      el('ok-count').textContent = '0';
      el('fail-count').textContent = '0';
      el('ts').textContent = '—';
    }
    function runProbes() {
      el('loading').textContent = 'Probing…';
      el('btn-run').disabled = true;
      var toProbe = allRows.filter(function(r) { return r.probe && !r.tr.classList.contains('hidden'); });
      var skip = allRows.filter(function(r) { return !r.tr.classList.contains('hidden') && !r.probe; }).length;
      el('skip-count').textContent = skip;
      var ok = 0, fail = 0;
      el('ok-count').textContent = '0';
      el('fail-count').textContent = '0';
      function runBatch(offset) {
        var batch = toProbe.slice(offset, offset + BATCH);
        if (batch.length === 0) {
          el('loading').textContent = 'Done.';
          el('btn-run').disabled = false;
          el('ts').textContent = new Date().toLocaleTimeString();
          return;
        }
        Promise.all(batch.map(function(r) {
          var start = performance.now();
          return fetch(base + r.path, { method: 'GET', headers: { 'Accept': 'application/json' } })
            .then(function(res) {
              var time = Math.round(performance.now() - start);
              var ok_ = res.status >= 200 && res.status < 400;
              if (ok_) ok++; else fail++;
              var statusEl = r.tr.querySelector('[data-status]');
              var codeEl = r.tr.querySelector('[data-code]');
              var timeEl = r.tr.querySelector('[data-time]');
              statusEl.textContent = ok_ ? 'OK' : 'Fail';
              statusEl.className = 'badge ' + (ok_ ? 'ok' : 'fail');
              codeEl.textContent = res.status;
              codeEl.className = ok_ ? 'code-ok' : 'code-fail';
              timeEl.textContent = time + ' ms';
            })
            .catch(function(e) {
              fail++;
              r.tr.querySelector('[data-status]').textContent = 'Err';
              r.tr.querySelector('[data-status]').className = 'badge fail';
              r.tr.querySelector('[data-code]').textContent = '—';
              r.tr.querySelector('[data-code]').className = 'code-fail';
              r.tr.querySelector('[data-time]').textContent = (e.message || String(e)).slice(0, 18);
            })
            .finally(function() {
              el('ok-count').textContent = ok;
              el('fail-count').textContent = fail;
            });
        })).then(function() { runBatch(offset + BATCH); });
      }
      runBatch(0);
    }
    function reload() {
      el('loading').textContent = 'Loading endpoints…';
      el('btn-run').disabled = true;
      fetchEndpoints()
        .then(function(payload) {
          renderTable(payload.endpoints, payload.categories);
          el('btn-run').disabled = false;
        })
        .catch(function(e) {
          el('loading').textContent = 'Error: ' + (e.message || e);
          el('btn-run').disabled = false;
        });
    }
    el('q').addEventListener('input', applyFilter);
    el('cat').addEventListener('change', applyFilter);
    el('btn-other').addEventListener('click', function() {
      showOther = !showOther;
      el('btn-other').textContent = showOther ? 'Hide other' : 'Show other';
      reload();
    });
    reload();
  </script>
</body>
</html>
"""

def _annotate_endpoint(path: str, methods: list, probe: bool) -> dict:
    category = normalize_category(category_for(path))
    return {
        "path": path,
        "methods": sorted(methods) if methods else ["GET"],
        "probe": probe,
        "category": category,
        "category_label": label_for(category),
    }


def _categories_for(endpoints: list) -> list:
    counts = defaultdict(int)
    for ep in endpoints:
        counts[ep.get("category") or "root"] += 1
    return [
        {"id": key, "label": label_for(key), "count": counts[key]}
        for key in sorted(counts, key=lambda k: (-counts[k], k))
    ]


def _get_api_endpoints():
    """List all /api routes from Flask url_map with category metadata."""
    seen = set()
    out = []
    try:
        for rule in current_app.url_map.iter_rules():
            path = rule.rule
            if not path.startswith("/api") or path in ("/api", "/api/"):
                continue
            methods = [m for m in rule.methods if m not in ("HEAD", "OPTIONS")]
            if not methods:
                continue
            key = (path, tuple(sorted(methods)))
            if key in seen:
                continue
            seen.add(key)
            has_params = "<" in path
            out.append(_annotate_endpoint(path, methods, not has_params and "GET" in methods))
        out.sort(key=lambda x: (x.get("category") or "", x["path"]))
        if not out:
            out = [
                _annotate_endpoint(p, ["GET"], True) for p in MONITOR_ENDPOINTS_FALLBACK
            ]
    except Exception:
        out = [
            _annotate_endpoint(p, ["GET"], True) for p in MONITOR_ENDPOINTS_FALLBACK
        ]
    return out


def _monitor_payload(include_internal: bool = False) -> dict:
    """Build monitor endpoints from the shared API Lab catalog."""
    try:
        catalog = build_catalog(current_app.url_map.iter_rules())
    except Exception:
        catalog = {
            "endpoints": [
                {"method": "GET", "path": p, "category": "health", "try_safe": True, "internal": False}
                for p in MONITOR_ENDPOINTS_FALLBACK
            ],
            "categories": [{"id": "health", "label": "Health", "count": len(MONITOR_ENDPOINTS_FALLBACK), "internal": False}],
        }

    by_path = {}
    for row in catalog.get("endpoints") or []:
        if not include_internal and row.get("internal"):
            continue
        path = row["path"]
        entry = by_path.get(path)
        if entry is None:
            entry = {
                "path": path,
                "methods": [],
                "category": row.get("category") or "more",
                "label": next(
                    (c["label"] for c in catalog.get("categories", []) if c["id"] == row.get("category")),
                    row.get("category") or "Other",
                ),
                "internal": bool(row.get("internal")),
                "probe": False,
            }
            by_path[path] = entry
        method = row["method"]
        if method not in entry["methods"]:
            entry["methods"].append(method)
        if is_try_safe(method, path):
            entry["probe"] = True

    endpoints = sorted(by_path.values(), key=lambda item: (item["category"], item["path"]))
    for item in endpoints:
        item["methods"] = sorted(item["methods"])

    categories = catalog.get("categories") or []
    if not include_internal:
        categories = [c for c in categories if not c.get("internal")]
    # Recompute counts for filtered set
    counts = {}
    for item in endpoints:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    categories = [
        {**c, "count": counts.get(c["id"], 0)}
        for c in categories
        if counts.get(c["id"], 0) > 0
    ]
    return {
        "success": True,
        "endpoints": endpoints,
        "categories": categories,
        "count": len(endpoints),
        "internal_hidden": not include_internal,
    }


@api_monitor_bp.route("/api/monitor/endpoints", methods=["GET"])
def monitor_endpoints_json():
    """Return cleaned API endpoints (path, methods, category, probe) for the table."""
    include_internal = (request.args.get("internal") or "").strip().lower() in (
        "1", "true", "yes", "all",
    )
    payload = _monitor_payload(include_internal=include_internal)
    category = (request.args.get("category") or "").strip().lower()
    if category and category != "all":
        endpoints = [ep for ep in payload["endpoints"] if ep.get("category") == category]
        payload = {
            **payload,
            "endpoints": endpoints,
            "count": len(endpoints),
            "filtered": True,
        }
    else:
        payload["filtered"] = False
    return jsonify(payload)


@api_monitor_bp.route("/api/", methods=["GET"], strict_slashes=False)
@api_monitor_bp.route("/api", methods=["GET"])
def monitor_page():
    """Serve the API monitor table (HTML). Endpoints loaded via /api/monitor/endpoints."""
    base = request.url_root.rstrip("/")
    base_js = json.dumps(base)
    return render_template_string(
        MONITOR_HTML,
        base=base,
        base_js=base_js,
    ), 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store, max-age=0"}


@api_monitor_bp.route("/api/monitor/status", methods=["GET"])
def monitor_status_json():
    """Mounted-route census for the debugger health card.

    The previous implementation HTTP-probed every API route from inside the
    request. On a single uWSGI worker that calls back into the same process
    and hangs until the proxy times out. This reports routes that are actually
    registered, which is what the health card can answer without a self-request.
    """
    rules = []
    try:
        for rule in current_app.url_map.iter_rules():
            path = rule.rule or ""
            if not path.startswith("/api/"):
                continue
            methods = sorted(m for m in (rule.methods or set()) if m not in {"HEAD", "OPTIONS"})
            rules.append({
                "path": path,
                "methods": methods,
                "ok": True,
                "mounted": True,
            })
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "check": "mounted_routes",
            "live_probe": False,
            "ok": 0,
            "fail": 1,
            "total": 0,
            "endpoints": [],
        }), 200
    rules.sort(key=lambda item: item["path"])
    return jsonify({
        "success": True,
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "check": "mounted_routes",
        "live_probe": False,
        "ok": len(rules),
        "fail": 0,
        "total": len(rules),
        "endpoints": rules,
    })


@api_monitor_bp.route("/api/monitor/unit-tests", methods=["GET", "POST"])
def monitor_unit_tests():
    """List or run allowlisted API Monitor unit tests (user create suite + categories)."""
    if request.method == "GET" and request.args.get("run") not in ("1", "true", "yes"):
        return jsonify({
            "success": True,
            "run": False,
            "modules": MONITOR_UNIT_TEST_MODULES,
            "description": "User create/login/accounting unit tests + monitor categories.",
            "create_user": "/api/monitor/create-user",
        })

    if not _monitor_ops_ok():
        return jsonify({
            "success": False,
            "error": "Ops authorization required to run unit tests",
            "code": "ops_forbidden",
            "modules": MONITOR_UNIT_TEST_MODULES,
        }), 403

    body = request.get_json(silent=True) or {}
    raw_modules = body.get("modules")
    if raw_modules is None:
        raw_modules = request.args.getlist("module") or request.args.getlist("modules")
    if isinstance(raw_modules, str):
        raw_modules = [p.strip() for p in raw_modules.split(",") if p.strip()]
    module_ids = list(raw_modules) if raw_modules else None
    result = run_monitor_unit_tests(module_ids)
    status = 200 if result.get("success") or result.get("run") else 500
    return jsonify(result), status


@api_monitor_bp.route("/api/monitor/create-user", methods=["POST"])
def monitor_create_user():
    """Mint a coherent test user via onboarding (same path the unit tests protect)."""
    if not _monitor_ops_ok():
        return jsonify({
            "success": False,
            "error": "Ops authorization required to create test users",
            "code": "ops_forbidden",
        }), 403

    data = request.get_json(silent=True) or {}
    result = create_monitor_test_user(
        user_id=data.get("user_id"),
        username=data.get("username") or data.get("display_name"),
        ip_address=request.remote_addr,
        user_agent=request.headers.get("User-Agent", "API-Monitor/unit-create"),
    )
    status = 201 if result.get("success") else (409 if result.get("existing") else 400)
    return jsonify(result), status


@api_monitor_bp.route("/api/monitor/benchmarks", methods=["GET", "POST"])
def monitor_website_benchmarks():
    """Run or describe website benchmarks aligned with international standards."""
    standards = load_standards()
    if request.method == "GET" and request.args.get("run") not in ("1", "true", "yes"):
        return jsonify({
            "success": True,
            "run": False,
            "standards_version": standards.get("version"),
            "ambition": standards.get("ambition"),
            "sources": standards.get("sources"),
            "weights": standards.get("weights"),
            "default_paths": standards.get("default_paths"),
            "unit_tests": standards.get("unit_tests"),
            "description": "Core Web Vitals, HTTP, SEO, news readiness, accessibility, and unit-test suites.",
            "how_to_improve": "Edit data/website_benchmark_standards.json; keep unit suites green; supply lab LCP/INP/CLS when available.",
        })

    if not _monitor_ops_ok():
        return jsonify({
            "success": False,
            "error": "Ops authorization required to run live website benchmarks",
            "code": "ops_forbidden",
            "standards_version": standards.get("version"),
        }), 403

    body = request.get_json(silent=True) or {}
    include_unit = bool(
        body.get("include_unit_tests")
        or body.get("run_unit_tests")
        or request.args.get("include_unit_tests") in ("1", "true", "yes")
    )
    run_units = bool(body.get("run_unit_tests") or include_unit)
    unit_results = body.get("unit_test_results") if isinstance(body.get("unit_test_results"), dict) else None

    html_fixture = body.get("html")
    if isinstance(html_fixture, str) and html_fixture.strip():
        if include_unit and unit_results is None and run_units:
            unit_results = run_unit_suites_from_standards(standards)
        report = score_html(
            html_fixture,
            url=body.get("url") or "https://masternoder.dk/",
            lab_metrics=body.get("lab_metrics") or {},
            standards=standards,
        )
        payload = {
            "success": True,
            "run": True,
            "mode": "html_fixture",
            "standards_version": standards.get("version"),
            "overall_score": report.get("overall_score"),
            "news_ready_pages": 1 if report.get("news_ready") else 0,
            "count": 1,
            "pages": [report],
            "improvements": report.get("improvements") or [],
            "sources": standards.get("sources"),
        }
        if include_unit or unit_results is not None:
            payload = merge_unit_tests_into_site_report(payload, unit_results, standards)
        return jsonify(payload)

    base_url = (body.get("base_url") or request.args.get("base_url") or request.url_root or "").rstrip("/")
    paths = body.get("paths") or request.args.getlist("path")
    if isinstance(paths, str):
        paths = [p.strip() for p in paths.split(",") if p.strip()]
    if paths:
        urls = [base_url + (p if str(p).startswith("/") else f"/{p}") for p in paths]
    else:
        urls = body.get("urls") or default_urls(base_url, standards)
    lab_by_url = body.get("lab_by_url") if isinstance(body.get("lab_by_url"), dict) else None
    result = benchmark_urls(
        urls,
        standards=standards,
        lab_by_url=lab_by_url,
        include_unit_tests=include_unit,
        unit_test_results=unit_results,
        run_unit_tests=run_units and unit_results is None,
    )
    result["run"] = True
    result["mode"] = "live_fetch"
    return jsonify(result)
