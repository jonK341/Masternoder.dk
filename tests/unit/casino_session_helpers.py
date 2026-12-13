"""Test helpers for casino routes that bind play/reward identity to the Flask session (KTD4)."""
from __future__ import annotations

import pytest
from flask import Flask
from flask.testing import FlaskClient


class SessionClaimClient(FlaskClient):
    """Test client that signs in as the ``user_id`` named in a JSON body before each request.

    Game-flow tests drive several players through one client; the routes now ignore a client-chosen
    ``user_id`` unless it matches the session, so these tests sign each player in explicitly.
    """

    def open(self, *args, **kwargs):
        body = kwargs.get("json")
        if isinstance(body, dict) and str(body.get("user_id") or "").strip():
            with self.session_transaction() as sess:
                sess["user_id"] = str(body["user_id"]).strip()
        return super().open(*args, **kwargs)


@pytest.fixture
def signed_in_as_body_user(monkeypatch):
    """Use as ``pytest.mark.usefixtures`` or an autouse wrapper in a test module."""
    monkeypatch.setattr(Flask, "test_client_class", SessionClaimClient)
