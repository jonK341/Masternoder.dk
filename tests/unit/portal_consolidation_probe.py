"""Subprocess helper for test_portal_consolidation.py.

Builds the Flask app (LITE_APP set by the caller), requests every old path / internal link and prints JSON.
Run from the repo root:  LITE_APP=1 python tests/unit/portal_consolidation_probe.py
"""
import contextlib
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
import tempfile  # noqa: E402

_tmp = tempfile.mkdtemp(prefix='portal_probe_')
os.environ.update(OUTPUT_DIR=os.path.join(_tmp, 'output'), UPLOAD_DIR=os.path.join(_tmp, 'uploads'),
                  PRODUCTION='false', FLASK_ENV='development', DATABASE_URL='sqlite:///' + os.path.join(_tmp, 'p.db').replace('\\', '/'))

from tests.unit.portal_links import collect_internal_links, retired_map  # noqa: E402

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    from src.app import create_app
    app = create_app()
client = app.test_client()


def get(path):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        r = client.get(path, follow_redirects=False)
    return r.status_code, r.headers.get('Location')


out = {'retired': {}, 'links': {}}
for slug, target in retired_map().items():
    for variant in (f'/{slug}', f'/{slug}/', f'/{slug}/index.html', f'/{slug}?utm=keep'):
        out['retired'][variant] = list(get(variant)) + [target]
for link in sorted(collect_internal_links()):
    out['links'][link] = list(get(link))
print('PROBE_JSON=' + json.dumps(out))
