"""Atomic JSON file helpers with recovery for concatenated / truncated dumps."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


def _merge_entity_maps(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """Merge entity maps; keep the entry with the newest updated_at/created_at."""
    out = dict(base)
    for key, val in extra.items():
        if key not in out:
            out[key] = val
            continue
        cur = out[key]
        if not isinstance(cur, dict) or not isinstance(val, dict):
            out[key] = val
            continue
        cur_ts = float(cur.get("updated_at") or cur.get("created_at") or 0)
        new_ts = float(val.get("updated_at") or val.get("created_at") or 0)
        if new_ts >= cur_ts:
            out[key] = val
    return out


_ENTITY_MAP_KEYS = frozenset(
    {"jobs", "calls", "referrals", "stakes", "sinks", "contracts"}
)


def _merge_documents(docs: list[Any], *, seed: dict[str, Any] | None = None) -> dict[str, Any]:
    merged: dict[str, Any] = dict(seed or {})
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        for key, val in doc.items():
            if isinstance(val, dict) and (
                key in _ENTITY_MAP_KEYS
                or (key.endswith("s") and isinstance(merged.get(key), dict))
            ):
                existing = merged.get(key)
                if isinstance(existing, dict):
                    merged[key] = _merge_entity_maps(existing, val)
                else:
                    merged[key] = dict(val)
            else:
                # Later document wins for scalars / nested tool state.
                merged[key] = val
    return merged


def load_json_object(path: Path, *, default: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load a JSON object from *path*.

    If the file contains concatenated JSON documents (``Extra data``), recover by
    decoding every complete top-level value, merging known entity maps, rewriting a
    clean file, and keeping ``*.corrupt.*.bak`` of the original bytes.
    """
    fallback = dict(default or {})
    if not path.is_file():
        return fallback
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return fallback
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else fallback
    except json.JSONDecodeError as exc:
        # Truncated / empty / garbage — try streaming recovery when Extra data
        # or when we can still peel off a leading object.
        docs: list[Any] = []
        decoder = json.JSONDecoder()
        idx = 0
        length = len(raw)
        while idx < length:
            while idx < length and raw[idx].isspace():
                idx += 1
            if idx >= length:
                break
            try:
                obj, end = decoder.raw_decode(raw, idx)
            except json.JSONDecodeError:
                break
            docs.append(obj)
            idx = end
        if not docs:
            # Unrecoverable: quarantine and start fresh.
            _quarantine(path, raw)
            return fallback
        merged = _merge_documents(docs, seed=fallback)
        _quarantine(path, raw)
        atomic_write_json(path, merged)
        # Surface soft signal for operators / tests.
        merged.setdefault("_recovered_from_corrupt", True)
        merged.setdefault("_recovered_doc_count", len(docs))
        merged.setdefault("_recovered_at", time.time())
        merged.setdefault("_json_error", f"{exc.msg} at pos {exc.pos}")
        return merged


def _quarantine(path: Path, raw: str) -> None:
    bak = path.with_suffix(path.suffix + f".corrupt.{int(time.time())}.bak")
    try:
        bak.write_text(raw, encoding="utf-8")
    except OSError:
        # Best-effort; do not block startup if backup fails.
        pass


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Write JSON via tempfile + ``os.replace`` (works on Windows and POSIX)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = dict(data)
    # Never persist recovery bookkeeping into the durable store.
    for meta in ("_recovered_from_corrupt", "_recovered_doc_count", "_recovered_at", "_json_error"):
        payload.pop(meta, None)
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
