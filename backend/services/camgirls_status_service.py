"""
Lightweight camgirls platform status — online/availability without full studio service.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from backend.services.camgirls_agents_service import agent_for_performer
from backend.services.camgirls_livekit_service import public_status as livekit_status
from backend.services.camgirls_media_service import get_performer_media_meta
from backend.services.camgirls_payout_service import list_payout_addresses
from backend.services.mn2_explorer_urls import (
    explorer_address_url,
    explorer_base_url,
    explorer_fallback_base_url,
    explorer_kind,
    explorer_tx_url,
    load_explorer_config,
)

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_NEXT_TODOS_FILE = os.path.join(_ROOT, "data", "camgirls_next_todos.json")
_OPS_STATE_FILE = os.path.join(_ROOT, "data", "camgirls_ops_state.json")

# Studio stack every active AI performer is wired for (UI + API parity).
STUDIO_TECH_FEATURES = [
    "ai_chat",
    "gifts",
    "dances",
    "tip_menu",
    "fan_club",
    "private_timer",
    "wheel",
    "leaderboard",
    "offline_message",
    "favorites",
    "agent_action",
    "mn2_wallet",
    "paypal_checkout",
    "voice_livekit",
]


_EXPLORER_PROBE_TTL_S = 120.0
_explorer_probe_lock = threading.Lock()
_explorer_probe_cache: Dict[str, Any] = {"at": 0.0, "url": "", "ok": None}


def _probe_explorer(base_url: str) -> Optional[bool]:
    """True/False when the explorer host answers or not, None when not probed.

    A 502 from nginx (upstream down) or a refused connection counts as down; any other
    HTTP answer counts as up. The result is cached for two minutes per worker so the
    status call never waits on a dead host more than once in a while.
    """
    if (os.environ.get("CAMGIRLS_EXPLORER_PROBE") or "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    if not base_url.lower().startswith(("http://", "https://")):
        return None
    now = time.time()
    with _explorer_probe_lock:
        cached = _explorer_probe_cache
        if cached["url"] == base_url and now - float(cached["at"]) < _EXPLORER_PROBE_TTL_S:
            return cached["ok"]
    ok: Optional[bool]
    try:
        req = urllib.request.Request(base_url, method="HEAD", headers={"User-Agent": "mn-camgirls-status/1"})
        with urllib.request.urlopen(req, timeout=2.0) as resp:  # nosec - fixed operator-configured URL
            ok = int(resp.status) < 500
    except urllib.error.HTTPError as exc:
        ok = int(exc.code) < 500
    except Exception:
        ok = False
    with _explorer_probe_lock:
        _explorer_probe_cache.update({"at": now, "url": base_url, "ok": ok})
    return ok


def explorer_info() -> Dict[str, Any]:
    """Explorer links for the studio bridge, falling back when the self-hosted one is down.

    camgirls.masternoder.dk proxies to an eiquidus on 127.0.0.1:3000. When that process is
    down every explorer link on the studio opens a 502, so the studio uses the configured
    fallback (chainz) until the host answers again.
    """
    cfg = load_explorer_config()
    base = explorer_base_url(cfg)
    fallback = explorer_fallback_base_url(cfg)
    kind = explorer_kind(cfg)
    healthy = _probe_explorer(base) if kind == "iquidus" else None
    use_fallback = healthy is False and fallback.rstrip("/") != base.rstrip("/")
    active = fallback if use_fallback else base
    active_cfg = {
        "explorer_base_url": active,
        "explorer_kind": "chainz" if "chainz.cryptoid" in active.lower() else "iquidus",
    }
    return {
        "url": active,
        "configured_url": base,
        "fallback_url": fallback,
        "healthy": healthy,
        "degraded": bool(use_fallback),
        "kind": active_cfg["explorer_kind"],
        "address_url": explorer_address_url("{q}", active_cfg),
        "tx_url": explorer_tx_url("{q}", active_cfg),
        "studio_path": "/camgirls/",
        "app_mirror_path": "/app/",
        "nginx_required": False,
    }


def paypal_configured() -> bool:
    return bool(
        (os.environ.get("PAYPAL_CLIENT_ID") or "").strip()
        and (os.environ.get("PAYPAL_CLIENT_SECRET") or "").strip()
    )


def _read_ops_state_file() -> Dict[str, Any]:
    if not os.path.isfile(_OPS_STATE_FILE):
        return {}
    try:
        with open(_OPS_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _roster_scale_snapshot(performer_count: int) -> Dict[str, Any]:
    ops = _read_ops_state_file()
    target = int(ops.get("roster_target") or 250)
    waves = ops.get("waves") if isinstance(ops.get("waves"), list) else []
    next_milestone = int(ops.get("next_milestone") or 50)
    return {
        "target": target,
        "current": performer_count,
        "remaining": max(0, target - performer_count),
        "progress_pct": round(min(100.0, (performer_count / target) * 100.0), 1) if target else 0.0,
        "next_milestone": next_milestone,
        "milestone_reached": performer_count >= next_milestone,
        "waves": waves,
        "scale_paused": bool(ops.get("scale_paused")),
        "scale_pause_reason": ops.get("scale_pause_reason"),
    }


def _read_next_todos_file() -> Dict[str, Any]:
    if not os.path.isfile(_NEXT_TODOS_FILE):
        return {}
    try:
        with open(_NEXT_TODOS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _next_todos_by_category(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    categories = data.get("categories")
    if not isinstance(categories, list):
        return []
    out: List[Dict[str, Any]] = []
    for cat in categories:
        if not isinstance(cat, dict):
            continue
        items = cat.get("items")
        if not isinstance(items, list):
            items = []
        out.append(
            {
                "id": str(cat.get("id") or ""),
                "title": str(cat.get("title") or ""),
                "description": str(cat.get("description") or ""),
                "items": [i for i in items if isinstance(i, dict)],
            }
        )
    return out


def _flatten_next_todos(categories: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    flat: List[Dict[str, Any]] = []
    for cat in categories:
        for item in cat.get("items") or []:
            if isinstance(item, dict):
                flat.append(item)
    return flat


def _load_next_todos() -> List[Dict[str, Any]]:
    data = _read_next_todos_file()
    categories = _next_todos_by_category(data)
    if categories:
        return _flatten_next_todos(categories)
    items = data.get("items")
    if isinstance(items, list):
        return [i for i in items if isinstance(i, dict)]
    return []


def studio_tech_for_performer(
    performer_row: Dict[str, Any],
    *,
    livekit: Dict[str, Any],
    paypal_on: bool,
) -> Dict[str, Any]:
    pid = str(performer_row.get("id") or "")
    agent = agent_for_performer(pid) or {}
    voice_mode = "live" if livekit.get("configured") else "stub"
    features = list(STUDIO_TECH_FEATURES)
    if not paypal_on:
        features = [f for f in features if f != "paypal_checkout"]
    return {
        "ai_enabled": bool(performer_row.get("ai_enabled", True)),
        "studio_available": bool(performer_row.get("ai_enabled", True)),
        "online": True,
        "voice_mode": voice_mode,
        "payments": ["mn2"] + (["paypal"] if paypal_on else []),
        "features": features,
        "agent_id": agent.get("agent_id"),
        "agent_display_name": agent.get("display_name"),
        "task_kind": agent.get("task_kind") or "default",
        "casino_skill_set": agent.get("casino_skill_set") or [],
    }


def _performers_paths() -> List[str]:
    return [
        os.path.join(_ROOT, "data", "camgirls_performers_production.json"),
        os.path.join(_ROOT, "data", "camgirls_performers.json"),
    ]


def _load_performers() -> List[Dict[str, Any]]:
    for path in _performers_paths():
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [p for p in data if isinstance(p, dict)]
            if isinstance(data, dict):
                rows = data.get("performers")
                if isinstance(rows, list):
                    return [p for p in rows if isinstance(p, dict)]
        except Exception:
            continue
    return []


def roster_milestone(minimum: int) -> Dict[str, Any]:
    """Local catalog check for the 50 / 100 / 250 roster verify todos."""
    try:
        floor = max(1, int(minimum))
    except (TypeError, ValueError):
        floor = 15
    performers = _load_performers()
    missing_media: List[str] = []
    missing_agent: List[str] = []
    for row in performers:
        pid = str(row.get("id") or "")
        if not pid:
            continue
        if not agent_for_performer(pid):
            missing_agent.append(pid)
        meta = get_performer_media_meta(pid)
        if not meta or not meta.get("slug"):
            missing_media.append(pid)
    payout_ids = {
        str(row.get("performer_id") or "")
        for row in (list_payout_addresses().get("performers") or [])
        if isinstance(row, dict) and row.get("payout_address")
    }
    performer_ids = [str(row.get("id") or "") for row in performers if row.get("id")]
    missing_payout = [pid for pid in performer_ids if pid not in payout_ids]
    count = len(performer_ids)
    ok = count >= floor and not missing_media and not missing_agent
    return {
        "success": True,
        "ok": ok,
        "minimum": floor,
        "performers": count,
        "agents_linked": count - len(missing_agent),
        "media_ready": count - len(missing_media),
        "payout_addresses": count - len(missing_payout),
        "missing_media": missing_media[:12],
        "missing_agent": missing_agent[:12],
        "missing_payout": missing_payout[:12],
    }


def platform_status(compact: bool = False) -> Dict[str, Any]:
    """
    AI performers are always available for chat/studio; voice is live only when LiveKit is configured.
    """
    livekit = livekit_status()
    performers: List[Dict[str, Any]] = []

    try:
        from backend.services.camgirls_service import list_performers_catalog

        cat = list_performers_catalog(user_id="default_user", lite=True)
        performers = cat.get("performers") if isinstance(cat.get("performers"), list) else []
    except Exception:
        performers = _load_performers()

    paypal_on = paypal_configured()
    try:
        from backend.services.camgirls_studio_service import studio_catalog

        cat = studio_catalog()
        program_features = (
            cat.get("standard_program_features")
            if cat.get("success")
            else ["tip_menu", "gifts", "dances", "fan_club", "private_timer", "wheel", "voice_stub"]
        )
    except Exception:
        program_features = list(STUDIO_TECH_FEATURES)

    roster: List[Dict[str, Any]] = []
    for p in performers:
        pid = str(p.get("id") or "")
        tech = studio_tech_for_performer(p, livekit=livekit, paypal_on=paypal_on)
        roster.append(
            {
                "id": pid,
                "display_name": p.get("display_name") or pid,
                "avatar_url": p.get("avatar_url"),
                "tagline": p.get("tagline"),
                **tech,
            }
        )

    agents_linked = sum(1 for r in roster if r.get("agent_id"))
    todos_data = _read_next_todos_file()
    next_todos_by_category = _next_todos_by_category(todos_data)
    next_todos = (
        _flatten_next_todos(next_todos_by_category)
        if next_todos_by_category
        else _load_next_todos()
    )

    try:
        from backend.services.camgirls_catalog_db_service import catalog_source_label

        catalog_source = catalog_source_label()
    except Exception:
        catalog_source = "json"

    scale = _roster_scale_snapshot(len(roster))
    return {
        "success": True,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "catalog_source": catalog_source,
        "explorer": explorer_info(),
        "studio_mode": "ai_always_on",
        "roster_scale": scale,
        "performers_count": len(roster),
        "performers_online": len(roster),
        "agents_linked": agents_linked,
        "voice_live": bool(livekit.get("configured")),
        "paypal_configured": paypal_on,
        "livekit": livekit,
        "studio_program_features": program_features,
        "platform_tech": {
            "payments": ["mn2"] + (["paypal"] if paypal_on else []),
            "features": roster[0].get("features") if roster else STUDIO_TECH_FEATURES,
            "agent_tools": "/api/camgirls/agent-tools",
            "agent_action": "/api/camgirls/agent-action",
        },
        "performers": [] if compact else roster,
        "next_todos": [] if (compact and next_todos_by_category) else next_todos,
        "next_todos_by_category": next_todos_by_category,
        "compact": bool(compact),
        "note": (
            "Performers are AI studio personas — chat, gifts, and dances work 24/7. "
            + (
                "PayPal checkout active for unlock, tip, and gift."
                if paypal_on
                else "PayPal env not set — MN2-only checkout."
            )
            + " "
            + (
                "Voice is live via LiveKit."
                if livekit.get("configured")
                else "Voice preview until LIVEKIT_* is configured."
            )
        ),
    }
