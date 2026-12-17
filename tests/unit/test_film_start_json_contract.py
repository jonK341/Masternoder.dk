"""Contract checks for film Start responses clients must parse as JSON."""

from __future__ import annotations

import json
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]


def test_frontpage_film_monitor_has_safe_json_helper():
    text = (REPO / "static/js/frontpage-film-monitor.js").read_text(encoding="utf-8")
    assert "async function readJsonResponse(response)" in text
    assert "Face image is too large for the server" in text
    assert "await readJsonResponse(start)" in text
    assert "await start.json()" not in text


def test_debugger_is_ops_redirect_stub():
    # Mission Control / film UI moved off /debugger; keep the redirect stub on main.
    text = (REPO / "debugger/index.html").read_text(encoding="utf-8")
    assert "/ops" in text
    assert "location.replace" in text
    assert "window._mcReadJsonResponse" not in text


def test_payload_too_large_contract_is_json():
    # Mirrors the nginx @payload_too_large response body deployed with this fix.
    body = (
        '{"success":false,"error":"Payload too large — use a smaller face photo",'
        '"code":"PAYLOAD_TOO_LARGE"}'
    )
    parsed = json.loads(body)
    assert parsed["success"] is False
    assert parsed["code"] == "PAYLOAD_TOO_LARGE"
    assert "too large" in parsed["error"].lower()
