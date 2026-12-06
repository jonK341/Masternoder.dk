"""Paid upgrades catalog — hands/feet style unlocks bought with MN2."""

from __future__ import annotations

import time
import uuid
from typing import Any

from mn2_limb_daemon.tools.store import JsonStore

# Built-in catalog. Community packs can extend via config.
DEFAULT_CATALOG: dict[str, dict[str, Any]] = {
    "hands_basic": {
        "label": "Hands · Basic",
        "price_mn2": 1.0,
        "limb": "place",
        "grants": {"max_jobs_per_tick": 2, "auto_amount_mn2": 0.2},
        "description": "Faster job marketplace throughput.",
    },
    "hands_pro": {
        "label": "Hands · Pro",
        "price_mn2": 5.0,
        "limb": "place",
        "requires": ["hands_basic"],
        "grants": {"max_jobs_per_tick": 5, "auto_amount_mn2": 0.5, "milestones": True},
        "description": "Milestones + higher job volume.",
    },
    "feet_basic": {
        "label": "Feet · Basic",
        "price_mn2": 1.0,
        "limb": "mesh",
        "grants": {"max_calls_per_tick": 2, "auto_amount_mn2": 0.1},
        "description": "More agent↔agent mesh hops per tick.",
    },
    "feet_pro": {
        "label": "Feet · Pro",
        "price_mn2": 5.0,
        "limb": "mesh",
        "requires": ["feet_basic"],
        "grants": {"max_calls_per_tick": 5, "auto_amount_mn2": 0.25, "peer_directory": True},
        "description": "Peer directory + denser mesh traffic.",
    },
    "heart_stake": {
        "label": "Heart · Stake Core",
        "price_mn2": 2.0,
        "limb": "reputation",
        "grants": {"capacity_per_mn2": 2, "auto_confirm_stakes": True},
        "description": "Double capacity per staked MN2.",
    },
    "voice_referral": {
        "label": "Voice · Referral Amp",
        "price_mn2": 1.5,
        "limb": "referral",
        "grants": {"default_commission_mn2": 0.1, "max_pays_per_tick": 3},
        "description": "Higher affiliate commission ceiling.",
    },
    "vault_sinks": {
        "label": "Vault · Sink Router",
        "price_mn2": 2.5,
        "limb": "sinks",
        "grants": {"multi_treasury": True, "casino_routing": True},
        "description": "Shop + casino sink routing controls.",
    },
}


class UpgradeShop:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        catalog: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.catalog = dict(catalog or DEFAULT_CATALOG)
        self.configure(settings or {})
        data = self.store.get()
        if "owned" not in data:
            self.store.update({"owned": {}, "purchases": []})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        extra = settings.get("catalog") if isinstance(settings.get("catalog"), dict) else {}
        if extra:
            merged = dict(DEFAULT_CATALOG)
            merged.update(extra)
            self.catalog = merged
        self.pay_mode = str(settings.get("pay_mode") or "ledger").strip().lower() or "ledger"

    def list_catalog(self) -> dict[str, Any]:
        owned = set((self.store.get().get("owned") or {}).keys())
        rows = []
        for uid, meta in self.catalog.items():
            rows.append(
                {
                    "id": uid,
                    **meta,
                    "owned": uid in owned,
                    "locked": any(req not in owned for req in (meta.get("requires") or [])),
                }
            )
        rows.sort(key=lambda r: (r.get("limb") or "", float(r.get("price_mn2") or 0)))
        return {"ok": True, "enabled": self.enabled, "upgrades": rows, "owned": sorted(owned)}

    def owned_ids(self) -> list[str]:
        return sorted((self.store.get().get("owned") or {}).keys())

    def purchase(
        self,
        upgrade_id: str,
        *,
        buyer_id: str = "local",
        txid: str | None = None,
        fee_quote: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("upgrades_disabled")
        uid = (upgrade_id or "").strip()
        meta = self.catalog.get(uid)
        if meta is None:
            raise KeyError(uid)
        owned = dict(self.store.get().get("owned") or {})
        if uid in owned:
            raise ValueError("already_owned")
        for req in meta.get("requires") or []:
            if req not in owned:
                raise ValueError(f"requires:{req}")
        price = float(meta.get("price_mn2") or 0)
        if price <= 0:
            raise ValueError("invalid_price")
        pay_txid = (txid or "").strip() or f"ledger:upgrade:{uid}:{uuid.uuid4().hex[:8]}"
        now = time.time()
        row = {
            "purchase_id": f"upg_{uuid.uuid4().hex[:10]}",
            "upgrade_id": uid,
            "buyer_id": (buyer_id or "local").strip() or "local",
            "price_mn2": price,
            "txid": pay_txid,
            "fee": fee_quote or {},
            "purchased_at": now,
            "grants": dict(meta.get("grants") or {}),
            "limb": meta.get("limb"),
        }

        def _mut(data: dict[str, Any]) -> None:
            owned_map = dict(data.get("owned") or {})
            owned_map[uid] = {
                "purchased_at": now,
                "txid": pay_txid,
                "buyer_id": row["buyer_id"],
            }
            data["owned"] = owned_map
            purchases = list(data.get("purchases") or [])
            purchases.insert(0, row)
            data["purchases"] = purchases[:200]

        self.store.mutate(_mut)
        return {"ok": True, "purchase": row, "owned": self.owned_ids()}

    def grants_merged(self) -> dict[str, Any]:
        """Flatten owned upgrade grants for status/UI."""
        owned = set(self.owned_ids())
        merged: dict[str, Any] = {}
        for uid in owned:
            meta = self.catalog.get(uid) or {}
            for key, value in (meta.get("grants") or {}).items():
                merged[f"{meta.get('limb') or 'any'}.{key}"] = value
        return merged
