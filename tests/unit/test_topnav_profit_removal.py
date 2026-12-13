"""Top nav consistency + profit daemon removal from the portal."""
import glob
import json
import os
import re
import shutil
import subprocess

import pytest

from tests.unit.portal_links import ROOT, retired_map

HTML = os.path.join(ROOT, 'static', 'html', 'mn-portal-topnav.html')
MANIFEST = os.path.join(ROOT, 'static', 'data', 'nav_portal_manifest.json')
TOOLBAR_JS = os.path.join(ROOT, 'static', 'js', 'navigation-toolbar.js')


def _read(rel):
    return open(os.path.join(ROOT, rel), encoding='utf-8', errors='ignore').read()


def _html_groups():
    h = open(HTML, encoding='utf-8').read()
    groups = {}
    for m in re.finditer(r'aria-labelledby="nav-cat-([a-z]+)">(.*?)</section>', h, re.S):
        groups[m.group(1)] = re.findall(r'data-page-id="([a-z0-9_]+)"', m.group(2))
    return groups


def _js_fallback_groups():
    s = _read('static/js/navigation-toolbar.js')
    block = re.search(r'NAV_CATEGORIES = \[\n(.*?)\n\s*\];', s, re.S).group(1)
    return {m.group(1): re.findall(r"'([a-z0-9_]+)'", m.group(2))
            for m in re.finditer(r"\{ id: '([a-z]+)'.*?ids: \[([^\]]*)\]", block)}


def test_static_html_manifest_and_js_fallback_agree():
    html = _html_groups()
    fallback = _js_fallback_groups()
    manifest = json.load(open(MANIFEST, encoding='utf-8'))
    assert set(html) == set(fallback) == {'play', 'account', 'finance', 'create', 'intel', 'social'}
    for tpl_id, tpl in manifest['templates'].items():
        got = {c['id']: c['ids'] for c in tpl['categories']}
        assert set(got) == set(html), tpl_id
        for cid, ids in got.items():
            assert sorted(ids) == sorted(html[cid]) == sorted(fallback[cid]), (tpl_id, cid)
        for fav in tpl.get('favorites', []):
            assert any(fav in ids for ids in got.values()), (tpl_id, fav)


def test_nav_has_no_duplicate_ids_and_a_sensible_top_level():
    ids = [i for v in _html_groups().values() for i in v]
    assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
    assert len(_html_groups()) <= 6
    # every id has a link definition in the JS list
    js = _read('static/js/navigation-toolbar.js')
    for i in ids:
        assert "id: '%s'" % i in js, i
    manifest = json.load(open(MANIFEST, encoding='utf-8'))
    for tpl in manifest['templates'].values():
        flat = [i for c in tpl['categories'] for i in c['ids']]
        assert len(flat) == len(set(flat))


def test_portal_layout_has_a_single_menu_control():
    html = open(HTML, encoding='utf-8').read()
    assert 'navToolbarToggle' not in html
    assert 'id="navPortalTrigger"' in html
    css = _read('static/css/navigation-toolbar.css')
    assert '.nav-toolbar--portal-void .nav-toolbar-toggle { display: none !important; }' in css


def test_hosting_uses_the_shared_portal_topnav():
    s = _read('hosting/index.html')
    assert 'mn-portal-topnav.js' in s
    assert 'navigation-toolbar.js' not in s


def test_every_nav_page_loads_the_toolbar_through_the_shared_loader_only():
    bad = []
    for f in glob.glob(os.path.join(ROOT, '**', '*.html'), recursive=True):
        rel = os.path.relpath(f, ROOT).replace('\\', '/')
        if rel.split('/')[0] in ('vidgenerator', 'node_modules', 'mobile', 'docs', '.venv', 'output', 'data'):
            continue
        s = open(f, encoding='utf-8', errors='ignore').read()
        if re.search(r'<script[^>]+src="/static/js/navigation-toolbar\.js', s):
            bad.append(rel)
    assert not bad, bad


def test_no_user_facing_profit_daemon_links_or_api_calls():
    needle = re.compile(r"""(href\s*[:=]\s*['"]?[^'"\s>]*|['"(])/profit/?(['")\s>?#]|$)|/api/profit-daemon""")
    hits = []
    for pat in ('*.html', '*.js'):
        for f in glob.glob(os.path.join(ROOT, '**', pat), recursive=True):
            rel = os.path.relpath(f, ROOT).replace('\\', '/')
            if rel.split('/')[0] in ('vidgenerator', 'node_modules', 'mobile', 'docs', '.venv', 'output', 'data', 'tests', 'trader_app'):
                continue
            if rel == 'profit/index.html':
                continue  # redirect stub
            s = open(f, encoding='utf-8', errors='ignore').read()
            for ln in s.split('\n'):
                if needle.search(ln):
                    hits.append((rel, ln.strip()[:100]))
    assert not hits, hits[:10]


def test_backend_has_no_profit_daemon_hrefs_or_blueprint():
    for rel in ('backend/services/platform_upgrades_service.py', 'backend/services/platform_upgrades_batch2_service.py',
                'backend/services/profit_daemon_news_service.py'):
        assert '"/profit/"' not in _read(rel) and "'/profit/'" not in _read(rel), rel
    assert 'profit_daemon_routes' not in _read('backend/register_blueprints.py')
    assert "'profit'," not in _read('backend/routes/all_page_routes.py').split('_PAGE_REDIRECTS')[0]


def test_profit_daemon_files_are_gone_but_shared_code_stays():
    for rel in ('backend/routes/profit_daemon_routes.py', 'static/js/profit-daemon-monitor.js',
                'static/css/profit-daemon-monitor.css', 'systemd/masternoder-profit-daemon.service',
                'scripts/run_profit_daemon_server.sh', 'scripts/deploy_profit_daemon_server.py'):
        assert not os.path.exists(os.path.join(ROOT, rel)), rel
    for rel in ('scripts/all_profit_daemons.py', 'backend/services/profit_daemon_ops_service.py',
                'backend/services/profit_daemon_monitor_service.py', 'backend/services/profit_daemon_paths.py',
                'backend/services/profit_daemon_news_service.py', 'scripts/unified_trading_daemon.py'):
        assert os.path.exists(os.path.join(ROOT, rel)), rel


def test_profit_redirects_to_exchange_via_map_and_stub():
    assert retired_map()['profit'] == '/exchange/'
    stub = _read('profit/index.html')
    assert 'Redirect stub' in stub and 'var t = "/exchange/"' in stub
    assert 'profit-daemon-monitor' not in stub


NODE = shutil.which('node')


@pytest.mark.skipif(not NODE, reason='node not installed')
def test_active_state_picks_one_best_link():
    script = r"""
const vm = require('vm'), fs = require('fs');
const ctx = { console, setInterval() { return 0; }, setTimeout() { return 0; }, clearInterval() {}, URL, URLSearchParams, localStorage: { getItem() { return null; }, setItem() {} } };
ctx.window = ctx; ctx.window.MN_PORTAL_TOPNAV_STATIC = true;
ctx.window.location = { origin: 'https://x.test', pathname: '/', search: '' };
ctx.window.addEventListener = () => {};
ctx.document = { body: { appendChild() {} }, createElement() { return {}; }, head: { appendChild() {} }, querySelector() { return null; }, querySelectorAll() { return []; },
  getElementById() { return null; }, readyState: 'complete', addEventListener() {} };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const items = [
  { id: 'home', path: '/' }, { id: 'casino', path: '/casino/' }, { id: 'library', path: '/compendium/' },
  { id: 'exchange', path: '/exchange' }, { id: 'ops', path: '/ops' }, { id: 'shop', path: '/shop' },
];
const pick = ctx.window.NavigationToolbar.pickActiveId;
const out = [pick('/', items), pick('/casino/crash/', items), pick('/compendium/page-3.html', items),
  pick('/exchange/', items), pick('/exchange', items), pick('/shop/index.html', items), pick('/nowhere', items), pick('/shopping', items)];
console.log(JSON.stringify(out));
"""
    r = subprocess.run([NODE, '-e', script, TOOLBAR_JS], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    assert json.loads(r.stdout.strip().splitlines()[-1]) == ['home', 'casino', 'library', 'exchange', 'exchange', 'shop', None, None]


def test_topnav_asset_version_bumped_for_this_change():
    """The nav HTML/JS/CSS are fetched with ?v=ASSET_V and cached for a day: an unchanged key keeps serving the
    old menu (with the Profit Daemon link) and can mix old HTML with new JS."""
    import pathlib
    import re

    src = (pathlib.Path(__file__).resolve().parents[2] / "static/js/mn-portal-topnav.js").read_text(encoding="utf-8")
    m = re.search(r"var ASSET_V = '([^']+)'", src)
    assert m and m.group(1) != "20261128noability"
