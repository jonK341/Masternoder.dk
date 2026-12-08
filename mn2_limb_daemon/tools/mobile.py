"""Mobile companion — compact status + one-tap operator actions.

Phone-friendly snapshot of head/tools health and quick demo txs for community
operators (wallet probe, fee quote, treasury quote, mission list, cron due).
"""

from __future__ import annotations

import time
from typing import Any, Callable

from mn2_limb_daemon.tools.ideas import ideas_payload


ActionFn = Callable[[], dict[str, Any]]


class MobileCompanion:
    def __init__(
        self,
        settings: dict[str, Any] | None = None,
        *,
        tools: Any | None = None,
    ) -> None:
        self.tools = tools
        self.configure(settings or {})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.default_demo_amount = float(settings.get("default_demo_amount") or 0.05)

    def bind_tools(self, tools: Any) -> None:
        self.tools = tools

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "default_demo_amount": self.default_demo_amount,
            "actions": sorted(self.action_catalog().keys()),
            "note": "Phone-friendly status + one-tap operator demos.",
        }

    def action_catalog(self) -> dict[str, str]:
        catalog = {
            "snapshot": "Compact head/tools snapshot",
            "wallet_probe": "Probe MN2 RPC wallet",
            "fee_quote": "Quote protocol fee on demo amount",
            "treasury_quote": "Quote treasury split on demo amount",
            "missions": "List mission board",
            "cron_due": "Run due cron schedules",
            "passport_list": "List active passports",
            "relay_status": "Relay bandwidth status",
            "battle_status": "Battle bridge status",
            "watchtower_status": "Watchtower status",
            "ideas": "Top tool ideas backlog",
            # Usable money loops (delegated to playbook)
            "mission_earn": "Claim→submit→pay a welcome mission",
            "escrow_round": "Full escrow open→fund→release",
            "battle_house": "Settle a house battle bet",
            "pack_buy": "Buy cheapest signed pack",
            "play_tour": "Run playbook money-loop tour",
        }
        return catalog

    def snapshot(self) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("mobile_companion_disabled")
        tools = self.tools
        if tools is None:
            raise ValueError("tools_unbound")
        cat = tools.catalog()
        installed = [t.get("id") for t in (cat.get("installed") or [])]
        return {
            "ok": True,
            "ts": time.time(),
            "installed_count": len(installed),
            "installed": installed,
            "fee": cat.get("fee"),
            "entitlements": {
                "tier": (cat.get("entitlements") or {}).get("tier"),
            },
            "missions": cat.get("missions"),
            "escrow": cat.get("escrow"),
            "packs": cat.get("packs"),
            "passport": cat.get("passport"),
            "relay": cat.get("relay"),
            "battle": cat.get("battle"),
            "scheduler": cat.get("scheduler"),
            "watchtower": cat.get("watchtower"),
            "treasury": cat.get("treasury"),
            "wallet": cat.get("wallet"),
            "rate_limit": cat.get("rate_limit"),
            "peers": cat.get("peers"),
            "mobile": self.status(),
        }

    def run_action(self, action: str, *, amount_mn2: float | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("mobile_companion_disabled")
        tools = self.tools
        if tools is None:
            raise ValueError("tools_unbound")
        act = (action or "").strip().lower() or "snapshot"
        amt = float(amount_mn2) if amount_mn2 is not None else self.default_demo_amount

        if act == "snapshot":
            return self.snapshot()
        if act == "wallet_probe":
            return {"ok": True, "action": act, "result": tools.wallet.probe()}
        if act == "fee_quote":
            return {"ok": True, "action": act, "result": tools.apply_fee(amt, kind="economic")}
        if act == "treasury_quote":
            return {"ok": True, "action": act, "result": tools.treasury.quote(amt, kind="fee")}
        if act == "missions":
            return {"ok": True, "action": act, "result": tools.missions.list_board()}
        if act == "cron_due":
            return {"ok": True, "action": act, "result": tools.scheduler.run_due()}
        if act == "passport_list":
            return {"ok": True, "action": act, "result": tools.passport.list_passports()}
        if act == "relay_status":
            return {"ok": True, "action": act, "result": tools.relay.status()}
        if act == "battle_status":
            return {"ok": True, "action": act, "result": tools.battle.status()}
        if act == "watchtower_status":
            return {"ok": True, "action": act, "result": tools.watchtower.status()}
        if act == "ideas":
            return {"ok": True, "action": act, "result": ideas_payload()}
        # Delegate usable money loops to the shared playbook.
        play_map = {
            "mission_earn": "mission_earn",
            "escrow_round": "escrow_round",
            "battle_house": "battle_house",
            "pack_buy": "pack_buy",
            "play_tour": "tour",
        }
        if act in play_map and getattr(tools, "playbook", None) is not None:
            return {
                "ok": True,
                "action": act,
                "result": tools.playbook.run(play_map[act], player_id="mobile"),
            }
        raise ValueError(f"action_not_allowed:{act}")

    def tui_text(self) -> str:
        snap = self.snapshot()
        missions = snap.get("missions") or {}
        escrow = snap.get("escrow") or {}
        passport = snap.get("passport") or {}
        relay = snap.get("relay") or {}
        battle = snap.get("battle") or {}
        scheduler = snap.get("scheduler") or {}
        watchtower = snap.get("watchtower") or {}
        treasury = snap.get("treasury") or {}
        wallet = snap.get("wallet") or {}
        lines = [
            "MN2 Limb Mobile Companion",
            f"installed: {snap.get('installed_count')} tools",
            f"tier: {(snap.get('entitlements') or {}).get('tier')}",
            f"missions: {missions.get('mission_count')} open_asg={missions.get('open_assignments')}",
            f"escrow: total={escrow.get('total')} counts={escrow.get('counts')}",
            f"passport active: {passport.get('active')}/{passport.get('total')}",
            f"relay posts: {relay.get('posts')} clients={relay.get('clients')}",
            f"battle vol: {battle.get('volume_mn2')} outcomes={battle.get('outcomes')}",
            f"cron active: {scheduler.get('active')}/{scheduler.get('schedules')}",
            f"watchtower atts: {watchtower.get('attestations')} cases={watchtower.get('cases')}",
            f"treasury vol: {treasury.get('volume_mn2')} recipients={treasury.get('recipients')}",
            f"wallet rpc_ok: {wallet.get('rpc_ok')} bal={wallet.get('wallet_balance')}",
            "",
            "actions: " + ", ".join(sorted(self.action_catalog().keys())),
        ]
        return "\n".join(str(x) for x in lines)
