"""Protocol fee / toll router — skim a share of economic amounts to treasury."""

from __future__ import annotations

from typing import Any


class FeeRouter:
    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self.configure(settings or {})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.fee_bps = max(0, int(settings.get("fee_bps") or 100))  # 100 = 1%
        self.min_fee_mn2 = float(settings.get("min_fee_mn2") or 0.001)
        self.max_fee_mn2 = float(settings.get("max_fee_mn2") or 1.0)
        self.treasury_address = str(settings.get("treasury_address") or "").strip()
        self.free_kinds = {
            str(k).strip().lower()
            for k in (settings.get("free_kinds") or ["dry_run", "health"])
            if str(k).strip()
        }

    def quote(self, amount_mn2: float, *, kind: str = "economic") -> dict[str, Any]:
        amount = max(0.0, float(amount_mn2 or 0))
        kind_n = (kind or "economic").strip().lower() or "economic"
        if not self.enabled or kind_n in self.free_kinds or amount <= 0:
            return {
                "ok": True,
                "enabled": self.enabled,
                "kind": kind_n,
                "gross_mn2": amount,
                "fee_mn2": 0.0,
                "net_mn2": amount,
                "fee_bps": self.fee_bps,
                "treasury_address": self.treasury_address or None,
                "waived": True,
            }
        raw = amount * (self.fee_bps / 10000.0)
        fee = round(min(self.max_fee_mn2, max(self.min_fee_mn2, raw)), 8)
        if fee >= amount:
            fee = round(max(0.0, amount * 0.05), 8)
        net = round(max(0.0, amount - fee), 8)
        return {
            "ok": True,
            "enabled": True,
            "kind": kind_n,
            "gross_mn2": amount,
            "fee_mn2": fee,
            "net_mn2": net,
            "fee_bps": self.fee_bps,
            "treasury_address": self.treasury_address or None,
            "waived": False,
        }

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "fee_bps": self.fee_bps,
            "min_fee_mn2": self.min_fee_mn2,
            "max_fee_mn2": self.max_fee_mn2,
            "treasury_address": self.treasury_address or None,
            "free_kinds": sorted(self.free_kinds),
        }
