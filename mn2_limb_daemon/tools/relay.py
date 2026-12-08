"""Public live relay — remote heads post limb events through an operator node.

Monetizes bandwidth: per-event + per-KB fees (via fee router), with a simple
per-client sliding window so free riders cannot flood the operator head.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections import defaultdict, deque
from typing import Any, Callable

from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]
ALLOWED_LIMBS = frozenset({"place", "mesh", "reputation", "referral", "sinks"})
ALLOWED_KINDS = frozenset(
    {
        "relay",
        "job",
        "service",
        "bond",
        "commission",
        "sink",
        "mesh_call",
        "place_job",
        "reputation",
        "referral",
        "event",
    }
)


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _payload_bytes(payload: Any) -> int:
    if payload is None:
        return 0
    if isinstance(payload, (bytes, bytearray)):
        return len(payload)
    if isinstance(payload, str):
        return len(payload.encode("utf-8"))
    try:
        return len(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    except Exception:  # noqa: BLE001
        return len(str(payload).encode("utf-8"))


class LiveRelay:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        *,
        fee_fn: FeeFn | None = None,
    ) -> None:
        self.store = store
        self.fee_fn = fee_fn
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self.configure(settings or {})
        data = self.store.get()
        if "clients" not in data:
            self.store.update({"clients": {}, "posts": [], "credits": {}})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.price_per_event_mn2 = float(settings.get("price_per_event_mn2") or 0.001)
        self.price_per_kb_mn2 = float(settings.get("price_per_kb_mn2") or 0.0005)
        self.max_payload_bytes = max(256, int(settings.get("max_payload_bytes") or 65536))
        self.max_posts_per_minute = max(1, int(settings.get("max_posts_per_minute") or 20))
        self.window_seconds = max(5, int(settings.get("window_seconds") or 60))
        self.require_secret = bool(settings.get("require_secret", True))
        self.pay_mode = str(settings.get("pay_mode") or "ledger").strip().lower() or "ledger"
        self.operator_id = str(settings.get("operator_id") or "operator").strip() or "operator"

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def status(self) -> dict[str, Any]:
        data = self.store.get()
        return {
            "enabled": self.enabled,
            "clients": len(data.get("clients") or {}),
            "posts": len(data.get("posts") or []),
            "price_per_event_mn2": self.price_per_event_mn2,
            "price_per_kb_mn2": self.price_per_kb_mn2,
            "max_posts_per_minute": self.max_posts_per_minute,
            "max_payload_bytes": self.max_payload_bytes,
            "require_secret": self.require_secret,
            "note": "Remote heads post limb events; bandwidth fee = event + KB via fee router.",
        }

    def quote_bandwidth(self, *, payload: Any = None, events: int = 1) -> dict[str, Any]:
        n = max(1, int(events))
        nbytes = _payload_bytes(payload)
        kb = nbytes / 1024.0
        gross = round(self.price_per_event_mn2 * n + self.price_per_kb_mn2 * kb, 8)
        fee = {"fee_mn2": 0.0, "net_mn2": gross, "waived": True, "kind": "relay_bandwidth"}
        if self.fee_fn is not None and gross > 0:
            fee = self.fee_fn(gross, "relay_bandwidth")
        return {
            "ok": True,
            "events": n,
            "payload_bytes": nbytes,
            "gross_mn2": gross,
            "fee": fee,
            "price_per_event_mn2": self.price_per_event_mn2,
            "price_per_kb_mn2": self.price_per_kb_mn2,
        }

    def list_clients(self) -> dict[str, Any]:
        rows = list((self.store.get().get("clients") or {}).values())
        # Never leak secret hashes in public list? keep hash internal — strip for safety
        safe = []
        for r in rows:
            safe.append(
                {
                    "client_id": r.get("client_id"),
                    "name": r.get("name"),
                    "peer_id": r.get("peer_id"),
                    "pay_address": r.get("pay_address"),
                    "posts": r.get("posts") or 0,
                    "bytes_in": r.get("bytes_in") or 0,
                    "fees_mn2": r.get("fees_mn2") or 0.0,
                    "created_at": r.get("created_at"),
                    "updated_at": r.get("updated_at"),
                }
            )
        safe.sort(key=lambda x: float(x.get("updated_at") or 0), reverse=True)
        st = self.status()
        return {
            "ok": True,
            "clients": safe[:200],
            "enabled": st.get("enabled"),
            "posts": st.get("posts"),
            "price_per_event_mn2": st.get("price_per_event_mn2"),
            "price_per_kb_mn2": st.get("price_per_kb_mn2"),
            "max_posts_per_minute": st.get("max_posts_per_minute"),
        }

    def list_posts(self, *, client_id: str = "", limit: int = 100) -> dict[str, Any]:
        rows = list(self.store.get().get("posts") or [])
        if client_id:
            cid = client_id.strip()
            rows = [r for r in rows if r.get("client_id") == cid]
        return {"ok": True, "posts": rows[: max(1, min(500, int(limit)))]}

    def register_client(
        self,
        *,
        name: str,
        client_id: str = "",
        secret: str = "",
        peer_id: str = "",
        pay_address: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("relay_disabled")
        label = (name or "").strip()
        if not label:
            raise ValueError("name_required")
        cid = (client_id or "").strip() or f"rcl_{uuid.uuid4().hex[:10]}"
        raw_secret = (secret or "").strip() or secrets.token_urlsafe(18)
        if len(raw_secret) < 8:
            raise ValueError("secret_too_short")
        now = time.time()
        row = {
            "client_id": cid,
            "name": label,
            "secret_hash": _hash_secret(raw_secret),
            "peer_id": (peer_id or "").strip() or None,
            "pay_address": (pay_address or "").strip() or None,
            "note": (note or "").strip() or None,
            "posts": 0,
            "bytes_in": 0,
            "fees_mn2": 0.0,
            "created_at": now,
            "updated_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            clients = dict(data.get("clients") or {})
            existing = clients.get(cid)
            if existing:
                row["created_at"] = existing.get("created_at") or now
                row["posts"] = existing.get("posts") or 0
                row["bytes_in"] = existing.get("bytes_in") or 0
                row["fees_mn2"] = existing.get("fees_mn2") or 0.0
            clients[cid] = row
            data["clients"] = clients

        self.store.mutate(_mut)
        return {
            "ok": True,
            "client": {
                "client_id": cid,
                "name": label,
                "peer_id": row["peer_id"],
                "pay_address": row["pay_address"],
                "note": row["note"],
            },
            "secret": raw_secret,
            "warning": "store_secret_now_not_shown_again",
        }

    def _auth(self, client_id: str, secret: str) -> dict[str, Any]:
        cid = (client_id or "").strip()
        if not cid:
            raise ValueError("client_id_required")
        row = (self.store.get().get("clients") or {}).get(cid)
        if row is None:
            raise KeyError(cid)
        if self.require_secret:
            provided = (secret or "").strip()
            if not provided:
                raise ValueError("secret_required")
            expected = str(row.get("secret_hash") or "")
            if not hmac.compare_digest(_hash_secret(provided), expected):
                raise ValueError("invalid_client_secret")
        return row

    def _rate_ok(self, client_id: str) -> dict[str, Any]:
        now = time.time()
        cutoff = now - float(self.window_seconds)
        bucket = self._hits[client_id]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_posts_per_minute:
            retry = max(0.0, (bucket[0] + self.window_seconds) - now) if bucket else float(self.window_seconds)
            return {
                "allowed": False,
                "remaining": 0,
                "retry_after_seconds": round(retry, 2),
                "limit": self.max_posts_per_minute,
            }
        bucket.append(now)
        return {
            "allowed": True,
            "remaining": self.max_posts_per_minute - len(bucket),
            "limit": self.max_posts_per_minute,
        }

    def post(
        self,
        *,
        client_id: str,
        secret: str = "",
        limb: str = "mesh",
        kind: str = "relay",
        amount_mn2: float = 0.0,
        from_agent: str = "",
        to_agent: str = "",
        note: str = "",
        payload: Any = None,
        txid: str = "",
        ref_id: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("relay_disabled")
        client = self._auth(client_id, secret)
        cid = str(client.get("client_id"))
        gate = self._rate_ok(cid)
        if not gate.get("allowed"):
            raise ValueError(f"relay_rate_limited:{gate.get('retry_after_seconds')}")

        limb_n = (limb or "mesh").strip().lower() or "mesh"
        if limb_n not in ALLOWED_LIMBS:
            raise ValueError(f"limb_not_allowed:{limb_n}")
        kind_n = (kind or "relay").strip().lower() or "relay"
        if kind_n not in ALLOWED_KINDS:
            raise ValueError(f"kind_not_allowed:{kind_n}")

        nbytes = _payload_bytes(payload)
        if nbytes > self.max_payload_bytes:
            raise ValueError(f"payload_too_large:{nbytes}>{self.max_payload_bytes}")

        src = (from_agent or "").strip() or cid
        dst = (to_agent or "").strip() or self.operator_id
        if src == dst:
            raise ValueError("wash_or_self_transfer_forbidden")

        quote = self.quote_bandwidth(payload=payload, events=1)
        fee = quote.get("fee") or {}
        fee_mn2 = float(fee.get("fee_mn2") or 0)
        gross = float(quote.get("gross_mn2") or 0)
        now = time.time()
        post_id = f"rlp_{uuid.uuid4().hex[:12]}"
        settle_txid = (txid or "").strip() or f"ledger:relay:{post_id}"
        if self.pay_mode != "ledger" and not (txid or "").strip():
            raise ValueError("txid_required_for_onchain_pay_mode")

        row = {
            "post_id": post_id,
            "client_id": cid,
            "client_name": client.get("name"),
            "limb": limb_n,
            "kind": kind_n,
            "amount_mn2": round(max(0.0, float(amount_mn2 or 0)), 8),
            "from_agent": src,
            "to_agent": dst,
            "note": (note or "").strip() or f"relay:{kind_n}",
            "payload_bytes": nbytes,
            "payload": payload if isinstance(payload, (dict, list, str, int, float, bool)) or payload is None else str(payload)[:2000],
            "ref_id": (ref_id or "").strip() or None,
            "bandwidth_gross_mn2": gross,
            "fee": fee,
            "txid": settle_txid,
            "posted_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            clients = dict(data.get("clients") or {})
            cur = dict(clients.get(cid) or client)
            cur["posts"] = int(cur.get("posts") or 0) + 1
            cur["bytes_in"] = int(cur.get("bytes_in") or 0) + nbytes
            cur["fees_mn2"] = round(float(cur.get("fees_mn2") or 0) + fee_mn2 + gross, 8)
            cur["updated_at"] = now
            clients[cid] = cur
            data["clients"] = clients
            posts = list(data.get("posts") or [])
            posts.insert(0, row)
            data["posts"] = posts[:1000]

        self.store.mutate(_mut)
        return {
            "ok": True,
            "post": row,
            "rate": gate,
            "quote": quote,
            "forward": {
                "limb": limb_n,
                "kind": kind_n,
                "amount_mn2": row["amount_mn2"] or gross,
                "from_agent": src,
                "to_agent": dst,
                "txid": settle_txid,
                "note": row["note"],
            },
        }
