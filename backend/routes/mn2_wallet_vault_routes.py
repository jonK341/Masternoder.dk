"""MN2 wallet vault APIs: quote, encrypt, decrypt, list sealed items."""
from __future__ import annotations

import base64

from flask import Blueprint, jsonify, request

from backend.services.account_resolution_service import resolve_user_id
from backend.services.mn2_wallet_vault_service import (
    decrypt_for_user,
    encrypt_for_user,
    get_item,
    iso_report,
    list_items,
    list_processes,
    load_pending_snapshot,
    preview_local_snapshot,
    preview_process,
    quote,
    store_pending_snapshot,
)

mn2_wallet_vault_bp = Blueprint("mn2_wallet_vault", __name__)

_BLOCKED_UIDS = frozenset({"", "default_user", "anon", "anonymous"})


def _clean_uid(raw: str) -> str:
    uid = str(raw or "").strip()
    if uid.lower() in _BLOCKED_UIDS or uid.lower().startswith("v_"):
        return ""
    return uid


def _uid(from_body: bool = True) -> str:
    # Match MN2 wallet APIs: prefer the explicit wallet user_id the UI already sends.
    explicit = ""
    if from_body:
        body = request.get_json(silent=True) or {}
        explicit = str(body.get("user_id") or "").strip()
    if not explicit:
        explicit = str(request.args.get("user_id") or "").strip()
    cleaned = _clean_uid(explicit)
    if cleaned:
        return cleaned
    return _clean_uid(resolve_user_id(from_body=from_body, from_query=True) or "")


@mn2_wallet_vault_bp.route("/api/mn2/vault/processes", methods=["GET"])
def vault_processes():
    return jsonify(list_processes()), 200


@mn2_wallet_vault_bp.route("/api/mn2/vault/preview", methods=["GET"])
def vault_preview():
    user_id = _uid(from_body=False)
    result = preview_process(user_id, str(request.args.get("process") or request.args.get("process_id") or ""))
    return jsonify(result), (200 if result.get("success") else 400)


def _snapshot_bytes(body: dict) -> tuple:
    payload_b64 = body.get("payload_b64")
    plaintext = body.get("plaintext")
    snapshot = body.get("snapshot")
    if payload_b64:
        try:
            return base64.b64decode(str(payload_b64).encode("ascii"), validate=True), None
        except (ValueError, TypeError):
            return None, "File payload is not valid base64"
    text = snapshot if snapshot is not None else plaintext
    if text is None:
        return None, "Provide a process snapshot"
    return str(text).encode("utf-8"), None


@mn2_wallet_vault_bp.route("/api/mn2/vault/preview-snapshot", methods=["POST"])
def vault_preview_snapshot():
    body = request.get_json(silent=True) or {}
    raw, err = _snapshot_bytes(body)
    if err:
        return jsonify({"success": False, "error": err}), 400
    result = preview_local_snapshot(raw or b"")
    return jsonify(result), (200 if result.get("success") else 400)


@mn2_wallet_vault_bp.route("/api/mn2/vault/pending", methods=["POST", "GET"])
def vault_pending():
    if request.method == "GET":
        result = load_pending_snapshot(str(request.args.get("id") or request.args.get("pending") or ""))
        return jsonify(result), (200 if result.get("success") else 404)
    body = request.get_json(silent=True) or {}
    raw, err = _snapshot_bytes(body)
    if err:
        return jsonify({"success": False, "error": err}), 400
    result = store_pending_snapshot(raw or b"")
    return jsonify(result), (200 if result.get("success") else 400)


@mn2_wallet_vault_bp.route("/api/mn2/vault/iso-report", methods=["GET"])
def vault_iso_report():
    return jsonify(iso_report()), 200


@mn2_wallet_vault_bp.route("/api/mn2/vault/quote", methods=["GET"])
def vault_quote():
    raw = request.args.get("bytes") or request.args.get("size") or "0"
    try:
        size = int(raw)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "bytes must be an integer"}), 400
    if size < 0:
        return jsonify({"success": False, "error": "bytes must be >= 0"}), 400
    return jsonify(quote(size)), 200


@mn2_wallet_vault_bp.route("/api/mn2/vault/encrypt", methods=["POST"])
def vault_encrypt():
    body = request.get_json(silent=True) or {}
    user_id = _uid(from_body=True)
    plaintext = body.get("plaintext")
    process_id = str(body.get("process_id") or body.get("process") or "custom")
    pending_id = str(body.get("pending_id") or "").strip()
    if pending_id:
        pending = load_pending_snapshot(pending_id)
        if not pending.get("success"):
            return jsonify(pending), 400
        plaintext = pending.get("snapshot")
        process_id = "local_process"
    result = encrypt_for_user(
        user_id=user_id,
        passphrase=str(body.get("passphrase") or ""),
        plaintext=plaintext,
        payload_b64=body.get("payload_b64"),
        filename=str(body.get("filename") or "note.txt"),
        process_id=process_id,
    )
    status = 200 if result.get("success") else 400
    if result.get("code") == "insufficient_mn2":
        status = 402
    return jsonify(result), status


@mn2_wallet_vault_bp.route("/api/mn2/vault/decrypt", methods=["POST"])
def vault_decrypt():
    body = request.get_json(silent=True) or {}
    user_id = _uid(from_body=True)
    package = body.get("package")
    if isinstance(package, str):
        package = None
    package_bytes = None
    package_file_b64 = body.get("package_file_b64")
    if package_file_b64:
        try:
            package_bytes = base64.b64decode(str(package_file_b64).encode("ascii"), validate=True)
        except (ValueError, TypeError):
            return jsonify({"success": False, "error": "Vault package file is not valid base64"}), 400
    result = decrypt_for_user(
        user_id=user_id,
        passphrase=str(body.get("passphrase") or ""),
        package=package if isinstance(package, dict) else None,
        item_id=str(body.get("item_id") or "").strip() or None,
        package_bytes=package_bytes,
    )
    return jsonify(result), (200 if result.get("success") else 400)


@mn2_wallet_vault_bp.route("/api/mn2/vault/items", methods=["GET"])
def vault_items():
    user_id = _uid(from_body=False)
    result = list_items(user_id)
    return jsonify(result), (200 if result.get("success") else 400)


@mn2_wallet_vault_bp.route("/api/mn2/vault/item", methods=["GET"])
def vault_item():
    user_id = _uid(from_body=False)
    result = get_item(user_id, str(request.args.get("id") or ""))
    return jsonify(result), (200 if result.get("success") else 404)
