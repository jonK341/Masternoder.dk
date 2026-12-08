"""Money machine — viewer presence + revenue scorecard for the limb daemon.

Turns the installed tools into a measurable earn loop:
  viewers → pack sales / tips / casino·shop sinks → fee router → treasury splits.

Internal auto_progress demos are NOT counted as revenue.
"""

from __future__ import annotations

import secrets
import time
from typing import Any

from mn2_limb_daemon.tools.store import JsonStore

VIEWER_TTL_SEC = 90.0
HOUSE_PUBLISHER_ID = "pub_house_machine"
HOUSE_PACK_TITLE = "Operator Starter Pack"


class MoneyMachine:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        *,
        tools: Any | None = None,
    ) -> None:
        self.store = store
        self.tools = tools
        self.configure(settings or {})
        data = self.store.get()
        if "viewers" not in data:
            self.store.update(
                {
                    "viewers": {},
                    "tips": [],
                    "stats": {
                        "heartbeats": 0,
                        "tips_mn2": 0.0,
                        "pack_sales": 0,
                        "pack_volume_mn2": 0.0,
                    },
                }
            )

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.viewer_ttl_sec = float(settings.get("viewer_ttl_sec") or VIEWER_TTL_SEC)
        self.tip_min_mn2 = float(settings.get("tip_min_mn2") or 0.01)
        self.public_page = str(settings.get("public_page") or "/economy/").strip() or "/economy/"
        self.auto_seed_offers = bool(settings.get("auto_seed_offers", True))

    def bind_tools(self, tools: Any) -> None:
        self.tools = tools

    def status(self) -> dict[str, Any]:
        snap = self.snapshot(include_offers=False)
        return {
            "enabled": self.enabled,
            "viewers_live": snap.get("viewers_live"),
            "revenue_mn2": snap.get("revenue_mn2"),
            "public_page": self.public_page,
            "note": "Viewer presence + pack/tip/sink revenue scorecard.",
        }

    def _prune_viewers(self, viewers: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        keep: dict[str, Any] = {}
        for vid, row in (viewers or {}).items():
            last = float((row or {}).get("last_seen") or 0)
            if ts - last <= self.viewer_ttl_sec:
                keep[str(vid)] = dict(row or {})
        return keep

    def heartbeat(
        self,
        *,
        viewer_id: str,
        page: str = "/economy/",
        referrer: str = "",
        user_id: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("money_machine_disabled")
        vid = (viewer_id or "").strip() or f"anon_{secrets.token_hex(4)}"
        now = time.time()

        def _mut(data: dict[str, Any]) -> None:
            viewers = self._prune_viewers(dict(data.get("viewers") or {}), now=now)
            viewers[vid] = {
                "viewer_id": vid,
                "page": (page or "/economy/").strip() or "/economy/",
                "referrer": (referrer or "")[:200],
                "user_id": (user_id or "").strip(),
                "last_seen": now,
            }
            data["viewers"] = viewers
            stats = dict(data.get("stats") or {})
            stats["heartbeats"] = int(stats.get("heartbeats") or 0) + 1
            data["stats"] = stats

        self.store.mutate(_mut)
        live = len(self._prune_viewers(self.store.get().get("viewers") or {}, now=now))
        return {"ok": True, "viewer_id": vid, "viewers_live": live, "ttl_sec": self.viewer_ttl_sec}

    def tip(
        self,
        *,
        amount_mn2: float,
        from_user: str = "viewer",
        note: str = "",
        txid: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("money_machine_disabled")
        amount = float(amount_mn2 or 0)
        if amount < self.tip_min_mn2:
            raise ValueError(f"tip_below_min:{self.tip_min_mn2}")
        tools = self.tools
        if tools is None:
            raise ValueError("tools_unbound")

        # Prefer treasury split (house books); fall back to fee quote only.
        distributed = None
        try:
            distributed = tools.treasury.distribute(
                amount,
                kind="fee",
                source="economy_tip",
                note=note or "viewer tip",
                txid=txid,
            )
        except Exception as exc:  # noqa: BLE001
            distributed = {"ok": False, "error": str(exc)[:200]}

        fee = tools.apply_fee(amount, kind="tip")
        tip_id = f"tip_{secrets.token_hex(5)}"
        now = time.time()
        row = {
            "tip_id": tip_id,
            "amount_mn2": amount,
            "from_user": (from_user or "viewer").strip() or "viewer",
            "note": (note or "")[:200],
            "txid": (txid or "").strip() or f"ledger:tip:{tip_id}",
            "fee": fee,
            "distribution": (distributed or {}).get("distribution"),
            "created_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            tips = list(data.get("tips") or [])
            tips.insert(0, row)
            data["tips"] = tips[:200]
            stats = dict(data.get("stats") or {})
            stats["tips_mn2"] = round(float(stats.get("tips_mn2") or 0) + amount, 8)
            data["stats"] = stats

        self.store.mutate(_mut)
        return {"ok": True, "tip": row, "distributed": distributed}

    def record_pack_sale(self, *, price_mn2: float) -> None:
        amount = float(price_mn2 or 0)
        if amount <= 0:
            return

        def _mut(data: dict[str, Any]) -> None:
            stats = dict(data.get("stats") or {})
            stats["pack_sales"] = int(stats.get("pack_sales") or 0) + 1
            stats["pack_volume_mn2"] = round(float(stats.get("pack_volume_mn2") or 0) + amount, 8)
            data["stats"] = stats

        self.store.mutate(_mut)

    def ensure_offers(self) -> dict[str, Any]:
        """Seed a house pack so the public page has something to sell."""
        if not self.enabled:
            raise ValueError("money_machine_disabled")
        tools = self.tools
        if tools is None:
            raise ValueError("tools_unbound")
        if not self.auto_seed_offers:
            return {"ok": True, "seeded": False, "reason": "auto_seed_offers_off"}

        listed = tools.packs.list_packs()
        raw_packs = listed.get("packs")
        packs = list(raw_packs) if isinstance(raw_packs, list) else []
        if packs:
            return {"ok": True, "seeded": False, "packs": len(packs), "offers": packs[:10]}

        secret = secrets.token_hex(16)
        publishers = tools.packs.list_publishers().get("publishers") or []
        pub_id = None
        for row in publishers:
            if row.get("publisher_id") == HOUSE_PUBLISHER_ID or row.get("name") == "House Operator":
                pub_id = row.get("publisher_id")
                break
        if not pub_id:
            registered = tools.packs.register_publisher(
                name="House Operator",
                pay_address=str((tools.fee.status() or {}).get("treasury_address") or ""),
                secret=secret,
                publisher_id=HOUSE_PUBLISHER_ID,
            )
            pub_id = (registered.get("publisher") or {}).get("publisher_id") or HOUSE_PUBLISHER_ID
            # store secret for republish — keep in machine store only
            self.store.update({"house_pack_secret": secret, "house_publisher_id": pub_id})
        else:
            recovered = str(self.store.get().get("house_pack_secret") or "")
            try:
                pub_row = tools.packs._publisher(str(pub_id))
                recovered = str(pub_row.get("secret") or recovered or secret)
            except Exception:  # noqa: BLE001
                recovered = recovered or secret
            secret = recovered
            self.store.update({"house_pack_secret": secret, "house_publisher_id": pub_id})

        published = tools.packs.publish(
            publisher_id=str(pub_id),
            secret=secret,
            title=HOUSE_PACK_TITLE,
            price_mn2=1.0,
            grants={"max_jobs_per_tick": 2, "auto_amount_mn2": 0.15},
            description="Viewer pack: unlocks basic place throughput grants.",
            pack_id="pack_house_starter",
        )
        return {"ok": True, "seeded": True, "publisher_id": pub_id, "pack": published.get("pack")}

    def snapshot(self, *, include_offers: bool = True) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("money_machine_disabled")
        tools = self.tools
        if tools is None:
            raise ValueError("tools_unbound")
        now = time.time()
        data = self.store.get()
        viewers = self._prune_viewers(dict(data.get("viewers") or {}), now=now)
        stats = dict(data.get("stats") or {})

        battle = tools.battle.status()
        treasury = tools.treasury.status()
        packs = tools.packs.status()
        missions = tools.missions.status()
        fee = tools.fee.status()
        upgrades_owned = tools.upgrades.owned_ids()

        tips_mn2 = float(stats.get("tips_mn2") or 0)
        pack_vol = float(stats.get("pack_volume_mn2") or 0)
        treasury_vol = float(treasury.get("volume_mn2") or 0)
        battle_vol = float(battle.get("volume_mn2") or 0)

        # Tips are booked via treasury.distribute — count tips once, then other treasury volume.
        other_treasury = max(0.0, treasury_vol - tips_mn2)
        revenue = round(tips_mn2 + pack_vol + battle_vol + other_treasury, 8)

        offers = []
        if include_offers:
            try:
                self.ensure_offers()
            except Exception:  # noqa: BLE001
                pass
            offers = list((tools.packs.list_packs().get("packs") or [])[:12])

        return {
            "ok": True,
            "ts": now,
            "enabled": True,
            "public_page": self.public_page,
            "viewers_live": len(viewers),
            "viewers": list(viewers.values())[:50],
            "revenue_mn2": revenue,
            "breakdown": {
                "tips_mn2": tips_mn2,
                "treasury_volume_mn2": treasury_vol,
                "pack_volume_mn2": pack_vol,
                "battle_volume_mn2": battle_vol,
                "pack_sales": int(stats.get("pack_sales") or packs.get("sales") or 0),
                "fee_bps": fee.get("fee_bps"),
            },
            "missions": missions,
            "packs": packs,
            "offers": offers,
            "upgrades_owned": upgrades_owned,
            "heartbeats": int(stats.get("heartbeats") or 0),
            "money_loop": [
                "Viewers open /economy/ (heartbeat)",
                "Buy Operator Starter Pack or tip operators",
                "Casino/shop MN2 spends notify limb sinks",
                "Fee router skims bps → treasury split (shop/casino/ops/dev)",
            ],
            "note": "Demo auto_progress trades are excluded from revenue.",
        }
