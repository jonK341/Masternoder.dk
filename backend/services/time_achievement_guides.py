"""Static time-achievement guides for the achievement guides page."""
from __future__ import annotations

from typing import Any, Dict, List

GUIDES: Dict[str, Dict[str, Any]] = {
    "daily": {
        "title": "Daily Achievements",
        "icon": "📅",
        "color": "#00ff88",
        "description": "Short loops you can finish in one sitting.",
        "achievements": [
            {
                "id": "daily-login",
                "name": "First Light",
                "description": "Open the site and claim the daily visit reward.",
                "points": 25,
                "time_requirement": "2 minutes",
                "difficulty": "Easy",
                "tips": ["Use the same account each morning.", "Claim before the daily reset."],
                "rewards": ["XP", "Daily badge"],
            },
            {
                "id": "daily-quest",
                "name": "Quest Dash",
                "description": "Finish one daily quest from the quest board.",
                "points": 40,
                "time_requirement": "10 minutes",
                "difficulty": "Easy",
                "tips": ["Pick the shortest quest first.", "Turn in rewards before you log off."],
                "rewards": ["Quest points", "Coins"],
            },
            {
                "id": "daily-social",
                "name": "Crew Ping",
                "description": "Send one social chat message or feed post.",
                "points": 20,
                "time_requirement": "3 minutes",
                "difficulty": "Easy",
                "tips": ["Keep it useful for the crew.", "Chat ping can unlock a social MN2 claim."],
                "rewards": ["Social points"],
            },
        ],
    },
    "weekly": {
        "title": "Weekly Achievements",
        "icon": "📆",
        "color": "#00d4ff",
        "description": "Goals that need a few sessions across the week.",
        "achievements": [
            {
                "id": "weekly-battle",
                "name": "Arena Week",
                "description": "Win three battles before the weekly reset.",
                "points": 80,
                "time_requirement": "3 sessions",
                "difficulty": "Medium",
                "tips": ["Queue when your loadout is ready.", "Review losses before the next fight."],
                "rewards": ["Battle points", "Trophy progress"],
            },
            {
                "id": "weekly-create",
                "name": "Clip Week",
                "description": "Publish two gallery clips or generator videos.",
                "points": 90,
                "time_requirement": "2 sessions",
                "difficulty": "Medium",
                "tips": ["Reuse a strong prompt.", "Check Gallery after each job finishes."],
                "rewards": ["Creator XP"],
            },
        ],
    },
    "monthly": {
        "title": "Monthly Achievements",
        "icon": "🗓️",
        "color": "#ffaa00",
        "description": "Longer arcs that reward consistency.",
        "achievements": [
            {
                "id": "monthly-streak",
                "name": "Month Keeper",
                "description": "Stay active on 20 days in the same month.",
                "points": 200,
                "time_requirement": "20 days",
                "difficulty": "Hard",
                "tips": ["A short daily visit still counts.", "Watch the streak counter on Profile."],
                "rewards": ["Monthly trophy"],
            },
            {
                "id": "monthly-stake",
                "name": "Steady Stake",
                "description": "Keep a staking position open through the month.",
                "points": 180,
                "time_requirement": "30 days",
                "difficulty": "Hard",
                "tips": ["Stake only what you can leave locked.", "Check staking monitor after upgrades."],
                "rewards": ["Staking rank"],
            },
        ],
    },
    "streak": {
        "title": "Streak Achievements",
        "icon": "🔥",
        "color": "#ff4444",
        "description": "Protect consecutive-day progress.",
        "achievements": [
            {
                "id": "streak-7",
                "name": "Seven Flame",
                "description": "Hold a 7-day activity streak.",
                "points": 70,
                "time_requirement": "7 days",
                "difficulty": "Medium",
                "tips": ["Set a daily reminder.", "A missed day resets the flame."],
                "rewards": ["Streak badge"],
            },
            {
                "id": "streak-30",
                "name": "Month Flame",
                "description": "Hold a 30-day activity streak.",
                "points": 300,
                "time_requirement": "30 days",
                "difficulty": "Very Hard",
                "tips": ["Travel days still need one short visit.", "Do not switch accounts mid-streak."],
                "rewards": ["Rare streak trophy"],
            },
        ],
    },
    "invest": {
        "title": "Time Investment Achievements",
        "icon": "⏱️",
        "color": "#ff00ff",
        "description": "Rewards for deep sessions, not just check-ins.",
        "achievements": [
            {
                "id": "invest-hour",
                "name": "Deep Hour",
                "description": "Spend a focused hour in Game, Battle, or Generator.",
                "points": 60,
                "time_requirement": "60 minutes",
                "difficulty": "Medium",
                "tips": ["Mute extra tabs.", "Finish the session with a save."],
                "rewards": ["Focus XP"],
            },
            {
                "id": "invest-mastery",
                "name": "Long Craft",
                "description": "Accumulate ten hours in one portal this season.",
                "points": 250,
                "time_requirement": "10 hours",
                "difficulty": "Extreme",
                "tips": ["Pick one portal and stay with it.", "Review stats after each long session."],
                "rewards": ["Mastery title"],
            },
        ],
    },
}


def all_guides() -> Dict[str, Dict[str, Any]]:
    return GUIDES


def recommended_for_user(user_id: str) -> List[Dict[str, Any]]:
    picks = []
    for category in ("daily", "streak", "weekly"):
        guide = GUIDES[category]
        achievement = (guide.get("achievements") or [None])[0]
        if not achievement:
            continue
        picks.append(
            {
                "achievement": achievement,
                "category": category,
                "category_info": {
                    "title": guide["title"],
                    "icon": guide["icon"],
                    "color": guide["color"],
                },
                "user_id": user_id,
            }
        )
    return picks
