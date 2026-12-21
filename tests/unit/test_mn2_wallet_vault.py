"""Wallet vault: per-MB MN2 quotes, AES-GCM round-trip, tamper and fee gates."""
from __future__ import annotations

import base64
import hashlib
import inspect
import json
import os

import pytest
from flask import Flask

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

pytestmark = pytest.mark.unit

PUBLIC_VAULT_FUNCTIONS = (
    "vault_details",
    "list_processes",
    "validate_local_process_snapshot",
    "snapshot_process",
    "preview_process",
    "preview_local_snapshot",
    "canonical_snapshot_sha256",
    "store_pending_snapshot",
    "load_pending_snapshot",
    "iso_report",
    "save_iso_report",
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


def _local_snapshot(**overrides):
    payload = {
        "process_id": "local_process",
        "kind": "local_process",
        "analysis": "metadata",
        "memory_captured": False,
        "process": {"pid": "4242", "name": "masternoder2-qt.exe"},
    }
    payload.update(overrides)
    return json.dumps(payload)


@pytest.fixture()
def vault_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MN2_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("MN2_VAULT_KDF_ITERATIONS", "1200")
    from backend.services import mn2_wallet_vault_service as vault

    charges = []

    def fake_balance(user_id):
        return 1.0

    def fake_charge(user_id, amount, metadata):
        charges.append(("charge", user_id, float(amount), dict(metadata or {})))
        return {"success": True}

    def fake_refund(user_id, amount, metadata):
        charges.append(("refund", user_id, float(amount), dict(metadata or {})))
        return {"success": True}

    monkeypatch.setattr(vault, "user_mn2_balance", fake_balance)
    monkeypatch.setattr(vault, "charge_mn2", fake_charge)
    monkeypatch.setattr(vault, "refund_mn2", fake_refund)
    monkeypatch.setattr(vault, "append_entry", lambda *a, **k: None)
    return vault, charges


def test_quote_bills_started_megabytes(vault_env):
    vault, _charges = vault_env
    empty = vault.quote(0)
    one = vault.quote(1)
    two_mb = vault.quote(vault.BYTES_PER_MB + 1)
    assert empty["billed_mb"] == 0
    assert empty["fee_mn2"] == 0
    assert one["billed_mb"] == 1
    assert one["fee_mn2"] == pytest.approx(0.001)
    assert two_mb["billed_mb"] == 2
    assert two_mb["fee_mn2"] == pytest.approx(0.002)
    assert one["decrypt_fee_mn2"] == 0


def test_encrypt_decrypt_roundtrip_charges_one_mb(vault_env):
    vault, charges = vault_env
    sealed = vault.encrypt_for_user("vault-user", "passphrase", plaintext="castle notes")
    assert sealed["success"] is True
    assert sealed["billed_mb"] == 1
    assert sealed["fee_mn2"] == pytest.approx(0.001)
    assert charges and charges[0][0] == "charge"
    opened = vault.decrypt_for_user("vault-user", "passphrase", package=sealed["package"])
    assert opened["success"] is True
    assert opened["plaintext"] == "castle notes"
    listed = vault.list_items("vault-user")
    assert listed["items"][0]["sha256"] == sealed["package"]["sha256"]


def test_wrong_passphrase_and_tamper_fail(vault_env):
    vault, _charges = vault_env
    sealed = vault.encrypt_for_user("vault-user", "passphrase", plaintext="secret")
    bad = vault.decrypt_for_user("vault-user", "other-pass", package=sealed["package"])
    assert bad["success"] is False
    tampered = dict(sealed["package"])
    tampered["sha256"] = "00" * 32
    broken = vault.decrypt_for_user("vault-user", "passphrase", package=tampered)
    assert broken["success"] is False


def test_insufficient_balance_does_not_encrypt(vault_env, monkeypatch):
    vault, charges = vault_env
    monkeypatch.setattr(vault, "user_mn2_balance", lambda user_id: 0.0)
    result = vault.encrypt_for_user("vault-user", "passphrase", plaintext="no funds")
    assert result["success"] is False
    assert result["code"] == "insufficient_mn2"
    assert charges == []


def test_vault_routes_quote_and_encrypt(vault_env):
    vault, _charges = vault_env
    from backend.routes.mn2_wallet_vault_routes import mn2_wallet_vault_bp

    app = Flask(__name__)
    app.register_blueprint(mn2_wallet_vault_bp)
    client = app.test_client()
    quote = client.get("/api/mn2/vault/quote?bytes=12")
    assert quote.status_code == 200
    assert quote.get_json()["billed_mb"] == 1

    encrypt = client.post(
        "/api/mn2/vault/encrypt",
        json={
            "user_id": "vault-user",
            "passphrase": "passphrase",
            "plaintext": "route notes",
            "filename": "note.txt",
        },
    )
    assert encrypt.status_code == 200
    body = encrypt.get_json()
    assert body["success"] is True
    decrypt = client.post(
        "/api/mn2/vault/decrypt",
        json={
            "user_id": "vault-user",
            "passphrase": "passphrase",
            "package": body["package"],
        },
    )
    assert decrypt.status_code == 200
    assert decrypt.get_json()["plaintext"] == "route notes"


def test_profile_wallet_has_vault_tab():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    html = open(os.path.join(root, "profile", "index.html"), encoding="utf-8").read()
    js = open(os.path.join(root, "static", "js", "profile-mn2-wallet.js"), encoding="utf-8").read()
    wallets = open(os.path.join(root, "wallets", "index.html"), encoding="utf-8").read()
    assert 'data-wallet-tab="vault"' in html
    assert 'data-wallet-panel="vault"' in html
    vault_page = open(os.path.join(root, "vault", "index.html"), encoding="utf-8").read()
    assert "/api/mn2/vault/encrypt" in js
    assert "Wallet vault" in wallets
    assert 'id="mn2-vault-process"' in vault_page
    assert "AES-256-GCM" in vault_page
    assert 'id="local-pay"' in vault_page
    assert "Pay and encrypt snapshot" in vault_page
    assert "/vault" in wallets
    assert "/vault#local-pay" in wallets
    cfg = json.load(open(os.path.join(root, "data", "mn2_config.json"), encoding="utf-8"))
    assert cfg["wallet_vault"]["fee_mn2_per_mb"] == 0.001


def test_process_catalog_and_details(vault_env):
    vault, _charges = vault_env
    listed = vault.list_processes()
    ids = [row["id"] for row in listed["processes"]]
    assert ids == ["wallet", "staking", "shop", "points", "ledger", "exchange", "local_process", "custom"]
    assert listed["details"]["algorithm"] == "AES-256-GCM"
    assert listed["details"]["integrity"] == "SHA-256"
    assert listed["details"]["pow_hash"] == "SHA256CSM"
    assert listed["details"]["passphrase_stored"] is False
    assert listed["details"]["enrichments_optional"] is True
    assert len(listed["details"]["optional_enrichments"]) == 10


def test_preview_and_encrypt_wallet_process(vault_env, monkeypatch):
    vault, charges = vault_env
    monkeypatch.setattr(
        vault,
        "snapshot_process",
        lambda user_id, process_id: {
            "success": True,
            "process_id": process_id,
            "snapshot": {
                "process_id": process_id,
                "user_id": user_id,
                "captured_at": "2026-12-20T00:00:00Z",
                "data": {"balance": {"mn2_balance": 1.5}, "password": "[redacted]"},
            },
            "raw": b'{"process_id":"wallet","data":{"balance":{"mn2_balance":1.5}}}',
            "bytes": 58,
            "keys": ["balance"],
        },
    )
    preview = vault.preview_process("vault-user", "wallet")
    assert preview["success"] is True
    assert preview["process_id"] == "wallet"
    assert preview["keys"] == ["balance"]
    assert preview["fee_mn2"] == pytest.approx(0.001)
    sealed = vault.encrypt_for_user("vault-user", "passphrase", process_id="wallet")
    assert sealed["success"] is True
    assert sealed["process_id"] == "wallet"
    assert charges and charges[0][3]["process_id"] == "wallet"
    opened = vault.decrypt_for_user("vault-user", "passphrase", package=sealed["package"])
    assert opened["success"] is True
    assert opened["process_id"] == "wallet"
    assert '"process_id":"wallet"' in (opened["plaintext"] or "")


def test_vault_routes_processes_and_preview(vault_env, monkeypatch):
    vault, _charges = vault_env
    monkeypatch.setattr(
        vault,
        "preview_process",
        lambda user_id, process_id: {
            "success": True,
            "process_id": process_id,
            "bytes": 12,
            "billed_mb": 1,
            "fee_mn2": 0.001,
            "keys": ["balance"],
        },
    )
    from backend.routes.mn2_wallet_vault_routes import mn2_wallet_vault_bp

    app = Flask(__name__)
    app.register_blueprint(mn2_wallet_vault_bp)
    client = app.test_client()
    processes = client.get("/api/mn2/vault/processes")
    assert processes.status_code == 200
    body = processes.get_json()
    assert body["success"] is True
    assert any(row["id"] == "wallet" for row in body["processes"])
    preview = client.get("/api/mn2/vault/preview?process=wallet&user_id=vault-user")
    assert preview.status_code == 200
    assert preview.get_json()["process_id"] == "wallet"


def test_local_process_snapshot_encrypt_charges_fee(vault_env):
    vault, charges = vault_env
    snapshot = json.dumps({
        "process_id": "local_process",
        "kind": "local_process",
        "analysis": "metadata",
        "memory_captured": False,
        "process": {"pid": "4242", "name": "masternoder2-qt.exe"},
    })
    sealed = vault.encrypt_for_user(
        "vault-user",
        "passphrase",
        plaintext=snapshot,
        process_id="local_process",
    )
    assert sealed["success"] is True
    assert sealed["process_id"] == "local_process"
    assert charges and charges[0][0] == "charge"
    opened = vault.decrypt_for_user("vault-user", "passphrase", package=sealed["package"])
    assert opened["success"] is True
    assert opened["process_id"] == "local_process"
    rejected = vault.encrypt_for_user(
        "vault-user",
        "passphrase",
        plaintext=json.dumps({
            "process_id": "local_process",
            "memory_captured": True,
            "process": {"pid": "1", "name": "x", "memory_dump": "nope"},
        }),
        process_id="local_process",
    )
    assert rejected["success"] is False


def test_public_vault_functions_are_exported(vault_env):
    vault, _charges = vault_env
    exported = {
        name
        for name, obj in inspect.getmembers(vault, inspect.isfunction)
        if not name.startswith("_")
    }
    missing = [name for name in PUBLIC_VAULT_FUNCTIONS if name not in exported]
    assert missing == []
    for name in PUBLIC_VAULT_FUNCTIONS:
        assert callable(getattr(vault, name))


def test_vault_details_and_iso_timestamps(vault_env):
    vault, _charges = vault_env
    details = vault.vault_details()
    assert details["algorithm"] == "AES-256-GCM"
    assert details["kdf"] == "PBKDF2-SHA256"
    assert details["integrity"] == "SHA-256"
    assert details["package_version"] == 1
    assert details["package_format"] == "mn2vault"
    assert details["package_file"] == "mn2-vault-package.mn2vault"
    assert details["steps"] == [
        "Choose a site process, or upload the Qt Process snapshot",
        "Enter a passphrase and pay the started-megabyte fee",
        "Download the .mn2vault file. Opening it later is free",
    ]
    assert details["decrypt_fee_mn2"] == 0.0
    assert details["passphrase_stored"] is False
    assert details["secrets_redacted"] is True
    assert details["kdf_iterations"] >= 1000
    stamped = vault._utcnow()
    assert stamped.endswith("Z")
    assert "T" in stamped


def test_billed_megabytes_boundaries(vault_env):
    vault, _charges = vault_env
    assert vault.billed_megabytes(0) == 0
    assert vault.billed_megabytes(-4) == 0
    assert vault.billed_megabytes(1) == 1
    assert vault.billed_megabytes(vault.BYTES_PER_MB) == 1
    assert vault.billed_megabytes(vault.BYTES_PER_MB + 1) == 2


def test_seal_open_roundtrip_and_package_shape(vault_env):
    vault, _charges = vault_env
    package = vault.seal_bytes(b"vault-bytes", "passphrase")
    assert package["v"] == 1
    assert package["alg"] == "AES-256-GCM"
    assert package["kdf"] == "PBKDF2-SHA256"
    assert package["iter"] == 1200
    assert package["bytes"] == len(b"vault-bytes")
    assert len(package["sha256"]) == 64
    opened = vault.open_bytes(package, "passphrase")
    assert opened == b"vault-bytes"


def test_open_bytes_rejects_bad_package_and_kdf_bounds(vault_env):
    vault, _charges = vault_env
    package = vault.seal_bytes(b"plain", "passphrase")
    with pytest.raises(ValueError):
        vault.open_bytes(None, "passphrase")
    low = dict(package)
    low["iter"] = 10
    with pytest.raises(ValueError):
        vault.open_bytes(low, "passphrase")
    high = dict(package)
    high["iter"] = 3_000_000
    with pytest.raises(ValueError):
        vault.open_bytes(high, "passphrase")
    tampered = dict(package)
    raw = base64.b64decode(tampered["ciphertext"])
    flipped = bytes([raw[0] ^ 0x01]) + raw[1:]
    tampered["ciphertext"] = base64.b64encode(flipped).decode("ascii")
    tampered["sha256"] = hashlib.sha256(flipped).hexdigest()
    with pytest.raises(Exception):
        vault.open_bytes(tampered, "passphrase")


def test_validate_local_process_snapshot_rejects_bad_payloads(vault_env):
    vault, _charges = vault_env
    assert vault.validate_local_process_snapshot(b"not-json")
    assert vault.validate_local_process_snapshot(b"[]")
    assert vault.validate_local_process_snapshot(_local_snapshot(process_id="wallet", kind="wallet").encode("utf-8"))
    assert vault.validate_local_process_snapshot(_local_snapshot(memory_captured=True).encode("utf-8"))
    assert vault.validate_local_process_snapshot(_local_snapshot(process={"pid": "", "name": "x"}).encode("utf-8"))
    assert vault.validate_local_process_snapshot(
        _local_snapshot(memory_dump="nope").encode("utf-8")
    )
    assert vault.validate_local_process_snapshot(_local_snapshot().encode("utf-8")) is None
    hashed = json.loads(_local_snapshot())
    hashed["snapshot_sha256"] = vault.canonical_snapshot_sha256(hashed)
    assert vault.validate_local_process_snapshot(json.dumps(hashed).encode("utf-8")) is None
    hashed["snapshot_sha256"] = "0" * 64
    assert vault.validate_local_process_snapshot(json.dumps(hashed).encode("utf-8"))


def test_canonical_snapshot_hash_matches_compact_sorted_json(vault_env):
    vault, _charges = vault_env
    parsed = {
        "process_id": "local_process",
        "kind": "local_process",
        "analysis": "metadata",
        "memory_captured": False,
        "captured_at": "2026-12-20T21:17:56Z",
        "note": "Qt wallet process analysis. Process memory is not captured.",
        "process": {
            "pid": "1948",
            "name": "masternoder2-qt.exe",
            "path": r"C:\Users\jonkh\OneDrive\Skrivebord\masternoder2-qt.exe",
            "owner": r"WINDOWS-ONFRD47\jonkh",
            "threads": 41,
        },
        "snapshot_sha256": "ignored",
        "signature": "ignored",
        "signed_address": "ignored",
    }
    raw = vault.canonical_snapshot_bytes(parsed)
    expected = (
        '{"analysis":"metadata","captured_at":"2026-12-20T21:17:56Z","kind":"local_process",'
        '"memory_captured":false,"note":"Qt wallet process analysis. Process memory is not captured.",'
        '"process":{"name":"masternoder2-qt.exe","owner":"WINDOWS-ONFRD47\\\\jonkh",'
        '"path":"C:\\\\Users\\\\jonkh\\\\OneDrive\\\\Skrivebord\\\\masternoder2-qt.exe","pid":"1948","threads":41},'
        '"process_id":"local_process"}'
    ).encode("utf-8")
    assert raw == expected
    parsed["snapshot_sha256"] = vault.canonical_snapshot_sha256(parsed)
    assert vault.validate_local_process_snapshot(json.dumps(parsed).encode("utf-8")) is None


def test_stored_deposit_address_falls_back_without_helper(vault_env, monkeypatch):
    vault, _charges = vault_env
    monkeypatch.delattr(vault.mn2_wallet_service, "stored_deposit_address", raising=False)
    monkeypatch.setattr(vault.mn2_wallet_service, "_load_addresses", lambda: {"vault-user": "JFallback"})
    monkeypatch.setattr(vault.mn2_wallet_service, "_entry_primary", lambda entry: entry)
    assert vault.stored_deposit_address("vault-user") == "JFallback"


def test_snapshot_and_preview_site_processes(vault_env, monkeypatch):
    vault, _charges = vault_env
    monkeypatch.setattr(vault, "get_balance", lambda uid: {"mn2_balance": 2.5, "password": "hidden"})
    monkeypatch.setattr(vault, "stored_deposit_address", lambda uid: "JExample")
    monkeypatch.setattr(vault, "get_entries_by_user", lambda uid, limit=40: [{"amount": 1, "token": "abc"}])
    monkeypatch.setattr(vault, "get_stake", lambda uid: {"staked": 1.0, "secret": "x"})
    monkeypatch.setattr(vault, "get_inventory", lambda uid: [{"item": "sword", "qty": 1}])
    monkeypatch.setattr(vault.unified_points_db, "get_all_points", lambda uid: {"xp": 9, "seed": "nope"})
    monkeypatch.setattr(vault, "multi_wallet_overview", lambda uid: {"coins": ["MN2"]})

    unsigned = vault.snapshot_process("", "wallet")
    assert unsigned["success"] is False
    custom = vault.snapshot_process("vault-user", "custom")
    assert custom["success"] is False

    for process_id, expected_key in (
        ("wallet", "balance"),
        ("staking", "stake"),
        ("shop", "inventory"),
        ("points", "points"),
        ("ledger", "ledger"),
        ("exchange", "exchange"),
    ):
        snap = vault.snapshot_process("vault-user", process_id)
        assert snap["success"] is True
        assert snap["process_id"] == process_id
        assert expected_key in snap["keys"]
        raw = json.loads(snap["raw"].decode("utf-8"))
        blob = json.dumps(raw)
        assert "hidden" not in blob
        assert "abc" not in blob
        preview = vault.preview_process("vault-user", process_id)
        assert preview["success"] is True
        assert preview["fee_mn2"] == pytest.approx(0.001)
        assert preview["label"]


def test_encrypt_gates_and_refund(vault_env, monkeypatch):
    vault, charges = vault_env
    assert vault.encrypt_for_user("", "passphrase", plaintext="x")["success"] is False
    assert vault.encrypt_for_user("vault-user", "short", plaintext="x")["success"] is False
    assert vault.encrypt_for_user("vault-user", "passphrase", plaintext="x", process_id="nope")["success"] is False
    assert vault.encrypt_for_user("vault-user", "passphrase", process_id="custom")["success"] is False
    too_big = vault.encrypt_for_user("vault-user", "passphrase", plaintext="a" * (8 * vault.BYTES_PER_MB + 1))
    assert too_big["success"] is False

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(vault, "seal_bytes", boom)
    failed = vault.encrypt_for_user("vault-user", "passphrase", plaintext="refund me")
    assert failed["success"] is False
    assert any(row[0] == "charge" for row in charges)
    assert any(row[0] == "refund" for row in charges)


def test_encrypt_disabled_and_payload_b64(vault_env, monkeypatch):
    vault, _charges = vault_env
    real_config = vault._config

    def disabled():
        cfg = real_config()
        cfg["enabled"] = False
        return cfg

    monkeypatch.setattr(vault, "_config", disabled)
    blocked = vault.encrypt_for_user("vault-user", "passphrase", plaintext="nope")
    assert blocked["success"] is False
    monkeypatch.setattr(vault, "_config", real_config)

    payload = base64.b64encode(b"\xff\xfe\x00binary").decode("ascii")
    sealed = vault.encrypt_for_user("vault-user", "passphrase", payload_b64=payload, filename="blob.bin")
    assert sealed["success"] is True
    opened = vault.decrypt_for_user("vault-user", "passphrase", package=sealed["package"])
    assert opened["success"] is True
    assert opened["plaintext"] is None
    assert base64.b64decode(opened["payload_b64"]) == b"\xff\xfe\x00binary"


def test_list_get_item_and_decrypt_by_id(vault_env):
    vault, _charges = vault_env
    sealed = vault.encrypt_for_user("vault-user", "passphrase", plaintext="keep me")
    item_id = sealed["item"]["id"]
    listed = vault.list_items("vault-user")
    assert listed["success"] is True
    assert listed["items"][0]["id"] == item_id
    assert "package" not in listed["items"][0]
    found = vault.get_item("vault-user", item_id)
    assert found["success"] is True
    assert found["item"]["package"]["sha256"] == sealed["package"]["sha256"]
    missing = vault.get_item("vault-user", "missing")
    assert missing["success"] is False
    opened = vault.decrypt_for_user("vault-user", "passphrase", item_id=item_id)
    assert opened["success"] is True
    assert opened["plaintext"] == "keep me"
    assert opened["fee_mn2"] == 0.0
    assert vault.list_items("")["success"] is False
    assert vault.decrypt_for_user("vault-user", "passphrase")["success"] is False


def test_store_trims_to_max_items(vault_env, monkeypatch):
    vault, _charges = vault_env
    real_config = vault._config

    def small_store():
        cfg = real_config()
        cfg["max_items"] = 2
        return cfg

    monkeypatch.setattr(vault, "_config", small_store)
    first = vault.encrypt_for_user("vault-user", "passphrase", plaintext="one")
    second = vault.encrypt_for_user("vault-user", "passphrase", plaintext="two")
    third = vault.encrypt_for_user("vault-user", "passphrase", plaintext="three")
    assert first["success"] and second["success"] and third["success"]
    listed = vault.list_items("vault-user")
    ids = [row["id"] for row in listed["items"]]
    assert len(ids) == 2
    assert first["item"]["id"] not in ids
    assert third["item"]["id"] in ids


def test_balance_charge_refund_helpers(monkeypatch):
    from backend.services import mn2_wallet_vault_service as vault

    monkeypatch.setattr(vault, "get_balance", lambda uid: {"mn2_balance": 4.25})
    points = []

    def fake_add(user_id, point_type, amount, source=None, metadata=None):
        points.append((user_id, point_type, float(amount), source, dict(metadata or {})))
        return {"success": True}

    monkeypatch.setattr(vault.unified_points_db, "add_points", fake_add)
    assert vault.user_mn2_balance("vault-user") == pytest.approx(4.25)
    assert vault.charge_mn2("vault-user", 0, {})["success"] is True
    assert vault.refund_mn2("vault-user", 0, {})["success"] is True
    vault.charge_mn2("vault-user", 0.001, {"reference": "c1"})
    vault.refund_mn2("vault-user", 0.001, {"reference": "r1"})
    assert points[0][2] == pytest.approx(-0.001)
    assert points[1][2] == pytest.approx(0.001)


def test_unsafe_user_ids_are_hashed_for_store(vault_env):
    vault, _charges = vault_env
    unsafe = "../escape"
    sealed = vault.encrypt_for_user(unsafe, "passphrase", plaintext="safe store")
    assert sealed["success"] is True
    hashed = vault._safe_uid(unsafe)
    assert hashed != unsafe
    path = vault._user_path(unsafe)
    assert hashed in path
    assert os.path.exists(path)


def test_vault_routes_cover_remaining_apis(vault_env):
    vault, _charges = vault_env
    from backend.routes.mn2_wallet_vault_routes import mn2_wallet_vault_bp

    app = Flask(__name__)
    app.register_blueprint(mn2_wallet_vault_bp)
    client = app.test_client()

    bad_quote = client.get("/api/mn2/vault/quote?bytes=nope")
    assert bad_quote.status_code == 400
    negative = client.get("/api/mn2/vault/quote?bytes=-1")
    assert negative.status_code == 400

    encrypt = client.post(
        "/api/mn2/vault/encrypt",
        json={
            "user_id": "vault-user",
            "passphrase": "passphrase",
            "process_id": "local_process",
            "plaintext": _local_snapshot(),
            "filename": "local-process.json",
        },
    )
    assert encrypt.status_code == 200
    body = encrypt.get_json()
    item_id = body["item"]["id"]

    listed = client.get("/api/mn2/vault/items?user_id=vault-user")
    assert listed.status_code == 200
    assert listed.get_json()["items"]

    found = client.get("/api/mn2/vault/item?user_id=vault-user&id=" + item_id)
    assert found.status_code == 200
    missing = client.get("/api/mn2/vault/item?user_id=vault-user&id=missing")
    assert missing.status_code == 404

    opened = client.post(
        "/api/mn2/vault/decrypt",
        json={"user_id": "vault-user", "passphrase": "passphrase", "item_id": item_id},
    )
    assert opened.status_code == 200
    assert "local_process" in (opened.get_json().get("plaintext") or "")

    broke = client.post(
        "/api/mn2/vault/encrypt",
        json={"user_id": "vault-user", "passphrase": "short", "plaintext": "x"},
    )
    assert broke.status_code == 400


def test_encrypt_route_insufficient_balance(vault_env, monkeypatch):
    vault, _charges = vault_env
    monkeypatch.setattr(vault, "user_mn2_balance", lambda user_id: 0.0)
    from backend.routes.mn2_wallet_vault_routes import mn2_wallet_vault_bp

    app = Flask(__name__)
    app.register_blueprint(mn2_wallet_vault_bp)
    client = app.test_client()
    encrypt = client.post(
        "/api/mn2/vault/encrypt",
        json={"user_id": "vault-user", "passphrase": "passphrase", "plaintext": "no funds"},
    )
    assert encrypt.status_code == 402
    assert encrypt.get_json()["code"] == "insufficient_mn2"


def test_preview_pending_and_iso_enrichments(vault_env):
    vault, charges = vault_env
    good = _local_snapshot(process={"pid": "4242", "name": "masternoder2-qt.exe", "path": "C:\\\\wallet.exe"})
    preview = vault.preview_local_snapshot(good.encode("utf-8"))
    assert preview["success"] is True
    assert preview["preview"]["pid"] == "4242"
    assert preview["preview"]["name"] == "masternoder2-qt.exe"
    assert preview["fee_mn2"] == 0.001
    assert vault.preview_local_snapshot(b"not-json")["success"] is False

    pending = vault.store_pending_snapshot(good.encode("utf-8"))
    assert pending["success"] is True
    assert pending["fee_charged"] is False
    loaded = vault.load_pending_snapshot(pending["pending_id"])
    assert loaded["success"] is True
    assert "4242" in loaded["snapshot"]
    assert charges == []

    report = vault.save_iso_report({
        "iso": {"quality_model": "ISO/IEC 25010:2023"},
        "quote_4096": {"p95_s": 0.01},
        "seal_open": {"p95_s": 0.02},
        "kdf_iterations": 1200,
    })
    assert vault.iso_report()["recorded_at"] == report["recorded_at"]

    from backend.routes.mn2_wallet_vault_routes import mn2_wallet_vault_bp

    app = Flask(__name__)
    app.register_blueprint(mn2_wallet_vault_bp)
    client = app.test_client()
    bad = client.post("/api/mn2/vault/preview-snapshot", json={"plaintext": "nope"})
    assert bad.status_code == 400
    uploaded = client.post("/api/mn2/vault/pending", json={"plaintext": good})
    assert uploaded.status_code == 200
    pending_id = uploaded.get_json()["pending_id"]
    fetched = client.get("/api/mn2/vault/pending?id=" + pending_id)
    assert fetched.status_code == 200
    iso = client.get("/api/mn2/vault/iso-report")
    assert iso.status_code == 200
    sealed = client.post(
        "/api/mn2/vault/encrypt",
        json={
            "user_id": "vault-user",
            "passphrase": "passphrase",
            "process_id": "local_process",
            "pending_id": pending_id,
        },
    )
    assert sealed.status_code == 200
    assert sealed.get_json()["process_id"] == "local_process"
