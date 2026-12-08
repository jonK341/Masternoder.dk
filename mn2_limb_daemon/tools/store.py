"""Tiny JSON persistence for daemon tools state."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any


class JsonStore:
    def __init__(self, path: Path, default: dict[str, Any] | None = None) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write(dict(default or {}))

    def _read(self) -> dict[str, Any]:
        with self.path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        tmp.replace(self.path)

    def get(self) -> dict[str, Any]:
        with self.lock:
            return self._read()

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            data.update(patch)
            self._write(data)
            return data

    def mutate(self, mutator: Any) -> dict[str, Any]:
        with self.lock:
            data = self._read()
            mutator(data)
            self._write(data)
            return data
