"""Rights and law paragraphs, reading progress, and discussion groups."""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from backend.services.unified_points_database import unified_points_db

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STORE_PATH = os.path.join(BASE_DIR, "data", "rights_law_store.json")
_LOCK = threading.Lock()

PARAGRAPHS: Dict[str, Dict[str, Any]] = {
    "privacy": {
        "title": "Data Protection Rights",
        "paragraphs": [
            {
                "id": "privacy-account",
                "title": "Account data stays yours",
                "content": "Your profile, wallet balance, and play history belong to your account. You can review them on Profile and request a correction when something is wrong.",
                "points_value": 10,
            },
            {
                "id": "privacy-minimal",
                "title": "Collect only what play needs",
                "content": "MasterNoder uses account, session, and gameplay signals to run the site. Optional features stay off until you open them.",
                "points_value": 10,
            },
            {
                "id": "privacy-local",
                "title": "Local device data",
                "content": "The browser may keep a local user id so progress can resume. Clearing site data signs that local session out of saved progress.",
                "points_value": 10,
            },
            {
                "id": "privacy-share",
                "title": "No surprise sharing",
                "content": "Public pages show only what you publish: posts, chat, leaderboard names, and explorer addresses you look up.",
                "points_value": 10,
            },
        ],
    },
    "ip": {
        "title": "Intellectual Property Rights",
        "paragraphs": [
            {
                "id": "ip-uploads",
                "title": "You keep rights to your uploads",
                "content": "Videos, images, and text you upload stay yours. Uploading grants the site a license to host and display that work for the feature you used.",
                "points_value": 12,
            },
            {
                "id": "ip-generated",
                "title": "Generated clips",
                "content": "Clips you generate are stored for your account. Do not present another person's work as your own prompt source.",
                "points_value": 12,
            },
            {
                "id": "ip-respect",
                "title": "Respect other creators",
                "content": "Do not upload music, footage, or art you do not have permission to use. Reported copies can be removed from Gallery and Social.",
                "points_value": 12,
            },
            {
                "id": "ip-brand",
                "title": "Site marks",
                "content": "MasterNoder names and logos identify the platform. Fan use is fine; impersonating the official site is not.",
                "points_value": 12,
            },
        ],
    },
    "rights": {
        "title": "User Rights",
        "paragraphs": [
            {
                "id": "rights-fair-play",
                "title": "Fair play",
                "content": "Battles, quests, and casino rounds use the published rules for that mode. Exploits that mint points or MN2 outside those rules can be reversed.",
                "points_value": 10,
            },
            {
                "id": "rights-wallet",
                "title": "Wallet control",
                "content": "Site MN2 is an in-app balance. Deposit and withdraw tools live on Profile. Keep recovery details private.",
                "points_value": 10,
            },
            {
                "id": "rights-speech",
                "title": "Speak and report",
                "content": "You can post, chat, and report abuse. Harassment, scams, and illegal content are removed.",
                "points_value": 10,
            },
            {
                "id": "rights-leave",
                "title": "Leave anytime",
                "content": "You can stop using the site and ask for account help through Profile security tools.",
                "points_value": 10,
            },
        ],
    },
    "content": {
        "title": "Content Rights",
        "paragraphs": [
            {
                "id": "content-public",
                "title": "Public posts",
                "content": "A public post or gallery item can be viewed by other players. Unpublish or delete when you no longer want it shown.",
                "points_value": 8,
            },
            {
                "id": "content-moderation",
                "title": "Moderation",
                "content": "The platform may hide content that breaks the rules. You can still appeal through support channels.",
                "points_value": 8,
            },
            {
                "id": "content-age",
                "title": "Age and sensitive media",
                "content": "Do not post sexual content involving minors or non-consensual intimate media. Those posts are removed and can lock the account.",
                "points_value": 8,
            },
            {
                "id": "content-credit",
                "title": "Credit sources",
                "content": "When you remix or quote someone, credit the source in the post or clip description.",
                "points_value": 8,
            },
        ],
    },
    "platform": {
        "title": "Platform Rights",
        "paragraphs": [
            {
                "id": "platform-availability",
                "title": "Service availability",
                "content": "Features can pause for maintenance, chain sync, or provider outages. Balances stay recorded while a page is offline.",
                "points_value": 8,
            },
            {
                "id": "platform-rules",
                "title": "Rule changes",
                "content": "Reward rates and shop prices can change. The live page is the source of truth at claim time.",
                "points_value": 8,
            },
            {
                "id": "platform-security",
                "title": "Security actions",
                "content": "The platform may freeze a session that looks stolen. Restore access from Profile security after you confirm the account.",
                "points_value": 8,
            },
            {
                "id": "platform-community",
                "title": "Community spaces",
                "content": "Discussion groups are player-run. Hosts should keep threads on topic and lawful.",
                "points_value": 8,
            },
        ],
    },
}

SEED_GROUPS = [
    {
        "group_id": "privacy-circle",
        "group_name": "Privacy Circle",
        "description": "Account data, sessions, and what stays private.",
        "category": "privacy",
        "is_public": True,
        "members": [],
        "discussions": [],
    },
    {
        "group_id": "creator-rights",
        "group_name": "Creator Rights",
        "description": "Uploads, generated clips, and credit.",
        "category": "ip",
        "is_public": True,
        "members": [],
        "discussions": [],
    },
]


def _now() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _empty_store() -> Dict[str, Any]:
    return {"users": {}, "groups": [dict(group) for group in SEED_GROUPS]}


def _load() -> Dict[str, Any]:
    if not os.path.exists(STORE_PATH):
        return _empty_store()
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle) or {}
    except Exception:
        data = {}
    data.setdefault("users", {})
    data.setdefault("groups", [dict(group) for group in SEED_GROUPS])
    if not data["groups"]:
        data["groups"] = [dict(group) for group in SEED_GROUPS]
    return data


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(STORE_PATH), exist_ok=True)
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, STORE_PATH)


def _user(data: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    users = data.setdefault("users", {})
    row = users.setdefault(
        user_id,
        {"read": [], "groups": [], "rights_points": 0, "participation_points": 0},
    )
    row.setdefault("read", [])
    row.setdefault("groups", [])
    row.setdefault("rights_points", 0)
    row.setdefault("participation_points", 0)
    return row


def _paragraph_by_id(paragraph_id: str) -> Optional[Dict[str, Any]]:
    for category in PARAGRAPHS.values():
        for paragraph in category.get("paragraphs") or []:
            if paragraph.get("id") == paragraph_id:
                return paragraph
    return None


def _public_group(group: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "group_id": group.get("group_id"),
        "group_name": group.get("group_name"),
        "description": group.get("description"),
        "category": group.get("category") or "general",
        "is_public": bool(group.get("is_public", True)),
        "member_count": len(group.get("members") or []),
        "discussion_count": len(group.get("discussions") or []),
    }


def _award(user_id: str, point_type: str, amount: float, source: str) -> None:
    try:
        unified_points_db.add_points(user_id, point_type, amount, source=source)
    except Exception:
        pass


def list_paragraphs() -> Dict[str, Any]:
    return PARAGRAPHS


def get_paragraph(paragraph_id: str) -> Optional[Dict[str, Any]]:
    return _paragraph_by_id(paragraph_id)


def read_paragraph(user_id: str, paragraph_id: str) -> Dict[str, Any]:
    paragraph = _paragraph_by_id(paragraph_id)
    if not paragraph:
        return {"success": False, "error": "Paragraph not found"}
    with _LOCK:
        data = _load()
        row = _user(data, user_id)
        already = paragraph_id in row["read"]
        earned = 0 if already else int(paragraph.get("points_value") or 0)
        if not already:
            row["read"].append(paragraph_id)
            row["rights_points"] = int(row.get("rights_points") or 0) + earned
            _save(data)
        else:
            _save(data)
    if earned:
        _award(user_id, "knowledge_points", earned, "rights_law_read")
    return {
        "success": True,
        "already_read": already,
        "points_earned": earned,
        "paragraph_id": paragraph_id,
        "total_rights_points": int(row.get("rights_points") or 0),
        "total_paragraphs_read": len(row.get("read") or []),
    }


def list_groups() -> List[Dict[str, Any]]:
    with _LOCK:
        data = _load()
        return [_public_group(group) for group in data.get("groups") or [] if group.get("is_public", True)]


def user_groups(user_id: str) -> List[Dict[str, Any]]:
    with _LOCK:
        data = _load()
        joined = set((_user(data, user_id).get("groups") or []))
        return [_public_group(group) for group in data.get("groups") or [] if group.get("group_id") in joined]


def join_group(user_id: str, group_id: str) -> Dict[str, Any]:
    with _LOCK:
        data = _load()
        group = next((item for item in data.get("groups") or [] if item.get("group_id") == group_id), None)
        if not group:
            return {"success": False, "error": "Group not found"}
        members = group.setdefault("members", [])
        row = _user(data, user_id)
        if user_id not in members:
            members.append(user_id)
        if group_id not in row["groups"]:
            row["groups"].append(group_id)
            row["participation_points"] = int(row.get("participation_points") or 0) + 10
            awarded = True
        else:
            awarded = False
        _save(data)
        public = _public_group(group)
    if awarded:
        _award(user_id, "social_points", 10, "rights_law_join")
    return {"success": True, "group": public, "already_member": not awarded}


def create_group(user_id: str, group_name: str, description: str, category: str = "general", is_public: bool = True) -> Dict[str, Any]:
    name = (group_name or "").strip()
    desc = (description or "").strip()
    if not name or not desc:
        return {"success": False, "error": "Name and description required"}
    group = {
        "group_id": "grp-" + uuid.uuid4().hex[:10],
        "group_name": name[:80],
        "description": desc[:400],
        "category": (category or "general").strip() or "general",
        "is_public": bool(is_public),
        "members": [user_id],
        "discussions": [],
        "created_by": user_id,
        "created_at": _now(),
    }
    with _LOCK:
        data = _load()
        data.setdefault("groups", []).append(group)
        row = _user(data, user_id)
        row["groups"].append(group["group_id"])
        row["participation_points"] = int(row.get("participation_points") or 0) + 50
        _save(data)
    _award(user_id, "social_points", 50, "rights_law_create_group")
    return {"success": True, "group": _public_group(group)}


def group_discussions(group_id: str) -> Dict[str, Any]:
    with _LOCK:
        data = _load()
        group = next((item for item in data.get("groups") or [] if item.get("group_id") == group_id), None)
        if not group:
            return {"success": False, "error": "Group not found", "discussions": []}
        return {"success": True, "group_id": group_id, "discussions": list(group.get("discussions") or [])}


def user_rights(user_id: str) -> Dict[str, Any]:
    with _LOCK:
        data = _load()
        row = _user(data, user_id)
        return {
            "success": True,
            "user_id": user_id,
            "total_rights_points": int(row.get("rights_points") or 0),
            "total_paragraphs_read": len(row.get("read") or []),
            "read": list(row.get("read") or []),
        }


def user_participation(user_id: str) -> Dict[str, Any]:
    with _LOCK:
        data = _load()
        row = _user(data, user_id)
        return {
            "success": True,
            "user_id": user_id,
            "total_groups": len(row.get("groups") or []),
            "participation_points": int(row.get("participation_points") or 0),
        }
