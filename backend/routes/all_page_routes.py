"""
All Page Routes
Generic routes for serving HTML pages from project root (static/, index.html, generator/, etc.)
"""
from urllib.parse import urlsplit, urlencode, parse_qsl
from flask import Blueprint, send_from_directory, redirect, request, render_template, make_response, jsonify
import json
import os
import urllib.parse
import urllib.request

all_page_bp = Blueprint('all_pages', __name__)

# Version for cache busting - bump on deploy
CONTENT_VERSION = "20260428a"


def _base_path():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _static_dir():
    """Static assets at project root: static/ (merged from former vidgenerator/static)."""
    return os.path.join(_base_path(), 'static')


# Serve static files at /static/ from project root static/ (avoid clash with Flask default 'static' endpoint)
@all_page_bp.route('/static/<path:filename>', endpoint='serve_root_static')
def serve_static(filename):
    from flask import abort
    static_dir = _static_dir()
    if not os.path.isdir(static_dir):
        return abort(404)
    try:
        return send_from_directory(static_dir, filename)
    except Exception:
        return abort(404)




# All pages are registered automatically from this list (create_page_route below).
# Add any new page subdir with index.html at project root here to expose it.
PAGES = [
    'gallery', 'battle', 'shop',
    'quests', 'news', 'battlegrounds',
    'rights-law', 'theme_premium',
    'agent_support', 'game', 'generator', 'ops',
    'social', 'profile', 'user', 'trophies',
    'compendium', 'starmap25',
    'aggregator', 'explorer',
    'market', 'nft', 'exchange', 'casino', 'camgirls', 'command-center', 'hosting',
    'wallets', 'podcast', 'create-app', 'business-control',
    'discord-play',
]

# Retired / merged pages (portal consolidation). Every key is an old page path (no leading slash)
# and every value is its new home. Redirects are 301 and keep the original query string; targets may
# carry their own ?tab= / #hash. The same map is enforced by a before_app_request hook below so the
# redirect wins even when another blueprint also registers the old URL, and in LITE_APP mode.
# Mirrored by redirect-stub index.html files in the old page directories (nginx serves those
# straight from disk before Flask is asked).
_PAGE_REDIRECTS = {
    # earlier aliases
    'achievements': '/trophies',
    'chat': '/ops#discussion',
    'lab': '/ops',
    'debugger': '/ops',
    'debugger/dashboard': '/ops',
    # MN2 crypto hub: staking pages are tabs of /explorer
    'staking-leaderboard': '/explorer?tab=leaderboard',
    'staking-teams': '/explorer?tab=teams',
    'staking-monitor': '/explorer?tab=staking',
    'proof-of-reserves': '/explorer?tab=reserves',
    # admin / monitor pages folded into their parent portal page
    'dashboard/agents_control': '/agents?tab=control',
    'social-monitor': '/social?tab=network',
    'customers': '/aggregator?tab=fulfillment',
    'api-lab': '/ops#apis',
    'generator/hub': '/generator',
    'generator/v2': '/generator',
    'dashboard/points': '/profile?tab=points',
    # legal: /legal/terms is the full terms page
    'terms': '/legal/terms',
    # retired, zero-hit, unlinked pages -> nearest equivalent
    'academic-perspective': '/compendium',
    'advanced_calculator': '/game',
    'beta_testing': '/ops',
    'champions-league': '/battle',
    # profit daemon removed from the portal (old /profit bookmarks land on the exchange)
    'profit': '/exchange/',
    'danish-divine-tech-tree': '/game',
    'editor': '/generator',
    'milkyway': '/starmap25',
    'monetization': '/shop',
    'tech-tree': '/game',
    'time-achievement-guides': '/trophies',
    'trophie': '/trophies',
    'victory-tech-tree': '/game',
}

# Real pages that exist as files but had no route (404). Served as-is.
_STATIC_PAGE_FILES = {
    '/legal/terms': ('legal', 'terms'),
    '/legal/privacy': ('legal', 'privacy'),
}


def _norm_page_path(path: str) -> str:
    p = path or '/'
    if p.endswith('/index.html'):
        p = p[:-len('/index.html')] or '/'
    if len(p) > 1:
        p = p.rstrip('/')
    return p


def _redirect_with_query(target: str):
    """301 to target, keeping the request's query string (target's own params win)."""
    parts = urlsplit(target)
    params = dict(parse_qsl(request.query_string.decode('utf-8', 'ignore'), keep_blank_values=True))
    params.update(dict(parse_qsl(parts.query, keep_blank_values=True)))
    url = parts.path
    if params:
        url += '?' + urlencode(params)
    if parts.fragment:
        url += '#' + parts.fragment
    return redirect(url, code=301)


# Pages removed from PAGES: redirect HTML routes not covered by dashboard_page_routes
_CONSOLIDATED_PROFILE_TABS = {
    'leaderboards': 'leaderboard',
    'unified_dashboard': 'points',
}


def _register_profile_redirects():
    """Register /path -> /profile?tab=... for removed standalone stat pages."""

    def _make_handler(tab: str, name: str):
        def _redirect():
            return redirect(f'/profile?tab={tab}', code=301)

        _redirect.__name__ = name
        return _redirect

    for slug, tab in _CONSOLIDATED_PROFILE_TABS.items():
        safe = slug.replace('-', '_')
        h = _make_handler(tab, f'redirect_{safe}_to_profile')
        all_page_bp.add_url_rule(f'/{slug}', view_func=h, strict_slashes=False)
        all_page_bp.add_url_rule(f'/{slug}/index.html', view_func=h)


_register_profile_redirects()


def _register_page_redirects():
    """Register retired page URLs as deliberate redirects instead of fake 200 fallbacks."""

    def _make_handler(target: str, name: str):
        def _redirect():
            return _redirect_with_query(target)

        _redirect.__name__ = name
        return _redirect

    for slug, target in _PAGE_REDIRECTS.items():
        safe = slug.replace('-', '_').replace('/', '_')
        handler = _make_handler(target, f'redirect_{safe}_page')
        all_page_bp.add_url_rule(f'/{slug}', view_func=handler, strict_slashes=False)
        all_page_bp.add_url_rule(f'/{slug}/index.html', view_func=handler)


_register_page_redirects()


@all_page_bp.before_app_request
def _retired_page_redirect():
    """Enforce the retired-page map before routing, whichever blueprint also claims the URL."""
    if request.method not in ('GET', 'HEAD'):
        return None
    target = _PAGE_REDIRECTS.get(_norm_page_path(request.path).lstrip('/'))
    if target:
        return _redirect_with_query(target)
    return None


def _register_static_page_files():
    def _make_handler(dir_parts):
        def _serve():
            base_path = _base_path()
            resp = send_from_directory(os.path.join(base_path, *dir_parts), 'index.html',
                                       mimetype='text/html; charset=utf-8')
            resp.headers['Cache-Control'] = 'public, max-age=300, stale-while-revalidate=60'
            return resp

        _serve.__name__ = 'static_page_' + '_'.join(dir_parts)
        return _serve

    for route, dir_parts in _STATIC_PAGE_FILES.items():
        h = _make_handler(dir_parts)
        all_page_bp.add_url_rule(route, view_func=h, strict_slashes=False)
        all_page_bp.add_url_rule(route + '/index.html', view_func=h)


_register_static_page_files()


@all_page_bp.route('/', methods=['GET'])
def root_index():
    """Serve index.html at project root for /."""
    try:
        base_path = _base_path()
        for dir_name, file_name in [('', 'index.html')]:
            page_path = os.path.join(base_path, dir_name, file_name) if dir_name else os.path.join(base_path, file_name)
            if os.path.exists(page_path):
                directory = os.path.join(base_path, dir_name) if dir_name else base_path
                resp = send_from_directory(directory, 'index.html', mimetype='text/html; charset=utf-8')
                resp.headers['Cache-Control'] = 'public, max-age=300, stale-while-revalidate=60'
                resp.headers['ETag'] = CONTENT_VERSION
                resp.headers['X-Content-Version'] = CONTENT_VERSION
                return resp
    except Exception:
        pass
    return (
        '<!DOCTYPE html><html><head><meta charset="UTF-8"><title>MasterNoder</title></head>'
        '<body><h1>MasterNoder</h1><p><a href="/generator">Generator</a> | '
        '<a href="/gallery">Gallery</a></p></body></html>',
        200,
        {'Content-Type': 'text/html; charset=utf-8'},
    )

def create_page_route(page_name):
    """Create route handlers for a page. Use default arg to capture page_name per handler (closure fix)."""
    _ep = f'page_{page_name}'
    _pn = page_name  # capture for closure

    # Root routes only; /vidgenerator/* redirects handled by vidgenerator_redirect_path
    @all_page_bp.route(f'/{page_name}', methods=['GET'], endpoint=_ep)
    @all_page_bp.route(f'/{page_name}/', methods=['GET'], endpoint=f'{_ep}_slash')
    @all_page_bp.route(f'/{page_name}/index.html', methods=['GET'], endpoint=f'{_ep}_html')
    def page_handler(_page_name=_pn):
        """Generic page handler - _page_name default captures correct page per route."""
        try:
            base_path = _base_path()
            # Handle special cases
            if _page_name == 'theme_premium':
                page_path = os.path.join(base_path, 'theme_premium', 'index.html')
            elif _page_name == 'champions-league':
                page_path = os.path.join(base_path, 'champions-league', 'index.html')
            elif _page_name == 'agent_support':
                page_path = os.path.join(base_path, 'agent_support', 'index.html')
            elif _page_name == 'compendium':
                page_path = os.path.join(base_path, 'compendium', 'index.html')
            else:
                page_path = os.path.join(base_path, _page_name, 'index.html')
            
            if os.path.exists(page_path):
                # Stream with send_file for faster TTFB (same as root_index)
                if _page_name in ('theme_premium', 'champions-league', 'agent_support', 'lab', 'compendium'):
                    dir_path = os.path.dirname(page_path)
                    resp = send_from_directory(dir_path, 'index.html', mimetype='text/html; charset=utf-8')
                else:
                    resp = send_from_directory(
                        os.path.join(base_path, _page_name),
                        'index.html',
                        mimetype='text/html; charset=utf-8',
                    )
                resp.headers['Cache-Control'] = 'public, max-age=300, stale-while-revalidate=60'
                resp.headers['ETag'] = CONTENT_VERSION
                resp.headers['X-Content-Version'] = CONTENT_VERSION
                return resp
            
            # Fallback HTML
            html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{_page_name.replace('-', ' ').replace('_', ' ').title()} - MasterNoder</title>
    <link rel="stylesheet" href="/static/css/modern-design-system.css">
    <style>
        body {{ 
            padding: 100px 20px 60px; 
            font-family: Arial, sans-serif; 
            background: linear-gradient(135deg, #0a0a0f 0%, #1a1a2e 50%, #0a0a0f 100%);
            color: #ffffff;
        }}
        .error-container {{
            max-width: 800px;
            margin: 0 auto;
            text-align: center;
            padding: 40px;
            background: rgba(255, 0, 0, 0.1);
            border-radius: 20px;
            border: 2px solid rgba(255, 0, 0, 0.3);
        }}
    </style>
</head>
<body>
    <div class="error-container">
        <h1>{_page_name.replace('-', ' ').replace('_', ' ').title()} Page Not Found</h1>
        <p>The {_page_name} page file could not be located at: {page_path}</p>
    </div>
</body>
</html>"""
            
            return html, 200, {'Content-Type': 'text/html; charset=utf-8'}
            
        except Exception as e:
            return f"Error loading {_page_name} page: {str(e)}", 500
    
    page_handler.__name__ = f'{_pn}_index'
    return page_handler

# Create routes for all pages
for page in PAGES:
    create_page_route(page)


@all_page_bp.route('/casino', methods=['GET'])
def casino_redirect():
    """Nav and bookmarks often use /casino without a trailing slash."""
    return redirect('/casino/', code=301)


@all_page_bp.route('/casino/', methods=['GET'])
@all_page_bp.route('/casino/index.html', methods=['GET'])
def casino_page():
    """Serve virtual-coins casino page."""
    try:
        base_path = _base_path()
        page_dir = os.path.join(base_path, 'casino')
        if os.path.isfile(os.path.join(page_dir, 'index.html')):
            resp = send_from_directory(page_dir, 'index.html', mimetype='text/html; charset=utf-8')
            resp.headers['Cache-Control'] = 'public, max-age=300, stale-while-revalidate=60'
            resp.headers['ETag'] = CONTENT_VERSION
            resp.headers['X-Content-Version'] = CONTENT_VERSION
            return resp
    except Exception as exc:
        return f'Error loading casino page: {exc}', 500
    return 'Casino page not found', 404


@all_page_bp.route('/hosting/hosting-ui.css', methods=['GET'])
def hosting_ui_stylesheet():
    """Styles for the masternode hosting hub (/hosting/)."""
    try:
        base_path = _base_path()
        page_dir = os.path.join(base_path, 'hosting')
        if os.path.isfile(os.path.join(page_dir, 'hosting-ui.css')):
            resp = send_from_directory(page_dir, 'hosting-ui.css', mimetype='text/css; charset=utf-8')
            resp.headers['Cache-Control'] = 'public, max-age=3600, stale-while-revalidate=300'
            return resp
    except Exception:
        pass
    return 'Stylesheet not found', 404


def _serve_casino_subdir(subdir: str, fallback_redirect: str):
    """Serve OG-friendly room/landing HTML under casino/<subdir>/."""
    try:
        base_path = _base_path()
        page_dir = os.path.join(base_path, 'casino', subdir)
        if os.path.isfile(os.path.join(page_dir, 'index.html')):
            resp = send_from_directory(page_dir, 'index.html', mimetype='text/html; charset=utf-8')
            resp.headers['Cache-Control'] = 'public, max-age=300, stale-while-revalidate=60'
            return resp
    except Exception as exc:
        return f'Error loading casino/{subdir}: {exc}', 500
    return redirect(fallback_redirect, code=302)


@all_page_bp.route('/casino/go/', methods=['GET'])
@all_page_bp.route('/casino/go', methods=['GET'])
def casino_ads_landing():
    """Meta ads / paid traffic landing — pixel + Fund & Play CTAs."""
    return _serve_casino_subdir(
        'go',
        '/casino/?utm_source=meta&utm_medium=ads&utm_campaign=casino_traffic#casino-fund-play',
    )


@all_page_bp.route('/casino/slots/', methods=['GET'])
@all_page_bp.route('/casino/slots', methods=['GET'])
def casino_slots_room_redirect():
    """SEO / share deep-link into slots room (OG HTML then client jump)."""
    return _serve_casino_subdir(
        'slots',
        '/casino/?tab=slots&utm_source=seo&utm_medium=deep_link&utm_campaign=casino_traffic',
    )


@all_page_bp.route('/casino/tables/', methods=['GET'])
@all_page_bp.route('/casino/tables', methods=['GET'])
def casino_tables_room_redirect():
    """SEO / share deep-link into Tables room (OG HTML then client jump)."""
    return _serve_casino_subdir(
        'tables',
        '/casino/?tab=tables&utm_source=seo&utm_medium=room_og&utm_campaign=casino_traffic#casino-blackjack',
    )


@all_page_bp.route('/casino/small-games/', methods=['GET'])
@all_page_bp.route('/casino/small-games', methods=['GET'])
def casino_small_games_room_redirect():
    """SEO / share deep-link into small-games room (OG HTML then client jump)."""
    return _serve_casino_subdir(
        'small-games',
        '/casino/?tab=small-games&utm_source=seo&utm_medium=deep_link&utm_campaign=casino_traffic',
    )


@all_page_bp.route('/casino/crash/', methods=['GET'])
@all_page_bp.route('/casino/crash', methods=['GET'])
def casino_crash_room_redirect():
    """SEO / share deep-link into crash (OG HTML then client jump)."""
    return _serve_casino_subdir(
        'crash',
        '/casino/?tab=home&utm_source=seo&utm_medium=deep_link&utm_campaign=casino_traffic#casino-crash',
    )


@all_page_bp.route('/r/', methods=['GET'])
@all_page_bp.route('/r/<code>', methods=['GET'])
def invite_party_landing(code: str = ''):
    """Invite Party referral landing — free, fun, shareable /r/<code>."""
    try:
        base_path = _base_path()
        page_dir = os.path.join(base_path, 'r')
        if os.path.isfile(os.path.join(page_dir, 'index.html')):
            resp = send_from_directory(page_dir, 'index.html', mimetype='text/html; charset=utf-8')
            resp.headers['Cache-Control'] = 'public, max-age=120, stale-while-revalidate=60'
            if code:
                resp.headers['X-Invite-Code'] = str(code)[:32]
            return resp
    except Exception as exc:
        return f'Error loading Invite Party: {exc}', 500
    # Fallback deep-link into casino if landing page missing
    clean = (code or '').strip()
    if clean:
        return redirect(
            f'/casino/?ref={clean}&utm_source=referral&utm_medium=landing&utm_campaign=invite_party',
            code=302,
        )
    return redirect('/casino/?utm_source=referral&utm_medium=landing&utm_campaign=invite_party', code=302)


@all_page_bp.route('/casino/manifest.webmanifest', methods=['GET'])
def casino_manifest():
    """PWA manifest for casino (Play TWA + installable web app)."""
    try:
        base_path = _base_path()
        page_dir = os.path.join(base_path, 'casino')
        if os.path.isfile(os.path.join(page_dir, 'manifest.webmanifest')):
            resp = send_from_directory(
                page_dir,
                'manifest.webmanifest',
                mimetype='application/manifest+json; charset=utf-8',
            )
            resp.headers['Cache-Control'] = 'public, max-age=3600, stale-while-revalidate=300'
            return resp
    except Exception:
        pass
    return 'Manifest not found', 404


@all_page_bp.route('/casino/sw.js', methods=['GET'])
def casino_service_worker():
    """Casino PWA service worker (push + notificationclick)."""
    try:
        base_path = _base_path()
        page_dir = os.path.join(base_path, 'casino')
        if os.path.isfile(os.path.join(page_dir, 'sw.js')):
            resp = send_from_directory(page_dir, 'sw.js', mimetype='application/javascript; charset=utf-8')
            resp.headers['Cache-Control'] = 'no-cache'
            resp.headers['Service-Worker-Allowed'] = '/casino/'
            return resp
    except Exception:
        pass
    return 'Service worker not found', 404


@all_page_bp.route('/.well-known/assetlinks.json', methods=['GET'])
def well_known_assetlinks():
    """Android Digital Asset Links for TWA / App Links."""
    try:
        static_dir = _static_dir()
        path = os.path.join(static_dir, '.well-known', 'assetlinks.json')
        if os.path.isfile(path):
            resp = send_from_directory(
                os.path.join(static_dir, '.well-known'),
                'assetlinks.json',
                mimetype='application/json; charset=utf-8',
            )
            resp.headers['Cache-Control'] = 'public, max-age=3600'
            return resp
    except Exception:
        pass
    return 'Not found', 404


@all_page_bp.route('/.well-known/apple-app-site-association', methods=['GET'])
def well_known_aasa():
    """Apple Universal Links association file (no file extension)."""
    try:
        static_dir = _static_dir()
        path = os.path.join(static_dir, '.well-known', 'apple-app-site-association')
        if os.path.isfile(path):
            resp = send_from_directory(
                os.path.join(static_dir, '.well-known'),
                'apple-app-site-association',
                mimetype='application/json; charset=utf-8',
            )
            resp.headers['Cache-Control'] = 'public, max-age=3600'
            return resp
    except Exception:
        pass
    return 'Not found', 404


@all_page_bp.route('/debugger/flask', methods=['GET'], endpoint='debugger_flask_template')
@all_page_bp.route('/debugger/flask/', methods=['GET'], endpoint='debugger_flask_template_slash')
@all_page_bp.route('/vidgenerator/debugger', methods=['GET'], endpoint='vidgenerator_debugger_redirect')
@all_page_bp.route('/vidgenerator/debugger/', methods=['GET'], endpoint='vidgenerator_debugger_redirect_slash')
def debugger_from_flask_template():
    """Lab + Debugger merged into /ops."""
    return redirect('/ops', code=302)


# Compendium (Rulebook V2.1) — page-1.html through page-10.html
def _compendium_gate(page_number: int):
    """Redirect to library paywall when premium page is locked."""
    if not page_number or page_number <= 3:
        return None
    try:
        from backend.services.account_resolution_service import resolve_user_id
        from backend.services.compendium_access_service import can_access_page

        uid = resolve_user_id(from_body=False, from_query=True)
        if not can_access_page(uid, page_number):
            return redirect(f"/compendium/?locked={page_number}", code=302)
    except Exception:
        pass
    return None


@all_page_bp.route('/compendium/page-<int:n>.html', methods=['GET'])
@all_page_bp.route('/compendium/page-<int:n>', methods=['GET'])
def compendium_page(n):
    if n < 1 or n > 10:
        return "Invalid compendium page", 404
    blocked = _compendium_gate(n)
    if blocked:
        return blocked
    try:
        base_path = _base_path()
        page_path = os.path.join(base_path, 'compendium', f'page-{n}.html')
        if os.path.exists(page_path):
            with open(page_path, 'r', encoding='utf-8') as f:
                content = f.read()
            headers = {
                'Content-Type': 'text/html; charset=utf-8',
                'Cache-Control': 'public, max-age=300, stale-while-revalidate=60',
                'ETag': CONTENT_VERSION,
                'X-Content-Version': CONTENT_VERSION,
            }
            return content, 200, headers
    except Exception:
        pass
    return "Page not found", 404


def _serve_compendium_rulebook_viewer_html():
    """Serve shared rulebook-viewer.html (same shell for v1, v4–v16, v3-2)."""
    try:
        base_path = _base_path()
        page_path = os.path.join(base_path, 'compendium', 'rulebook-viewer.html')
        if os.path.exists(page_path):
            with open(page_path, 'r', encoding='utf-8') as f:
                content = f.read()
            headers = {
                'Content-Type': 'text/html; charset=utf-8',
                'Cache-Control': 'public, max-age=300, stale-while-revalidate=60',
                'ETag': CONTENT_VERSION,
                'X-Content-Version': CONTENT_VERSION,
            }
            return content, 200, headers
    except Exception:
        pass
    return None


@all_page_bp.route('/compendium/rulebook-v3-2.html', methods=['GET'])
@all_page_bp.route('/compendium/rulebook-v3-2', methods=['GET'])
def compendium_rulebook_v3_2():
    """V3.2 systemic protocols — URL uses hyphen; API id is v3.2."""
    out = _serve_compendium_rulebook_viewer_html()
    if out:
        return out
    return "Page not found", 404


@all_page_bp.route('/compendium/rulebook-v<int:n>.html', methods=['GET'])
@all_page_bp.route('/compendium/rulebook-v<int:n>', methods=['GET'])
def compendium_rulebook_version(n):
    """Serve rulebook viewer for V1–V16."""
    if n < 1 or n > 16:
        return "Invalid rulebook version", 404
    from backend.services.compendium_access_service import RULEBOOK_PAGE_MAP

    page_num = RULEBOOK_PAGE_MAP.get(n)
    blocked = _compendium_gate(page_num) if page_num else None
    if blocked:
        return blocked
    out = _serve_compendium_rulebook_viewer_html()
    if out:
        return out
    return "Page not found", 404


@all_page_bp.route('/compendium/hunters-rulebook.html', methods=['GET'])
@all_page_bp.route('/compendium/hunters-rulebook', methods=['GET'])
def compendium_hunters_rulebook():
    """Serve Hunters Rulebook (Part II of unified compendium)."""
    blocked = _compendium_gate(11)
    if blocked:
        return blocked
    try:
        base_path = _base_path()
        page_path = os.path.join(base_path, 'compendium', 'hunters-rulebook.html')
        if os.path.exists(page_path):
            with open(page_path, 'r', encoding='utf-8') as f:
                content = f.read()
            headers = {
                'Content-Type': 'text/html; charset=utf-8',
                'Cache-Control': 'public, max-age=300, stale-while-revalidate=60',
                'ETag': CONTENT_VERSION,
                'X-Content-Version': CONTENT_VERSION,
            }
            return content, 200, headers
    except Exception:
        pass
    return "Page not found", 404


# Agents page — dedicated route to avoid endpoint-naming conflicts with create_page_route loop
@all_page_bp.route('/agents', methods=['GET'])
@all_page_bp.route('/agents/', methods=['GET'])
@all_page_bp.route('/agents/index.html', methods=['GET'])
def agents_page():
    """Serve agents/index.html at project root."""
    try:
        base_path = _base_path()
        page_path = os.path.join(base_path, 'agents', 'index.html')
        if os.path.exists(page_path):
            with open(page_path, 'r', encoding='utf-8') as f:
                content = f.read()
            return content, 200, {
                'Content-Type': 'text/html; charset=utf-8',
                'Cache-Control': 'public, max-age=300, stale-while-revalidate=60',
                'ETag': CONTENT_VERSION,
                'X-Content-Version': CONTENT_VERSION,
            }
    except Exception as e:
        return f"Error loading agents page: {str(e)}", 500
    return (
        '<!DOCTYPE html><html><head><meta charset="UTF-8"><title>Agents - MasterNoder</title></head>'
        '<body><h1>Agent Report</h1><p>Page file not found.</p></body></html>',
        200,
        {'Content-Type': 'text/html; charset=utf-8'},
    )


# --- SEO: sitemap + robots ---
_SITEMAP_PATHS = (
    '/',
    '/generator/',
    '/camgirls/',
    '/exchange/',
    '/casino/',
    '/casino/go/',
    '/casino/slots/',
    '/casino/tables/',
    '/casino/small-games/',
    '/casino/crash/',
    '/r/',
    '/discord-play/',
    '/podcast/',
    '/hosting/',
    '/shop/',
    '/game/',
    '/battle/',
    '/explorer/',
    '/compendium/',
    '/library/',
    '/profile/',
)


@all_page_bp.route('/robots.txt', methods=['GET'])
def robots_txt():
    base = (os.environ.get('BASE_URL') or 'https://masternoder.dk').rstrip('/')
    body = '\n'.join([
        'User-agent: *',
        'Allow: /',
        '',
        f'Sitemap: {base}/sitemap.xml',
        '',
    ])
    resp = make_response(body, 200)
    resp.headers['Content-Type'] = 'text/plain; charset=utf-8'
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp


@all_page_bp.route('/sitemap.xml', methods=['GET'])
def sitemap_xml():
    base = (os.environ.get('BASE_URL') or 'https://masternoder.dk').rstrip('/')
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path in _SITEMAP_PATHS:
        loc = base + (path if path != '/' else '/')
        high = (
            '/hosting/', '/generator/', '/camgirls/', '/exchange/', '/casino/',
            '/casino/go/', '/casino/slots/', '/casino/tables/', '/casino/small-games/',
            '/casino/crash/',
            '/r/', '/discord-play/', '/podcast/', '/shop/',
        )
        priority = '1.0' if path == '/' else ('0.9' if path in high else '0.7')
        changefreq = 'daily' if path.startswith('/casino') or path == '/' else 'weekly'
        loc = base + (path if path != '/' else '/')
        lines.append('  <url>')
        lines.append(f'    <loc>{loc}</loc>')
        lines.append(f'    <changefreq>{changefreq}</changefreq>')
        lines.append(f'    <priority>{priority}</priority>')
        lines.append('  </url>')
    try:
        from backend.services.camgirls_service import list_active_performer_ids

        app_base = (os.environ.get('CAMGIRLS_APP_BASE_URL') or 'https://camgirls.masternoder.dk/app').rstrip('/')
        lines.append('  <url>')
        lines.append(f'    <loc>{app_base}/</loc>')
        lines.append('    <changefreq>daily</changefreq>')
        lines.append('    <priority>0.92</priority>')
        lines.append('  </url>')
        for pid in list_active_performer_ids():
            for loc in (f'{base}/camgirls/p/{pid}/', f'{app_base}/p/{pid}/'):
                lines.append('  <url>')
                lines.append(f'    <loc>{loc}</loc>')
                lines.append('    <changefreq>weekly</changefreq>')
                lines.append('    <priority>0.75</priority>')
                lines.append('  </url>')
    except Exception:
        pass
    lines.append('</urlset>')
    body = '\n'.join(lines)
    resp = make_response(body, 200)
    resp.headers['Content-Type'] = 'application/xml; charset=utf-8'
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp


def _seo_ops_ok() -> bool:
    """Ops token for the outbound ping helper; fails closed in production without a secret."""
    import hmac
    secret = (os.environ.get('MN2_OPS_SECRET') or '').strip()
    if not secret:
        return not (
            os.environ.get('PRODUCTION', '').strip().lower() in ('1', 'true', 'yes')
            or os.environ.get('FLASK_ENV', '').strip().lower() == 'production'
        )
    token = (request.headers.get('X-Ops-Token') or '').strip()
    return bool(token) and hmac.compare_digest(token.encode('utf-8'), secret.encode('utf-8'))


@all_page_bp.route('/api/seo/ping-sitemap', methods=['POST'])
def seo_ping_sitemap():
    """Ping Google/Bing sitemap endpoints + optional IndexNow (ops helper, X-Ops-Token)."""
    if not _seo_ops_ok():
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    base = (os.environ.get('BASE_URL') or 'https://masternoder.dk').rstrip('/')
    sitemap = f'{base}/sitemap.xml'
    results = []
    for name, ping_tmpl in (
        ('google', 'https://www.google.com/ping?sitemap={sitemap}'),
        ('bing', 'https://www.bing.com/ping?sitemap={sitemap}'),
    ):
        try:
            ping_url = ping_tmpl.format(sitemap=urllib.parse.quote(sitemap, safe=''))
            req = urllib.request.Request(ping_url, method='GET')
            with urllib.request.urlopen(req, timeout=12) as resp:
                results.append({'engine': name, 'status': getattr(resp, 'status', 200), 'ok': True})
        except Exception as exc:
            results.append({'engine': name, 'ok': False, 'error': str(exc)[:200]})

    indexnow_key = (os.environ.get('INDEXNOW_KEY') or '').strip()
    if indexnow_key:
        try:
            payload = json.dumps({
                'host': urllib.parse.urlparse(base).hostname or 'masternoder.dk',
                'key': indexnow_key,
                'keyLocation': f'{base}/{indexnow_key}.txt',
                'urlList': [base + p for p in _SITEMAP_PATHS[:12]],
            }).encode('utf-8')
            req = urllib.request.Request(
                'https://api.indexnow.org/indexnow',
                data=payload,
                headers={'Content-Type': 'application/json; charset=utf-8'},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                results.append({'engine': 'indexnow', 'status': getattr(resp, 'status', 200), 'ok': True})
        except Exception as exc:
            results.append({'engine': 'indexnow', 'ok': False, 'error': str(exc)[:200]})
    else:
        results.append({'engine': 'indexnow', 'ok': False, 'skipped': 'INDEXNOW_KEY not set'})

    return jsonify({'success': True, 'sitemap': sitemap, 'results': results})


# --- /vidgenerator redirects (301 to root) ---
@all_page_bp.route('/vidgenerator', methods=['GET'])
def vidgenerator_redirect_root():
    """Redirect /vidgenerator to / (primary site)."""
    return redirect('/', code=301)


@all_page_bp.route('/vidgenerator/', methods=['GET'])
def vidgenerator_redirect_slash():
    """Redirect /vidgenerator/ to /."""
    return redirect('/', code=301)


@all_page_bp.route('/vidgenerator/static/<path:filename>', methods=['GET'])
def vidgenerator_redirect_static(filename):
    """Redirect /vidgenerator/static/* to /static/*."""
    return redirect(f'/static/{filename}', code=301)


@all_page_bp.route('/vidgenerator/<path:subpath>', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
def vidgenerator_redirect_path(subpath):
    """Redirect /vidgenerator/<path> to /<path>. Use 308 for api/ so method (POST etc.) is preserved."""
    target = '/' + subpath.rstrip('/')
    if subpath.endswith('/'):
        target = target + '/'
    qs = request.query_string.decode('utf-8') if request.query_string else ''
    if qs:
        target = target + ('?' + qs)
    # 308 preserves request method (POST stays POST); 301 can turn POST into GET in some clients
    code = 308 if subpath.startswith('api/') else 301
    return redirect(target, code=code)


# Knowledge Library (/library) — registers its routes on all_page_bp (full + LITE_APP mode).
from backend.routes import library_routes  # noqa: E402,F401
