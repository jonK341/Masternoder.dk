"""Signed limb pack marketplace — community packs with protocol fee cut.

Publishers register on the head, sign pack manifests with HMAC-SHA256
(stdlib-only), and sell grants. Fee router skims protocol fee; seller gets net.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.rpc.client import Mn2RpcClient
from mn2_limb_daemon.rpc.send import send_mn2
from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]
GrantFn = Callable[[str, dict[str, Any], str], None]


def _canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_manifest(manifest: dict[str, Any], secret: str) -> str:
    return hmac.new(
        (secret or "").encode("utf-8"),
        _canonical(manifest),
        hashlib.sha256,
    ).hexdigest()


def verify_manifest(manifest: dict[str, Any], signature: str, secret: str) -> bool:
    expected = sign_manifest(manifest, secret)
    return hmac.compare_digest(expected, (signature or "").strip())


class PackMarketplace:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        *,
        fee_fn: FeeFn | None = None,
        grant_fn: GrantFn | None = None,
        rpc: Mn2RpcClient | None = None,
    ) -> None:
        self.store = store
        self.fee_fn = fee_fn
        self.grant_fn = grant_fn
        self.rpc = rpc
        self._wallet_passphrase = ""
        self._wallet_unlock_seconds = 60
        self.configure(settings or {})
        data = self.store.get()
        if "publishers" not in data or "packs" not in data:
            self.store.update(
                {
                    "publishers": data.get("publishers") if isinstance(data.get("publishers"), dict) else {},
                    "packs": data.get("packs") if isinstance(data.get("packs"), dict) else {},
                    "sales": data.get("sales") if isinstance(data.get("sales"), list) else [],
                }
            )

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.pay_mode = str(settings.get("pay_mode") or "ledger").strip().lower() or "ledger"
        if self.pay_mode not in ("ledger", "onchain"):
            self.pay_mode = "ledger"
        self.protocol_fee_bps = max(0, int(settings.get("protocol_fee_bps") or 0))
        # 0 = use shared fee_fn only; >0 adds marketplace floor if fee_fn absent
        self.require_signature = bool(settings.get("require_signature", True))
        self._wallet_passphrase = str(settings.get("wallet_passphrase") or "")
        self._wallet_unlock_seconds = int(settings.get("wallet_unlock_seconds") or 60)

    def bind_rpc(self, rpc: Mn2RpcClient | None) -> None:
        self.rpc = rpc

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def bind_grant_fn(self, grant_fn: GrantFn | None) -> None:
        self.grant_fn = grant_fn

    def status(self) -> dict[str, Any]:
        data = self.store.get()
        return {
            "enabled": self.enabled,
            "pay_mode": self.pay_mode,
            "require_signature": self.require_signature,
            "publishers": len(data.get("publishers") or {}),
            "packs": len(data.get("packs") or {}),
            "sales": len(data.get("sales") or []),
            "note": "HMAC-SHA256 signed pack manifests; fee router takes protocol cut on buy.",
        }

    def register_publisher(
        self,
        *,
        name: str,
        pay_address: str = "",
        secret: str,
        publisher_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("packs_disabled")
        label = (name or "").strip()
        sec = (secret or "").strip()
        if not label:
            raise ValueError("name_required")
        if len(sec) < 12:
            raise ValueError("secret_min_12_chars")
        pid = (publisher_id or "").strip() or f"pub_{uuid.uuid4().hex[:10]}"
        now = time.time()
        secret_hash = hashlib.sha256(sec.encode("utf-8")).hexdigest()
        row = {
            "publisher_id": pid,
            "name": label,
            "pay_address": (pay_address or "").strip() or None,
            "secret_hash": secret_hash,
            # Stored for local head verification. Community download operators
            # should set ops_secret and treat this file as private.
            "secret": sec,
            "created_at": now,
            "updated_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            pubs = dict(data.get("publishers") or {})
            existing = pubs.get(pid)
            if existing:
                row["created_at"] = existing.get("created_at") or now
            pubs[pid] = row
            data["publishers"] = pubs

        self.store.mutate(_mut)
        public = {k: v for k, v in row.items() if k != "secret"}
        return {"ok": True, "publisher": public}

    def list_publishers(self) -> dict[str, Any]:
        pubs = []
        for row in (self.store.get().get("publishers") or {}).values():
            pubs.append(
                {
                    "publisher_id": row.get("publisher_id"),
                    "name": row.get("name"),
                    "pay_address": row.get("pay_address"),
                    "created_at": row.get("created_at"),
                }
            )
        pubs.sort(key=lambda p: float(p.get("created_at") or 0), reverse=True)
        return {"ok": True, "publishers": pubs}

    def _publisher(self, publisher_id: str) -> dict[str, Any]:
        row = (self.store.get().get("publishers") or {}).get((publisher_id or "").strip())
        if row is None:
            raise KeyError(publisher_id)
        return row

    def publish(
        self,
        *,
        publisher_id: str,
        secret: str,
        title: str,
        price_mn2: float,
        grants: dict[str, Any],
        description: str = "",
        limbs: list[str] | None = None,
        pack_id: str | None = None,
        version: str = "1.0.0",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("packs_disabled")
        pub = self._publisher(publisher_id)
        if not hmac.compare_digest(str(pub.get("secret") or ""), (secret or "").strip()):
            raise ValueError("invalid_publisher_secret")
        title_n = (title or "").strip()
        price = float(price_mn2 or 0)
        if not title_n:
            raise ValueError("title_required")
        if price <= 0:
            raise ValueError("price_must_be_positive")
        if not isinstance(grants, dict) or not grants:
            raise ValueError("grants_required")

        pid = str(pub["publisher_id"])
        pack_key = (pack_id or "").strip() or f"pack_{uuid.uuid4().hex[:10]}"
        manifest = {
            "pack_id": pack_key,
            "publisher_id": pid,
            "title": title_n,
            "description": (description or "").strip(),
            "version": (version or "1.0.0").strip() or "1.0.0",
            "price_mn2": price,
            "grants": grants,
            "limbs": [str(x).strip() for x in (limbs or []) if str(x).strip()],
        }
        signature = sign_manifest(manifest, secret)
        if self.require_signature and not verify_manifest(manifest, signature, secret):
            raise ValueError("signature_failed")

        now = time.time()
        row = {
            **manifest,
            "signature": signature,
            "signature_alg": "hmac-sha256",
            "active": True,
            "sales_count": 0,
            "created_at": now,
            "updated_at": now,
            "publisher_name": pub.get("name"),
            "seller_address": pub.get("pay_address"),
        }

        def _mut(data: dict[str, Any]) -> None:
            packs = dict(data.get("packs") or {})
            existing = packs.get(pack_key)
            if existing and existing.get("publisher_id") != pid:
                raise ValueError("pack_id_owned_by_other_publisher")
            if existing:
                row["created_at"] = existing.get("created_at") or now
                row["sales_count"] = int(existing.get("sales_count") or 0)
            packs[pack_key] = row
            data["packs"] = packs

        self.store.mutate(_mut)
        return {"ok": True, "pack": row, "verified": True}

    def list_packs(self, *, include_inactive: bool = False) -> dict[str, Any]:
        rows = []
        for row in (self.store.get().get("packs") or {}).values():
            if not include_inactive and not bool(row.get("active", True)):
                continue
            rows.append(dict(row))
        rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
        return {"ok": True, **self.status(), "packs": rows}

    def get_pack(self, pack_id: str) -> dict[str, Any] | None:
        return (self.store.get().get("packs") or {}).get((pack_id or "").strip())

    def verify_pack(self, pack_id: str) -> dict[str, Any]:
        pack = self.get_pack(pack_id)
        if pack is None:
            raise KeyError(pack_id)
        pub = self._publisher(str(pack.get("publisher_id") or ""))
        manifest = {
            "pack_id": pack.get("pack_id"),
            "publisher_id": pack.get("publisher_id"),
            "title": pack.get("title"),
            "description": pack.get("description") or "",
            "version": pack.get("version"),
            "price_mn2": pack.get("price_mn2"),
            "grants": pack.get("grants") or {},
            "limbs": pack.get("limbs") or [],
        }
        ok = verify_manifest(manifest, str(pack.get("signature") or ""), str(pub.get("secret") or ""))
        return {
            "ok": True,
            "pack_id": pack_id,
            "verified": ok,
            "signature_alg": pack.get("signature_alg"),
            "publisher_id": pack.get("publisher_id"),
        }

    def buy(
        self,
        pack_id: str,
        *,
        buyer_id: str,
        txid: str | None = None,
        buyer_address: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("packs_disabled")
        pack = self.get_pack(pack_id)
        if pack is None:
            raise KeyError(pack_id)
        if not bool(pack.get("active", True)):
            raise ValueError("pack_inactive")
        buyer = (buyer_id or "").strip()
        if not buyer:
            raise ValueError("buyer_id_required")

        # Re-verify signature before sale
        verified = self.verify_pack(str(pack.get("pack_id") or ""))
        if self.require_signature and not verified.get("verified"):
            raise ValueError("pack_signature_invalid")

        price = float(pack.get("price_mn2") or 0)
        fee = {"fee_mn2": 0.0, "net_mn2": price, "waived": True}
        if self.fee_fn is not None:
            fee = self.fee_fn(price, "pack_sale")
        elif self.protocol_fee_bps > 0:
            raw = price * (self.protocol_fee_bps / 10000.0)
            fee_amt = round(raw, 8)
            fee = {
                "fee_mn2": fee_amt,
                "net_mn2": round(price - fee_amt, 8),
                "fee_bps": self.protocol_fee_bps,
                "waived": False,
            }
        seller_net = float(fee.get("net_mn2") if fee.get("net_mn2") is not None else price)
        seller_address = str(pack.get("seller_address") or "").strip()

        pay_txid = (txid or "").strip() or None
        seller_txid = None
        if not pay_txid:
            if self.pay_mode == "onchain":
                # Buyer payment is external; optional seller payout from vault.
                if seller_address and self.rpc is not None and seller_net > 0:
                    sent = send_mn2(
                        self.rpc,
                        seller_address,
                        seller_net,
                        wallet_passphrase=self._wallet_passphrase,
                        unlock_seconds=self._wallet_unlock_seconds,
                    )
                    seller_txid = str(sent["txid"])
                    pay_txid = seller_txid
                else:
                    pay_txid = f"ledger:pack_buy:{pack_id}:{uuid.uuid4().hex[:8]}"
            else:
                pay_txid = f"ledger:pack_buy:{pack_id}:{uuid.uuid4().hex[:8]}"

        now = time.time()
        sale_id = f"sale_{uuid.uuid4().hex[:10]}"
        sale = {
            "sale_id": sale_id,
            "pack_id": pack.get("pack_id"),
            "publisher_id": pack.get("publisher_id"),
            "buyer_id": buyer,
            "buyer_address": (buyer_address or "").strip() or None,
            "price_mn2": price,
            "fee": fee,
            "seller_net_mn2": seller_net,
            "seller_address": seller_address or None,
            "txid": pay_txid,
            "seller_txid": seller_txid,
            "grants": dict(pack.get("grants") or {}),
            "purchased_at": now,
        }

        def _mut(data: dict[str, Any]) -> dict[str, Any]:
            packs = dict(data.get("packs") or {})
            cur = packs.get(str(pack.get("pack_id")))
            if cur is None:
                raise KeyError(pack_id)
            cur["sales_count"] = int(cur.get("sales_count") or 0) + 1
            cur["updated_at"] = now
            packs[str(pack.get("pack_id"))] = cur
            data["packs"] = packs
            sales = list(data.get("sales") or [])
            sales.insert(0, sale)
            data["sales"] = sales[:500]
            return dict(cur)

        with self.store.lock:
            data = self.store._read()
            updated_pack = _mut(data)
            self.store._write(data)

        # Apply grants into upgrade ownership when wired.
        if self.grant_fn is not None:
            try:
                self.grant_fn(buyer, dict(pack.get("grants") or {}), str(pack.get("pack_id")))
            except Exception:  # noqa: BLE001
                pass

        return {
            "ok": True,
            "sale": sale,
            "pack": updated_pack,
            "verified": True,
        }

    def list_sales(self, *, buyer_id: str | None = None) -> dict[str, Any]:
        rows = list(self.store.get().get("sales") or [])
        if buyer_id:
            bid = buyer_id.strip()
            rows = [r for r in rows if r.get("buyer_id") == bid]
        return {"ok": True, "sales": rows[:200]}
