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

from backend.routes.api_lab_routes import category_for, label_for, normalize_category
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
  <title>API Monitor — masternoder.dk</title>
  <style>
    :root { --bg: #0d0d0f; --card: #16161a; --text: #e4e4e7; --muted: #71717a; --ok: #22c55e; --err: #ef4444; --accent: #3b82f6; --row: #111113; --border: #252528; }
    * { box-sizing: border-box; }
    body { font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 1.25rem; line-height: 1.45; font-size: 14px; }
    .header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 0.75rem; margin-bottom: 1.25rem; }
    h1 { font-size: 1.5rem; font-weight: 600; margin: 0; letter-spacing: -0.02em; }
    .sub { color: var(--muted); font-size: 0.875rem; margin-top: 0.2rem; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); gap: 0.75rem; margin-bottom: 1.25rem; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 0.9rem 1rem; text-align: center; }
    .card .val { font-size: 1.5rem; font-weight: 700; line-height: 1.2; }
    .card .lbl { font-size: 0.75rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; margin-top: 0.25rem; }
    .card.ok .val { color: var(--ok); }
    .card.fail .val { color: var(--err); }
    .card.skip .val { color: var(--muted); }
    .card.total .val { color: var(--text); }
    .card.ts .val { font-size: 0.9rem; font-weight: 500; color: var(--muted); }
    .actions { display: flex; align-items: center; gap: 0.5rem; }
    .btn { padding: 0.45rem 1rem; background: var(--accent); color: #fff; border: none; border-radius: 8px; cursor: pointer; font-size: 0.875rem; font-weight: 500; }
    .btn:hover { filter: brightness(1.08); }
    .btn:disabled { opacity: 0.6; cursor: not-allowed; }
    .wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 10px; background: var(--card); }
    table { width: 100%; border-collapse: collapse; min-width: 520px; }
    th { text-align: left; padding: 0.6rem 0.85rem; background: #1c1c1f; color: var(--muted); font-weight: 600; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.03em; border-bottom: 1px solid var(--border); }
    td { padding: 0.5rem 0.85rem; border-bottom: 1px solid var(--border); font-size: 0.875rem; }
    tr:last-child td { border-bottom: none; }
    tr:hover { background: rgba(255,255,255,0.02); }
    .path { word-break: break-all; font-family: ui-monospace, monospace; font-size: 0.8rem; }
    .badge { display: inline-block; padding: 0.2rem 0.5rem; border-radius: 6px; font-size: 0.75rem; font-weight: 600; }
    .badge.ok { background: rgba(34,197,94,0.15); color: var(--ok); }
    .badge.fail { background: rgba(239,68,68,0.15); color: var(--err); }
    .badge.pending { background: rgba(113,113,122,0.2); color: var(--muted); }
    .code-ok { color: var(--ok); font-variant-numeric: tabular-nums; }
    .code-fail { color: var(--err); font-variant-numeric: tabular-nums; }
    .time { font-variant-numeric: tabular-nums; color: var(--muted); }
    .cat { color: var(--muted); font-size: 0.8rem; text-transform: capitalize; white-space: nowrap; }
    .filters { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-bottom: 1rem; }
    .chip { padding: 0.35rem 0.7rem; border-radius: 999px; border: 1px solid var(--border); background: var(--card); color: var(--muted); cursor: pointer; font-size: 0.75rem; font-weight: 600; }
    .chip:hover { border-color: var(--accent); color: var(--text); }
    .chip.active { background: rgba(59,130,246,0.18); border-color: var(--accent); color: var(--text); }
    #loading { color: var(--muted); font-size: 0.875rem; padding: 0.85rem 1rem; }
    .panel { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 1rem; margin-bottom: 1.25rem; }
    .panel h2 { margin: 0 0 0.5rem; font-size: 1rem; font-weight: 600; }
    .panel .hint { color: var(--muted); font-size: 0.8rem; margin: 0 0 0.75rem; }
    .panel-row { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: center; margin-bottom: 0.75rem; }
    .panel input { background: var(--row); border: 1px solid var(--border); color: var(--text); border-radius: 8px; padding: 0.4rem 0.65rem; font-size: 0.85rem; min-width: 160px; }
    .btn.secondary { background: #27272a; }
    .btn.ok { background: #15803d; }
    .module-list { list-style: none; margin: 0 0 0.75rem; padding: 0; display: grid; gap: 0.35rem; }
    .module-list li { font-size: 0.8rem; color: var(--muted); }
    .module-list strong { color: var(--text); font-weight: 600; }
    #unit-out, #create-out, #bench-out { white-space: pre-wrap; font-family: ui-monospace, monospace; font-size: 0.75rem; background: var(--row); border: 1px solid var(--border); border-radius: 8px; padding: 0.75rem; max-height: 280px; overflow: auto; color: var(--muted); display: none; }
  </style>
</head>
<body>
  <div class="header">
    <div>
      <h1>API Monitor</h1>
      <p class="sub">masternoder.dk · categorized by API prefix · <a href="{{ base }}/api/">refresh</a></p>
    </div>
    <div class="actions">
      <button class="btn" id="btn-run" onclick="runProbes()">Probe all</button>
    </div>
  </div>
  <div class="cards">
    <div class="card ok"><div class="val" id="ok-count">0</div><div class="lbl">OK</div></div>
    <div class="card fail"><div class="val" id="fail-count">0</div><div class="lbl">Fail</div></div>
    <div class="card skip"><div class="val" id="skip-count">0</div><div class="lbl">Skip</div></div>
    <div class="card total"><div class="val" id="total-count">0</div><div class="lbl">Total</div></div>
    <div class="card ts"><div class="val" id="ts">—</div><div class="lbl">Last check</div></div>
  </div>
  <div class="panel-row" style="margin-bottom:1rem">
    <input id="ops-token" type="password" placeholder="Ops token (required in production)" autocomplete="off" style="min-width:220px" />
  </div>
  <div class="panel" id="bench-panel">
    <h2>Website benchmarks · news / CWV</h2>
    <p class="hint">Scores pages against web.dev Core Web Vitals, Lighthouse SEO, WCAG 2.2 HTML basics, Open Graph, schema.org NewsArticle, plus allowlisted unit-test suites (ISO/IEC 25010 reliability). Thresholds in <code>data/website_benchmark_standards.json</code> (improvable).</p>
    <div class="panel-row">
      <input id="bench-base" type="text" placeholder="Base URL (default: this origin)" style="min-width:220px" />
      <input id="bench-paths" type="text" placeholder="Paths: /,/news,/profile" style="min-width:200px" />
      <label style="font-size:0.8rem;color:var(--muted);display:flex;gap:0.35rem;align-items:center"><input id="bench-unit" type="checkbox" checked /> Include unit tests</label>
      <button class="btn ok" id="btn-bench" type="button">Run website benchmarks</button>
    </div>
    <pre id="bench-out"></pre>
  </div>
  <div class="panel" id="unit-panel">
    <h2>Unit tests · user create</h2>
    <p class="hint">Runs the allowlisted user-accounting pytest suite (create/login/logout/idle/wallet) and can mint a live test user through the same onboarding path.</p>
    <ul class="module-list" id="unit-modules"></ul>
    <div class="panel-row">
      <button class="btn ok" id="btn-unit" type="button">Run user unit tests</button>
      <button class="btn secondary" id="btn-unit-monitor" type="button">Run monitor category tests</button>
      <input id="create-username" type="text" placeholder="Display name (optional)" maxlength="48" />
      <input id="create-userid" type="text" placeholder="user_id (optional)" maxlength="64" />
      <button class="btn" id="btn-create" type="button">Create test user</button>
    </div>
    <pre id="unit-out"></pre>
    <pre id="create-out"></pre>
  </div>
  <div class="filters" id="cat-filters" aria-label="Filter by category"></div>
  <div class="wrap">
    <table>
      <thead><tr><th>Category</th><th>Endpoint</th><th>Status</th><th>Code</th><th>Time</th></tr></thead>
      <tbody id="tbody"></tbody>
    </table>
  </div>
  <p id="loading">Loading endpoints…</p>
  <script>
    var base = window.location.origin || '';
    var BATCH = 6;
    var allEndpoints = [];
    var categories = [];
    var activeCategory = 'all';
    var rows = [];
    function el(id) { return document.getElementById(id); }
    var FALLBACK_ENDPOINTS = ['/api/health','/api/version','/api/points/all','/api/stats/summary','/api/trophies/list','/api/frontpage/init','/api/battle/stats','/api/mn2/balance','/api/mn2/deposit-address','/api/shop/currency','/api/game/hunters/battle-bridge-snapshot','/api/lab/chapter2-research','/api/lab/technologies','/api/lab/progression','/api/lab/v2/status','/api/lab/overview','/api/lab/research-log','/api/lab/share-card','/api/lab/projects','/api/lab/roundtable/messages','/api/lab/explore'];
    function categoryFromPath(path) {
      var raw = path || '/';
      var prefixes = ['/vidgenerator/api/', '/api/'];
      for (var i = 0; i < prefixes.length; i++) {
        if (raw.indexOf(prefixes[i]) === 0) {
          var rest = raw.slice(prefixes[i].length).replace(/^\/+|\/+$/g, '');
          return (rest.split('/')[0] || 'root');
        }
      }
      return 'root';
    }
    function fetchEndpoints() {
      return fetch(base + '/api/monitor/endpoints', { headers: { 'Accept': 'application/json' } })
        .then(function(r) {
          if (!r.ok) throw new Error('Endpoints request failed: ' + r.status);
          return r.json();
        })
        .then(function(data) {
          var eps = (data && data.endpoints) ? data.endpoints : [];
          if (eps.length === 0) {
            eps = FALLBACK_ENDPOINTS.map(function(p) {
              return { path: p, methods: ['GET'], probe: true, category: categoryFromPath(p), category_label: categoryFromPath(p) };
            });
          }
          categories = (data && data.categories) ? data.categories : [];
          if (!categories.length) {
            var counts = {};
            eps.forEach(function(ep) {
              var c = ep.category || categoryFromPath(ep.path);
              counts[c] = (counts[c] || 0) + 1;
              ep.category = c;
              ep.category_label = ep.category_label || c;
            });
            categories = Object.keys(counts).sort().map(function(id) {
              return { id: id, label: id, count: counts[id] };
            });
          }
          return eps;
        });
    }
    function renderFilters() {
      var wrap = el('cat-filters');
      wrap.innerHTML = '';
      var chips = [{ id: 'all', label: 'All', count: allEndpoints.length }].concat(categories);
      chips.forEach(function(cat) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'chip' + (activeCategory === cat.id ? ' active' : '');
        btn.textContent = cat.label + ' (' + cat.count + ')';
        btn.addEventListener('click', function() {
          activeCategory = cat.id;
          renderFilters();
          renderTable(filteredEndpoints());
          runProbes();
        });
        wrap.appendChild(btn);
      });
    }
    function filteredEndpoints() {
      if (activeCategory === 'all') return allEndpoints.slice();
      return allEndpoints.filter(function(ep) { return (ep.category || '') === activeCategory; });
    }
    function renderTable(endpoints) {
      const tbody = el('tbody');
      tbody.innerHTML = '';
      el('total-count').textContent = endpoints.length;
      rows = endpoints.map(ep => {
        const tr = document.createElement('tr');
        tr.dataset.category = ep.category || '';
        tr.innerHTML =
          '<td class="cat">' + (ep.category_label || ep.category || '—') + '</td>' +
          '<td class="path">' + ep.path + '</td>' +
          '<td><span class="badge pending" data-status>—</span></td>' +
          '<td class="time" data-code>—</td>' +
          '<td class="time" data-time>—</td>';
        tbody.appendChild(tr);
        return { tr, path: ep.path, probe: ep.probe, category: ep.category };
      });
      el('loading').textContent = rows.length + ' endpoints' +
        (activeCategory !== 'all' ? ' in ' + activeCategory : '') +
        '. Probing in batches…';
    }
    function runProbes() {
      el('loading').textContent = 'Probing…';
      el('btn-run').disabled = true;
      const toProbe = rows.filter(r => r.probe);
      const skip = rows.length - toProbe.length;
      el('skip-count').textContent = skip;
      let ok = 0, fail = 0;
      function runBatch(offset) {
        const batch = toProbe.slice(offset, offset + BATCH);
        if (batch.length === 0) {
          el('loading').textContent = 'Done.';
          el('btn-run').disabled = false;
          el('ts').textContent = new Date().toLocaleTimeString();
          return;
        }
        Promise.all(batch.map(r => {
          const start = performance.now();
          return fetch(base + r.path, { method: 'GET', headers: { 'Accept': 'application/json' } })
            .then(res => {
              const time = Math.round(performance.now() - start);
              const ok_ = res.status >= 200 && res.status < 400;
              if (ok_) ok++; else fail++;
              const statusEl = r.tr.querySelector('[data-status]');
              const codeEl = r.tr.querySelector('[data-code]');
              const timeEl = r.tr.querySelector('[data-time]');
              statusEl.textContent = ok_ ? 'OK' : 'Fail';
              statusEl.className = 'badge ' + (ok_ ? 'ok' : 'fail');
              codeEl.textContent = res.status;
              codeEl.className = ok_ ? 'code-ok' : 'code-fail';
              timeEl.textContent = time + ' ms';
              timeEl.className = 'time';
            })
            .catch(e => {
              fail++;
              r.tr.querySelector('[data-status]').textContent = 'Err';
              r.tr.querySelector('[data-status]').className = 'badge fail';
              r.tr.querySelector('[data-code]').textContent = '—';
              r.tr.querySelector('[data-code]').className = 'code-fail';
              r.tr.querySelector('[data-time]').textContent = (e.message || String(e)).slice(0, 18);
            })
            .finally(() => {
              el('ok-count').textContent = ok;
              el('fail-count').textContent = fail;
            });
        })).then(() => runBatch(offset + BATCH));
      }
      runBatch(0);
    }
    function showOut(id, text) {
      var node = el(id);
      node.style.display = 'block';
      node.textContent = text;
    }
    function loadUnitModules() {
      return fetch(base + '/api/monitor/unit-tests', { headers: { 'Accept': 'application/json' } })
        .then(function(r) { return r.json(); })
        .then(function(data) {
          var list = el('unit-modules');
          list.innerHTML = '';
          (data.modules || []).forEach(function(mod) {
            var li = document.createElement('li');
            li.innerHTML = '<strong>' + mod.name + '</strong> — ' + (mod.description || mod.path);
            list.appendChild(li);
          });
        })
        .catch(function() { /* panel stays empty */ });
    }
    function opsHeaders() {
      var headers = { 'Content-Type': 'application/json', 'Accept': 'application/json' };
      var token = (el('ops-token').value || '').trim();
      if (token) headers['X-Ops-Token'] = token;
      return headers;
    }
    function runUnitTests(moduleIds) {
      el('btn-unit').disabled = true;
      el('btn-unit-monitor').disabled = true;
      showOut('unit-out', 'Running unit tests…');
      var payload = { modules: moduleIds || [] };
      var token = (el('ops-token').value || '').trim();
      if (token) payload.token = token;
      fetch(base + '/api/monitor/unit-tests', {
        method: 'POST',
        credentials: 'same-origin',
        headers: opsHeaders(),
        body: JSON.stringify(payload)
      })
        .then(function(r) { return r.json().then(function(d) { return { status: r.status, data: d }; }); })
        .then(function(res) {
          var d = res.data || {};
          var summary = 'HTTP ' + res.status +
            ' · passed=' + (d.passed || 0) +
            ' failed=' + (d.failed || 0) +
            ' skipped=' + (d.skipped || 0) +
            (d.error ? (' · error=' + d.error) : '') +
            '\\n\\n' + (d.output || JSON.stringify(d, null, 2));
          showOut('unit-out', summary);
        })
        .catch(function(e) { showOut('unit-out', 'Error: ' + (e.message || e)); })
        .finally(function() {
          el('btn-unit').disabled = false;
          el('btn-unit-monitor').disabled = false;
        });
    }
    function createTestUser() {
      el('btn-create').disabled = true;
      showOut('create-out', 'Creating test user…');
      var body = {};
      var uname = (el('create-username').value || '').trim();
      var uid = (el('create-userid').value || '').trim();
      var token = (el('ops-token').value || '').trim();
      if (uname) body.username = uname;
      if (uid) body.user_id = uid;
      if (token) body.token = token;
      fetch(base + '/api/monitor/create-user', {
        method: 'POST',
        credentials: 'same-origin',
        headers: opsHeaders(),
        body: JSON.stringify(body)
      })
        .then(function(r) { return r.json().then(function(d) { return { status: r.status, data: d }; }); })
        .then(function(res) {
          showOut('create-out', JSON.stringify(res.data, null, 2));
        })
        .catch(function(e) { showOut('create-out', 'Error: ' + (e.message || e)); })
        .finally(function() { el('btn-create').disabled = false; });
    }
    function runBenchmarks() {
      el('btn-bench').disabled = true;
      showOut('bench-out', 'Running website benchmarks…');
      var payload = {};
      var token = (el('ops-token').value || '').trim();
      var baseUrl = (el('bench-base').value || '').trim();
      var paths = (el('bench-paths').value || '').trim();
      if (token) payload.token = token;
      if (baseUrl) payload.base_url = baseUrl;
      if (paths) payload.paths = paths.split(',').map(function(p) { return p.trim(); }).filter(Boolean);
      payload.include_unit_tests = !!(el('bench-unit') && el('bench-unit').checked);
      payload.run_unit_tests = payload.include_unit_tests;
      fetch(base + '/api/monitor/benchmarks', {
        method: 'POST',
        credentials: 'same-origin',
        headers: opsHeaders(),
        body: JSON.stringify(payload)
      })
        .then(function(r) { return r.json().then(function(d) { return { status: r.status, data: d }; }); })
        .then(function(res) {
          var d = res.data || {};
          var lines = [
            'HTTP ' + res.status,
            'overall=' + (d.overall_score != null ? d.overall_score : '—') +
              ' · news_ready_pages=' + (d.news_ready_pages != null ? d.news_ready_pages : '—') +
              '/' + (d.count || 0) +
              ' · standards=' + (d.standards_version || '—') +
              (d.unit_tests && d.unit_tests.score != null ? (' · unit_tests=' + d.unit_tests.score) : '')
          ];
          (d.pages || []).forEach(function(p) {
            lines.push(
              (p.news_ready ? 'READY' : 'GAP') +
              ' ' + (p.overall_score != null ? p.overall_score : '—') +
              '  ' + (p.url || '')
            );
          });
          (d.improvements || []).slice(0, 8).forEach(function(item) {
            lines.push('- [' + item.id + '] ' + (item.how_to_improve || item.detail || ''));
          });
          showOut('bench-out', lines.join('\\n'));
        })
        .catch(function(e) { showOut('bench-out', 'Error: ' + (e.message || e)); })
        .finally(function() { el('btn-bench').disabled = false; });
    }
    el('btn-unit').addEventListener('click', function() { runUnitTests([]); });
    el('btn-unit-monitor').addEventListener('click', function() { runUnitTests(['api_monitor_categories']); });
    el('btn-create').addEventListener('click', createTestUser);
    el('btn-bench').addEventListener('click', runBenchmarks);
    loadUnitModules();
    fetchEndpoints()
      .then(function(eps) {
        allEndpoints = eps;
        renderFilters();
        renderTable(filteredEndpoints());
        runProbes();
      })
      .catch(function(e) { el('loading').textContent = 'Error: ' + (e.message || e); });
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


@api_monitor_bp.route("/api/monitor/endpoints", methods=["GET"])
def monitor_endpoints_json():
    """Return categorized API endpoints (path, methods, probe, category) for the table."""
    all_endpoints = _get_api_endpoints()
    categories = _categories_for(all_endpoints)
    category = (request.args.get("category") or "").strip().lower()
    endpoints = all_endpoints
    if category and category != "all":
        endpoints = [ep for ep in all_endpoints if ep.get("category") == category]
    return jsonify({
        "success": True,
        "endpoints": endpoints,
        "count": len(endpoints),
        "categories": categories,
        "filtered": bool(category and category != "all"),
    })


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
