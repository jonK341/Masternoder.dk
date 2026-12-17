"""Tiny JSON persistence for daemon tools state."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from mn2_limb_daemon.json_file import atomic_write_json, load_json_object


class JsonStore:
    def __init__(self, path: Path, default: dict[str, Any] | None = None) -> None:
        self.path = path
        self.lock = threading.RLock()
        self._default = dict(default or {})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._write(dict(self._default))
        else:
            self._read()

    def _read(self) -> dict[str, Any]:
        data = load_json_object(self.path, default=dict(self._default))
        return data if isinstance(data, dict) else dict(self._default)

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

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
