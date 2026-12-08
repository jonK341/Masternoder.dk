"""Shared fail-closed checks for ops / cron endpoints.

Rule: when a secret is configured, the request must present it (constant-time
compare). When no secret is configured, the request is refused in production
(PRODUCTION=true or FLASK_ENV=production) and allowed only in local dev/tests.
"""
from __future__ import annotations

import hmac
import os
from typing import Iterable, Optional


def is_production() -> bool:
    return (os.environ.get("FLASK_ENV") == "production") or (
        str(os.environ.get("PRODUCTION", "")).strip().lower() in ("1", "true", "yes")
    )


def configured_secret(env_names: Iterable[str]) -> str:
    for name in env_names:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return ""


def token_matches(provided: Optional[str], secret: str) -> bool:
    if not secret:
        return False
    return hmac.compare_digest(str(provided or "").strip().encode(), secret.encode())


def secret_ok(provided_tokens: Iterable[Optional[str]], env_names: Iterable[str]) -> bool:
    """True when any provided token matches the configured secret.

    No secret configured: True only outside production (dev/tests), else False.
    """
    secret = configured_secret(env_names)
    if not secret:
        return not is_production()
    return any(token_matches(t, secret) for t in provided_tokens if t)
