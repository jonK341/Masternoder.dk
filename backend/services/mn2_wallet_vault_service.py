"""
MN2 wallet vault: passphrase encryption for user data, billed per started megabyte.

Confidentiality uses AES-256-GCM. SHA-256 is the integrity seal on the ciphertext.
The user passphrase never leaves the request; the server stores only sealed packages.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from backend.services.exchange_multi_wallet_service import multi_wallet_overview
from backend.services.mn2_ledger import append_entry, get_entries_by_user
from backend.services.mn2_rpc_client import _call as mn2_rpc_call
from backend.services.mn2_staking_service import get_stake
from backend.services import mn2_wallet_service
from backend.services.mn2_wallet_service import get_balance
from backend.services.shop_db_service import get_inventory
from backend.services.unified_points_database import unified_points_db

BYTES_PER_MB = 1024 * 1024
_AAD = b"mn2-wallet-vault-v1"
_PACKAGE_VERSION = 1
_PACKAGE_MAGIC = b"MN2V"
_PACKAGE_FILENAME = "mn2-vault-package.mn2vault"
_ALG = "AES-256-GCM"
_KDF = "PBKDF2-SHA256"
_MIN_KDF_ITERATIONS = 1000
_MAX_KDF_ITERATIONS = 2_000_000
_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
_STORE_LOCK = threading.Lock()
_SAFE_UID = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_SECRET_KEY_PARTS = ("password", "passphrase", "secret", "private", "token", "seed", "mnemonic", "rpc_pass")
PROCESS_CATALOG = (
    {
        "id": "wallet",
        "label": "MN2 wallet",
        "summary": "Site balance, stored deposit address, and recent wallet ledger rows.",
    },
    {
        "id": "staking",
        "label": "Staking",
        "summary": "Stake balance, rewards, APR, and longevity tier.",
    },
    {
        "id": "shop",
        "label": "Shop inventory",
        "summary": "Owned shop items and quantities.",
    },
    {
        "id": "points",
        "label": "Points",
        "summary": "Unified points and MN2 balances.",
    },
    {
        "id": "ledger",
        "label": "MN2 ledger",
        "summary": "Recent MN2 ledger events for this account.",
    },
    {
        "id": "exchange",
        "label": "Exchange wallets",
        "summary": "Per-coin exchange wallet overview.",
    },
    {
        "id": "local_process",
        "label": "Local computer process",
        "summary": "Pay to encrypt a process analysis snapshot from the Qt wallet Process tab.",
    },
    {
        "id": "custom",
        "label": "Custom data",
        "summary": "A note or file you attach yourself.",
    },
)
_PROCESS_IDS = frozenset(row["id"] for row in PROCESS_CATALOG)
_PENDING_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_PENDING_TTL_S = 3600
_PENDING_MAX_FILES = 80
_HASH_SKIP_KEYS = ("snapshot_sha256", "signature", "signed_address")
ISO_MODEL = {
    "quality_model": "ISO/IEC 25010:2023",
    "characteristic": "performance efficiency",
    "subcharacteristic": "time behaviour",
    "measurement": "ISO/IEC 25023:2016",
    "test_process": "ISO/IEC/IEEE 29119",
    "crypto": {
        "aes": "ISO/IEC 18033-3",
        "authenticated_encryption": "ISO/IEC 19772",
        "sha256": "ISO/IEC 10118-3",
        "kdf": "RFC 8018 PBKDF2 / NIST SP 800-132",
    },
}
OPTIONAL_ENRICHMENTS = (
    {
        "id": "direct_upload",
        "label": "Direct Qt upload",
        "summary": "Upload a Process-tab snapshot to a short-lived site pending id, then pay. Copy-paste still works.",
    },
    {
        "id": "configurable_pay_url",
        "label": "Configurable pay URL",
        "summary": "Qt uses MN2_VAULT_URL or QSettings mn2VaultUrl. Production default remains https://masternoder.dk.",
    },
    {
        "id": "quote_before_pay",
        "label": "Quote before pay",
        "summary": "Bytes, billed MB, and MN2 fee are shown before the encrypt charge.",
    },
    {
        "id": "open_package_qt",
        "label": "Open package in Qt",
        "summary": "Paste a website seal into Data vault or the Process tab and decrypt locally. Opening is free.",
    },
    {
        "id": "richer_metadata",
        "label": "Richer safe metadata",
        "summary": "Start time, executable SHA-256, and owner. Process memory is still not captured.",
    },
    {
        "id": "snapshot_preview",
        "label": "Snapshot preview",
        "summary": "The website shows PID, name, and path and rejects bad JSON before charging.",
    },
    {
        "id": "signed_snapshot",
        "label": "Signed snapshot",
        "summary": "Optional SHA-256 of the analysis and wallet signmessage over that hash.",
    },
    {
        "id": "iso_report",
        "label": "ISO report",
        "summary": "Last vault time-behaviour numbers from ISO/IEC 25010 / 25023.",
    },
    {
        "id": "production_deploy",
        "label": "Production vault",
        "summary": "/vault, APIs, and static JS on masternoder.dk.",
    },
    {
        "id": "qt_test_binaries",
        "label": "1.3.3.0 test binaries",
        "summary": "Local Linux/Windows test builds. GitHub TARGET_VERSION stays v1.3.2.0 until published.",
    },
)


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _config() -> Dict[str, Any]:
    path = os.path.join(_repo_root(), "data", "mn2_config.json")
    cfg: Dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
                if isinstance(loaded, dict):
                    cfg = loaded.get("wallet_vault") or {}
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            cfg = {}
    env_iter = (os.environ.get("MN2_VAULT_KDF_ITERATIONS") or "").strip()
    iterations = int(env_iter) if env_iter.isdigit() else int(cfg.get("kdf_iterations") or 200000)
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "fee_mn2_per_mb": float(cfg.get("fee_mn2_per_mb") or 0.001),
        "max_bytes": int(cfg.get("max_bytes") or (8 * BYTES_PER_MB)),
        "min_passphrase_len": int(cfg.get("min_passphrase_len") or 8),
        "kdf_iterations": max(1000, iterations),
        "max_items": int(cfg.get("max_items") or 40),
    }


def _vault_dir(create: bool = False) -> str:
    override = (os.environ.get("MN2_VAULT_DIR") or "").strip()
    path = override or os.path.join(_repo_root(), "data", "mn2_wallet_vault")
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def _safe_uid(user_id: str) -> str:
    raw = str(user_id or "").strip()
    if _SAFE_UID.fullmatch(raw):
        return raw
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _user_path(user_id: str, create_dir: bool = False) -> str:
    return os.path.join(_vault_dir(create=create_dir), f"{_safe_uid(user_id)}.json")


def _user_lock(user_id: str) -> threading.Lock:
    key = _safe_uid(user_id)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(part in lowered for part in _SECRET_KEY_PARTS):
                cleaned[key] = "[redacted]"
            else:
                cleaned[key] = _redact(item)
        return cleaned
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def vault_details() -> Dict[str, Any]:
    cfg = _config()
    return {
        "algorithm": _ALG,
        "kdf": _KDF,
        "kdf_iterations": cfg["kdf_iterations"],
        "integrity": "SHA-256",
        "package_version": _PACKAGE_VERSION,
        "package_file": _PACKAGE_FILENAME,
        "package_format": "mn2vault",
        "aad": "mn2-wallet-vault-v1",
        "fee_mn2_per_mb": cfg["fee_mn2_per_mb"],
        "decrypt_fee_mn2": 0.0,
        "min_passphrase_len": cfg["min_passphrase_len"],
        "max_bytes": cfg["max_bytes"],
        "max_items": cfg["max_items"],
        "passphrase_stored": False,
        "secrets_redacted": True,
        "pow_hash": "SHA256CSM",
        "pow_note": (
            "SHA256CSM is the MasterNoder2 chain hash. "
            "The vault uses AES-256-GCM for confidentiality and SHA-256 as the package seal."
        ),
        "steps": [
            "Choose a site process, or upload the Qt Process snapshot",
            "Enter a passphrase and pay the started-megabyte fee",
            "Download the .mn2vault file. Opening it later is free",
        ],
        "optional_enrichments": [dict(row) for row in OPTIONAL_ENRICHMENTS],
        "enrichments_optional": True,
    }


def list_processes() -> Dict[str, Any]:
    return {
        "success": True,
        "processes": [dict(row) for row in PROCESS_CATALOG],
        "details": vault_details(),
    }


def _safe_call(label: str, fn, fallback: Any) -> Any:
    try:
        return fn()
    except Exception as exc:
        return {"success": False, "source": label, "error": str(exc), "fallback": fallback}


def validate_local_process_snapshot(raw: bytes) -> Optional[str]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, TypeError, ValueError, json.JSONDecodeError):
        return "Local process snapshot must be JSON from the Qt wallet Process tab"
    if not isinstance(parsed, dict):
        return "Local process snapshot must be a JSON object"
    kind = str(parsed.get("process_id") or parsed.get("kind") or "").strip().lower()
    if kind != "local_process":
        return "Snapshot must be a local computer process analysis"
    if parsed.get("memory_captured") is True:
        return "Process memory dumps are not accepted"
    process = parsed.get("process")
    if not isinstance(process, dict):
        return "Snapshot must include process metadata"
    if not str(process.get("pid") or "").strip() or not str(process.get("name") or "").strip():
        return "Snapshot must include process pid and name"
    forbidden = ("memory_dump", "ram_dump", "heap", "pages", "minidump")
    root_keys = {str(key).lower() for key in parsed.keys()}
    process_keys = {str(key).lower() for key in process.keys()}
    if any(name in root_keys or name in process_keys for name in forbidden):
        return "Process memory dumps are not accepted"
    digest = str(parsed.get("snapshot_sha256") or "").strip().lower()
    if digest:
        expected = canonical_snapshot_sha256(parsed)
        if digest != expected:
            return "Snapshot SHA-256 does not match the analysis"
    signature = str(parsed.get("signature") or "").strip()
    signed_address = str(parsed.get("signed_address") or "").strip()
    if signature and not signed_address:
        return "Signed snapshot must include signed_address"
    if signature and signed_address:
        verify = _verify_snapshot_signature(signed_address, signature, digest or canonical_snapshot_sha256(parsed))
        if verify is False:
            return "Snapshot signature did not verify"
    return None


def canonical_snapshot_bytes(parsed: Dict[str, Any]) -> bytes:
    cleaned = {key: value for key, value in parsed.items() if key not in _HASH_SKIP_KEYS}
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def canonical_snapshot_sha256(parsed: Dict[str, Any]) -> str:
    return hashlib.sha256(canonical_snapshot_bytes(parsed)).hexdigest()


def _verify_snapshot_signature(address: str, signature: str, message: str) -> Optional[bool]:
    result = mn2_rpc_call("verifymessage", [address, signature, message], timeout_sec=4.0)
    if result.get("error"):
        return None
    verified = result.get("result")
    if verified is True:
        return True
    if verified is False:
        return False
    return None


def preview_local_snapshot(raw: bytes) -> Dict[str, Any]:
    snap_err = validate_local_process_snapshot(raw)
    if snap_err:
        return {"success": False, "error": snap_err}
    parsed = json.loads(raw.decode("utf-8"))
    process = parsed.get("process") or {}
    digest = str(parsed.get("snapshot_sha256") or "").strip().lower() or canonical_snapshot_sha256(parsed)
    signature = str(parsed.get("signature") or "").strip()
    signed_address = str(parsed.get("signed_address") or "").strip()
    signature_status = "unsigned"
    if signature and signed_address:
        verified = _verify_snapshot_signature(signed_address, signature, digest)
        if verified is True:
            signature_status = "verified"
        elif verified is False:
            return {"success": False, "error": "Snapshot signature did not verify"}
        else:
            signature_status = "unverified"
    priced = quote(len(raw))
    priced.update({
        "success": True,
        "process_id": "local_process",
        "preview": {
            "pid": str(process.get("pid") or ""),
            "name": str(process.get("name") or ""),
            "path": str(process.get("path") or ""),
            "owner": str(process.get("owner") or ""),
            "started_at": str(process.get("started_at") or process.get("elapsed") or ""),
            "exe_sha256": str(process.get("exe_sha256") or ""),
        },
        "snapshot_sha256": digest,
        "signed_address": signed_address,
        "signature_status": signature_status,
        "memory_captured": False,
        "pay_ready": True,
    })
    return priced


def _pending_dir(create: bool = False) -> str:
    path = os.path.join(_vault_dir(create=create), "pending")
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def _pending_path(pending_id: str) -> str:
    return os.path.join(_pending_dir(), f"{pending_id}.json")


def _cleanup_pending() -> None:
    folder = _pending_dir()
    if not os.path.isdir(folder):
        return
    now = datetime.now(timezone.utc)
    rows: List[Tuple[float, str]] = []
    for name in os.listdir(folder):
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            expires = str((data or {}).get("expires_at") or "")
            stamp = datetime.fromisoformat(expires.replace("Z", "+00:00")) if expires else now
            if stamp <= now:
                os.remove(path)
                continue
            rows.append((os.path.getmtime(path), path))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            try:
                os.remove(path)
            except OSError:
                pass
    rows.sort()
    extra = len(rows) - _PENDING_MAX_FILES
    for _, path in rows[: max(0, extra)]:
        try:
            os.remove(path)
        except OSError:
            pass


def store_pending_snapshot(raw: bytes) -> Dict[str, Any]:
    preview = preview_local_snapshot(raw)
    if not preview.get("success"):
        return preview
    pending_id = secrets.token_urlsafe(18)
    created = datetime.now(timezone.utc).replace(microsecond=0)
    expires = created + timedelta(seconds=_PENDING_TTL_S)
    record = {
        "id": pending_id,
        "created_at": created.isoformat().replace("+00:00", "Z"),
        "expires_at": expires.isoformat().replace("+00:00", "Z"),
        "bytes": len(raw),
        "snapshot": raw.decode("utf-8"),
        "snapshot_sha256": preview.get("snapshot_sha256"),
        "preview": preview.get("preview"),
    }
    _pending_dir(create=True)
    _cleanup_pending()
    path = _pending_path(pending_id)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
    os.replace(tmp, path)
    priced = quote(len(raw))
    priced.update({
        "success": True,
        "pending_id": pending_id,
        "expires_at": record["expires_at"],
        "preview": preview.get("preview"),
        "snapshot_sha256": preview.get("snapshot_sha256"),
        "pay_url_path": f"/vault?pending={pending_id}#local-pay",
        "fee_charged": False,
    })
    return priced


def load_pending_snapshot(pending_id: str) -> Dict[str, Any]:
    wanted = str(pending_id or "").strip()
    if not _PENDING_ID.fullmatch(wanted):
        return {"success": False, "error": "Pending snapshot id is invalid"}
    _cleanup_pending()
    path = _pending_path(wanted)
    if not os.path.exists(path):
        return {"success": False, "error": "Pending snapshot not found or expired"}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {"success": False, "error": "Pending snapshot could not be read"}
    snapshot = str((data or {}).get("snapshot") or "")
    preview = preview_local_snapshot(snapshot.encode("utf-8"))
    if not preview.get("success"):
        return preview
    preview.update({
        "pending_id": wanted,
        "snapshot": snapshot,
        "expires_at": data.get("expires_at"),
        "fee_charged": False,
    })
    return preview


def _iso_report_path(create: bool = False) -> str:
    return os.path.join(_vault_dir(create=create), "iso_report.json")


def save_iso_report(report: Dict[str, Any]) -> Dict[str, Any]:
    payload = dict(report or {})
    payload["success"] = True
    payload["iso"] = payload.get("iso") or ISO_MODEL
    payload["recorded_at"] = payload.get("recorded_at") or _utcnow()
    path = _iso_report_path(create=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    os.replace(tmp, path)
    return payload


def load_iso_report() -> Optional[Dict[str, Any]]:
    path = _iso_report_path()
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            data["success"] = True
            return data
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return None


def _time_call(fn, repeats: int, warmup: int = 1) -> Dict[str, float]:
    for _ in range(max(0, warmup)):
        fn()
    samples: List[float] = []
    for _ in range(max(1, repeats)):
        started = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - started)
    ordered = sorted(samples)
    p95_index = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
    p50_index = min(len(ordered) - 1, max(0, int(round(0.50 * (len(ordered) - 1)))))
    return {
        "samples": len(ordered),
        "p50_s": ordered[p50_index],
        "p95_s": ordered[p95_index],
        "mean_s": sum(ordered) / len(ordered),
        "min_s": ordered[0],
        "max_s": ordered[-1],
    }


def sample_iso_report() -> Dict[str, Any]:
    cfg = _config()
    quote_timing = _time_call(lambda: quote(4096), repeats=20, warmup=2)
    payload = b"iso-vault-sample"

    def roundtrip():
        package = seal_bytes(payload, "passphrase")
        opened = open_bytes(package, "passphrase")
        if opened != payload:
            raise RuntimeError("ISO vault sample failed to open")

    seal_repeats = 2 if cfg["kdf_iterations"] >= 50000 else 5
    seal_timing = _time_call(roundtrip, repeats=seal_repeats, warmup=1)
    return save_iso_report({
        "iso": ISO_MODEL,
        "source": "live_sample",
        "kdf_iterations": cfg["kdf_iterations"],
        "quote_4096": quote_timing,
        "seal_open": seal_timing,
    })


def iso_report() -> Dict[str, Any]:
    stored = load_iso_report()
    cfg = _config()
    if stored and int(stored.get("kdf_iterations") or 0) == int(cfg["kdf_iterations"]):
        return stored
    return sample_iso_report()


def stored_deposit_address(user_id: str) -> Optional[str]:
    """Read a stored deposit address, including older wallet services without the helper."""
    helper = getattr(mn2_wallet_service, "stored_deposit_address", None)
    if callable(helper):
        return helper(user_id)
    uid = str(user_id or "").strip()
    if not uid:
        return None
    loader = getattr(mn2_wallet_service, "_load_addresses", None)
    entry_primary = getattr(mn2_wallet_service, "_entry_primary", None)
    if not callable(loader):
        return None
    entry = (loader() or {}).get(uid)
    if callable(entry_primary):
        return entry_primary(entry)
    if isinstance(entry, dict):
        return str(entry.get("address") or entry.get("deposit_address") or "") or None
    text = str(entry or "").strip()
    return text or None


def snapshot_process(user_id: str, process_id: str) -> Dict[str, Any]:
    uid = str(user_id or "").strip()
    pid = str(process_id or "").strip().lower()
    if pid not in _PROCESS_IDS or pid in ("custom", "local_process"):
        return {"success": False, "error": "Choose a site process to encrypt"}
    if not uid:
        return {"success": False, "error": "Sign in to use the wallet vault"}

    payload: Dict[str, Any]
    if pid == "wallet":
        balance = get_balance(uid)
        payload = {
            "balance": balance,
            "deposit_address": stored_deposit_address(uid),
            "ledger": get_entries_by_user(uid, limit=40),
        }
    elif pid == "staking":
        payload = {"stake": get_stake(uid)}
    elif pid == "shop":
        payload = {"inventory": get_inventory(uid)}
    elif pid == "points":
        payload = {"points": unified_points_db.get_all_points(uid)}
    elif pid == "ledger":
        payload = {"ledger": get_entries_by_user(uid, limit=100)}
    elif pid == "exchange":
        payload = {"exchange": _safe_call("exchange", lambda: multi_wallet_overview(uid), {})}
    else:
        return {"success": False, "error": "Unknown process"}

    snapshot = {
        "process_id": pid,
        "user_id": uid,
        "captured_at": _utcnow(),
        "data": _redact(payload),
    }
    raw = json.dumps(snapshot, sort_keys=True, default=str).encode("utf-8")
    return {
        "success": True,
        "process_id": pid,
        "snapshot": snapshot,
        "raw": raw,
        "bytes": len(raw),
        "keys": sorted(payload.keys()),
    }


def preview_process(user_id: str, process_id: str) -> Dict[str, Any]:
    snap = snapshot_process(user_id, process_id)
    if not snap.get("success"):
        return snap
    priced = quote(int(snap["bytes"]))
    process = next(row for row in PROCESS_CATALOG if row["id"] == snap["process_id"])
    priced.update({
        "process_id": snap["process_id"],
        "label": process["label"],
        "summary": process["summary"],
        "keys": snap["keys"],
        "captured_at": (snap.get("snapshot") or {}).get("captured_at"),
        "preview": "The site will snapshot this process and encrypt the raw process data.",
        "redaction": "Secret field names such as password, token, seed, and private keys are replaced before encrypt.",
        "details": vault_details(),
    })
    return priced


def billed_megabytes(byte_count: int) -> int:
    size = int(byte_count or 0)
    if size <= 0:
        return 0
    return (size + BYTES_PER_MB - 1) // BYTES_PER_MB


def quote(byte_count: int) -> Dict[str, Any]:
    cfg = _config()
    size = max(0, int(byte_count or 0))
    billed_mb = billed_megabytes(size)
    fee = round(billed_mb * float(cfg["fee_mn2_per_mb"]), 8)
    return {
        "success": True,
        "enabled": cfg["enabled"],
        "bytes": size,
        "billed_mb": billed_mb,
        "fee_mn2_per_mb": cfg["fee_mn2_per_mb"],
        "fee_mn2": fee,
        "max_bytes": cfg["max_bytes"],
        "decrypt_fee_mn2": 0.0,
        "algorithm": _ALG,
        "kdf": _KDF,
        "integrity": "SHA-256",
        "details": vault_details(),
    }


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(str(text or "").encode("ascii"), validate=True)


def _derive_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def _validate_passphrase(passphrase: str) -> Optional[str]:
    cfg = _config()
    if not isinstance(passphrase, str) or len(passphrase) < cfg["min_passphrase_len"]:
        return f"Passphrase must be at least {cfg['min_passphrase_len']} characters"
    return None


def seal_bytes(plaintext: bytes, passphrase: str) -> Dict[str, Any]:
    cfg = _config()
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt, cfg["kdf_iterations"])
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, _AAD)
    digest = hashlib.sha256(ciphertext).hexdigest()
    return {
        "v": _PACKAGE_VERSION,
        "alg": _ALG,
        "kdf": _KDF,
        "iter": cfg["kdf_iterations"],
        "salt": _b64e(salt),
        "nonce": _b64e(nonce),
        "ciphertext": _b64e(ciphertext),
        "bytes": len(plaintext),
        "sha256": digest,
    }


def package_to_bytes(package: Dict[str, Any]) -> bytes:
    if not isinstance(package, dict):
        raise ValueError("Vault package is missing")
    salt = _b64d(package.get("salt") or "")
    nonce = _b64d(package.get("nonce") or "")
    ciphertext = _b64d(package.get("ciphertext") or "")
    digest_hex = str(package.get("sha256") or "")
    iterations = int(package.get("iter") or 0)
    version = int(package.get("v") or _PACKAGE_VERSION)
    if len(salt) != 16 or len(nonce) != 12 or len(digest_hex) != 64:
        raise ValueError("Vault package fields are incomplete")
    if version != _PACKAGE_VERSION:
        raise ValueError("Vault package version is not supported")
    digest = bytes.fromhex(digest_hex)
    return (
        _PACKAGE_MAGIC
        + bytes([version])
        + iterations.to_bytes(4, "big")
        + salt
        + nonce
        + digest
        + len(ciphertext).to_bytes(4, "big")
        + ciphertext
    )


def package_from_bytes(raw: bytes) -> Dict[str, Any]:
    data = bytes(raw or b"")
    header = 4 + 1 + 4 + 16 + 12 + 32 + 4
    if len(data) < header or data[:4] != _PACKAGE_MAGIC:
        raise ValueError("File is not an MN2 vault package")
    version = data[4]
    if version != _PACKAGE_VERSION:
        raise ValueError("Vault package version is not supported")
    iterations = int.from_bytes(data[5:9], "big")
    salt = data[9:25]
    nonce = data[25:37]
    digest = data[37:69]
    cipher_len = int.from_bytes(data[69:73], "big")
    ciphertext = data[73:]
    if cipher_len != len(ciphertext) or cipher_len < 16:
        raise ValueError("Vault package ciphertext length is invalid")
    return {
        "v": version,
        "alg": _ALG,
        "kdf": _KDF,
        "iter": iterations,
        "salt": _b64e(salt),
        "nonce": _b64e(nonce),
        "ciphertext": _b64e(ciphertext),
        "bytes": max(0, cipher_len - 16),
        "sha256": digest.hex(),
    }


def open_bytes(package: Dict[str, Any], passphrase: str) -> bytes:
    if not isinstance(package, dict):
        raise ValueError("Vault package is missing")
    ciphertext = _b64d(package.get("ciphertext") or "")
    expected = str(package.get("sha256") or "")
    actual = hashlib.sha256(ciphertext).hexdigest()
    if not expected or expected != actual:
        raise ValueError("Vault package failed the SHA-256 integrity check")
    salt = _b64d(package.get("salt") or "")
    nonce = _b64d(package.get("nonce") or "")
    iterations = int(package.get("iter") or _config()["kdf_iterations"])
    if iterations < _MIN_KDF_ITERATIONS or iterations > _MAX_KDF_ITERATIONS:
        raise ValueError("Vault package KDF iterations are out of range")
    key = _derive_key(passphrase, salt, iterations)
    return AESGCM(key).decrypt(nonce, ciphertext, _AAD)


def user_mn2_balance(user_id: str) -> float:
    result = get_balance(user_id)
    return float(result.get("mn2_balance") or 0)


def charge_mn2(user_id: str, amount: float, metadata: Dict[str, Any]) -> Dict[str, Any]:
    if amount <= 0:
        return {"success": True, "amount": 0}
    return unified_points_db.add_points(
        user_id,
        "mn2_balance",
        -float(amount),
        source="wallet_vault_encrypt",
        metadata=metadata,
    )


def refund_mn2(user_id: str, amount: float, metadata: Dict[str, Any]) -> Dict[str, Any]:
    if amount <= 0:
        return {"success": True, "amount": 0}
    return unified_points_db.add_points(
        user_id,
        "mn2_balance",
        float(amount),
        source="wallet_vault_refund",
        metadata=metadata,
    )


def _load_user_store(user_id: str) -> Dict[str, Any]:
    path = _user_path(user_id)
    if not os.path.exists(path):
        return {"user_id": user_id, "items": []}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return {"user_id": user_id, "items": []}


def _save_user_store(user_id: str, store: Dict[str, Any]) -> None:
    path = _user_path(user_id, create_dir=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(store, handle, indent=2)
    os.replace(tmp, path)


def _public_item(item: Dict[str, Any], include_package: bool = False) -> Dict[str, Any]:
    row = {
        "id": item.get("id"),
        "filename": item.get("filename"),
        "bytes": item.get("bytes"),
        "billed_mb": item.get("billed_mb"),
        "fee_mn2": item.get("fee_mn2"),
        "sha256": item.get("sha256"),
        "created_at": item.get("created_at"),
        "process_id": item.get("process_id") or "custom",
    }
    if include_package:
        row["package"] = item.get("package")
    return row


def list_items(user_id: str) -> Dict[str, Any]:
    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required", "items": []}
    store = _load_user_store(uid)
    items = [_public_item(item) for item in store.get("items") or [] if isinstance(item, dict)]
    items.reverse()
    return {"success": True, "user_id": uid, "items": items, "quote": quote(0)}


def get_item(user_id: str, item_id: str) -> Dict[str, Any]:
    uid = str(user_id or "").strip()
    wanted = str(item_id or "").strip()
    if not uid or not wanted:
        return {"success": False, "error": "user_id and item id required"}
    store = _load_user_store(uid)
    for item in store.get("items") or []:
        if isinstance(item, dict) and str(item.get("id")) == wanted:
            return {"success": True, "user_id": uid, "item": _public_item(item, include_package=True)}
    return {"success": False, "error": "Vault item not found"}


def _decode_payload(plaintext: Optional[str], payload_b64: Optional[str]) -> Tuple[Optional[bytes], Optional[str]]:
    if payload_b64:
        try:
            return _b64d(payload_b64), None
        except (ValueError, TypeError):
            return None, "File payload is not valid base64"
    if plaintext is None:
        return None, "Provide text or a file to encrypt"
    return str(plaintext).encode("utf-8"), None


def encrypt_for_user(
    user_id: str,
    passphrase: str,
    plaintext: Optional[str] = None,
    payload_b64: Optional[str] = None,
    filename: str = "note.txt",
    process_id: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = _config()
    if not cfg["enabled"]:
        return {"success": False, "error": "Wallet vault is disabled"}
    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "Sign in to use the wallet vault"}
    pass_err = _validate_passphrase(passphrase)
    if pass_err:
        return {"success": False, "error": pass_err}

    pid = str(process_id or "").strip().lower() or "custom"
    if pid not in _PROCESS_IDS:
        return {"success": False, "error": "Choose a site process to encrypt"}

    if pid == "local_process":
        raw, decode_err = _decode_payload(plaintext, payload_b64)
        if decode_err:
            return {"success": False, "error": decode_err}
        assert raw is not None
        snap_err = validate_local_process_snapshot(raw)
        if snap_err:
            return {"success": False, "error": snap_err}
        safe_name = "local-process.json"
    elif pid != "custom":
        snap = snapshot_process(uid, pid)
        if not snap.get("success"):
            return snap
        raw = snap["raw"]
        safe_name = f"{pid}.json"
    else:
        raw, decode_err = _decode_payload(plaintext, payload_b64)
        if decode_err:
            return {"success": False, "error": decode_err}
        assert raw is not None
        safe_name = os.path.basename(str(filename or "note.txt"))[:120] or "note.txt"

    if not raw:
        return {"success": False, "error": "Nothing to encrypt"}
    if len(raw) > cfg["max_bytes"]:
        return {"success": False, "error": f"Payload exceeds {cfg['max_bytes']} bytes"}

    priced = quote(len(raw))
    fee = float(priced["fee_mn2"])

    with _user_lock(uid):
        balance = user_mn2_balance(uid)
        if balance + 1e-12 < fee:
            return {
                "success": False,
                "error": "Insufficient MN2 balance for vault fee",
                "code": "insufficient_mn2",
                "fee_mn2": fee,
                "mn2_balance": balance,
                "billed_mb": priced["billed_mb"],
            }
        charge_meta = {
            "reference": f"vault-encrypt-{secrets.token_hex(8)}",
            "bytes": len(raw),
            "billed_mb": priced["billed_mb"],
            "filename": safe_name,
            "process_id": pid,
        }
        charged = charge_mn2(uid, fee, charge_meta)
        if not charged.get("success"):
            return {"success": False, "error": charged.get("error") or "Could not charge vault fee"}
        try:
            package = seal_bytes(raw, passphrase)
        except Exception:
            refund_mn2(uid, fee, {"reference": charge_meta["reference"] + "-refund"})
            return {"success": False, "error": "Encryption failed; MN2 fee refunded"}

        item = {
            "id": secrets.token_hex(8),
            "filename": safe_name,
            "process_id": pid,
            "bytes": len(raw),
            "billed_mb": priced["billed_mb"],
            "fee_mn2": fee,
            "sha256": package["sha256"],
            "created_at": _utcnow(),
            "package": package,
        }
        with _STORE_LOCK:
            store = _load_user_store(uid)
            items: List[Dict[str, Any]] = [row for row in store.get("items") or [] if isinstance(row, dict)]
            items.append(item)
            store["user_id"] = uid
            store["items"] = items[-int(cfg["max_items"]) :]
            _save_user_store(uid, store)
        try:
            append_entry(
                uid,
                "vault_encrypt",
                fee,
                metadata={
                    "item_id": item["id"],
                    "bytes": item["bytes"],
                    "billed_mb": item["billed_mb"],
                    "sha256": item["sha256"],
                    "filename": safe_name,
                    "process_id": pid,
                },
            )
        except Exception:
            pass

    remaining = user_mn2_balance(uid)
    return {
        "success": True,
        "user_id": uid,
        "item": _public_item(item, include_package=True),
        "package": package,
        "package_file_b64": _b64e(package_to_bytes(package)),
        "package_filename": _PACKAGE_FILENAME,
        "package_format": "mn2vault",
        "fee_mn2": fee,
        "billed_mb": priced["billed_mb"],
        "bytes": len(raw),
        "process_id": pid,
        "mn2_balance": remaining,
        "decrypt_fee_mn2": 0.0,
    }


def decrypt_for_user(
    user_id: str,
    passphrase: str,
    package: Optional[Dict[str, Any]] = None,
    item_id: Optional[str] = None,
    package_bytes: Optional[bytes] = None,
) -> Dict[str, Any]:
    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "Sign in to use the wallet vault"}
    pass_err = _validate_passphrase(passphrase)
    if pass_err:
        return {"success": False, "error": pass_err}

    sealed = package
    filename = "opened.txt"
    if package_bytes:
        try:
            sealed = package_from_bytes(package_bytes)
            filename = _PACKAGE_FILENAME
        except Exception:
            return {"success": False, "error": "Could not read vault package file"}
    if item_id:
        found = get_item(uid, item_id)
        if not found.get("success"):
            return found
        item = found.get("item") or {}
        sealed = item.get("package")
        filename = str(item.get("filename") or filename)
    if not isinstance(sealed, dict):
        return {"success": False, "error": "Provide a vault package or item id"}

    try:
        raw = open_bytes(sealed, passphrase)
    except Exception:
        return {"success": False, "error": "Could not open vault package"}

    text = None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    process_id = None
    if text:
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                process_id = parsed.get("process_id")
        except (TypeError, ValueError, json.JSONDecodeError):
            process_id = None
    return {
        "success": True,
        "user_id": uid,
        "filename": filename,
        "bytes": len(raw),
        "plaintext": text,
        "payload_b64": _b64e(raw),
        "fee_mn2": 0.0,
        "sha256": sealed.get("sha256"),
        "process_id": process_id,
        "algorithm": sealed.get("alg") or _ALG,
        "integrity": "SHA-256",
    }
