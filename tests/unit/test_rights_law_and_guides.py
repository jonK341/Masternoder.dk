"""Rights-law and time-achievement guide APIs used by current pages."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from flask import Flask

from backend.routes.rights_law_routes import rights_law_bp
from backend.routes.time_achievement_guides_routes import time_achievement_guides_bp
from backend.services import rights_law_system


@pytest.fixture
def guides_app(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="rights_law_") as temp_dir:
        store = Path(temp_dir) / "rights_law_store.json"
        store.write_text(json.dumps({"users": {}, "groups": []}), encoding="utf-8")
        monkeypatch.setattr(rights_law_system, "STORE_PATH", str(store))
        monkeypatch.setattr(rights_law_system, "_award", lambda *args, **kwargs: None)
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(rights_law_bp)
        app.register_blueprint(time_achievement_guides_bp)
        yield app


def test_rights_law_page_flow(guides_app):
    client = guides_app.test_client()
    paragraphs = client.get("/api/rights-law/paragraphs")
    assert paragraphs.status_code == 200
    body = paragraphs.get_json()
    assert body["success"] is True
    assert "privacy" in body["paragraphs"]
    first = body["paragraphs"]["privacy"]["paragraphs"][0]

    read = client.post(f"/api/rights-law/paragraphs/{first['id']}/read", json={"user_id": "reader-1"})
    assert read.status_code == 200
    assert read.get_json()["points_earned"] == first["points_value"]

    again = client.post(f"/api/rights-law/paragraphs/{first['id']}/read", json={"user_id": "reader-1"})
    assert again.get_json()["already_read"] is True
    assert again.get_json()["points_earned"] == 0

    groups = client.get("/api/rights-law/groups")
    assert groups.status_code == 200
    assert groups.get_json()["groups"]

    created = client.post(
        "/api/rights-law/groups/create",
        json={"user_id": "reader-1", "group_name": "Readers", "description": "Study group", "category": "rights"},
    )
    assert created.status_code == 200
    group_id = created.get_json()["group"]["group_id"]

    joined = client.post("/api/rights-law/groups/privacy-circle/join", json={"user_id": "reader-1"})
    assert joined.status_code == 200

    mine = client.get("/api/rights-law/user/reader-1/groups")
    assert mine.status_code == 200
    ids = {row["group_id"] for row in mine.get_json()["groups"]}
    assert group_id in ids
    assert "privacy-circle" in ids

    discussions = client.get(f"/api/rights-law/groups/{group_id}/discussions")
    assert discussions.status_code == 200
    assert discussions.get_json()["discussions"] == []

    rights = client.get("/api/rights-law/user/reader-1/rights")
    participation = client.get("/api/rights-law/user/reader-1/participation")
    assert rights.get_json()["total_paragraphs_read"] == 1
    assert participation.get_json()["total_groups"] >= 2


def test_time_achievement_guides(guides_app):
    client = guides_app.test_client()
    guides = client.get("/api/time-achievement-guides/all")
    assert guides.status_code == 200
    payload = guides.get_json()["guides"]
    assert "daily" in payload
    achievement = payload["daily"]["achievements"][0]
    assert achievement["name"]
    assert achievement["tips"]
    recommended = client.get("/api/time-achievement-guides/user/reader-1/recommended")
    assert recommended.status_code == 200
    assert recommended.get_json()["recommended"]
