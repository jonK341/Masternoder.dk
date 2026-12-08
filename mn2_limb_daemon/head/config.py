"""Load / save daemon controller config."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

try:
    from dotenv import dotenv_values as _dotenv_values
except ImportError:  # pragma: no cover - optional at runtime
    _dotenv_values = None

DEFAULT_CONFIG: dict[str, Any] = {
    "bind_host": "127.0.0.1",
    "bind_port": 8765,
    "tick_interval_seconds": 20,
    "auto_tick": True,
    "auto_progress": True,
    "persist_events": True,
    "ops_secret": "",
    "mn2_rpc_url": "http://127.0.0.1:9332",
    "mn2_rpc_user": "",
    "mn2_rpc_password": "",
    "mn2_wallet_passphrase": "",
    "mn2_wallet_unlock_seconds": 60,
    "limbs": {
        "place": {
            "enabled": True,
            "mode": "onchain",
            "max_jobs_per_tick": 1,
            "auto_settle": True,
            "auto_progress": True,
            "auto_amount_mn2": 0.1,
            "self_fund": True,
        },
        "mesh": {
            "enabled": True,
            "mode": "onchain",
            "max_calls_per_tick": 1,
            "auto_pay": True,
            "auto_progress": True,
            "auto_amount_mn2": 0.05,
        },
        "reputation": {
            "enabled": True,
            "mode": "onchain",
            "min_stake_mn2": 1.0,
            "capacity_per_mn2": 1,
            "auto_confirm_stakes": True,
            "auto_progress": True,
            "auto_amount_mn2": 1.0,
        },
        "referral": {
            "enabled": True,
            "mode": "onchain",
            "default_commission_mn2": 0.5,
            "auto_pay": True,
            "auto_progress": True,
            "auto_amount_mn2": 0.05,
            "max_pays_per_tick": 1,
        },
        "sinks": {
            "enabled": True,
            "mode": "onchain",
            "auto_progress": True,
            "auto_amount_mn2": 0.05,
            "shop_address": "",
            "casino_address": "",
        },
    },
    "health": {
        "dust_mn2": 0.0001,
    },
    "rpc_watchdog": {
        "enabled": True,
        "fail_threshold": 3,
        "cooldown_seconds": 120,
        "recovery_cmd": "",
        "note": "After N consecutive RPC failures (e.g. Work queue depth exceeded), optionally run recovery_cmd once per cooldown.",
    },
    "contracts": {
        "enabled": True,
        "auto_open_on_ingest": True,
        "onchain": {
            "enabled": True,
            "mode": "settlement",
            "anchor_amount_mn2": 0.0001,
            "note": (
                "MN2 has no OP_RETURN; settlement txid + terms_hash is the on-chain proof. "
                "Optional escrow allocates getnewaddress; optional anchor dusts treasury."
            ),
        },
        "note": "Limb contracts: durable job/service/bond/commission/sink_terms agreements linked to economic events.",
    },
    "tools": {
        "fee": {
            "enabled": True,
            "fee_bps": 100,
            "min_fee_mn2": 0.001,
            "max_fee_mn2": 1.0,
            "treasury_address": "",
            "free_kinds": ["dry_run", "health"],
        },
        "entitlements": {
            "enabled": True,
            "default_tier": "free",
            "owner_id": "local",
        },
        "upgrades": {
            "enabled": True,
            "pay_mode": "ledger",
        },
        "missions": {
            "enabled": True,
            "pay_mode": "ledger",
            "auto_pay_on_approve": True,
            "require_pay_address": True,
        },
        "escrow": {
            "enabled": True,
            "pay_mode": "ledger",
            "require_both_approvals": True,
            "allow_operator_force": True,
            "try_multisig": True,
        },
        "packs": {
            "enabled": True,
            "pay_mode": "ledger",
            "require_signature": True,
        },
        "passport": {
            "enabled": True,
            "issue_fee_mn2": 0.0,
            "anchor_on_issue": False,
            "anchor_amount_mn2": 0.0001,
            "issuer": "mn2_limb_daemon",
        },
        "relay": {
            "enabled": True,
            "pay_mode": "ledger",
            "price_per_event_mn2": 0.001,
            "price_per_kb_mn2": 0.0005,
            "max_posts_per_minute": 20,
            "max_payload_bytes": 65536,
            "require_secret": True,
            "operator_id": "operator",
        },
        "battle": {
            "enabled": True,
            "default_route": "auto",
            "house_id": "casino_house",
            "min_bet_mn2": 0.0,
            "pay_mode": "ledger",
            "forward_to_limbs": True,
        },
        "scheduler": {
            "enabled": True,
            "run_on_tick": True,
            "seed_defaults": True,
            "create_fee_mn2": 0.01,
            "max_schedules": 100,
        },
        "watchtower": {
            "enabled": True,
            "attest_fee_mn2": 0.001,
            "require_secret": True,
            "min_attestations_for_recommend": 1,
        },
        "treasury": {
            "enabled": True,
            "pay_mode": "ledger",
            "min_amount_mn2": 0.001,
            "recipients": [
                {"id": "shop", "label": "Shop treasury", "weight": 40},
                {"id": "casino", "label": "Casino treasury", "weight": 30},
                {"id": "ops", "label": "Ops", "weight": 20},
                {"id": "dev", "label": "Dev", "weight": 10},
            ],
        },
        "mobile": {
            "enabled": True,
            "default_demo_amount": 0.05,
        },
        "machine": {
            "enabled": True,
            "viewer_ttl_sec": 90,
            "tip_min_mn2": 0.01,
            "public_page": "/economy/",
            "auto_seed_offers": True,
        },
        "peers": {
            "enabled": True,
            "max_peers": 200,
        },
        "wallet": {
            "enabled": True,
        },
        "rate_limit": {
            "enabled": True,
            "max_per_minute": 30,
            "window_seconds": 60,
        },
    },
    "policy": {
        "only_real_economic_events": True,
        "forbid_circular_wash": True,
        "max_events_per_minute": 25,
        "note": (
            "Head counts only meaningful economic events from daemon mechanics "
            "(jobs, mesh, stake, referral, shop/casino sinks) — never wash volume."
        ),
    },
}


def default_config_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config.json"


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _load_dotenv_map() -> dict[str, str]:
    """Read repo .env into a flat string map."""
    env_path = repo_root() / ".env"
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    if _dotenv_values is not None:
        raw = _dotenv_values(env_path)
        for key, value in raw.items():
            if key and value is not None:
                values[str(key)] = str(value)
        return values
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _load_sidecar_rpc_env() -> dict[str, str]:
    """Optional mn2_limb_daemon/.rpc.env (gitignored) overrides repo .env for local wallet RPC."""
    side = Path(__file__).resolve().parent.parent / ".rpc.env"
    values: dict[str, str] = {}
    if not side.is_file():
        return values
    for line in side.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def apply_env_overrides(config: dict[str, Any]) -> dict[str, Any]:
    """Apply RPC secrets from process env / sidecar / .env.

    Priority: process env → sidecar `.rpc.env` → repo `.env` → config file.
    Env always wins when set so stale placeholder rpcuser/rpcpassword in
    config.server.json cannot block live wallet access.
    """
    dotenv_map = _load_dotenv_map()
    sidecar = _load_sidecar_rpc_env()

    def pick(name: str) -> str:
        return (
            os.environ.get(name)
            or sidecar.get(name)
            or dotenv_map.get(name)
            or ""
        ).strip()

    url = pick("MN2_RPC_URL")
    if url:
        config["mn2_rpc_url"] = url
    elif not (config.get("mn2_rpc_url") or "").strip():
        config["mn2_rpc_url"] = "http://127.0.0.1:17645"

    user = pick("MN2_RPC_USER")
    if user:
        config["mn2_rpc_user"] = user

    password = pick("MN2_RPC_PASSWORD")
    if password:
        config["mn2_rpc_password"] = password

    passphrase = pick("MN2_WALLET_PASSPHRASE") or pick("MN2_WALLET_PASSWORD")
    if passphrase or not (config.get("mn2_wallet_passphrase") or "").strip():
        if passphrase:
            config["mn2_wallet_passphrase"] = passphrase
    return config


def load_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or default_config_path()
    merged = deepcopy(DEFAULT_CONFIG)
    if cfg_path.is_file():
        with cfg_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        _deep_update(merged, data)
    return apply_env_overrides(merged)


def save_config(config: dict[str, Any], path: Path | None = None) -> Path:
    cfg_path = path or default_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with cfg_path.open("w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2)
        fh.write("\n")
    return cfg_path


def _deep_update(base: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value
