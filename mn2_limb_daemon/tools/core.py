"""ToolsCore — fee, entitlements, upgrades, peers, wallet, rate limit."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from mn2_limb_daemon.rpc.client import Mn2RpcClient
from mn2_limb_daemon.tools.battle import BattleBridge
from mn2_limb_daemon.tools.entitlements import EntitlementGate
from mn2_limb_daemon.tools.escrow import EscrowVault
from mn2_limb_daemon.tools.fee_router import FeeRouter
from mn2_limb_daemon.tools.ideas import ideas_payload
from mn2_limb_daemon.tools.missions import MissionBoard
from mn2_limb_daemon.tools.packs import PackMarketplace
from mn2_limb_daemon.tools.passport import AgentPassportRegistry
from mn2_limb_daemon.tools.peers import PeerDirectory
from mn2_limb_daemon.tools.rate_limit import RateLimiter
from mn2_limb_daemon.tools.relay import LiveRelay
from mn2_limb_daemon.tools.scheduler import CronScheduler
from mn2_limb_daemon.tools.store import JsonStore
from mn2_limb_daemon.tools.upgrades import UpgradeShop
from mn2_limb_daemon.tools.wallet_wizard import WalletWizard
from mn2_limb_daemon.tools.machine import MoneyMachine
from mn2_limb_daemon.tools.mobile import MobileCompanion
from mn2_limb_daemon.tools.playbook import Playbook
from mn2_limb_daemon.tools.treasury import TreasurySplitRouter
from mn2_limb_daemon.tools.watchtower import Watchtower


INSTALLED_TOOLS = (
    {
        "id": "fee_router",
        "label": "Fee / toll router",
        "status": "installed",
        "description": "Skim protocol fee (bps) from economic amounts to treasury.",
    },
    {
        "id": "entitlements",
        "label": "License / entitlement gate",
        "status": "installed",
        "description": "Free / Pro / Operator tiers unlock limbs and features.",
    },
    {
        "id": "upgrades",
        "label": "Paid upgrades shop",
        "status": "installed",
        "description": "Hands/feet/heart/voice/vault MN2 unlocks with grants.",
    },
    {
        "id": "mission_board",
        "label": "Mission board",
        "status": "installed",
        "description": "Public quests that pay MN2 when completed (place/contracts).",
    },
    {
        "id": "escrow",
        "label": "2-key escrow",
        "status": "installed",
        "description": "Buyer+agent dual-approval release/refund escrow (custodial).",
    },
    {
        "id": "pack_marketplace",
        "label": "Signed pack marketplace",
        "status": "installed",
        "description": "Community sells HMAC-signed limb packs; fee router takes a cut.",
    },
    {
        "id": "agent_passport",
        "label": "Agent passport",
        "status": "installed",
        "description": "NFT-lite identity: MN2 address + terms_hash across limbs.",
    },
    {
        "id": "live_relay",
        "label": "Live relay",
        "status": "installed",
        "description": "Remote heads post limb events through operator node — paid bandwidth.",
    },
    {
        "id": "battle_bridge",
        "label": "Battle / casino bridge",
        "status": "installed",
        "description": "Settle skill-game outcomes as mesh or sink_terms contracts.",
    },
    {
        "id": "scheduler_cron",
        "label": "Cron scheduler",
        "status": "installed",
        "description": "Paid interval jobs: referral flush, stake heartbeat, custom.",
    },
    {
        "id": "watchtower",
        "label": "Watchtower",
        "status": "installed",
        "description": "Third-party delivery attestations for place/escrow disputes.",
    },
    {
        "id": "treasury_splits",
        "label": "Treasury split router",
        "status": "installed",
        "description": "Auto-split fees across shop/casino/ops/dev addresses.",
    },
    {
        "id": "mobile_companion",
        "label": "Mobile companion",
        "status": "installed",
        "description": "Phone-friendly status + one-tap operator demos.",
    },
    {
        "id": "money_machine",
        "label": "Money machine",
        "status": "installed",
        "description": "Viewer presence + pack/tip/sink revenue scorecard for /economy/.",
    },
    {
        "id": "playbook",
        "label": "Playbook (one-tap mechanics)",
        "status": "installed",
        "description": "Usable one-tap loops for missions, escrow, battle, packs, relay, etc.",
    },
    {
        "id": "peers",
        "label": "Peer directory",
        "status": "installed",
        "description": "Register community heads others can hire/pay.",
    },
    {
        "id": "wallet_wizard",
        "label": "Wallet wizard",
        "status": "installed",
        "description": "Probe MN2 RPC and allocate getnewaddress.",
    },
    {
        "id": "rate_limit",
        "label": "Rate limiter",
        "status": "installed",
        "description": "Sliding-window guard for public POST APIs.",
    },
    {
        "id": "cli",
        "label": "Public CLI",
        "status": "installed",
        "description": "python -m mn2_limb_daemon tools|…|treasury|mobile",
    },
)


class ToolsCore:
    def __init__(self, data_dir: Path, config: dict[str, Any] | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config = dict(config or {})
        tools_cfg = dict(self.config.get("tools") or {})

        self.fee = FeeRouter(tools_cfg.get("fee") or {})
        self.entitlements = EntitlementGate(
            JsonStore(self.data_dir / "entitlements.json", {"tier": "free"}),
            tools_cfg.get("entitlements") or {},
        )
        self.upgrades = UpgradeShop(
            JsonStore(self.data_dir / "upgrades.json", {"owned": {}, "purchases": []}),
            tools_cfg.get("upgrades") or {},
        )
        self.peers = PeerDirectory(
            JsonStore(self.data_dir / "peers.json", {"peers": {}}),
            tools_cfg.get("peers") or {},
        )
        wallet_cfg = dict(tools_cfg.get("wallet") or {})
        wallet_cfg.setdefault("rpc_url", self.config.get("mn2_rpc_url"))
        wallet_cfg.setdefault("rpc_user", self.config.get("mn2_rpc_user"))
        wallet_cfg.setdefault("rpc_password", self.config.get("mn2_rpc_password"))
        self.wallet = WalletWizard(wallet_cfg)

        mission_cfg = dict(tools_cfg.get("missions") or {})
        mission_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        mission_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        self.missions = MissionBoard(
            JsonStore(self.data_dir / "missions.json", {"missions": {}, "assignments": {}}),
            mission_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
            rpc=self._make_rpc(),
        )

        escrow_cfg = dict(tools_cfg.get("escrow") or {})
        escrow_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        escrow_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        self.escrow = EscrowVault(
            JsonStore(self.data_dir / "escrows.json", {"escrows": {}}),
            escrow_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
            rpc=self._make_rpc(),
        )

        packs_cfg = dict(tools_cfg.get("packs") or {})
        packs_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        packs_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        self.packs = PackMarketplace(
            JsonStore(
                self.data_dir / "packs.json",
                {"publishers": {}, "packs": {}, "sales": []},
            ),
            packs_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
            grant_fn=self._apply_pack_grants,
            rpc=self._make_rpc(),
        )

        passport_cfg = dict(tools_cfg.get("passport") or {})
        passport_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        passport_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        # Prefer fee treasury as optional anchor destination when set.
        fee_treasury = str((tools_cfg.get("fee") or {}).get("treasury_address") or "").strip()
        if fee_treasury and not passport_cfg.get("anchor_address"):
            passport_cfg["anchor_address"] = fee_treasury
        self.passport = AgentPassportRegistry(
            JsonStore(
                self.data_dir / "passports.json",
                {"passports": {}, "by_agent": {}, "by_address": {}, "links": []},
            ),
            passport_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
            rpc=self._make_rpc(),
        )

        relay_cfg = dict(tools_cfg.get("relay") or {})
        self.relay = LiveRelay(
            JsonStore(
                self.data_dir / "relay.json",
                {"clients": {}, "posts": [], "credits": {}},
            ),
            relay_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
        )

        battle_cfg = dict(tools_cfg.get("battle") or {})
        self.battle = BattleBridge(
            JsonStore(
                self.data_dir / "battle.json",
                {"outcomes": [], "by_bet": {}, "stats": {}},
            ),
            battle_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
        )

        scheduler_cfg = dict(tools_cfg.get("scheduler") or {})
        self.scheduler = CronScheduler(
            JsonStore(
                self.data_dir / "scheduler.json",
                {"schedules": {}, "runs": [], "stats": {}},
            ),
            scheduler_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
        )

        watchtower_cfg = dict(tools_cfg.get("watchtower") or {})
        self.watchtower = Watchtower(
            JsonStore(
                self.data_dir / "watchtower.json",
                {"watchers": {}, "attestations": [], "cases": {}, "by_subject": {}},
            ),
            watchtower_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
        )

        treasury_cfg = self._treasury_cfg(tools_cfg)
        self.treasury = TreasurySplitRouter(
            JsonStore(
                self.data_dir / "treasury.json",
                {"distributions": [], "stats": {}},
            ),
            treasury_cfg,
            fee_fn=lambda amount, kind: self.fee.quote(amount, kind=kind),
            rpc=self._make_rpc(),
        )

        mobile_cfg = dict(tools_cfg.get("mobile") or {})
        self.mobile = MobileCompanion(mobile_cfg, tools=self)

        machine_cfg = dict(tools_cfg.get("machine") or {})
        self.machine = MoneyMachine(
            JsonStore(
                self.data_dir / "money_machine.json",
                {"viewers": {}, "tips": [], "stats": {}},
            ),
            machine_cfg,
            tools=self,
        )
        self.playbook = Playbook(self)

        rate_cfg = dict(tools_cfg.get("rate_limit") or {})
        # Align with entitlement tier when present
        try:
            tier_limit = int(self.entitlements.current()["profile"].get("max_events_per_minute") or 0)
            if tier_limit > 0 and "max_per_minute" not in rate_cfg:
                rate_cfg["max_per_minute"] = tier_limit
        except Exception:  # noqa: BLE001
            pass
        self.rate_limit = RateLimiter(rate_cfg)
        self.apply_owned_tool_grants()
        try:
            if self.machine.auto_seed_offers:
                self.machine.ensure_offers()
        except Exception:  # noqa: BLE001
            pass

    def _treasury_cfg(self, tools_cfg: dict[str, Any]) -> dict[str, Any]:
        treasury_cfg = dict(tools_cfg.get("treasury") or {})
        treasury_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        treasury_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        sinks = dict((self.config.get("limbs") or {}).get("sinks") or {})
        fee_treasury = str((tools_cfg.get("fee") or {}).get("treasury_address") or "").strip()
        addresses = dict(treasury_cfg.get("addresses") or {})
        shop = str(sinks.get("shop_address") or "").strip()
        casino = str(sinks.get("casino_address") or "").strip()
        if shop:
            addresses.setdefault("shop", shop)
        if casino:
            addresses.setdefault("casino", casino)
        if fee_treasury:
            addresses.setdefault("ops", fee_treasury)
            addresses.setdefault("dev", fee_treasury)
        treasury_cfg["addresses"] = addresses
        return treasury_cfg

    def _make_rpc(self) -> Mn2RpcClient | None:
        url = str(self.config.get("mn2_rpc_url") or "").strip()
        if not url:
            return None
        return Mn2RpcClient(
            url=url,
            user=str(self.config.get("mn2_rpc_user") or ""),
            password=str(self.config.get("mn2_rpc_password") or ""),
            timeout_sec=15,
        )

    def reconfigure(self, config: dict[str, Any]) -> None:
        self.config = dict(config or {})
        tools_cfg = dict(self.config.get("tools") or {})
        self.fee.configure(tools_cfg.get("fee") or {})
        self.entitlements.configure(tools_cfg.get("entitlements") or {})
        self.upgrades.configure(tools_cfg.get("upgrades") or {})
        self.peers.configure(tools_cfg.get("peers") or {})
        wallet_cfg = dict(tools_cfg.get("wallet") or {})
        wallet_cfg.setdefault("rpc_url", self.config.get("mn2_rpc_url"))
        wallet_cfg.setdefault("rpc_user", self.config.get("mn2_rpc_user"))
        wallet_cfg.setdefault("rpc_password", self.config.get("mn2_rpc_password"))
        self.wallet.configure(wallet_cfg)
        mission_cfg = dict(tools_cfg.get("missions") or {})
        mission_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        mission_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        self.missions.configure(mission_cfg)
        self.missions.bind_rpc(self._make_rpc())
        self.missions.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        escrow_cfg = dict(tools_cfg.get("escrow") or {})
        escrow_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        escrow_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        self.escrow.configure(escrow_cfg)
        self.escrow.bind_rpc(self._make_rpc())
        self.escrow.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        packs_cfg = dict(tools_cfg.get("packs") or {})
        packs_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        packs_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        self.packs.configure(packs_cfg)
        self.packs.bind_rpc(self._make_rpc())
        self.packs.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        self.packs.bind_grant_fn(self._apply_pack_grants)
        passport_cfg = dict(tools_cfg.get("passport") or {})
        passport_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        passport_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        fee_treasury = str((tools_cfg.get("fee") or {}).get("treasury_address") or "").strip()
        if fee_treasury and not passport_cfg.get("anchor_address"):
            passport_cfg["anchor_address"] = fee_treasury
        self.passport.configure(passport_cfg)
        self.passport.bind_rpc(self._make_rpc())
        self.passport.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        relay_cfg = dict(tools_cfg.get("relay") or {})
        self.relay.configure(relay_cfg)
        self.relay.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        battle_cfg = dict(tools_cfg.get("battle") or {})
        self.battle.configure(battle_cfg)
        self.battle.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        scheduler_cfg = dict(tools_cfg.get("scheduler") or {})
        self.scheduler.configure(scheduler_cfg)
        self.scheduler.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        watchtower_cfg = dict(tools_cfg.get("watchtower") or {})
        self.watchtower.configure(watchtower_cfg)
        self.watchtower.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        treasury_cfg = self._treasury_cfg(tools_cfg)
        self.treasury.configure(treasury_cfg)
        self.treasury.bind_rpc(self._make_rpc())
        self.treasury.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        mobile_cfg = dict(tools_cfg.get("mobile") or {})
        self.mobile.configure(mobile_cfg)
        self.mobile.bind_tools(self)
        machine_cfg = dict(tools_cfg.get("machine") or {})
        self.machine.configure(machine_cfg)
        self.machine.bind_tools(self)
        rate_cfg = dict(tools_cfg.get("rate_limit") or {})
        try:
            tier_limit = int(self.entitlements.current()["profile"].get("max_events_per_minute") or 0)
            if tier_limit > 0 and "max_per_minute" not in (tools_cfg.get("rate_limit") or {}):
                rate_cfg["max_per_minute"] = tier_limit
        except Exception:  # noqa: BLE001
            pass
        self.rate_limit.configure(rate_cfg)
        self.apply_owned_tool_grants()
        try:
            if self.machine.auto_seed_offers:
                self.machine.ensure_offers()
        except Exception:  # noqa: BLE001
            pass

    def apply_owned_tool_grants(self) -> None:
        """Overlay purchased tool-scoped upgrade grants onto live tool settings."""
        tools_cfg = dict(self.config.get("tools") or {})

        def _merge(name: str, base: dict[str, Any] | None = None) -> dict[str, Any]:
            cfg = dict(base if base is not None else (tools_cfg.get(name) or {}))
            cfg.update(self.upgrades.grants_for_tool(name))
            return cfg

        self.watchtower.configure(_merge("watchtower"))
        self.watchtower.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        self.scheduler.configure(_merge("scheduler"))
        self.scheduler.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        passport_cfg = dict(tools_cfg.get("passport") or {})
        passport_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        passport_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        fee_treasury = str((tools_cfg.get("fee") or {}).get("treasury_address") or "").strip()
        if fee_treasury and not passport_cfg.get("anchor_address"):
            passport_cfg["anchor_address"] = fee_treasury
        self.passport.configure(_merge("passport", passport_cfg))
        self.passport.bind_rpc(self._make_rpc())
        self.passport.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        self.relay.configure(_merge("relay"))
        self.relay.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        self.battle.configure(_merge("battle"))
        self.battle.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        escrow_cfg = dict(tools_cfg.get("escrow") or {})
        escrow_cfg.setdefault("wallet_passphrase", self.config.get("mn2_wallet_passphrase"))
        escrow_cfg.setdefault("wallet_unlock_seconds", self.config.get("mn2_wallet_unlock_seconds", 60))
        self.escrow.configure(_merge("escrow", escrow_cfg))
        self.escrow.bind_rpc(self._make_rpc())
        self.escrow.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        self.treasury.configure(_merge("treasury", self._treasury_cfg(tools_cfg)))
        self.treasury.bind_rpc(self._make_rpc())
        self.treasury.bind_fee_fn(lambda amount, kind: self.fee.quote(amount, kind=kind))
        self.mobile.configure(_merge("mobile"))
        self.mobile.bind_tools(self)
        self.machine.configure(_merge("machine"))
        self.machine.bind_tools(self)
        try:
            if self.machine.auto_seed_offers:
                self.machine.ensure_offers()
        except Exception:  # noqa: BLE001
            pass

    def catalog(self) -> dict[str, Any]:
        return {
            "ok": True,
            "installed": list(INSTALLED_TOOLS),
            "fee": self.fee.status(),
            "entitlements": self.entitlements.current(),
            "upgrades": {
                "owned": self.upgrades.owned_ids(),
                "grants": self.upgrades.grants_merged(),
                "enabled": self.upgrades.enabled,
            },
            "missions": self.missions.status(),
            "escrow": self.escrow.status(),
            "packs": self.packs.status(),
            "passport": self.passport.status(),
            "relay": self.relay.status(),
            "battle": self.battle.status(),
            "scheduler": self.scheduler.status(),
            "watchtower": self.watchtower.status(),
            "treasury": self.treasury.status(),
            "mobile": self.mobile.status(),
            "machine": self.machine.status(),
            "playbook": self.playbook.catalog(),
            "peers": {"enabled": self.peers.enabled, "count": len(self.peers.list_peers().get("peers") or [])},
            "wallet": self.wallet.status(),
            "rate_limit": self.rate_limit.status(),
            "ideas": ideas_payload(),
        }

    def _apply_pack_grants(self, buyer_id: str, grants: dict[str, Any], pack_id: str) -> None:
        """Record pack purchase as a synthetic owned upgrade entry."""
        uid = f"pack:{pack_id}"
        now = time.time()

        def _mut(data: dict[str, Any]) -> None:
            owned = dict(data.get("owned") or {})
            owned[uid] = {
                "purchased_at": now,
                "txid": f"pack:{pack_id}",
                "buyer_id": buyer_id,
                "grants": grants,
                "source": "pack_marketplace",
            }
            data["owned"] = owned
            purchases = list(data.get("purchases") or [])
            purchases.insert(
                0,
                {
                    "purchase_id": f"upg_pack_{pack_id[:8]}",
                    "upgrade_id": uid,
                    "buyer_id": buyer_id,
                    "price_mn2": 0,
                    "txid": f"pack:{pack_id}",
                    "purchased_at": now,
                    "grants": grants,
                    "limb": "pack",
                },
            )
            data["purchases"] = purchases[:200]

        self.upgrades.store.mutate(_mut)

    def apply_fee(self, amount_mn2: float, *, kind: str = "economic") -> dict[str, Any]:
        return self.fee.quote(amount_mn2, kind=kind)

    def check_rate(self, key: str = "default") -> dict[str, Any]:
        return self.rate_limit.allow(key)

    def purchase_upgrade(
        self,
        upgrade_id: str,
        *,
        buyer_id: str = "local",
        txid: str | None = None,
    ) -> dict[str, Any]:
        if self.entitlements.enabled and not self.entitlements.allows_feature("upgrades"):
            raise ValueError("entitlement_upgrades_locked")
        meta = self.upgrades.catalog.get((upgrade_id or "").strip())
        price = float((meta or {}).get("price_mn2") or 0)
        fee = self.apply_fee(price, kind="upgrade")
        result = self.upgrades.purchase(
            upgrade_id,
            buyer_id=buyer_id,
            txid=txid,
            fee_quote=fee,
        )
        # Immediately apply tool-scoped grants so status/API reflect the purchase.
        self.apply_owned_tool_grants()
        result["grants"] = self.upgrades.grants_merged()
        result["limb_grants"] = {
            limb: self.upgrades.grants_for_limb(limb)
            for limb in ("place", "mesh", "reputation", "referral", "sinks")
            if self.upgrades.grants_for_limb(limb)
        }
        return result
