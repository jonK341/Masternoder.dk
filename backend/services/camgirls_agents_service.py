"""Camgirls AI agent personas and platform agent tools."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_MODELS_FILE = os.path.join(_ROOT, "data", "camgirls_agent_models.json")

_AGENT_TOOLS = [
    {"action": "catalog", "description": "List performers"},
    {"action": "chat", "description": "Send studio chat message"},
    {"action": "gift", "description": "Send a studio gift"},
    {"action": "tip", "description": "Tip performer MN2"},
    {"action": "unlock", "description": "Unlock performer room"},
    {"action": "fan_club", "description": "Join fan club"},
    {"action": "favorite", "description": "Toggle favorite"},
    {"action": "dance", "description": "Request a dance"},
    {"action": "wheel", "description": "Spin prize wheel"},
    {"action": "private", "description": "Start private timer"},
    {"action": "goal", "description": "Get tip goal status"},
    {"action": "offline_message", "description": "Leave offline message"},
    {"action": "voice_status", "description": "Voice/live status"},
    {"action": "studio_catalog", "description": "Studio gifts and dances"},
    {"action": "age_verify", "description": "Record 18+ age gate"},
    {"action": "history", "description": "Chat history"},
]


def _load_models() -> List[Dict[str, Any]]:
    if not os.path.isfile(_MODELS_FILE):
        return []
    try:
        with open(_MODELS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        rows = data.get("agents") if isinstance(data, dict) else data
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


def list_agent_models() -> List[Dict[str, Any]]:
    return _load_models()


def agent_for_performer(performer_id: str) -> Optional[Dict[str, Any]]:
    for m in _load_models():
        if m.get("performer_id") == performer_id:
            return m
    return None


_TASK_CYCLE = ("creative", "free", "default", "speed")


def ensure_agent_for_performer(performer_id: str, display_name: str = "") -> Dict[str, Any]:
    """Create a studio agent row when a wave performer has none yet."""
    pid = (performer_id or "").strip()
    if not pid:
        return {"success": False, "error": "performer_id_required"}
    existing = agent_for_performer(pid)
    if existing:
        return {"success": True, "created": False, "agent": existing}
    models = _load_models()
    name = (display_name or pid).strip() or pid
    slug = pid.replace("performer_", "", 1) or "studio"
    agent = {
        "agent_id": f"camgirl_agent_{slug}",
        "performer_id": pid,
        "display_name": f"{name} Agent",
        "task_kind": _TASK_CYCLE[len(models) % len(_TASK_CYCLE)],
        "casino_skill_set": ["welcome_host", "gift_recommendation"],
        "description": f"Studio agent for {name}.",
    }
    models.append(agent)
    with open(_MODELS_FILE, "w", encoding="utf-8") as f:
        json.dump({"agents": models}, f, indent=2)
        f.write("\n")
    return {"success": True, "created": True, "agent": agent}


def persona_system_prompt(row: Dict[str, Any]) -> Tuple[str, str]:
    name = row.get("display_name") or row.get("id") or "Performer"
    bio = row.get("bio") or ""
    agent = agent_for_performer(str(row.get("id") or ""))
    task = (agent or {}).get("task_kind") or "default"
    if task not in ("speed", "free", "default", "creative"):
        task = "default"
    system = f"You are {name}, a MasterNoder camgirl studio AI persona. Bio: {bio}"
    return system, task


AGENT_TOOLS = _AGENT_TOOLS


def list_agent_tools() -> List[Dict[str, Any]]:
    return list(AGENT_TOOLS)


_READ_ONLY_ACTIONS = (
    "catalog",
    "studio_catalog",
    "goal",
    "history",
    "voice_status",
    "age_verify",
)


def _as_amount(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def execute_agent_action(action: str, user_id: str, approved: bool = False, **kwargs) -> Dict[str, Any]:
    action = (action or "").strip().lower()
    mutating = action not in _READ_ONLY_ACTIONS
    if mutating and not approved:
        return {"success": False, "error": "mutating_action_requires_approved_true"}
    pid = str(kwargs.get("performer_id") or "")
    if action == "catalog":
        from backend.services.camgirls_service import list_performers_catalog
        return list_performers_catalog(user_id=user_id)
    if action == "chat":
        from backend.services.camgirls_service import chat_with_performer
        return chat_with_performer(user_id, pid, kwargs.get("message", ""))
    if action == "tip":
        from backend.services.camgirls_service import tip_performer
        # The HTTP route passes `amount_mn2`; older callers passed `amount`. Reading only
        # `amount` made every route-driven tip a zero-amount "below_minimum" failure.
        amount = _as_amount(kwargs.get("amount_mn2") or kwargs.get("amount"))
        return tip_performer(user_id, pid, amount)
    if action == "unlock":
        from backend.services.camgirls_service import unlock_performer
        return unlock_performer(user_id, pid)
    if action == "studio_catalog":
        from backend.services.camgirls_studio_service import studio_catalog
        return studio_catalog()
    if action == "goal":
        from backend.services.camgirls_social_service import get_goal_status
        return get_goal_status(pid)
    if action == "history":
        from backend.services.camgirls_service import get_chat_history
        return get_chat_history(user_id, pid)
    if action == "voice_status":
        from backend.services.camgirls_livekit_service import public_status
        return public_status()
    if action == "gift":
        from backend.services.camgirls_studio_service import tip_with_gift
        gift_id = str(kwargs.get("gift_id") or "").strip() or None
        amount = _as_amount(kwargs.get("amount_mn2")) or None
        return tip_with_gift(user_id, pid, gift_id=gift_id, amount_mn2=amount)
    if action == "dance":
        from backend.services.camgirls_studio_service import request_dance
        return request_dance(user_id, pid, str(kwargs.get("dance_id") or ""))
    if action == "fan_club":
        from backend.services.camgirls_social_service import join_fan_club
        return join_fan_club(user_id, pid)
    if action == "favorite":
        from backend.services.camgirls_social_service import toggle_favorite
        return toggle_favorite(user_id, pid)
    if action == "private":
        from backend.services.camgirls_social_service import start_private_show
        return start_private_show(user_id, pid, kwargs.get("minutes") or 5)
    if action == "offline_message":
        from backend.services.camgirls_social_service import send_offline_message
        return send_offline_message(user_id, pid, kwargs.get("message", ""))
    if action in ("age_verify", "wheel"):
        # Age checks need the person's own confirmation and the wheel has no server side yet,
        # so agents get an explicit answer instead of a generic unknown_action.
        return {"success": False, "error": "action_not_available_to_agents", "action": action}
    return {"success": False, "error": f"unknown_action:{action}"}
