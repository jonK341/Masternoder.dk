"""Static helpers: retired-page map and internal-link collection for the portal consolidation tests."""
import glob
import os
import re
from urllib.parse import urlsplit

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))

# Unrouted standalone pages left alone on purpose (no Flask route, no inbound links, own backend API).
ORPHAN_DIRS = ('forum', 'creator', 'fleet-progress-monitor', 'streamer', 'discord', 'terms')
SKIP_TOP = {'vidgenerator', 'scripts', 'mobile', 'backend', 'static', 'trader_app', '.venv', 'docs', 'tests',
            'output', 'instance', 'node_modules', 'migrations', 'data', 'src', 'config', 'content', 'pdf',
            'videos', 'docker', 'systemd', 'cron', 'r'}
SKIP_FILES = ('index.legacy.html', 'index_redesigned.html', 'performer.html')

# Paths that are deliberately not Flask routes in this app: explorer deep links are served by the explorer
# front end / separate explorer service, and /explorer/status.html is a static file served by nginx.
ALLOW_UNROUTED = {'/explorer/tx', '/explorer/block', '/explorer/address', '/explorer/status.html',
                  '/hosting/hosting-ui.css', '/profile/legacy'}

NAV_FILES = ['static/html/mn-portal-topnav.html']
JS_NAV_FILES = ['static/js/navigation-toolbar.js', 'static/js/frontpage-home.js', 'static/js/nav-portal-template.js',
                'static/js/mn2-global-bar.js']


def retired_map():
    src = open(os.path.join(ROOT, 'backend', 'routes', 'all_page_routes.py'), encoding='utf-8').read()
    a = src.index('_PAGE_REDIRECTS = {')
    b = src.index('\n}\n', a)
    return eval(src[a + len('_PAGE_REDIRECTS = '):b + 2])


_HTML_HREF = re.compile(r'''href=\\?["'](/[^"'\s<>]*)''')
_JS_PATTERNS = [
    re.compile(r'''href:\s*['"](/[^'"\s]*)['"]'''),
    re.compile(r'''url:\s*(?:APP_BASE\s*\+\s*)?['"](/[^'"\s]*)['"]'''),
    re.compile(r'''href=\\?["'](/[^"'\s<>]*)'''),
    re.compile(r'''location\.href\s*=\s*['"](/[^'"\s]*)['"]'''),
]


def _clean(h):
    h = h.replace('&amp;', '&')
    path = urlsplit(h).path
    if not path or path.startswith(('/api/', '/static/', '/vidgenerator/', '/socket.io')):
        return None
    if re.search(r'\.(js|css|png|jpe?g|gif|svg|ico|webp|json|xml|txt|webmanifest|md|pdf|mp4|mp3)$', path, re.I):
        return None
    if '${' in path or '{{' in path or '%' in path or '+' in path:
        return None
    if path.startswith('//'):
        return None
    # compendium rulebook viewer routes, invite links and per-item deep links are dynamic
    if path.startswith(('/compendium/', '/r/', '/camgirls/p/', '/casino/rooms/')):
        return None
    if path in ALLOW_UNROUTED:
        return None
    if len(path) > 1:
        path = path.rstrip('/')
    return path


def _page_files():
    files = []
    for f in glob.glob(os.path.join(ROOT, '*', '**', '*.html'), recursive=True) + glob.glob(os.path.join(ROOT, 'index.html')):
        rel = os.path.relpath(f, ROOT).replace('\\', '/')
        top = rel.split('/')[0]
        if top in SKIP_TOP or top in ORPHAN_DIRS or os.path.basename(rel) in SKIP_FILES:
            continue
        if rel.startswith(('landing_beautiful', '502', 'index.nginx')) and '/' not in rel:
            continue
        files.append(rel)
    return files


def collect_internal_links():
    links = set()
    for rel in _page_files() + NAV_FILES:
        s = open(os.path.join(ROOT, rel), encoding='utf-8', errors='ignore').read()
        for h in _HTML_HREF.findall(s):
            c = _clean(h)
            if c:
                links.add(c)
    for rel in JS_NAV_FILES:
        s = open(os.path.join(ROOT, rel), encoding='utf-8', errors='ignore').read()
        for pat in _JS_PATTERNS:
            for h in pat.findall(s):
                c = _clean(h)
                if c:
                    links.add(c)
    return links
