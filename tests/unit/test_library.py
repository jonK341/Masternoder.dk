"""Knowledge Library (/library): content, pages, search, menu links and sitemap."""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parents[2]


def _app():
    from backend.routes.all_page_routes import all_page_bp

    app = Flask(__name__, template_folder=str(ROOT / "backend" / "templates"))
    app.register_blueprint(all_page_bp)
    return app


@pytest.fixture(scope="module")
def client():
    return _app().test_client()


def test_at_least_ten_articles_in_all_requested_categories():
    from backend.services import library_service as lib

    arts = lib.load_articles()
    assert len(arts) >= 10
    used = {a["category"] for a in arts}
    for cid in ("mn2-basics", "wallets-security", "staking", "using-the-site", "crypto-concepts"):
        assert cid in used, cid
    for a in arts:
        assert a["title"] and a["summary"] and a["sources"], a["slug"]
        assert len(lib._plain_text(a["body_md"]).split()) >= 100, a["slug"]


def test_related_articles_exist():
    from backend.services import library_service as lib

    slugs = {a["slug"] for a in lib.load_articles()}
    for a in lib.load_articles():
        for s in a["related_articles"]:
            assert s in slugs, (a["slug"], s)


def test_content_lives_outside_data_dir():
    from backend.services import library_service as lib

    d = lib.content_dir().replace("\\", "/")
    assert d.endswith("content/library")
    assert "/data/" not in d


def test_markdown_renderer_escapes_html_and_blocks_javascript_links():
    from backend.services.library_service import render_markdown

    html, toc = render_markdown("## Head\n\n<script>alert(1)</script> [x](javascript:alert(1)) [ok](/shop/)\n\n- a\n- b\n\n| A | B |\n|---|---|\n| 1 | 2 |")
    assert "<script>" not in html
    assert "javascript:" not in html
    assert '<a href="/shop/">ok</a>' in html
    assert "<ul><li>a</li><li>b</li></ul>" in html
    assert "<table>" in html
    assert toc == [{"id": "head", "text": "Head", "level": 2}]


def test_search_and_filters():
    from backend.services import library_service as lib

    hits = lib.search("collateral")
    assert hits and hits[0]["slug"] == "masternodes-explained"
    staking = lib.search(category="staking")
    assert staking and all(h["category"] == "staking" for h in staking)
    assert lib.search("zzzznotaword") == []
    tagged = lib.search(tag="security")
    assert tagged and all("security" in [t.lower() for t in h["tags"]] for h in tagged)


def test_library_index_lists_featured_new_and_categories(client):
    for path in ("/library", "/library/"):
        r = client.get(path)
        assert r.status_code == 200, path
        body = r.get_data(as_text=True)
        assert "Featured" in body
        assert "New in the library" in body
        assert "MN2 &amp; masternodes basics" in body
        assert 'href="/library/what-is-mn2"' in body
        assert 'href="/compendium/"' in body


def test_library_index_search_and_category_filter(client):
    body = client.get("/library/?q=collateral").get_data(as_text=True)
    assert "Results for" in body and "/library/masternodes-explained" in body
    body = client.get("/library/?category=staking").get_data(as_text=True)
    assert "/library/staking-explained" in body
    assert "/library/blockchain-basics" not in body
    body = client.get("/library/?q=zzzznotaword").get_data(as_text=True)
    assert "No articles match" in body


def test_every_article_page_renders(client):
    from backend.services import library_service as lib

    for a in lib.load_articles():
        r = client.get(a["url"])
        assert r.status_code == 200, a["slug"]
        body = r.get_data(as_text=True)
        assert "<h1>" in body and "Sources" in body, a["slug"]
        assert 'class="lib-content"' in body


def test_article_aliases_and_unknown_slug(client):
    assert client.get("/library/index.html").status_code == 301
    r = client.get("/library/what-is-mn2.html")
    assert r.status_code == 301 and r.headers["Location"].endswith("/library/what-is-mn2")
    r = client.get("/library/does-not-exist")
    assert r.status_code == 404
    assert "Article not found" in r.get_data(as_text=True)
    # path traversal style slugs never reach the filesystem
    assert client.get("/library/..%2f..%2fREADME").status_code == 404


def test_library_api_is_read_only_json(client):
    r = client.get("/api/library/articles?q=wallet")
    assert r.status_code == 200
    data = r.get_json()
    assert data["success"] and data["count"] >= 1
    assert "body_md" not in data["articles"][0]
    cats = client.get("/api/library/categories").get_json()
    assert sum(c["count"] for c in cats["categories"]) == len(client.get("/api/library/articles").get_json()["articles"])
    assert client.post("/api/library/articles").status_code == 405


def test_library_menu_points_to_new_library():
    topnav = (ROOT / "static/html/mn-portal-topnav.html").read_text(encoding="utf-8")
    m = re.search(r'<a href="([^"]+)"[^>]*data-page-id="library"', topnav)
    assert m and m.group(1) == "/library/"
    toolbar = (ROOT / "static/js/navigation-toolbar.js").read_text(encoding="utf-8")
    assert "id: 'library'" in toolbar
    assert re.search(r"url: APP_BASE \+ '/library/', id: 'library'", toolbar)
    home = (ROOT / "static/js/frontpage-home.js").read_text(encoding="utf-8")
    assert "{ href: '/library/', label: 'Library'" in home


def test_compendium_links_to_library_and_paywall_unchanged():
    comp = (ROOT / "compendium/index.html").read_text(encoding="utf-8")
    assert 'href="/library/"' in comp
    from backend.services.compendium_access_service import FREE_PAGE_MAX, can_access_page

    assert FREE_PAGE_MAX == 3
    assert can_access_page("", 4) is False


def test_sitemap_lists_library(client):
    body = client.get("/sitemap.xml").get_data(as_text=True)
    assert "/library/</loc>" in body


def test_internal_links_in_library_articles_resolve(client):
    from backend.services import library_service as lib

    bad = []
    for a in lib.load_articles():
        hrefs = [l["href"] for l in a["related_links"]] + re.findall(r"\]\((/[^)\s]*)\)", a["body_md"])
        for h in hrefs:
            if h.startswith("http"):
                continue
            path = urlsplit(h).path
            r = client.get(path)
            if r.status_code not in (200, 301, 302, 308):
                bad.append((a["slug"], h, r.status_code))
    assert not bad, bad
