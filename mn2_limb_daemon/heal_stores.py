"""Heal or quarantine corrupt limb durable JSON stores so head can boot."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


STORE_DEFAULTS: dict[str, dict[str, Any]] = {
    "place_jobs.json": {"jobs": {}},
    "mesh_calls.json": {"calls": {}},
    "referral_ledger.json": {"referrals": {}},
    "reputation_stakes.json": {"stakes": {}},
    "sinks_ledger.json": {"sinks": {}},
    "limb_contracts.json": {"contracts": {}},
}


def data_dir_for(daemon_dir: Path | None = None) -> Path:
    base = daemon_dir or Path(__file__).resolve().parent
    return base / "data"


def _quarantine(path: Path, reason: str) -> Path:
    bak = path.with_suffix(path.suffix + f".corrupt.{int(time.time())}.bak")
    path.replace(bak)
    return bak


def heal_store_file(path: Path, *, default: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return status for one store file: ok | healed | quarantined | missing."""
    result: dict[str, Any] = {"path": str(path), "status": "missing"}
    if not path.is_file():
        return result
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        result["status"] = "empty"
        return result
    try:
        json.loads(raw)
        result["status"] = "ok"
        return result
    except json.JSONDecodeError as exc:
        result["error"] = f"{exc.msg} at pos {exc.pos}"
    fallback = dict(default or {})
    try:
        from mn2_limb_daemon.json_file import load_json_object

        data = load_json_object(path, default=fallback)
        if data.get("_recovered_from_corrupt"):
            result["status"] = "healed"
            result["doc_count"] = data.get("_recovered_doc_count")
        else:
            # Unrecoverable path already quarantined + rewritten by load_json_object,
            # or file was replaced with default.
            if path.is_file():
                try:
                    json.loads(path.read_text(encoding="utf-8"))
                    result["status"] = "healed"
                except json.JSONDecodeError:
                    bak = _quarantine(path, result.get("error", "corrupt"))
                    result["status"] = "quarantined"
                    result["backup"] = str(bak)
            else:
                result["status"] = "quarantined"
        return result
    except ImportError:
        bak = _quarantine(path, result.get("error", "corrupt"))
        result["status"] = "quarantined"
        result["backup"] = str(bak)
        result["hint"] = "git pull origin main  # installs json_file auto-heal"
        return result


def heal_all_stores(daemon_dir: Path | None = None) -> list[dict[str, Any]]:
    data_dir = data_dir_for(daemon_dir)
    data_dir.mkdir(parents=1 == 1, exist_ok=1 == 1)
    results: list[dict[str, Any]] = []
    for name, default in STORE_DEFAULTS.items():
        results.append(heal_store_file(data_dir / name, default=default))
    return results


def place_store_is_outdated(daemon_dir: Path | None = None) -> bool:
    """Return whether place_store still uses raw json.load (pre-heal checkout)."""
    base = daemon_dir or Path(__file__).resolve().parent
    path = base / "limbs" / "place_store.py"
    if not path.is_file():
        return path.is_file()  # missing file => not outdated
    text = path.read_text(encoding="utf-8")
    return ("json.load(fh)" in text) and ("load_json_object" not in text)
