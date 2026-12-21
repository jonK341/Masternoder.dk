"""Registration coverage for restored page APIs, vault, rights, and guides."""
from __future__ import annotations

import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def test_src_utils_rate_limiter_imports():
    import importlib

    from flask import Flask

    module = importlib.import_module("src.utils.rate_limiter")
    assert callable(module.rate_limit)

    app = Flask(__name__)

    @app.route("/rate-limit-bare")
    @module.rate_limit
    def _bare():
        return "ok"

    with app.test_client() as client:
        response = client.get("/rate-limit-bare")
    assert response.status_code == 200
    assert response.data == b"ok"


def test_stats_models_import_from_root_db():
    from src.db.models import DailyActivity, Documentary, MovieClip, ViewerInteraction, ViewerSession
    from src.db.models_agent import Agent

    assert Documentary.__tablename__ == "documentaries"
    assert MovieClip.__tablename__ == "movie_clips"
    assert ViewerSession.__tablename__ == "viewer_sessions"
    assert ViewerInteraction.__tablename__ == "viewer_interactions"
    assert DailyActivity.__tablename__ == "daily_activities"
    assert Agent.__tablename__ == "agents"


def _health_app():
    from src.app import create_app

    app = create_app()
    app.config["TESTING"] = True
    return app


@pytest.fixture(scope="module")
def registered_app():
    return _health_app()


def test_restored_frontend_apis_are_registered(registered_app):
    with registered_app.test_client() as client:
        beta = client.get("/api/beta-testing/tests")
        top10 = client.get("/api/champions-league/top10")
        live = client.get("/api/battlegrounds/demo/live")
        autosave = client.get("/api/auto-save/status?user_id=player-1")
        epic = client.get("/api/game/epic/progress?user_id=player-1")
        catalog = client.get("/api/aggregators/catalog?limit=3")
        rivals = client.get("/api/casino/rival-board?user_id=player-1")
        feed = client.get("/api/social/feed?user_id=player-1&limit=5")
        rights = client.get("/api/rights-law/paragraphs")
        guides = client.get("/api/time-achievement-guides/all")
        vault = client.get("/api/mn2/vault/quote?bytes=1024")
        explorer = client.get("/api/mn2/explorer/block/1")
        saved = client.post(
            "/api/point-repair/save-to-db",
            json={"user_id": "player-1", "points": {"points": 1}},
        )
    assert beta.status_code == 200
    assert top10.status_code == 200
    assert live.status_code == 200
    assert autosave.status_code == 200
    assert epic.status_code == 200
    assert catalog.status_code == 200
    assert rivals.status_code == 200
    assert feed.status_code == 200
    assert rights.status_code == 200
    assert guides.status_code == 200
    assert vault.status_code in {200, 400, 401}
    assert explorer.status_code in {200, 404}
    assert saved.status_code == 200
    assert saved.get_json().get("success") is True


def test_points_sync_reuses_current_app(registered_app):
    from backend.services import unified_points_sync

    with registered_app.app_context():
        ctx = unified_points_sync._get_db()
    assert ctx is not None
    app, _db = ctx
    assert app is registered_app


def test_lite_app_registers_used_page_apis():
    import src.app as appmod
    from src.app import create_app

    previous = os.environ.get("LITE_APP")
    os.environ["LITE_APP"] = "1"
    appmod._daemon_cached_app = None
    try:
        app = create_app()
        app.config["TESTING"] = True
        with app.test_client() as client:
            rights = client.get("/api/rights-law/paragraphs")
            guides = client.get("/api/time-achievement-guides/all")
            beta = client.get("/api/beta-testing/tests")
            top10 = client.get("/api/champions-league/top10")
            live = client.get("/api/battlegrounds/demo/live")
            epic = client.get("/api/game/epic/progress?user_id=player-1")
            repair = client.get("/api/point-repair/counters/player-1")
            feed = client.get("/api/social/feed?user_id=player-1&limit=3")
            vault = client.get("/vault")
            guides_page = client.get("/time-achievement-guides")
        assert "rights_law" in app.blueprints
        assert "time_achievement_guides" in app.blueprints
        assert "beta_testing" in app.blueprints
        assert "champions_league" in app.blueprints
        assert "mn2_wallet_vault" in app.blueprints
        assert rights.status_code == 200
        assert guides.status_code == 200
        assert beta.status_code == 200
        assert top10.status_code == 200
        assert live.status_code == 200
        assert epic.status_code == 200
        assert repair.status_code == 200
        assert feed.status_code == 200
        assert vault.status_code == 200
        assert guides_page.status_code == 200
    finally:
        if previous is None:
            os.environ.pop("LITE_APP", None)
        else:
            os.environ["LITE_APP"] = previous
        appmod._daemon_cached_app = None
