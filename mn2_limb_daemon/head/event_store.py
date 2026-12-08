"""Append-only JSONL persistence for head economic events."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Iterable


class EventStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("", encoding="utf-8")

    def append(self, event: dict[str, Any]) -> None:
        line = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def load_recent(self, limit: int = 5000) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 20000))
        with self._lock:
            if not self.path.is_file():
                return []
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[dict[str, Any]] = []
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                out.append(row)
            if len(out) >= lim:
                break
        return out

    def extend(self, events: Iterable[dict[str, Any]]) -> None:
        for ev in events:
            self.append(ev)
