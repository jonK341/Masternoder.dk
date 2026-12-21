"""Component checks for vault website, APIs, and Qt wallet source."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from flask import Flask

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
QT = ROOT / "external" / "MasterNoder2" / "src"

VAULT_HTML_IDS = (
    "mn2-vault-details",
    "mn2-vault-process",
    "mn2-vault-preview",
    "mn2-vault-quote",
    "mn2-vault-plaintext",
    "mn2-vault-file",
    "mn2-vault-passphrase",
    "mn2-vault-passphrase-confirm",
    "mn2-vault-encrypt",
    "mn2-vault-package",
    "mn2-vault-open-file",
    "mn2-vault-copy",
    "mn2-vault-download",
    "mn2-vault-decrypt",
    "mn2-vault-steps",
    "mn2-vault-opened",
    "mn2-vault-items",
    "local-pay",
    "mn2-local-snapshot",
    "mn2-local-file",
    "mn2-local-preview",
    "mn2-local-quote",
    "mn2-vault-iso",
    "mn2-local-passphrase",
    "mn2-local-passphrase-confirm",
    "mn2-local-pay",
    "mn2-local-package",
    "mn2-local-download",
)

VAULT_JS_HOOKS = (
    "wireVault",
    "wireVaultOnly",
    "wireLocalPay",
    "refreshVaultQuote",
    "refreshLocalQuote",
    "loadVaultProcesses",
    "loadVaultItems",
    "openVaultItem",
    "/api/mn2/vault/encrypt",
    "/api/mn2/vault/decrypt",
    "/api/mn2/vault/processes",
    "/api/mn2/vault/preview",
    "/api/mn2/vault/quote",
    "/api/mn2/vault/items",
    "/api/mn2/vault/preview-snapshot",
    "/api/mn2/vault/pending",
    "/api/mn2/vault/iso-report",
    "local_process",
    "timeout: 60000",
    "package_file_b64",
    "mn2-vault-package.mn2vault",
    "mn2-local-download",
)

QT_PROCESS_HOOKS = (
    "ProcessVaultPage",
    "PROCESS VAULT",
    "Pay and encrypt on website",
    "memory_captured",
    "local_process",
    "mn2VaultPageUrl",
    "local-pay",
    "snapshot_sha256",
    "exe_sha256",
    "Upload snapshot to website",
    "/api/mn2/vault/pending",
    "Open package",
)

QT_WIRING = (
    (QT / "qt" / "walletview.cpp", "processVaultPage = new ProcessVaultPage()"),
    (QT / "qt" / "walletview.cpp", "gotoProcessVaultPage"),
    (QT / "qt" / "walletframe.cpp", "gotoProcessVaultPage"),
    (QT / "qt" / "bitcoingui.cpp", "processVaultAction"),
    (QT / "qt" / "bitcoingui.cpp", 'tr("&Process")'),
    (QT / "qt" / "bitcoingui.cpp", "toolbar->addAction(processVaultAction)"),
    (QT / "Makefile.qt.include", "qt/processvaultpage.cpp"),
    (QT / "Makefile.qt.include", "qt/processvaultpage.h"),
    (QT / "qt" / "CMakeLists.txt", "processvaultpage.cpp"),
    (QT / "qt" / "vaultdialog.cpp", "AES-256-GCM"),
    (QT / "Makefile.qt.include", "qt/vaultdialog.cpp"),
    (QT / "qt" / "guiutil.cpp", "MN2_VAULT_URL"),
    (QT / "qt" / "guiutil.cpp", "mn2VaultUrl"),
    (QT / "qt" / "vaultdialog.cpp", "mn2VaultPageUrl"),
    (QT / "qt" / "walletview.cpp", "processVaultPage->setModel(walletModel)"),
    (QT / "qt" / "vaultdialog.cpp", "Paste a website or local sealed package"),
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_vault_page_exposes_every_ui_component():
    html = _read(ROOT / "vault" / "index.html")
    for element_id in VAULT_HTML_IDS:
        assert f'id="{element_id}"' in html
    assert 'data-page-length="unlimited"' in html
    assert "AES-256-GCM" in html
    assert "profile-mn2-wallet.js?v=20261221vault12" in html
    assert "Pay and encrypt snapshot" in html
    assert "Download .mn2vault" in html
    assert "Three steps" in html


def test_profile_and_wallets_expose_vault_components():
    profile = _read(ROOT / "profile" / "index.html")
    wallets = _read(ROOT / "wallets" / "index.html")
    assert 'data-wallet-tab="vault"' in profile
    assert 'data-wallet-panel="vault"' in profile
    assert 'id="mn2-vault-process"' in profile
    assert "/vault#local-pay" in profile
    assert "profile-mn2-wallet.js?v=20261221vault12" in profile
    assert 'id="mn2-vault-open-file"' in profile
    assert "/vault" in wallets
    assert "/vault#local-pay" in wallets
    assert ".mn2vault" in wallets


def test_vault_javascript_wires_all_client_functions():
    js = _read(ROOT / "static" / "js" / "profile-mn2-wallet.js")
    for hook in VAULT_JS_HOOKS:
        assert hook in js
    assert "local-pay" in js


def test_qt_process_tab_and_data_vault_components():
    if not (QT / "qt" / "processvaultpage.h").is_file():
        pytest.skip("MasterNoder2 Qt tree is not part of this website checkout")
    process_h = _read(QT / "qt" / "processvaultpage.h")
    process_cpp = _read(QT / "qt" / "processvaultpage.cpp")
    for hook in QT_PROCESS_HOOKS:
        assert hook in process_h or hook in process_cpp
    assert "QListWidgetItem" in process_cpp
    assert "encoded.lastIndexOf('\"')" in process_cpp
    assert "hashed.remove(\"snapshot_sha256\")" in process_cpp
    for path, needle in QT_WIRING:
        assert needle in _read(path), f"{path.name} missing {needle}"


def test_vault_config_page_route_and_static_hosting():
    cfg = json.loads(_read(ROOT / "data" / "mn2_config.json"))
    vault_cfg = cfg["wallet_vault"]
    assert vault_cfg["enabled"] is True
    assert vault_cfg["fee_mn2_per_mb"] == 0.001
    assert vault_cfg["max_bytes"] == 8 * 1024 * 1024
    assert vault_cfg["min_passphrase_len"] == 8
    assert vault_cfg["kdf_iterations"] == 200000
    from backend.routes.all_page_routes import PAGES

    assert "vault" in PAGES
    nginx = _read(ROOT / "config" / "nginx" / "static-hub-pages.conf.snippet")
    worker = _read(ROOT / "service-worker.js")
    assert "vault" in nginx
    assert "Service Worker" in worker or "/vault/" in worker


def test_vault_blueprint_registers_all_api_components():
    from backend.routes.mn2_wallet_vault_routes import mn2_wallet_vault_bp

    app = Flask(__name__)
    app.register_blueprint(mn2_wallet_vault_bp)
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    for path in (
        "/api/mn2/vault/processes",
        "/api/mn2/vault/preview",
        "/api/mn2/vault/quote",
        "/api/mn2/vault/encrypt",
        "/api/mn2/vault/decrypt",
        "/api/mn2/vault/items",
        "/api/mn2/vault/item",
        "/api/mn2/vault/preview-snapshot",
        "/api/mn2/vault/pending",
        "/api/mn2/vault/iso-report",
    ):
        assert path in rules


def test_wallet_vault_docs_and_next_qt_build():
    docs = _read(ROOT / "docs" / "MN2_WALLET_VAULT.md")
    assert "1.3.3.0" in docs
    assert "Final todo list" in docs
    assert ".mn2vault" in docs
    assert "JSON is useful for pasting a package" in docs
    from scripts.mn2_release_config import TARGET_VERSION

    assert TARGET_VERSION != "v1.3.3.0"
    patch_path = ROOT / "docs" / "patches" / "mn2-qt-v1.3.3.0-wallet-vault.patch"
    configure_path = ROOT / "external" / "MasterNoder2" / "configure.ac"
    if not patch_path.is_file() or not configure_path.is_file():
        return
    patch = _read(patch_path)
    configure = _read(configure_path)
    notes = _read(ROOT / "external" / "MasterNoder2" / "doc" / "release-notes" / "release-notes-1.3.3.0.md")
    downloads = _read(ROOT / "docs" / "MN2_DOWNLOADS.md")
    assert "processvaultpage.cpp" in patch
    assert "vaultdialog.cpp" in patch
    assert "define(_CLIENT_VERSION_MINOR, 3)" in configure
    assert "define(_CLIENT_VERSION_REVISION, 3)" in configure
    assert "1.3.3.0" in notes
    assert "MN2_WALLET_VAULT.md" in downloads


def test_vault_page_is_served_by_flask():
    from backend.routes.all_page_routes import all_page_bp

    app = Flask(__name__)
    app.register_blueprint(all_page_bp)
    client = app.test_client()
    page = client.get("/vault")
    assert page.status_code in (200, 301, 302, 308)
    if page.status_code != 200:
        follow = client.get("/vault/")
        assert follow.status_code == 200
        body = follow.get_data(as_text=True)
    else:
        body = page.get_data(as_text=True)
    assert "Wallet vault" in body
    assert "local-pay" in body
