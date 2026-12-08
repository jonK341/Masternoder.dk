# Unified points — profile usefulness audit

Date: 2026-12-08 (Europe/Copenhagen)

## Sources
- File store: `logs/unified_points/<user_id>.json` (`systems` map + `xp_total` / `level`)
- DB (optional merge): `player_levels`, `system_point_snapshots`, `user_trophy_unlocks`
- Hot path: `unified_points_db.get_all_points_fast()` (file only) for Profile

## Keep on Profile (core)
| Key | Why |
|-----|-----|
| `level`, `xp_total` | Progression identity |
| `mn2_balance` | Wallet / economy |
| `coins` | Shop currency |
| `game_points`, `battle_points` | Active play loops |

## Keep as secondary (useful)
`trophy_points`, `trophies_collected`, `activity_points`, `quest_points`, `social_points`, `knowledge_points`, `generation_points`, `compendium_points`, `communication_psychology_points`, `credits`, `mn2_staked`, `game_time_remaining_minutes`, `active_boosters`

## Drop / de-emphasize in default UI
`accuracy_grade`, empty `stats_points_*`, DNA clone/manipulation counters, `crypto_points` (mirrors MN2), zero-value system keys

## Remake
- Module: `backend/services/unified_points_profile.py` → `get_profile_points_panel(user_id)`
- Aggregated profile now returns `points_panel` (`core` + `useful` + `extra_nonzero`)
- Display path uses file-fast points to avoid SQLite lock stalls
