"""System logbook API — check errors and system changes."""
from __future__ import annotations

import hmac
import os

from flask import Blueprint, jsonify, request

from backend.services.system_logbook import (
    append_event,
    format_text_report,
    load_last_check,
    load_open_items,
    resolve_open_item,
    run_check,
)

system_logbook_bp = Blueprint("system_logbook", __name__)


def _ops_ok() -> bool:
    """Ops token check. Fails closed in production when no secret is configured."""
    secret = (os.environ.get("MN2_OPS_SECRET") or os.environ.get("MN2_SCAN_SECRET") or "").strip()
    if not secret:
        production = (
            os.environ.get("PRODUCTION", "").strip().lower() in ("1", "true", "yes")
            or os.environ.get("FLASK_ENV", "").strip().lower() == "production"
        )
        return not production
    token = (
        request.headers.get("X-Ops-Token")
        or request.headers.get("X-Scanner-Token")
        or ""
    ).strip()
    return bool(token) and hmac.compare_digest(token.encode("utf-8"), secret.encode("utf-8"))


@system_logbook_bp.route("/api/system/log-check", methods=["GET"])
def system_log_check():
    """Run or read system log check. ?fresh=1 rescans; ?format=text for plain text."""
    if not _ops_ok():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    fresh = str(request.args.get("fresh") or "").strip().lower() in ("1", "true", "yes")
    probe = str(request.args.get("probe") or "1").strip().lower() not in ("0", "false", "no")
    if fresh:
        digest = run_check(probe=probe, record=True)
    else:
        digest = load_last_check()
        if not digest:
            digest = run_check(probe=probe, record=True)
    if str(request.args.get("format") or "").strip().lower() == "text":
        return format_text_report(digest), 200, {"Content-Type": "text/plain; charset=utf-8"}
    return jsonify(digest), 200


@system_logbook_bp.route("/api/system/open-items", methods=["GET"])
def system_open_items():
    if not _ops_ok():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    items = load_open_items()
    status = (request.args.get("status") or "open").strip().lower()
    if status != "all":
        items = [i for i in items if i.get("status") == status]
    return jsonify({"success": True, "count": len(items), "items": items}), 200


@system_logbook_bp.route("/api/system/open-items/<item_id>/resolve", methods=["POST"])
def system_resolve_item(item_id: str):
    if not _ops_ok():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    body = request.get_json(silent=True) or {}
    ok = resolve_open_item(item_id, note=str(body.get("note") or ""))
    return jsonify({"success": ok, "id": item_id}), 200 if ok else 404


@system_logbook_bp.route("/api/system/log-event", methods=["POST"])
def system_log_event():
    """Record a manual change/error event."""
    if not _ops_ok():
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    body = request.get_json(silent=True) or {}
    event = append_event(
        str(body.get("kind") or "change"),
        source=str(body.get("source") or "api"),
        level=str(body.get("level") or "info"),
        message=str(body.get("message") or ""),
        details=body.get("details") if isinstance(body.get("details"), dict) else {},
    )
    return jsonify({"success": True, "event": event}), 200
