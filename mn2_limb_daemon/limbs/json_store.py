"""Atomic JSON object helpers with trailing-garbage recovery.

Limb stores previously used ``json.load`` on files that can accumulate
extra data after a crashed rewrite (concatenated objects / stray braces).
That raised ``JSONDecodeError: Extra data`` and bricked the head during
limb configure. These helpers keep the first valid object and rewrite a
clean file when trailing junk is present.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def read_json_object(path: Path) -> dict[str, Any]:
    """Load a JSON object from ``path``.

    If the file contains a valid object followed by trailing junk
    (``Extra data``), salvage the first object, quarantine the corrupt
    bytes beside the store, and rewrite a clean file.
    """
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    decoder = json.JSONDecoder()
    try:
        data, end = decoder.raw_decode(text)
    except json.JSONDecodeError:
        _quarantine(path, text, reason="unparseable")
        raise
    if not isinstance(data, dict):
        raise ValueError(f"expected JSON object in {path}, got {type(data).__name__}")
    trailing = text[end:]
    if trailing.strip():
        logger.warning(
            "Ignoring %d trailing bytes after first JSON object in %s; rewriting clean store",
            len(trailing),
            path,
        )
        _quarantine(path, text, reason="extra_data")
        write_json_object(path, data)
    return data


def write_json_object(path: Path, data: dict[str, Any]) -> None:
    """Atomically write a JSON object using a unique temp file in the same dir."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        Path(tmp_name).replace(path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _quarantine(path: Path, text: str, *, reason: str) -> None:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = path.with_name(f"{path.name}.quarantine_{reason}_{stamp}")
    try:
        dest.write_text(text, encoding="utf-8")
        logger.warning("Quarantined corrupt store to %s", dest)
    except OSError:
        logger.exception("Failed to quarantine corrupt store %s", path)
