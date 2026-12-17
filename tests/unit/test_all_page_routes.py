import os

from flask import Flask


def _app():
    from backend.middleware.auto_fix_404_middleware import register_auto_fix_middleware
    from backend.routes.all_page_routes import all_page_bp

    app = Flask(__name__)
    app.register_blueprint(all_page_bp)
    register_auto_fix_middleware(app)
    return app


def test_registered_pages_have_backing_index_files():
    from backend.routes.all_page_routes import PAGES, _base_path

    missing = [
        page for page in PAGES
        if not os.path.isfile(os.path.join(_base_path(), page, "index.html"))
    ]

    assert missing == []


def test_served_pages_include_content_version_header():
    from backend.routes.all_page_routes import CONTENT_VERSION, PAGES

    client = _app().test_client()

    for page in PAGES + ["agents"]:
        response = client.get(f"/{page}/")
        assert response.status_code == 200, page
        assert response.headers.get("X-Content-Version") == CONTENT_VERSION, page
        assert "Page Not Found" not in response.get_data(as_text=True), page


def test_retired_page_aliases_redirect_to_served_pages():
    client = _app().test_client()

    expected = {
        "/achievements": "/trophies",
        "/chat": "/ops#discussion",
    }
    for path, target in expected.items():
        response = client.get(path)
        assert response.status_code == 301, path
        assert response.headers["Location"].endswith(target), path


def test_legacy_vidgenerator_paths_redirect_to_root_site():
    client = _app().test_client()

    cases = {
        "/vidgenerator": "/",
        "/vidgenerator/": "/",
        "/vidgenerator/generator": "/generator",
        "/vidgenerator/api-lab/": "/api-lab/",
        "/vidgenerator/static/js/navigation-toolbar.js": "/static/js/navigation-toolbar.js",
    }
    for path, target in cases.items():
        response = client.get(path)
        assert response.status_code in (301, 302, 308), path
        location = response.headers.get("Location") or ""
        assert location.endswith(target), (path, location, target)


def test_wallet_and_staking_pages_are_first_class():
    client = _app().test_client()

    response = client.get("/wallets/")
    assert response.status_code == 200
    assert "Wallets" in response.get_data(as_text=True)

    # Staking pages were merged into tabs of the MN2 crypto hub (portal consolidation).
    for path, tab in {
        "/staking-leaderboard/": "leaderboard",
        "/staking-teams/": "teams",
        "/staking-monitor/": "staking",
        "/proof-of-reserves/": "reserves",
    }.items():
        response = client.get(path)
        assert response.status_code == 301, path
        assert response.headers["Location"].endswith(f"/explorer?tab={tab}"), path
