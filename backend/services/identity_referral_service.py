"""Durable identity-link + referral attribution writers (best-effort)."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)


def record_identity_link(
    user_id: str,
    link_type: str,
    link_value: str,
    *,
    metadata: Optional[Dict[str, Any]] = None,
) -> bool:
    """Upsert a device/social/provider → user link with last_seen history."""
    uid = (user_id or "").strip()
    lt = (link_type or "").strip().lower()
    lv = (link_value or "").strip()
    if not uid or not lt or not lv:
        return False
    try:
        from flask import has_app_context
        from src.db.models import db

        if not has_app_context():
            return False
        meta = json.dumps(metadata or {}, default=str)
        db.session.execute(
            text(
                """
                INSERT INTO user_identity_links
                    (user_id, link_type, link_value, is_current, metadata_json)
                VALUES (:user_id, :link_type, :link_value, 1, :metadata_json)
                ON CONFLICT(link_type, link_value, user_id) DO UPDATE SET
                    is_current = 1,
                    last_seen_at = CURRENT_TIMESTAMP,
                    metadata_json = excluded.metadata_json
                """
            ),
            {
                "user_id": uid,
                "link_type": lt[:64],
                "link_value": lv[:512],
                "metadata_json": meta,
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
        logger.debug("record_identity_link failed", exc_info=True)
        return False


def record_referral(
    referred_user_id: str,
    *,
    referrer_user_id: Optional[str] = None,
    referral_code: Optional[str] = None,
    referral_source: Optional[str] = None,
    referral_url: Optional[str] = None,
    landing_page: Optional[str] = None,
    campaign: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> bool:
    """Insert-or-ignore durable referral attribution for a new user."""
    referred = (referred_user_id or "").strip()
    if not referred:
        return False
    try:
        from flask import has_app_context
        from src.db.models import db

        if not has_app_context():
            return False
        db.session.execute(
            text(
                """
                INSERT OR IGNORE INTO user_referrals
                    (referred_user_id, referrer_user_id, referral_code, referral_source,
                     referral_url, landing_page, campaign, metadata_json)
                VALUES
                    (:referred_user_id, :referrer_user_id, :referral_code, :referral_source,
                     :referral_url, :landing_page, :campaign, :metadata_json)
                """
            ),
            {
                "referred_user_id": referred,
                "referrer_user_id": (referrer_user_id or "").strip() or None,
                "referral_code": (referral_code or "").strip() or None,
                "referral_source": (referral_source or "").strip() or None,
                "referral_url": (referral_url or "").strip() or None,
                "landing_page": (landing_page or "").strip() or None,
                "campaign": (campaign or "").strip() or None,
                "metadata_json": json.dumps(metadata or {}, default=str),
            },
        )
        db.session.commit()
        try:
            from backend.services.platform_events_service import emit_platform_event
            emit_platform_event(
                "referral.attributed",
                user_id=referred,
                source="identity_referral_service",
                payload={
                    "referrer_user_id": referrer_user_id,
                    "referral_code": referral_code,
                    "referral_source": referral_source,
                },
            )
        except Exception:
            pass
        return True
    except Exception:
        try:
            from src.db.models import db
            db.session.rollback()
        except Exception:
            pass
        logger.debug("record_referral failed", exc_info=True)
        return False
