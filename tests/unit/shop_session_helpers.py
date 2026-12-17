"""Shared helpers for shop session-binding tests (mirrors the casino session-bound pattern)."""
from __future__ import annotations

from flask import Flask


def make_shop_app(*blueprints) -> Flask:
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "shop-test-secret"
    for bp in blueprints:
        app.register_blueprint(bp)
    return app


def login(client, user_id: str) -> None:
    """Bind a signed-in session to *user_id* on the test client."""
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess.pop("signed_out", None)
