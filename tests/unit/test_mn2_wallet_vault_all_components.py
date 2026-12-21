"""Unit coverage for every vault component, API, and sealed-file format."""
from __future__ import annotations

import base64
import inspect
import json
from pathlib import Path

import pytest
from flask import Flask

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

PUBLIC_VAULT_FUNCTIONS = (
    "vault_details",
    "list_processes",
    "validate_local_process_snapshot",
    "canonical_snapshot_bytes",
    "canonical_snapshot_sha256",
    "preview_local_snapshot",
    "store_pending_snapshot",
    "load_pending_snapshot",
    "save_iso_report",
    "load_iso_report",
    "sample_iso_report",
    "iso_report",
    "stored_deposit_address",
    "snapshot_process",
    "preview_process",
    "billed_megabytes",
    "quote",
    "seal_bytes",
    "package_to_bytes",
    "package_from_bytes",
    "open_bytes",
    "user_mn2_balance",
    "charge_mn2",
    "refund_mn2",
    "list_items",
    "get_item",
    "encrypt_for_user",
    "decrypt_for_user",
)

VAULT_API_ROUTES = (
    ("GET", "/api/mn2/vault/processes"),
    ("GET", "/api/mn2/vault/preview"),
    ("GET", "/api/mn2/vault/quote"),
    ("POST", "/api/mn2/vault/encrypt"),
    ("POST", "/api/mn2/vault/decrypt"),
    ("GET", "/api/mn2/vault/items"),
    ("GET", "/api/mn2/vault/item"),
    ("POST", "/api/mn2/vault/preview-snapshot"),
    ("GET", "/api/mn2/vault/pending"),
    ("POST", "/api/mn2/vault/pending"),
    ("GET", "/api/mn2/vault/iso-report"),
)

SITE_COMPONENTS = (
    ROOT / "vault" / "index.html",
    ROOT / "profile" / "index.html",
    ROOT / "wallets" / "index.html",
    ROOT / "static" / "js" / "profile-mn2-wallet.js",
    ROOT / "backend" / "services" / "mn2_wallet_vault_service.py",
    ROOT / "backend" / "routes" / "mn2_wallet_vault_routes.py",
    ROOT / "docs" / "MN2_WALLET_VAULT.md",
)

QT_COMPONENTS = (
    ROOT / "external" / "MasterNoder2" / "src" / "qt" / "processvaultpage.cpp",
    ROOT / "external" / "MasterNoder2" / "src" / "qt" / "processvaultpage.h",
    ROOT / "external" / "MasterNoder2" / "src" / "qt" / "vaultdialog.cpp",
    ROOT / "external" / "MasterNoder2" / "src" / "qt" / "vaultdialog.h",
    ROOT / "external" / "MasterNoder2" / "src" / "qt" / "walletview.cpp",
    ROOT / "external" / "MasterNoder2" / "src" / "qt" / "bitcoingui.cpp",
)


@pytest.fixture()
def vault_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MN2_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("MN2_VAULT_KDF_ITERATIONS", "1200")
    from backend.services import mn2_wallet_vault_service as vault

    monkeypatch.setattr(vault, "user_mn2_balance", lambda user_id: 1.0)
    monkeypatch.setattr(vault, "charge_mn2", lambda user_id, amount, metadata: {"success": True})
    monkeypatch.setattr(vault, "refund_mn2", lambda user_id, amount, metadata: {"success": True})
    monkeypatch.setattr(vault, "append_entry", lambda *a, **k: None)
    return vault


def _client():
    from backend.routes.mn2_wallet_vault_routes import mn2_wallet_vault_bp

    app = Flask(__name__)
    app.register_blueprint(mn2_wallet_vault_bp)
    return app.test_client()


def test_every_public_vault_function_is_present_and_callable(vault_env):
    vault = vault_env
    for name in PUBLIC_VAULT_FUNCTIONS:
        fn = getattr(vault, name)
        assert callable(fn), name
        assert inspect.isfunction(fn), name


def test_every_site_and_qt_component_file_exists():
    paths = list(SITE_COMPONENTS)
    qt_root = ROOT / "external" / "MasterNoder2" / "src" / "qt" / "processvaultpage.cpp"
    if qt_root.is_file():
        paths.extend(QT_COMPONENTS)
    for path in paths:
        assert path.is_file(), str(path)
        assert path.stat().st_size > 0


def test_every_vault_api_route_is_registered():
    client = _client()
    rules = {(rule.rule, method) for rule in client.application.url_map.iter_rules() for method in rule.methods}
    for method, path in VAULT_API_ROUTES:
        assert (path, method) in rules, f"{method} {path}"


def test_vault_read_apis_respond(vault_env):
    client = _client()
    processes = client.get("/api/mn2/vault/processes")
    assert processes.status_code == 200
    body = processes.get_json()
    assert body["details"]["package_format"] == "mn2vault"
    assert body["details"]["package_file"] == "mn2-vault-package.mn2vault"
    quote = client.get("/api/mn2/vault/quote?bytes=1")
    assert quote.status_code == 200
    iso = client.get("/api/mn2/vault/iso-report")
    assert iso.status_code == 200
    missing = client.get("/api/mn2/vault/pending?id=missing-pending-id")
    assert missing.status_code == 404


def test_binary_package_is_smaller_and_opens(vault_env):
    vault = vault_env
    package = vault.seal_bytes(b"process metadata snapshot", "passphrase")
    raw = vault.package_to_bytes(package)
    pretty = json.dumps(package, indent=2).encode("utf-8")
    assert raw.startswith(b"MN2V")
    assert len(raw) < len(pretty)
    restored = vault.package_from_bytes(raw)
    assert restored["sha256"] == package["sha256"]
    assert vault.open_bytes(restored, "passphrase") == b"process metadata snapshot"
    assert vault.open_bytes(package, "passphrase") == b"process metadata snapshot"


def test_encrypt_returns_downloadable_mn2vault_and_decrypt_accepts_it(vault_env):
    vault = vault_env
    sealed = vault.encrypt_for_user("vault-user", "passphrase", plaintext="keep this")
    assert sealed["success"] is True
    assert sealed["package_filename"] == "mn2-vault-package.mn2vault"
    assert sealed["package_format"] == "mn2vault"
    raw = base64.b64decode(sealed["package_file_b64"])
    opened = vault.decrypt_for_user("vault-user", "passphrase", package_bytes=raw)
    assert opened["success"] is True
    assert opened["plaintext"] == "keep this"
    legacy = vault.decrypt_for_user("vault-user", "passphrase", package=sealed["package"])
    assert legacy["plaintext"] == "keep this"


def test_decrypt_route_opens_mn2vault_bytes(vault_env):
    vault = vault_env
    sealed = vault.encrypt_for_user("vault-user", "passphrase", plaintext="route file")
    client = _client()
    opened = client.post(
        "/api/mn2/vault/decrypt",
        json={
            "user_id": "vault-user",
            "passphrase": "passphrase",
            "package_file_b64": sealed["package_file_b64"],
        },
    )
    assert opened.status_code == 200
    assert opened.get_json()["plaintext"] == "route file"
    bad = client.post(
        "/api/mn2/vault/decrypt",
        json={
            "user_id": "vault-user",
            "passphrase": "passphrase",
            "package_file_b64": base64.b64encode(b"not-a-vault").decode("ascii"),
        },
    )
    assert bad.status_code == 400


def test_tampered_mn2vault_file_is_rejected(vault_env):
    vault = vault_env
    raw = bytearray(vault.package_to_bytes(vault.seal_bytes(b"abc", "passphrase")))
    raw[-1] ^= 0x01
    with pytest.raises(Exception):
        vault.open_bytes(vault.package_from_bytes(bytes(raw)), "passphrase")
    with pytest.raises(ValueError):
        vault.package_from_bytes(b"not-a-vault")
    with pytest.raises(ValueError):
        vault.package_from_bytes(b"MN2V")


def test_simplified_vault_copy_is_on_the_page():
    html = (ROOT / "vault" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "profile-mn2-wallet.js").read_text(encoding="utf-8")
    assert "Three steps" in html
    assert "Download .mn2vault" in html
    assert "Upload snapshot to website" in html
    assert "package_file_b64" in js
    assert "mn2-vault-open-file" in html
