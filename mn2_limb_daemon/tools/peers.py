"""Peer directory — register community limb heads others can hire/pay."""

from __future__ import annotations

import time
import uuid
from typing import Any

from mn2_limb_daemon.tools.store import JsonStore


class PeerDirectory:
    def __init__(self, store: JsonStore, settings: dict[str, Any] | None = None) -> None:
        self.store = store
        self.configure(settings or {})
        data = self.store.get()
        if "peers" not in data:
            self.store.update({"peers": {}})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.max_peers = max(1, int(settings.get("max_peers") or 200))

    def list_peers(self) -> dict[str, Any]:
        peers = list((self.store.get().get("peers") or {}).values())
        peers.sort(key=lambda p: float(p.get("updated_at") or 0), reverse=True)
        return {"ok": True, "enabled": self.enabled, "peers": peers[: self.max_peers]}

    def register(
        self,
        *,
        name: str,
        head_url: str,
        limbs: list[str] | None = None,
        pay_address: str = "",
        note: str = "",
        peer_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("peers_disabled")
        label = (name or "").strip()
        url = (head_url or "").strip().rstrip("/")
        if not label or not url:
            raise ValueError("name_and_head_url_required")
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("head_url_must_be_http")
        pid = (peer_id or "").strip() or f"peer_{uuid.uuid4().hex[:10]}"
        now = time.time()
        row = {
            "peer_id": pid,
            "name": label,
            "head_url": url,
            "limbs": [str(x).strip() for x in (limbs or []) if str(x).strip()],
            "pay_address": (pay_address or "").strip() or None,
            "note": (note or "").strip() or None,
            "updated_at": now,
            "created_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            peers = dict(data.get("peers") or {})
            existing = peers.get(pid)
            if existing:
                row["created_at"] = existing.get("created_at") or now
            peers[pid] = row
            # Cap size — drop oldest
            if len(peers) > self.max_peers:
                ordered = sorted(peers.values(), key=lambda p: float(p.get("updated_at") or 0))
                for drop in ordered[: max(0, len(peers) - self.max_peers)]:
                    peers.pop(drop["peer_id"], None)
            data["peers"] = peers

        self.store.mutate(_mut)
        return {"ok": True, "peer": row}

    def remove(self, peer_id: str) -> dict[str, Any]:
        pid = (peer_id or "").strip()

        def _mut(data: dict[str, Any]) -> None:
            peers = dict(data.get("peers") or {})
            if pid not in peers:
                raise KeyError(pid)
            peers.pop(pid, None)
            data["peers"] = peers

        try:
            self.store.mutate(_mut)
        except KeyError:
            raise
        return {"ok": True, "removed": pid}
