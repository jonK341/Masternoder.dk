"""Portal consolidation: old page URLs redirect to their new home, and no internal link points at a missing route.

Runs the app in a subprocess for both full mode and LITE_APP=1 mode.
"""
import json
import os
import re
import subprocess
import sys

import pytest

from tests.unit.portal_links import NAV_FILES, ROOT, collect_internal_links, retired_map

PROBE = os.path.join(ROOT, 'tests', 'unit', 'portal_consolidation_probe.py')
OK_LINK = {200, 301, 302, 303, 307, 308}


@pytest.fixture(scope='module', params=['full', 'lite'])
def probe(request):
    env = dict(os.environ)
    env['LITE_APP'] = '1' if request.param == 'lite' else '0'
    r = subprocess.run([sys.executable, PROBE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    m = re.search(r'PROBE_JSON=(\{.*\})', r.stdout)
    assert m, f'probe failed ({request.param}): {r.stderr[-1500:]}'
    return json.loads(m.group(1))


def test_retired_paths_redirect_301_to_new_home(probe):
    bad = []
    for path, (status, loc, target) in probe['retired'].items():
        want = target.split('#')[0].split('?')[0]
        if status != 301 or not loc or not loc.split('#')[0].split('?')[0].endswith(want):
            bad.append((path, status, loc, target))
    assert not bad, bad


def test_retired_redirect_keeps_query_and_target_tab(probe):
    for path, (status, loc, target) in probe['retired'].items():
        if path.endswith('?utm=keep'):
            assert 'utm=keep' in (loc or ''), (path, loc)
            if '?tab=' in target:
                assert target.split('?')[1].split('#')[0] in loc, (path, loc)


def test_every_internal_link_resolves(probe):
    missing = {p: v for p, v in probe['links'].items() if v[0] not in OK_LINK}
    assert not missing, missing


def test_nav_has_no_retired_or_duplicate_entries():
    html = open(os.path.join(ROOT, NAV_FILES[0]), encoding='utf-8').read()
    hrefs = [h.split('?')[0].rstrip('/') or '/' for h in re.findall(r'<a href="([^"]*)"', html)]
    retired = set('/' + k for k in retired_map())
    assert not [h for h in hrefs if h in retired], 'nav links a retired page'
    dup = {h for h in hrefs if hrefs.count(h) > 1}
    assert not dup, f'duplicate nav entries: {dup}'
    js = open(os.path.join(ROOT, 'static/js/navigation-toolbar.js'), encoding='utf-8').read()
    js_urls = re.findall(r"url: APP_BASE \+ '([^']*)'", js)
    assert not [u for u in js_urls if u.split('?')[0].rstrip('/') in retired], 'JS nav list links a retired page'


def test_redirect_stub_files_point_at_the_map():
    for slug, target in retired_map().items():
        f = os.path.join(ROOT, *slug.split('/'), 'index.html')
        if slug == 'terms' or not os.path.isfile(f):
            continue
        s = open(f, encoding='utf-8').read()
        if 'Redirect stub' in s:
            assert f'var t = "{target}"' in s, slug
        else:
            pytest.fail(f'{slug}/index.html exists but is not a redirect stub (nginx would serve the old page)')


def test_folded_tabs_exist_on_new_homes():
    def read(p):
        return open(os.path.join(ROOT, p), encoding='utf-8').read()
    for tab in ('leaderboard', 'teams', 'staking', 'reserves'):
        assert f'data-mn2-tab="{tab}"' in read('explorer/index.html')
    assert "'leaderboard'" in read('static/js/mn2-crypto-hub.js')
    assert 'id="tab-control"' in read('agents/index.html')
    assert 'id="tab-network"' in read('social/index.html')
    assert 'data-agg-tab="fulfillment"' in read('aggregator/index.html') and 'agg-customers-grid' in read('aggregator/index.html')
    assert 'id="ops-apilab"' in read('ops/index.html')
