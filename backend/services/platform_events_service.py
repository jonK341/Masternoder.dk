"""Append-only platform_events helpers (best-effort; never raises to callers)."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)


def emit_platform_event(
    kind: str,
    *,
    user_id: Optional[str] = None,
    source: Optional[str] = None,
    reference_id: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> bool:
    """Insert one platform_events row. Safe no-op if table/app missing."""
    kind_s = (kind or "").strip()
    if not kind_s:
        return False
    try:
        from flask import has_app_context
        from src.db.models import db

        if not has_app_context():
            return False
        db.session.execute(
            text(
                """
                INSERT INTO platform_events (user_id, kind, source, reference_id, payload_json)
                VALUES (:user_id, :kind, :source, :reference_id, :payload_json)
                """
            ),
            {
                "user_id": (user_id or "").strip() or None,
                "kind": kind_s[:120],
                "source": (source or "")[:120] or None,
                "reference_id": (reference_id or "")[:200] or None,
                "payload_json": json.dumps(payload or {}, default=str),
            },
        )
        db.session.commit()
        return True
    except Exception:
        try:
            from src.db.models import db
            db.session.rollback()
        except Exception:
            pass
        logger.debug("emit_platform_event failed kind=%s", kind_s, exc_info=True)
        return False
