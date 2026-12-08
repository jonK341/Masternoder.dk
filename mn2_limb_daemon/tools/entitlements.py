"""License / entitlement gate — free tier vs paid unlocks."""

from __future__ import annotations

import time
from typing import Any

from mn2_limb_daemon.tools.store import JsonStore

TIERS = {
    "free": {
        "label": "Free",
        "max_events_per_minute": 10,
        "limbs": ["place", "mesh", "sinks"],
        "auto_progress": False,
        "contracts": True,
        # Free can buy upgrades; paid limbs still gated by allows_limb().
        "upgrades": True,
    },
    "pro": {
        "label": "Pro",
        "max_events_per_minute": 40,
        "limbs": ["place", "mesh", "reputation", "referral", "sinks"],
        "auto_progress": True,
        "contracts": True,
        "upgrades": True,
    },
    "operator": {
        "label": "Operator",
        "max_events_per_minute": 120,
        "limbs": ["place", "mesh", "reputation", "referral", "sinks"],
        "auto_progress": True,
        "contracts": True,
        "upgrades": True,
        "peers": True,
        "fee_override": True,
    },
}


class EntitlementGate:
    def __init__(self, store: JsonStore, settings: dict[str, Any] | None = None) -> None:
        self.store = store
        self.configure(settings or {})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.default_tier = str(settings.get("default_tier") or "free").strip().lower() or "free"
        if self.default_tier not in TIERS:
            self.default_tier = "free"
        data = self.store.get()
        if "tier" not in data:
            self.store.update(
                {
                    "tier": self.default_tier,
                    "license_key": "",
                    "activated_at": None,
                    "owner_id": str(settings.get("owner_id") or "local"),
                }
            )

    def current(self) -> dict[str, Any]:
        data = self.store.get()
        tier = str(data.get("tier") or self.default_tier).lower()
        if tier not in TIERS:
            tier = self.default_tier
        profile = dict(TIERS[tier])
        return {
            "ok": True,
            "enabled": self.enabled,
            "tier": tier,
            "profile": profile,
            "license_key_set": bool(str(data.get("license_key") or "").strip()),
            "owner_id": data.get("owner_id") or "local",
            "activated_at": data.get("activated_at"),
            "tiers": {k: v["label"] for k, v in TIERS.items()},
        }

    def allows_limb(self, limb: str) -> bool:
        if not self.enabled:
            return True
        cur = self.current()
        return (limb or "").strip().lower() in set(cur["profile"].get("limbs") or [])

    def allows_feature(self, feature: str) -> bool:
        if not self.enabled:
            return True
        profile = self.current()["profile"]
        return bool(profile.get(feature))

    def activate(self, *, tier: str, license_key: str = "", owner_id: str = "") -> dict[str, Any]:
        tier_n = (tier or "").strip().lower()
        if tier_n not in TIERS:
            raise ValueError(f"invalid_tier:{tier_n}")
        key = (license_key or "").strip()
        if tier_n != "free" and len(key) < 8:
            raise ValueError("license_key_required")
        patch = {
            "tier": tier_n,
            "license_key": key,
            "activated_at": time.time(),
        }
        if owner_id.strip():
            patch["owner_id"] = owner_id.strip()
        self.store.update(patch)
        return self.current()
