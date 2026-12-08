"""
Vital mechanics of the MN2 Limb Daemon.

These are server-side automatic systems controlled by the head (127.0.0.1).
They are intentionally isolated from MasterNoder.dk front pages — the website
may later call head APIs, but the mechanics live here and can run unattended
on the webserver via auto_tick + limb enable flags.
"""

from __future__ import annotations

from typing import Any

# Feature map → daemon mechanic (limb or head module).
MECHANICS: dict[str, dict[str, Any]] = {
    "job_marketplace": {
        "limb": "place",
        "feature": "Agent job marketplace",
        "automatic": True,
        "description": "Users/agents post jobs; escrow + settle on completion.",
    },
    "agent_service_mesh": {
        "limb": "mesh",
        "feature": "Agent-to-agent service mesh",
        "automatic": True,
        "description": "Caller agents pay provider agents per work unit.",
    },
    "escrow_milestones": {
        "limb": "place",
        "feature": "Escrow + milestones + dispute",
        "automatic": True,
        "description": "Lock MN2, milestone release, dispute → release/refund.",
    },
    "reputation_staking": {
        "limb": "reputation",
        "feature": "Staking for capacity / reputation",
        "automatic": True,
        "description": "Stake/unstake/slash MN2 for capacity and ranking.",
    },
    "referral_affiliate": {
        "limb": "referral",
        "feature": "Referral / affiliate on-chain pay",
        "automatic": True,
        "description": "Commission when invitee buys MN2 or completes paid work.",
    },
    "shop_casino_sinks": {
        "limb": "sinks",
        "feature": "Shop + casino sinks",
        "automatic": False,
        "description": "Real shop/casino MN2 spends into treasury addresses.",
    },
    "network_health": {
        "limb": None,
        "module": "head.health",
        "feature": "Transparent network health",
        "automatic": True,
        "description": "Typed meaningful tx counts; dust filtered; no wash volume.",
    },
}


def mechanics_catalog() -> dict[str, Any]:
    return {
        "isolation": "daemon_only",
        "control_plane": "head@127.0.0.1",
        "website_front_pages": "not_coupled",
        "mechanics": MECHANICS,
        "contracts": {
            "enabled": True,
            "kinds": ["job", "service", "bond", "commission", "sink_terms"],
            "onchain": {
                "modes": ["settlement", "escrow", "anchor"],
                "op_return": False,
                "note": (
                    "MN2 RPC has no OP_RETURN data outs; contracts bind via terms_hash "
                    "+ settlement txid (or escrow address / optional dust anchor)."
                ),
            },
            "note": (
                "Limb contracts are durable agreements linked to settlements: "
                "job↔place, service↔mesh, bond↔reputation, commission↔referral, "
                "sink_terms↔sinks. See GET /api/contracts."
            ),
        },
        "tools": {
            "installed": [
                "fee_router",
                "entitlements",
                "upgrades",
                "mission_board",
                "escrow",
                "pack_marketplace",
                "agent_passport",
                "live_relay",
                "battle_bridge",
                "scheduler_cron",
                "watchtower",
                "treasury_splits",
                "money_machine",
                "playbook",
                "peers",
                "wallet_wizard",
                "rate_limit",
                "cli",
            ],
            "api": "/api/tools",
            "play": "/api/tools/play",
            "missions": "/api/tools/missions",
            "escrow": "/api/tools/escrow",
            "packs": "/api/tools/packs",
            "passport": "/api/tools/passport",
            "relay": "/api/tools/relay",
            "battle": "/api/tools/battle",
            "scheduler": "/api/tools/scheduler",
            "watchtower": "/api/tools/watchtower",
            "treasury": "/api/tools/treasury",
            "cli": "python -m mn2_limb_daemon play|machine|missions|…",
            "note": "Use `play` one-tap loops for missions/escrow/battle/packs/relay; money machine for /economy/.",
        },
        "note": (
            "Enable limbs in config and set auto_tick=true on the server so "
            "the head runs mechanics unattended. Front pages stay separate."
        ),
    }
