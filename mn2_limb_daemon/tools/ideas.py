"""Top next-tool ideas for the MN2 limb daemon (product backlog)."""

from __future__ import annotations

from typing import Any

# Ranked ideas — exposed via GET /api/tools/ideas
TOP_TOOL_IDEAS: list[dict[str, Any]] = [
    {
        "rank": 1,
        "id": "mission_board",
        "title": "Mission board",
        "why": "Public quests that pay MN2 when completed — turns free users into real economic actors.",
        "fits": ["place", "contracts"],
        "status": "installed",
        "api": "/api/tools/missions",
    },
    {
        "rank": 2,
        "id": "multisig_escrow",
        "title": "2-key escrow tool",
        "why": "Buyer + agent addresses with release/refund paths — biggest trust upgrade without OP_RETURN.",
        "fits": ["place", "contracts", "onchain"],
        "status": "installed",
        "api": "/api/tools/escrow",
        "model": "dual_approval_custodial + optional createmultisig 2-of-2 commitment",
    },
    {
        "rank": 3,
        "id": "pack_marketplace",
        "title": "Signed limb pack marketplace",
        "why": "People sell upgrade packs; your fee router takes a cut — community growth engine.",
        "fits": ["upgrades", "fee_router", "peers"],
        "status": "installed",
        "api": "/api/tools/packs",
        "signing": "hmac-sha256",
    },
    {
        "rank": 4,
        "id": "agent_passport",
        "title": "Agent passport NFT-lite",
        "why": "On-chain address + terms_hash identity card used across mesh/place/reputation.",
        "fits": ["reputation", "contracts"],
        "status": "installed",
        "api": "/api/tools/passport",
    },
    {
        "rank": 5,
        "id": "live_relay",
        "title": "Public relay with paid bandwidth",
        "why": "Let remote heads post events through your operator node — monetize ops.",
        "fits": ["fee_router", "rate_limit", "peers"],
        "status": "installed",
        "api": "/api/tools/relay",
    },
    {
        "rank": 6,
        "id": "battle_bridge",
        "title": "Battle / casino outcome bridge",
        "why": "Settle skill-game outcomes as mesh or sink_terms contracts — fun + volume.",
        "fits": ["sinks", "mesh", "contracts"],
        "status": "installed",
        "api": "/api/tools/battle",
    },
    {
        "rank": 7,
        "id": "scheduler_cron",
        "title": "Cron missions",
        "why": "Time-boxed auto jobs (daily stake top-up, weekly referral flush) as paid schedules.",
        "fits": ["upgrades", "referral", "reputation"],
        "status": "installed",
        "api": "/api/tools/scheduler",
    },
    {
        "rank": 8,
        "id": "watchtower",
        "title": "Watchtower + dispute evidence",
        "why": "Third-party observers attest job delivery; improves place dispute quality.",
        "fits": ["place", "peers", "contracts"],
        "status": "installed",
        "api": "/api/tools/watchtower",
    },
    {
        "rank": 9,
        "id": "treasury_splits",
        "title": "Treasury split router",
        "why": "Auto-split fees across shop/casino/ops/dev addresses — transparent house books.",
        "fits": ["fee_router", "sinks"],
        "status": "installed",
        "api": "/api/tools/treasury",
    },
    {
        "rank": 10,
        "id": "mobile_companion",
        "title": "Mobile companion CLI/TUI",
        "why": "Phone-friendly status + one-tap demo txs for community operators.",
        "fits": ["cli", "wallet_wizard"],
        "status": "installed",
        "api": "/api/tools/mobile",
    },
]


def ideas_payload() -> dict[str, Any]:
    return {
        "ok": True,
        "count": len(TOP_TOOL_IDEAS),
        "ideas": TOP_TOOL_IDEAS,
        "note": "Backlog only — install order should follow rank unless a monetization need jumps the queue.",
    }
