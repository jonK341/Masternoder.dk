"""Simple sliding-window rate limiter for public head APIs."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Any


class RateLimiter:
    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.RLock()
        self.configure(settings or {})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.max_per_minute = max(1, int(settings.get("max_per_minute") or 30))
        self.window_seconds = max(5, int(settings.get("window_seconds") or 60))

    def allow(self, key: str = "default") -> dict[str, Any]:
        if not self.enabled:
            return {"ok": True, "allowed": True, "remaining": self.max_per_minute}
        now = time.time()
        cutoff = now - float(self.window_seconds)
        with self._lock:
            bucket = self._hits[key or "default"]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_per_minute:
                retry = max(0.0, (bucket[0] + self.window_seconds) - now) if bucket else float(self.window_seconds)
                return {
                    "ok": False,
                    "allowed": False,
                    "remaining": 0,
                    "retry_after_seconds": round(retry, 2),
                    "limit": self.max_per_minute,
                }
            bucket.append(now)
            remaining = self.max_per_minute - len(bucket)
            return {
                "ok": True,
                "allowed": True,
                "remaining": remaining,
                "limit": self.max_per_minute,
            }

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "max_per_minute": self.max_per_minute,
            "window_seconds": self.window_seconds,
        }
