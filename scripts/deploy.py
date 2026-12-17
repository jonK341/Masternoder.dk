#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generic deploy: upload files by manifest name, clear cache, restart services.
Usage:
  python scripts/deploy.py profile     # profile + auth
  python scripts/deploy.py sync        # sync + agent DB
  python scripts/deploy.py loading     # loading optimizations
  python scripts/deploy.py hub_rollout   # NFT hub + portal nav + trophies tema + static_pages + fix_404
  python scripts/deploy.py static_pages  # root index.html pages + static/js + static/css (not bulk media)
  python scripts/deploy.py mn2_staking static_pages mn2_env --ask-pass  # multiple manifests (merged upload)
  python scripts/deploy.py mn2_staking static_pages mn2_env --list-files  # print merged upload set only
  python scripts/deploy.py trophies      # trophy levels, MN2 income, routes + data + UI
  python scripts/deploy.py compendium    # rulebook readers V1–V16, pages API, view tracker
  python scripts/deploy.py static_pages --upload-only   # upload only (no restart)
  python scripts/deploy.py battle_hunter_quick   # battle RPS/queue + Hunter XP + battle/profile UI + tournaments JS
  python scripts/deploy.py create_app_release static_pages --ask-pass
    # Create App super encoder, instant MN2 click rewards, compact frontpage (PR #81).
    # Laptop deploy: merge PR #81, pull branch, run command above, then test_url_timing per DEPLOY_PREP.md.
  python scripts/deploy.py service_check_backend --upload-only   # leaderboard/agents/service_check files; no uwsgi restart
  python scripts/deploy.py camgirls                 # code + data + UI (no 2k media files)
  python scripts/deploy.py camgirls_media           # gallery/icon WebP via tar batches (recommended)
  python scripts/deploy.py camgirls camgirls_media  # slim code deploy, then media batches
  python scripts/deploy.py --files path1 path2 ...
  python scripts/deploy.py --files debugger/index.html --upload-only   # upload only, no restart

SSH password: set DEPLOY_PASS, or use --ask-pass to prompt fresh (ignores .env and
environment), or run from an interactive terminal to be prompted once when DEPLOY_PASS is unset.
Camgirls media batch size: CAMGIRLS_MEDIA_BATCH_SIZE (default 40 performer slugs per tar).
"""
import os
import sys
import tarfile
import tempfile
import time
from datetime import datetime

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from deploy_ssh_env import deploy_host, deploy_user, require_deploy_pass, connect_deploy_ssh

SERVER_HOST = deploy_host()
SERVER_USER = deploy_user()
REMOTE_BASE = "/var/www/html"

_MN2_SHELL_SCRIPTS = (
    "mn2_fix_config_permissions.sh",
    "mn2_fix_daemon_privkey.sh",
    "mn2_hotfix_alias_provision_server.sh",
    "mn2_fleet_autostart.sh",
    "mn2_unlock_collateral.sh",
    "camgirls_py.sh",
)


def _mn2_apply_config_permissions(ssh) -> None:
    """Ensure www-data can read masternoder2.conf (root:www-data 640). Requires root SSH."""
    print("[2h] MN2 config permissions (www-data read masternoder2.conf)...")
    config_dir = f"{REMOTE_BASE}/config"
    inline = (
        f"CONFIG={config_dir} && "
        f"chown root:www-data \"$CONFIG\" && chmod 775 \"$CONFIG\"; "
        f"if [ -f \"$CONFIG/masternoder2.conf\" ]; then "
        f"chown root:www-data \"$CONFIG/masternoder2.conf\" && chmod 640 \"$CONFIG/masternoder2.conf\"; "
        f"fi; "
        f"if [ -f \"$CONFIG/masternode.conf\" ]; then "
        f"chown www-data:www-data \"$CONFIG/masternode.conf\" && chmod 664 \"$CONFIG/masternode.conf\"; "
        f"fi"
    )
    ssh.exec_command(inline, timeout=15)
    time.sleep(0.3)
    fix_sh = f"{REMOTE_BASE}/scripts/mn2_fix_config_permissions.sh"
    stdin, stdout, stderr = ssh.exec_command(
        f"test -f {fix_sh} && bash {fix_sh} --verify 2>&1 || echo SKIP",
        timeout=30,
    )
    text = ((stdout.read() or b"") + (stderr.read() or b"")).decode(errors="replace").strip()
    if "FAIL" in text:
        print("  [WARN] www-data MN2 config permissions failed — fix on server as root:")
        print(f"         sudo bash {fix_sh}")
        for line in text.splitlines():
            if "FAIL" in line:
                print(f"         {line}")
    elif "OK www-data can read" in text:
        print("  [OK] masternoder2.conf + masternode.conf permissions verified")
    else:
        print("  [OK] inline config permissions applied")
    for sh in _MN2_SHELL_SCRIPTS:
        ssh.exec_command(f"chmod +x {REMOTE_BASE}/scripts/{sh} 2>/dev/null || true", timeout=5)
    print()


# Code assets under static/ included by static_pages; bulk media only via named manifests.
_STATIC_CODE_SUBDIRS = ("js", "css", "html", "data")


def _static_pages_manifest():
    """Root site HTML (index.html + */index.html) and static JS/CSS (not img/audio/shop trees)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = []
    skip_dirs = {
        "backend", "vidgenerator", "vidgenerator.backup", "server_backup",
        ".git", "__pycache__", "node_modules", "mcps", ".cursor", "src",
    }
    idx_root = os.path.join(root, "index.html")
    if os.path.isfile(idx_root):
        out.append("index.html")
    try:
        for name in os.listdir(root):
            if name in skip_dirs or name.startswith("."):
                continue
            p = os.path.join(root, name)
            if not os.path.isdir(p):
                continue
            idx = os.path.join(p, "index.html")
            if os.path.isfile(idx):
                out.append(f"{name}/index.html")
    except OSError:
        pass
    mc = os.path.join(root, "dashboard", "master_control", "index.html")
    if os.path.isfile(mc):
        out.append("dashboard/master_control/index.html")
    static_dir = os.path.join(root, "static")
    if os.path.isdir(static_dir):
        for fn in os.listdir(static_dir):
            if fn.startswith(".") or fn.endswith(".backup"):
                continue
            full = os.path.join(static_dir, fn)
            if os.path.isfile(full):
                out.append(os.path.relpath(full, root).replace(os.sep, "/"))
        for sub in _STATIC_CODE_SUBDIRS:
            subdir = os.path.join(static_dir, sub)
            if not os.path.isdir(subdir):
                continue
            for dirpath, dirnames, filenames in os.walk(subdir):
                dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
                for fn in filenames:
                    if fn.startswith(".") or fn.endswith(".backup"):
                        continue
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, root).replace(os.sep, "/")
                    out.append(rel)
    return sorted(set(out))


MANIFESTS = {
    "profile": [
        "vidgenerator/profile/index.html",
        "vidgenerator/static/js/backend-connector.js",
        "vidgenerator/static/js/image-support.js",
        "vidgenerator/static/css/sync-status-widget.css",
        "vidgenerator/static/js/sync-status-widget.js",
        "backend/routes/social_auth_routes.py",
        "backend/routes/user_profile_routes.py",
        "backend/routes/user_account_routes.py",
        "backend/routes/missing_endpoints_routes.py",
        "backend/services/social_auth_service.py",
        "backend/services/account_identity_service.py",
        "backend/services/account_hard_delete_service.py",
        "backend/services/user_engagement.py",
        "backend/services/achievements_service.py",
        "backend/services/password_protection_service.py",
        "data/achievements.json",
    ],
    "sync": [
        "backend/services/unified_points_sync.py",
        "scripts/sync_database_migration.py",
        "backend/services/communication_psychology_service.py",
        "backend/services/dna_manipulation_system.py",
        "backend/services/user_engagement.py",
        "backend/services/agent_db_service.py",
        "backend/routes/missing_endpoints_routes.py",
        "docs/SYNC_AND_AGENT_KNOWLEDGE.md",
        "docs/TSS_AI_IMPLEMENTATION_GUIDE.md",
        "docs/LOADING_AND_VIDGENERATOR_STATE.md",
        "data/rulebook_v16_sync.json",
    ],
    "loading": [
        "vidgenerator/static/js/load-time-measurement.js",
        "vidgenerator/static/css/sync-status-widget.css",
        "vidgenerator/static/js/sync-status-widget.js",
        "vidgenerator/unified_dashboard/index.html",
        "vidgenerator/profile/index.html",
        "vidgenerator/stats/index.html",
        "vidgenerator/generator/index.html",
        "vidgenerator/battle/index.html",
        "vidgenerator/shop/index.html",
        "backend/routes/missing_endpoints_routes.py",
        "docs/LOADING_AND_VIDGENERATOR_STATE.md",
    ],
    # TTS (Piper/ElevenLabs/gTTS) + Audio Enhancement (DeepFilterNet/loudnorm) — pipeline + system overview
    "tts": [
        "backend/services/tts_service.py",
        "backend/services/audio_enhancement_service.py",
        "backend/services/video_generator_service.py",
        "backend/routes/system_overview_routes.py",
        "backend/routes/ai_providers_routes.py",
        "backend/routes/missing_endpoints_routes.py",
        "vidgenerator/debugger/index.html",
        "backend/templates/debugger/index.html",
        "docs/ENCODER_FREE_TIER.md",
    ],
    "generator": [
        "vidgenerator/generator/index.html",
        "vidgenerator/static/js/theme-timeline.js",
        "vidgenerator/static/css/theme-timeline.css",
        "vidgenerator/static/js/unified-generator-battle.js",
        "vidgenerator/static/js/load-time-measurement.js",
        "vidgenerator/static/js/error-manager.js",
        "vidgenerator/static/js/service-worker-gatherer.js",
        "vidgenerator/static/css/navigation-toolbar.css",
        "vidgenerator/static/js/navigation-toolbar.js",
        "backend/routes/missing_endpoints_routes.py",
    ],
    # Minimal set for generator UI + routes + blueprint; only restarts uwsgi-vidgenerator
    "generator_recent": [
        "generator/index.html",
        "static/css/mn2-generator-ww2.css",
        "static/css/mn2-hub-ww2.css",
        "static/js/generator-mn2-daemon.js",
        "static/js/mn2-hub-daemon.js",
        "static/js/page-length-guard.js",
        "static/css/page-length-cap.css",
        "static/js/navigation-toolbar.js",
        "backend/routes/missing_endpoints_routes.py",
        "backend/routes/generator_routes.py",
        "backend/routes/generator_shared.py",
        "backend/routes/gallery_routes.py",
        "backend/register_blueprints.py",
        "backend/services/video_generator_service.py",
        "backend/services/generator_crypto_rewards_service.py",
        "backend/services/generator_mn2_service.py",
        "backend/services/video_ai_bridge.py",
        "backend/services/agent_support_service.py",
        "backend/services/user_identification.py",
        "backend/run_generator_job.py",
        "data/generator_config.json",
        "data/mn2_config.json",
        "backend/services/generator_agent_service.py",
        "backend/services/generator_encode_service.py",
        "backend/services/generator_thumbnail_service.py",
        "backend/services/tts_service.py",
        "scripts/generator_stale_cleanup.py",
        "static/js/unified-point-counters.js",
    ],
    # Gallery + compact nav (no restart override; use full restart)
    "gallery_nav": [
        "gallery/index.html",
        "static/css/navigation-toolbar.css",
        "static/css/page-layout-metrics.css",
        "static/css/page-layout-metrics-debugger.css",
    ],
    # Star Map 25 upgrade: monitor, 50 projects, agent assignment, generator UI
    "starmap25": [
        "starmap25/index.html",
        "game/index.html",
        "trophies/index.html",
        "generator/index.html",
        "static/css/mn2-generator-ww2.css",
        "static/css/mn2-hub-ww2.css",
        "static/js/generator-mn2-daemon.js",
        "static/js/mn2-hub-daemon.js",
        "backend/routes/star_map_routes.py",
        "backend/routes/shop_routes.py",
        "backend/routes/debugger_agent_tasks_routes.py",
        "backend/services/shop_catalog_seed.py",
        "backend/services/agent_techs/agent_electric_magnet.py",
        "backend/services/agent_techs/agent_event_tracker.py",
        "data/config_3d_monitor.json",
        "data/starmap25_walkthrough.json",
        "data/star_map_25.json",
        "data/starmap25_system_packages.json",
        "data/starmap25_creature_collections.json",
        "data/star_map_25_investigations.json",
        "data/starmap25_agent_projects.json",
        "data/starmap25_ai_proof_docs.json",
        "data/starmap25_buildings.json",
        "data/starmap25_buildup.json",
        "data/starmap25_crypto.json",
        "data/starmap25_events.json",
        "data/starmap25_invasions.json",
        "data/starmap25_system_levels.json",
        "data/starmap25_trophies.json",
        "data/starmap25_units.json",
        "data/starmap25_walkthrough.json",
        "backend/services/starmap25_package_service.py",
        "docs/STARMAP_25_50_PROJECTS.md",
        "docs/STARMAP25_TODO_25.md",
        "docs/STARMAP25_UPGRADE_FINISH.md",
        "docs/plans/2026-11-26-1330-feature-starmap25-system-package-atlas-plan.md",
        "uwsgi.ini",
        ".uwsgi_touch_reload",
    ],
    # Rewind cleanup + deploy all commonly missing files (profile, sync, loading, tts, endpoints, blueprints, agent services)
    "rewind_missing": [
        "backend/routes/missing_endpoints_routes.py",
        "backend/register_blueprints.py",
        "vidgenerator/profile/index.html",
        "vidgenerator/static/js/backend-connector.js",
        "vidgenerator/static/css/sync-status-widget.css",
        "vidgenerator/static/js/sync-status-widget.js",
        "vidgenerator/static/js/image-support.js",
        "backend/routes/social_auth_routes.py",
        "backend/routes/user_profile_routes.py",
        "backend/services/unified_points_sync.py",
        "scripts/sync_database_migration.py",
        "backend/services/communication_psychology_service.py",
        "backend/services/dna_manipulation_system.py",
        "backend/services/user_engagement.py",
        "backend/services/agent_db_service.py",
        "backend/services/agent_controller.py",
        "backend/services/agent_automation.py",
        "backend/services/agent_skillset.py",
        "backend/services/agent_groups.py",
        "backend/services/agent_ability_tracker.py",
        "vidgenerator/static/js/load-time-measurement.js",
        "vidgenerator/unified_dashboard/index.html",
        "vidgenerator/stats/index.html",
        "vidgenerator/generator/index.html",
        "vidgenerator/battle/index.html",
        "vidgenerator/shop/index.html",
        "backend/services/tts_service.py",
        "backend/services/audio_enhancement_service.py",
        "backend/services/video_generator_service.py",
        "backend/routes/system_overview_routes.py",
        "backend/routes/ai_providers_routes.py",
        "vidgenerator/debugger/index.html",
        "docs/SYNC_AND_AGENT_KNOWLEDGE.md",
        "docs/TSS_AI_IMPLEMENTATION_GUIDE.md",
        "docs/LOADING_AND_VIDGENERATOR_STATE.md",
        "docs/ENCODER_FREE_TIER.md",
        "data/rulebook_v16_sync.json",
    ],
    # Trophy system: collector levels, passive income (pts + MN2), social, agent tools
    "trophies": [
        "trophies/index.html",
        "game/index.html",
        "static/js/page-length-guard.js",
        "static/css/page-length-cap.css",
        "static/js/navigation-toolbar.js",
        "static/css/trophies-page-tema.css",
        "static/css/trophies-ww2-theme.css",
        "static/data/nav_portal_manifest.json",
        "static/js/nav-portal-template.js",
        "profile/index.html",
        "backend/routes/trophies_routes.py",
        "backend/services/trophy_level_service.py",
        "backend/services/trophy_social_service.py",
        "backend/services/trophy_quest_service.py",
        "data/trophy_levels.json",
        "data/trophy_definitions.json",
    ],
    # Compendium + rulebook readers (V1–V16), view tracker, pages API
    "compendium": [
        "compendium/index.html",
        "compendium/rulebook-viewer.html",
        "compendium/hunters-rulebook.html",
        "compendium/page-1.html",
        "compendium/page-2.html",
        "compendium/page-3.html",
        "compendium/page-4.html",
        "compendium/page-5.html",
        "compendium/page-6.html",
        "compendium/page-7.html",
        "compendium/page-8.html",
        "compendium/page-9.html",
        "compendium/page-10.html",
        "static/js/compendium-view-tracker.js",
        "static/css/calm-reader.css",
        "static/js/calm-reader.js",
        "static/js/reader-launcher.js",
        "static/js/navigation-toolbar.js",
        "backend/routes/rulebook_routes.py",
        "backend/routes/compendium_routes.py",
        "backend/services/compendium_crypto_rewards_service.py",
        "backend/routes/all_page_routes.py",
        "backend/register_blueprints.py",
        "data/rulebook_index_v15.json",
        "data/rulebook_v1_core.json",
        "data/rulebook_v3_2_systemic_protocols.json",
        "data/rulebook_v4_star_map.json",
        "data/rulebook_v5_effect_clusters.json",
        "data/rulebook_v6_electric_magnet.json",
        "data/rulebook_v7_unified_points.json",
        "data/rulebook_v8_agents.json",
        "data/rulebook_v9_shop.json",
        "data/rulebook_v10_battle.json",
        "data/rulebook_v11_dna.json",
        "data/rulebook_v12_generator.json",
        "data/rulebook_v13_geo_session.json",
        "data/rulebook_v14_analytics.json",
        "data/rulebook_v16_sync.json",
        "data/hunters_rulebook_v2.json",
        "data/communication_psychology_theories.json",
        "data/mn2_config.json",
        "static/img/rulebook-compendium-v15.png",
        "static/img/rulebook-v1-core.png",
        "static/img/rulebook-v2-hunters.png",
        "static/img/rulebook-v3-comm-psych.png",
        "static/img/rulebook-v3-2-systemic.png",
        "static/img/rulebook-v4-star-map.png",
        "static/img/rulebook-v5-effect-clusters.png",
        "static/img/rulebook-v6-electric-magnet.png",
        "static/img/rulebook-v7-unified-points.png",
        "static/img/rulebook-v8-agents.png",
        "static/img/rulebook-v9-shop.png",
        "static/img/rulebook-v10-battle.png",
        "static/img/rulebook-v11-dna.png",
        "static/img/rulebook-v12-generator.png",
        "static/img/rulebook-v13-geo-session.png",
        "static/img/rulebook-v14-analytics.png",
        "static/img/rulebook-v16-sync.png",
        "scripts/generate_rulebook_images.py",
        "docs/RULEBOOK_READERS.md",
    ],
    # Create App super encoder, instant MN2 click rewards, frontpage compact layout (PR #81)
    "create_app_release": [
        "index.html",
        "create-app/index.html",
        "lab/index.html",
        "podcast/index.html",
        "game/index.html",
        "static/css/frontpage-home.css",
        "static/js/frontpage-home.js",
        "static/js/game-hub-panel.js",
        "static/js/navigation-toolbar.js",
        "static/js/click-through-game.js",
        "static/js/mobile-install.js",
        "backend/register_blueprints.py",
        "backend/routes/all_page_routes.py",
        "backend/routes/click_game_routes.py",
        "backend/routes/create_app_routes.py",
        "backend/routes/discord_routes.py",
        "backend/routes/customer_aggregator_routes.py",
        "backend/routes/lab_routes.py",
        "backend/services/mn2_order_payment_service.py",
        "backend/services/generator_mn2_service.py",
        "backend/services/agent_leaderboard_rewards_service.py",
        "backend/services/click_mn2_rewards_service.py",
        "backend/services/create_app_finish_checks.py",
        "backend/services/create_app_service.py",
        "backend/services/create_app_encode_service.py",
        "backend/services/video_generator_service.py",
        "backend/services/podcast_encode_service.py",
        "backend/services/podcast_service.py",
        "backend/services/generator_encode_service.py",
        "backend/services/super_encoder_service.py",
        "backend/services/encoder_v2_service.py",
        "backend/services/encoder_upgrade_service.py",
        "backend/services/encoder_order_service.py",
        "backend/services/discord_customer_ingest_service.py",
        "backend/services/encoder_customer_fulfillment_service.py",
        "backend/services/encoder_micro_rewards_service.py",
        "backend/services/ops_secret_service.py",
        "backend/services/ledger_customer_control_service.py",
        "backend/services/ledger_customer_aggregator_service.py",
        "backend/services/ledger_buy_potential_service.py",
        "backend/services/mn2_ledger.py",
        "backend/services/customer_aggregator_service.py",
        "customers/index.html",
        "data/encoder_orders.json",
        "data/discord_customer_index.json",
        "data/encoder_customer_fulfillment.json",
        "data/ledger_customer_controls.json",
        "data/ledger_customer_index.json",
        "data/encoder_v2_catalog.json",
        "data/encoder_v2_progress.json",
        "data/encoder_v2_ops_metrics.json",
        "scripts/build_encoder_v2_catalog.py",
        "data/agent_leaderboard_rewards.json",
        "data/create_apps.json",
        "data/lab_projects_seed.json",
        "data/mn2_config.json",
        "data/podcast_episodes.json",
        "mobile/podcast-twa/PLAY_STORE_LISTING.md",
        "mobile/podcast-twa/README.md",
        "mobile/podcast-twa/twa-manifest.json",
        "mobile/podcast-app/README.md",
        "mobile/podcast-app/package.json",
        "mobile/podcast-app/capacitor.config.ts",
        "scripts/audit_deploy_manifest.py",
    ],
    # Unified Game Hub: frontpage tabs + quest unification (Option C)
    "game_hub": [
        "index.html",
        "quests/index.html",
        "trophies/index.html",
        "static/css/frontpage-home.css",
        "static/js/game-hub-panel.js",
        "backend/routes/game_hub_routes.py",
        "backend/services/game_hub_service.py",
        "backend/services/trophy_quest_service.py",
        "backend/routes/quest_routes.py",
        "backend/services/trophies_db_service.py",
        "backend/services/user_engagement.py",
        "backend/routes/trophies_routes.py",
        "backend/register_blueprints.py",
    ],
    "casino": [
        "backend/register_blueprints.py",
        "backend/routes/casino_routes.py",
        "backend/routes/agent_casino_routes.py",
        "backend/services/casino_service.py",
        "backend/services/casino_rng.py",
        "backend/services/casino_ledger.py",
        "backend/services/casino_jackpot.py",
        "backend/services/casino_tournaments.py",
        "backend/services/casino_progression.py",
        "backend/services/casino_shop_service.py",
        "backend/services/casino_trophies_service.py",
        "backend/services/casino_competition_service.py",
        "backend/services/casino_social_service.py",
        "backend/services/casino_crash_crew_service.py",
        "backend/services/casino_game_duel_service.py",
        "backend/services/casino_streak_shield_service.py",
        "backend/services/casino_coupon_service.py",
        "backend/services/casino_keno_syndicate_service.py",
        "backend/services/casino_blackjack_tournament_service.py",
        "backend/services/casino_wheel_raid_service.py",
        "backend/services/casino_podcast_bonus_service.py",
        "backend/services/battle_pass_service.py",
        "backend/services/casino_discord_fanout.py",
        "backend/services/casino_agents_service.py",
        "backend/services/casino_agent_llm_planner.py",
        "backend/services/casino_responsible_gaming.py",
        "backend/services/casino_trophy_rake_rebate.py",
        "backend/services/casino_global_controller.py",
        "backend/services/casino_video_poker_ladder_service.py",
        "backend/services/casino_deposit_packs_service.py",
        "backend/services/casino_revenue_report.py",
        "backend/services/house_income_aggregator.py",
        "backend/services/engines/__init__.py",
        "backend/services/engines/crash.py",
        "backend/services/engines/plinko.py",
        "backend/services/engines/mines.py",
        "backend/services/engines/wheel.py",
        "backend/services/engines/keno.py",
        "backend/services/engines/hilo.py",
        "backend/services/engines/roulette.py",
        "backend/services/engines/slots.py",
        "backend/services/engines/slot_features.py",
        "backend/services/engines/cards.py",
        "data/casino_config.json",
        "data/casino_shop_catalog.json",
        "data/casino_trophies.json",
        "data/casino_achievements.json",
        "data/casino_marketing.json",
        "data/casino_traffic_loadons.json",
        "data/casino_meta_pixel.json",
        "data/casino_agents.json",
        "data/casino_agent_models.json",
        "r/index.html",
        "casino/go/index.html",
        "casino/slots/index.html",
        "casino/small-games/index.html",
        "casino/crash/index.html",
        "data/social_networks.json",
        "casino/index.html",
        "casino/manifest.webmanifest",
        "casino/sw.js",
        "cron/casino_invite_party_weekly.sh",
        "cron/casino_win_digest.sh",
        "cron/casino_push_daily.sh",
        "data/casino_partner_affiliates.json",
        "data/casino_traffic_loadons.json",
        "backend/services/casino_win_digest_service.py",
        "backend/services/casino_push_service.py",
        "backend/services/casino_clip_export_service.py",
        "backend/services/casino_partner_affiliate_service.py",
        "static/js/meta-pixel.js",
        "static/css/casino-referral-party.css",
        "command-center/index.html",
        "static/js/casino.js",
        "static/js/casino-cockpit.js",
        "static/js/command-center-hub.js",
        "static/css/casino.css",
        "static/js/casino-mobile.js",
        "static/css/casino-mobile.css",
        "static/js/casino-twa-shell.js",
        "static/css/casino-twa-shell.css",
        "static/img/casino/icon-192.svg",
        "static/img/casino/icon-512.svg",
        "static/img/casino/icon-maskable.svg",
        "static/img/casino/og-share.svg",
        "cron/discord_casino_fanout.sh",
        "cron/casino_daily_revenue_report.sh",
        "scripts/casino_ops_remote.py",
        "scripts/casino_ops_setup.sh",
        "scripts/casino_agent_daemon.py",
        "scripts/run_casino_agent_daemon.cmd",
        "backend/middleware/error_logging_middleware.py",
    ],
    # Digital Asset Links + Apple AASA — nginx serves /.well-known/ from web root (not static/)
    "well_known": [
        "static/.well-known/assetlinks.json",
        "static/.well-known/apple-app-site-association",
    ],
    # Fix production 404s: routes + fallbacks + blueprint registration (see logs/production_404_deploy_checklist.txt)
    "fix_404": [
        "backend/routes/missing_endpoints_routes.py",
        "backend/register_blueprints.py",
        "backend/routes/user_profile_routes.py",
        "backend/routes/user_account_routes.py",
        "backend/routes/battle_routes.py",
        "backend/routes/agent_automation_routes.py",
        "backend/routes/gallery_routes.py",
        "backend/routes/trophies_routes.py",
    ],
    # Quick battle (RPS / queue / Hunter XP), Hunters award_xp metadata, battle + profile UI, fantasy tournaments JS
    "battle_hunter_quick": [
        "backend/routes/battle_routes.py",
        "backend/routes/hunters_game.py",
        "backend/services/game_level_crypto_service.py",
        "data/game_level_crypto.json",
        "game/index.html",
        "static/css/game-tabulator.css",
        "static/js/game-tabulator.js",
        "static/js/game-level-crypto.js",
        "battle/index.html",
        "profile/index.html",
        "static/js/enhanced-game-mechanics.js",
    ],
    # Important-only: 502/recursion fix (agent_ai_intelligence RecursionError, restart script log path, docs)
    "important": [
        "backend/services/agent_ai_intelligence.py",
        "backend/services/path_corrector.py",
        "backend/middleware/signal_processor_middleware.py",
        "scripts/restart_uwsgi_fix_502.py",
        "docs/SERVER_QUICK_REFERENCE.md",
        "src/app/__init__.py",
    ],
    # Full solution: generator safeJson, profile/game time & boosters, shop apply, fallbacks, docs
    "solution": [
        "vidgenerator/generator/index.html",
        "vidgenerator/profile/index.html",
        "vidgenerator/game/index.html",
        "backend/routes/missing_endpoints_routes.py",
        "backend/routes/shop_routes.py",
        "backend/services/unified_points_database.py",
        "backend/services/user_profile.py",
        "docs/PAGES_AND_FUNCTIONS_AUDIT.md",
        "docs/STARMAP_25_TOP10_IDEAS.md",
        "docs/AGENTS_SKILLS_SYNC.md",
    ],
    # API monitor dashboard (GET /api/) + disabled /vidgenerator/api
    "monitor": [
        "backend/routes/api_monitor_routes.py",
        "backend/routes/vidgenerator_disabled_routes.py",
        "backend/register_blueprints.py",
    ],
    # User location (GPS), themes, criticism skill, profile/generator/agents/gallery/aggregator UI
    "location_themes_recent": [
        "backend/services/user_location_service.py",
        "backend/routes/user_profile_routes.py",
        "backend/routes/hunters_game.py",
        "backend/services/agent_skillset.py",
        "backend/routes/missing_endpoints_routes.py",
        "profile/index.html",
        "static/css/frontpage-home.css",
        "static/css/profile-hub.css",
        "static/js/profile-hub.js",
        "shop/index.html",
        "static/css/shop.css",
        "static/js/shop-hub.js",
        "static/js/shop-profile-manager.js",
        "generator/index.html",
        "static/css/mn2-generator-ww2.css",
        "static/css/mn2-hub-ww2.css",
        "static/js/generator-mn2-daemon.js",
        "static/js/mn2-hub-daemon.js",
        "theme_premium/index.html",
        "agents/index.html",
        "gallery/index.html",
        "aggregator/index.html",
        "static/css/mn2-aggregator-ww2.css",
        "static/js/aggregator-mn2-crypto.js",
        "static/css/aggregator-studio-themes.css",
        "static/css/aggregator-readability-fix.css",
        "static/css/camgirls-themes.css",
        "static/js/camgirls-themes.js",
        "static/js/theme-timeline.js",
        "docs/USER_LOCATION_GPS_SYSTEM.md",
        "docs/AGENT_SKILLS_AND_CONCLUSIONS.md",
        "docs/AGENTS_SKILLS_SYNC.md",
    ],
    # MN2 401 fix: upload only .env + systemd units, install units, restart uwsgi-vidgenerator
    "mn2_env": [
        ".env",
        "systemd/uwsgi-vidgenerator.service",
        "systemd/uwsgi-vidgenerator-5001.service",
        "uwsgi_common.ini",
        "systemd/masternoder2d.service.example",
        "scripts/run_masternoder2d.sh",
        "scripts/run_masternoder2d.ps1",
        "scripts/mn2_clear_daemon_lock.sh",
        "scripts/mn2_repair_daemon.sh",
        "cron/mn2_scan_deposits.sh",
        "cron/masternoder-mn2-scan.cron.d",
        "cron/mn2_accrue_rewards.sh",
        "cron/masternoder-mn2-accrue.cron.d",
        "cron/mn2_masternode_provision.sh",
        "cron/mn2_ops_watchdog.sh",
        "cron/masternoder-mn2-masternode-provision.cron.d",
        "cron/masternoder-mn2-watchdogs.cron.d",
        "scripts/mn2_staking_watchdog.py",
        "scripts/mn2_restore_staking_and_market_remote.py",
        "scripts/mn2_install_watchdogs_remote.py",
        "scripts/mn2_patch_rpc_retries.sh",
    ],
    # MN2 staking system backend: services + routes + blueprint registration + config + ops script.
    # Frontend (profile/staking-monitor pages + static/js/mn2-*.js) ships via the "static_pages" manifest;
    # cron + .env ship via "mn2_env". Restarts both uwsgi-vidgenerator units to load new env/Python.
    # NOTE: data/*.json here are CONFIG (safe to overwrite). Runtime state files (mn2_stakes.json,
    # mn2_ledger.json, reserve/rewards, onramp/p2p orders, agent_staking_agents.json) are intentionally
    # NOT deployed so the server's live state is never clobbered.
    #
    # REMEMBER: backend/services/monetization_config_service.py — required whenever
    # monetization_config.json or get_* helpers change (generator API tiers, mobile_iap,
    # coin packs). Missing on server => /api/generator/api/tiers returns tiers:[].
    "mn2_staking": [
        "backend/services/mn2_rpc_client.py",
        "backend/services/mn2_ledger.py",
        "backend/services/mn2_deposit_scanner.py",
        "backend/services/mn2_chainz.py",
        "backend/services/mn2_wallet_service.py",
        "backend/services/mn2_network_stats.py",
        "backend/services/mn2_explorer_data.py",
        "backend/services/mn2_explorer_urls.py",
        "backend/services/mn2_staking_service.py",
        "backend/services/mn2_staking_reconcile_service.py",
        "backend/services/mn2_staking_agents_service.py",
        "backend/services/agent_trader_staking_service.py",
        "backend/services/agent_trader_service.py",
        "backend/services/agent_kill_switch.py",
        "backend/services/p2p_market_service.py",
        "backend/services/mn2_earn_auth.py",
        "backend/services/mn2_copy_trading.py",
        "backend/services/mn2_onramp_service.py",
        "backend/services/mn2_p2p_service.py",
        "backend/services/mn2_masternode_service.py",
        "backend/services/mn2_masternode_hosting_service.py",
        "backend/services/mn2_masternode_rental_service.py",
        "backend/services/mn2_masternode_hosting_rewards_service.py",
        "backend/services/mn2_fleet_inventory_ops.py",
        "backend/services/mn2_hosting_treasury_ops.py",
        "backend/services/mn2_collateral_liquidity_ops.py",
        "backend/services/game_mn2_rewards.py",
        "hosting/hosting-ui.css",
        "docs/MN2_HOSTING_FLEET_DEPLOYMENT_CHECKLIST.md",
        "scripts/mn2_bootstrap_fleet_inventory.py",
        "scripts/mn2_bootstrap_fleet_inventory_remote.py",
        "scripts/mn2_agent_treasury_to_preferred_remote.py",
        "scripts/mn2_free_exchange_liquidity_remote.py",
        "scripts/mn2_probe_wallet_dat_backups_remote.py",
        "scripts/mn2_server_wallet_audit.py",
        "scripts/mn2_hosting_post_merge_gate_remote.py",
        "static/js/hosting-hub.js",
        "static/js/mn2-crypto-hub.js",
        "backend/services/mn2_services_hub.py",
        "backend/services/mn2_proof_of_reserves_service.py",
        "backend/services/mn2_staking_reconcile_service.py",
        "backend/services/mn2_float_gate.py",
        "backend/services/mn2_conservation_gate.py",
        "scripts/mn2_staking_reconcile_report.py",
        "scripts/mn2_reconcile_repair_p2p_escrow.py",
        "scripts/mn2_reconcile_repair_staking_ledger.py",
        "backend/services/discord_service.py",
        "backend/services/discord_m8_streams.py",
        "backend/services/casino_discord_fanout.py",
        "backend/services/casino_service.py",
        "backend/services/market_discord_fanout.py",
        "backend/services/game_discord_fanout.py",
        "backend/services/compendium_milestone_service.py",
        "backend/services/compendium_access_service.py",
        "backend/services/generator_api_key_service.py",
        "backend/services/battle_pass_service.py",
        "backend/services/camgirls_livekit_service.py",
        "backend/services/mobile_iap_service.py",
        "backend/services/shop_auction_service.py",
        "backend/services/discord_hosting_vip_service.py",
        "backend/services/tier_b_monetization_service.py",
        "backend/services/referral_purchase_rewards_service.py",
        "backend/services/shop_upsell_service.py",
        "backend/services/monetization_revenue_pulse_service.py",
        "backend/services/monetization_margin_report_service.py",
        "backend/services/monetization_scr_blend_service.py",
        "backend/services/monetization_config_service.py",
        "backend/services/monetization_streams_service.py",
        "backend/services/monetization_activity_queue_service.py",
        "backend/services/monetization_revenue_tracks_service.py",
        "backend/services/support_faq_service.py",
        "backend/services/copy_assist_service.py",
        "backend/services/mn2_risk_ops_service.py",
        "backend/services/agent_cron_service.py",
        "backend/routes/paypal_routes.py",
        "backend/services/discord_link_service.py",
        "backend/services/discord_linked_roles_service.py",
        "backend/services/shop_discord_promo_service.py",
        "backend/services/shop_checkout_promo_service.py",
        "backend/routes/battle_routes.py",
        "backend/routes/hunters_game.py",
        "backend/routes/shop_routes.py",
        "backend/routes/generator_routes.py",
        "backend/routes/camgirls_routes.py",
        "backend/routes/monetization_expansion_routes.py",
        "backend/routes/casino_routes.py",
        "backend/routes/monetization_routes.py",
        "backend/routes/ai_assist_routes.py",
        "backend/routes/cogs_routes.py",
        "data/discord_promo_codes.json",
        "profile/index.html",
        "backend/services/unified_points_database.py",
        "backend/routes/health_routes.py",
        "backend/routes/discord_routes.py",
        "backend/routes/platform_news_routes.py",
        "backend/services/video_generator_service.py",
        "backend/routes/mn2_routes.py",
        "backend/routes/mn2_staking_routes.py",
        "backend/routes/mn2_onramp_routes.py",
        "backend/routes/mn2_p2p_routes.py",
        "backend/routes/mn2_masternode_routes.py",
        "backend/routes/agent_staking_routes.py",
        "backend/routes/agent_treasury_routes.py",
        "backend/routes/agent_trader_staking_routes.py",
        "backend/routes/agent_controller_routes.py",
        "backend/routes/system_logbook_routes.py",
        "backend/routes/gap_fix_routes.py",
        "backend/routes/lab_routes.py",
        "backend/routes/bonus_template_store.py",
        "backend/services/system_logbook.py",
        "backend/services/game_level_crypto_service.py",
        "backend/services/trophy_level_service.py",
        "backend/services/compendium_access_service.py",
        "backend/services/mn2_explorer_status.py",
        "data/game_level_crypto.json",
        "scripts/system_log_check.py",
        "cron/system_log_check.sh",
        "cron/masternoder-system-log-check.cron.d",
        "backend/routes/p2p_market_routes.py",
        "backend/routes/agent_cron_routes.py",
        "backend/services/agent_cron_service.py",
        "backend/services/agent_wallet_service.py",
        "backend/services/treasury_signoff_service.py",
        "backend/routes/all_page_routes.py",
        "backend/register_blueprints.py",
        "data/mn2_config.json",
        "data/mn2_staking_config.json",
        "data/mn2_staking_terms.json",
        "data/mn2_masternode_config.json",
        "data/monetization_config.json",
        "data/casino_config.json",
        "data/monetization_streams.json",
        "data/monetization_revenue_tracks.json",
        "monetization/index.html",
        "static/css/ai-assist-widgets.css",
        "static/js/faq-widget.js",
        "static/js/copy-assist-widget.js",
        "static/js/debugger-risk-panel.js",
        "debugger/index.html",
        "shop/index.html",
        "hosting/index.html",
        "generator/index.html",
        "static/css/mn2-generator-ww2.css",
        "static/css/mn2-hub-ww2.css",
        "static/js/generator-mn2-daemon.js",
        "static/js/mn2-hub-daemon.js",
        "camgirls/index.html",
        "scripts/mn2_reconcile.py",
        "scripts/mn2_next_ops_remote.py",
        "scripts/mn2_ops_optionals_remote.py",
        "scripts/mn2_p1_monetization_remote.py",
        "scripts/mn2_start_masternode.py",
        "scripts/mn2_fix_daemon_privkey.sh",
        "scripts/mn2_ensure_rpc_conf.sh",
        "scripts/mn2_fix_config_permissions.sh",
        "scripts/mn2_unlock_collateral.sh",
        "scripts/mn2_repair_masternode_conf.sh",
        "scripts/mn2_fleet_autostart.sh",
        "scripts/mn2_staking_watchdog.py",
        "scripts/mn2_restore_staking_and_market_remote.py",
        "scripts/mn2_install_watchdogs_remote.py",
        "cron/mn2_ops_watchdog.sh",
        "cron/masternoder-mn2-watchdogs.cron.d",
        "scripts/mn2_masternode_fleet_ops_remote.py",
        "scripts/mn2_check_activetime_public.py",
        "scripts/mn2_test_ping_live.py",
        "scripts/mn2_hotfix_alias_provision_server.sh",
        "scripts/fix_explorer_subdomains_remote.py",
        "systemd/mn2-fleet-autostart.service.example",
        "scripts/treasury_signoff.py",
        "scripts/treasury_signoff_post.py",
        "scripts/treasury_signoff_post_ssh.py",
        "scripts/treasury_signoff_remote.py",
        "cron/agents_treasury_distribute.sh",
        "scripts/trader_staking_join_server.sh",
        "explorer/index.html",
        "aggregator/index.html",
        "generator/index.html",
        "casino/index.html",
        "profile/index.html",
        "game/index.html",
        "shop/index.html",
        "nft/index.html",
        "static/js/mn2-explorer-overview.js",
        "static/js/aggregator-mn2-crypto.js",
        "static/js/mn2-hub-daemon.js",
        "static/js/mn2-internal-market.js",
        "static/js/mn2-crypto-hub.js",
        "static/css/mn2-crypto-hub.css",
        "static/css/mn2-explorer-ww2.css",
        "static/css/mn2-aggregator-ww2.css",
        "static/css/mn2-generator-ww2.css",
        "static/css/mn2-hub-ww2.css",
        "scripts/_verify_trader_market_remote.py",
        "cron/discord_market_fanout.sh",
        "cron/discord_promo_rotator.sh",
        "cron/discord_game_fanout.sh",
        "cron/masternoder-discord-game.cron.d",
        "cron/masternoder-discord-market.cron.d",
        "cron/masternoder-discord-promo.cron.d",
        "cron/monetization_cron.sh",
        "cron/masternoder-monetization.cron.d",
        "cron/revenue_pulse_cron.sh",
        "cron/masternoder-revenue-pulse.cron.d",
        "cron/margin_report_cron.sh",
        "cron/masternoder-margin-report.cron.d",
        "cron/discord_activity_funnel.sh",
        "cron/mn2_read_ops_secret.sh",
    ],
    "nft_market": [
        "backend/routes/all_page_routes.py",
        "backend/routes/user_account_routes.py",
        "backend/services/nav_portal_preferences_service.py",
        "backend/services/nft_exchange_service.py",
        "backend/services/agent_wallet_service.py",
        "backend/routes/nft_routes.py",
        "backend/routes/agent_treasury_routes.py",
        "backend/routes/crypto_exchange_routes.py",
        "backend/routes/trophies_routes.py",
        "backend/routes/missing_endpoints_routes.py",
        "backend/routes/paypal_routes.py",
        "backend/services/paypal_service.py",
        "backend/routes/shop_routes.py",
        "backend/register_blueprints.py",
        "data/nft_catalog.json",
        "data/trophy_definitions.json",
        "market/index.html",
        "nft/index.html",
        "shop/index.html",
        "exchange/index.html",
        "profile/index.html",
        "static/css/nft-hub.css",
        "static/js/nft-hub.js",
        "static/js/nft-paypal-return.js",
        "static/js/nft-market.js",
        "static/js/cex-nft-market.js",
        "static/js/profile-nft-holdings.js",
        "static/js/profile-mn2-wallet.js",
        "static/css/exchange-frontpage.css",
        "static/css/nav-portal-themes.css",
        "static/js/nav-portal-template.js",
        "static/js/exchange-account-bridge.js",
        "static/js/exchange-onboard.js",
        "static/data/nav_portal_manifest.json",
        "trophies/index.html",
        "wallets/index.html",
        "index.html",
        "explorer/index.html",
        "profit/index.html",
        "static/img/nft/license-plate.svg",
        "static/img/nft/block-smile.svg",
        "static/img/nft/vault-holo.svg",
        "scripts/nft_market_smoke.py",
    ],
    "camgirls": [
        "backend/services/camgirls_service.py",
        "backend/services/camgirls_payout_service.py",
        "backend/services/camgirls_agents_service.py",
        "backend/services/camgirls_studio_service.py",
        "backend/services/camgirls_social_service.py",
        "backend/services/camgirls_status_service.py",
        "backend/services/camgirls_catalog_db_service.py",
        "backend/services/camgirls_catalog_sync_service.py",
        "backend/services/camgirls_paypal_service.py",
        "backend/services/camgirls_media_service.py",
        "backend/services/camgirls_media_paths.py",
        "backend/services/camgirls_media_render.py",
        "backend/services/camgirls_resell_shop_service.py",
        "backend/services/monetization_config_service.py",
        "backend/routes/shop_routes.py",
        "backend/services/mn2_wallet_service.py",
        "backend/services/mn2_rpc_client.py",
        "backend/services/platform_news_publish.py",
        "backend/services/discord_m8_streams.py",
        "backend/routes/discord_routes.py",
        "backend/routes/camgirls_routes.py",
        "backend/services/mn2_earn_auth.py",
        "backend/services/mn2_ledger.py",
        "backend/services/unified_points_database.py",
        "backend/services/llm_service.py",
        "backend/services/agent_skillset.py",
        "backend/services/agent_cron_service.py",
        "backend/routes/agent_cron_routes.py",
        "backend/routes/all_page_routes.py",
        "backend/routes/monetization_expansion_routes.py",
        "backend/register_blueprints.py",
        "backend/middleware/error_logging_middleware.py",
        "backend/services/mn2_chainz.py",
        "backend/routes/mn2_routes.py",
        "backend/routes/mn2_staking_routes.py",
        "data/camgirls_performers.json",
        "data/camgirls_agent_models.json",
        "data/camgirls_studio_catalog.json",
        # Payout JSON: commit checkout flags only; MN2 address keys filled on server via camgirls_provision_payout_addresses.py.
        "data/camgirls_payout_addresses.json",
        "data/camgirls_performers_production.json",
        "data/camgirls_performers_production.template.json",
        "scripts/camgirls_onboard_performers.py",
        "scripts/camgirls_batch_onboard.py",
        "scripts/camgirls_batch_onboard.sh",
        "scripts/camgirls_provision_payout_addresses.py",
        "scripts/camgirls_assign_and_reward.py",
        "data/camgirls_assignments.json",
        "data/camgirls_ops_state.json",
        "scripts/camgirls_py.sh",
        "scripts/project_env.py",
        "scripts/camgirls_post_deploy_verify.py",
        "scripts/camgirls_prod_fast_sync.sh",
        "scripts/camgirls_generate_performer_media.py",
        "scripts/camgirls_livekit_smoke.py",
        "scripts/camgirls_sync_catalog_db.py",
        "scripts/camgirls_phase4_nginx_remote.py",
        "config/nginx/camgirls-phase4-app.conf.snippet",
        "scripts/camgirls_discord_spotlight.py",
        "scripts/camgirls_remote_diag.py",
        "docs/CAMGIRLS_PHASE4_NGINX.md",
        "data/camgirls_next_todos.json",
        "data/camgirls_performers_wave.template.json",
        "data/camgirls_waves/wave2.json",
        "data/camgirls_waves/wave3.json",
        "data/camgirls_waves/wave4.json",
        "data/camgirls_waves/wave5.json",
        "data/camgirls_waves/wave6.json",
        "data/camgirls_waves/wave7.json",
        "data/camgirls_waves/wave8.json",
        "data/camgirls_waves/wave9.json",
        "data/camgirls_waves/wave10.json",
        "data/camgirls_performers_wave2.json",
        "data/camgirls_performers_wave3.json",
        "data/camgirls_ops_state.json",
        "scripts/camgirls_gen_scale_waves.py",
        "scripts/camgirls_prod_p2_ops.py",
        "data/camgirls_performer_media_meta.json",
        "docs/CAMGIRLS_SCALE_250.md",
        "backend/services/camgirls_wave_ops.py",
        "camgirls/index.html",
        "camgirls/performer.html",
        "shop/index.html",
        "static/js/camgirls.js",
        "static/js/camgirls-giga-intel.js",
        "static/js/camgirls-themes.js",
        "static/css/camgirls-giga-top10.css",
        "static/css/camgirls-themes.css",
        "static/css/camgirls-studio-base.css",
        "backend/services/camgirls_ui_intel_service.py",
        "static/js/camgirls-studio.js",
        "static/js/camgirls-livekit-voice.js",
        "static/js/camgirls-stream-voice.js",
        "static/js/camgirls-api-base.js",
        "static/js/camgirls-nav-fix.js",
        "static/js/command-center-hub.js",
        "scripts/camgirls_py.sh",
        "static/camgirls/avatar-demo.svg",
        "static/camgirls/avatar-sage.svg",
        "static/camgirls/avatar-ember.svg",
        "static/camgirls/avatar-iris.svg",
        "static/camgirls/avatar-aurora.svg",
        "static/camgirls/avatar-jade.svg",
        "static/camgirls/avatar-velvet.svg",
        "static/camgirls/avatar-skylar.svg",
        "static/camgirls/avatar-rio.svg",
        "static/camgirls/avatar-mist.svg",
        "static/camgirls/avatar-honey.svg",
        "static/camgirls/avatar-storm.svg",
        "static/camgirls/avatar-pixie.svg",
        "static/camgirls/avatar-venus.svg",
        "static/camgirls/preview-demo.svg",
    ],
    # Gallery/media assets — NOT expanded into file lists. Uploaded as tar batches by run_camgirls_media().
    "camgirls_media": [],
    # Reporter agent: knowledge-sharing ingredients cron (daily); set KNOWLEDGE_REPORT_SECRET in .env
    "knowledge_cron_env": [
        "cron/knowledge_sharing_report.sh",
        "cron/masternoder-knowledge-report.cron.d",
    ],
    # Agent platform crons (daily/weekly/monthly); set AGENT_CRON_SECRET — see docs/RESEARCH_AI_SYSTEMS.md
    "agents_cron_env": [
        "cron/agents_cron_daily.sh",
        "cron/agents_cron_weekly.sh",
        "cron/agents_cron_monthly.sh",
        "cron/agents_blueprint_route_fixer.sh",
        "cron/agents_api_service_skill.sh",
        "cron/agents_trader.sh",
        "cron/masternoder-agents-daily.cron.d",
        "cron/masternoder-agents-weekly.cron.d",
        "cron/masternoder-agents-monthly.cron.d",
        "cron/masternoder-agents-blueprint-route.cron.d",
        "cron/masternoder-agents-api-service.cron.d",
        "cron/masternoder-agents-trader.cron.d",
    ],
    # MN2 daemon config (masternoder2.conf); deploy config folder to server
    "config": [
        "config/masternoder2.conf.example",
        "config/masternoder2.conf",
    ],
    # Optional: agent daemon (scripts/agent_daemon.py) + systemd unit example — install unit manually on server
    "agent_daemon_env": [
        "scripts/agent_daemon.py",
        "systemd/masternoder-agent-daemon.service.example",
    ],
    # Leaderboard + /agents routing fix + service check script (upload-only, then run service_check with --restart-uwsgi)
    "service_check_backend": [
        "backend/routes/missing_endpoints_routes.py",
        "backend/routes/leaderboard_routes.py",
        "backend/services/unified_points_database.py",
        "scripts/service_check_all_components.py",
        "docs/SERVICE_CHECK_LEADERBOARD_AGENTS_FIX.md",
    ],
    # Investigate + remove leftover/outdated files on server (no uwsgi restart)
    "server_prune": [
        "scripts/server_orphan_scan.py",
        "scripts/server_prune_remote.sh",
        "scripts/server_cleanup_scan.py",
    ],
    # Live multi-wallet + venue-trading agents (code/config only — not local wallet JSON state)
    "exchange": [
        "backend/routes/crypto_exchange_routes.py",
        "backend/services/crypto_exchange_service.py",
        "backend/services/crypto_exchange_agent_service.py",
        "backend/services/exchange_binance_withdraw_service.py",
        "backend/services/exchange_multi_wallet_service.py",
        "backend/services/exchange_stable_markets_service.py",
        "backend/services/exchange_mn2_pool_service.py",
        "backend/services/exchange_venue_api_service.py",
        "backend/services/exchange_grid_bot_service.py",
        "backend/services/exchange_user_venue_execution_service.py",
        "backend/services/exchange_live_execution_service.py",
        "backend/services/exchange_arbitrage_service.py",
        "backend/services/exchange_sales_pool_service.py",
        "backend/services/mn2_spork_service.py",
        "data/crypto_exchange_config.json",
        "data/exchange_mn2_pool_config.json",
        "data/exchange_grid_bot_config.json",
        "scripts/exchange_multi_wallet_daemon.py",
        "scripts/exchange_master_daemon.py",
        "scripts/exchange_price_battle_daemon.py",
        "scripts/daemon_env.py",
        "data/exchange_price_battle_config.json",
        "backend/services/exchange_price_battle_service.py",
        "tests/unit/test_exchange_price_battle.py",
        "cron/exchange_master_tick.sh",
        "cron/exchange_price_battle_tick.sh",
        "cron/masternoder-price-battle.cron.d",
        "exchange/index.html",
        "profile/index.html",
        "wallets/index.html",
        "static/css/crypto-exchange.css",
        "static/css/profile-hub.css",
        "static/css/exchange-hub-sync.css",
        "static/js/crypto-exchange.js",
        "static/js/exchange-hub.js",
        "static/js/profile-hub.js",
        "static/js/profile-mn2-wallet.js",
        "static/js/wallet-swoop-hub.js",
        "tests/unit/test_exchange_multi_wallet.py",
        "tests/unit/test_exchange_stable_markets.py",
        "tests/unit/test_exchange_agent_venue_trading.py",
    ],
}

# Built at import: every root */index.html + static/js|css|html|data (see _static_pages_manifest)
MANIFESTS["static_pages"] = _static_pages_manifest()


# When using this manifest, restart both Gunicorn units (nginx upstream uses :5000 + :5001).
# uWSGI units are rollback-only and must stay disabled while Gunicorn is primary.
RESTART_APP_FOR = frozenset({
    "generator_recent",
    "monitor",
    "mn2_env",
    "mn2_staking",
    "camgirls",
    "trophies",
    "nft_market",
    "exchange",
    "compendium",
    "create_app_release",
    "game_hub",
    "casino",
    "config",
    "agent_daemon_env",
    "service_check_backend",
})
# Back-compat alias for older call sites / docs that still say "vidgenerator".
RESTART_VIDGENERATOR_ONLY_FOR = RESTART_APP_FOR
GUNICORN_UNITS = (
    "gunicorn-masternoder",
    "gunicorn-masternoder-5001",
)
# HTML/CSS/JS under /var/www/html — clear nginx cache + reload nginx only (no app restart)
RESTART_NGINX_ONLY_FOR = frozenset({"static_pages", "well_known", "camgirls_media"})

_WELL_KNOWN_PREFIX = "static/.well-known/"


def _needs_well_known_webroot_sync(files, manifest_names):
    """True when deploy uploads casino mobile association files under static/.well-known/."""
    if manifest_names and "well_known" in manifest_names:
        return True
    return any(f.replace("\\", "/").startswith(_WELL_KNOWN_PREFIX) for f in files)


def _sync_well_known_webroot(ssh):
    """Mirror static/.well-known/* to /.well-known/ for nginx root URL (see docs/CASINO_DEPLOY_OPS.md)."""
    cmd = (
        f"mkdir -p {REMOTE_BASE}/.well-known && "
        f"cp -a {REMOTE_BASE}/static/.well-known/* {REMOTE_BASE}/.well-known/ && "
        f"ls -1 {REMOTE_BASE}/.well-known/"
    )
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=15)
    out = (stdout.read() or b"").decode(errors="replace").strip()
    err = (stderr.read() or b"").decode(errors="replace").strip()
    if out:
        print(f"  {out.replace(chr(10), chr(10) + '  ')}")
    if err and "No such file" not in err:
        print(f"  [WARN] {err[:300]}")
    stdin, stdout, stderr = ssh.exec_command(
        f"test -f {REMOTE_BASE}/.well-known/assetlinks.json && echo OK", timeout=5
    )
    if (stdout.read() or b"").decode().strip() == "OK":
        print("  [OK] /.well-known/ synced from static/.well-known/")
    else:
        print("  [WARN] /.well-known/assetlinks.json missing after sync — check upload paths")


def run_server_prune(server_pass=None, with_disk=False):
    """SSH: upload prune scripts, print investigation, run safe cleanup (no service restart)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
    import server_orphan_scan as orphan  # noqa: E402

    if not server_pass:
        server_pass = require_deploy_pass()
    ssh = None
    sftp = None
    try:
        print("=" * 60)
        print("SERVER PRUNE — investigate + safe cleanup")
        print("=" * 60)
        print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        print()

        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        os.chdir(base)

        ssh, auth_method, _ = connect_deploy_ssh(server_pass)
        sftp = ssh.open_sftp()
        print(f"  [OK] Connected ({auth_method})")
        print()

        for local in MANIFESTS["server_prune"]:
            if not os.path.isfile(local):
                continue
            remote = f"{REMOTE_BASE}/{local.replace(os.sep, '/')}"
            ssh.exec_command(f"mkdir -p '{os.path.dirname(remote)}'", timeout=5)
            with open(local, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            with sftp.file(remote, "w") as rf:
                rf.write(content)
            print(f"  [OK] uploaded {local}")
        sftp.close()
        print()

        report = orphan.investigate(ssh)
        print("\n".join(report))
        print("\n--- CLEANUP ---")
        for line in orphan.cleanup(ssh, yes=True, with_disk=with_disk):
            print(f"  [OK] {line}")

        print("\n" + "=" * 60)
        print("SERVER PRUNE COMPLETE (no uwsgi restart)")
        print("=" * 60)
        return True
    except Exception as e:
        print(f"[ERROR] {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        if sftp:
            try:
                sftp.close()
            except Exception:
                pass
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass


# One-shot: NFT hub + portal nav tema + trophies + page routes + PayPal (see docs in commit message).
HUB_ROLLOUT_COMPONENTS = ("static_pages", "trophies", "nft_market", "fix_404")

HUB_ROLLOUT_EXTRAS = []


def _hub_rollout_category_gifs():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cat_dir = os.path.join(root, "static", "img", "nav", "categories")
    out = []
    if os.path.isdir(cat_dir):
        for fn in sorted(os.listdir(cat_dir)):
            if fn.lower().endswith(".gif"):
                out.append(f"static/img/nav/categories/{fn}")
    return out


def _hub_rollout_nav_svgs():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    nav_dir = os.path.join(root, "static", "img", "nav")
    out = []
    if os.path.isdir(nav_dir):
        for fn in sorted(os.listdir(nav_dir)):
            if fn.lower().endswith(".svg"):
                out.append(f"static/img/nav/{fn}")
    return out


def _camgirls_media_batch_size() -> int:
    try:
        return max(5, min(80, int(os.environ.get("CAMGIRLS_MEDIA_BATCH_SIZE") or "40")))
    except (TypeError, ValueError):
        return 40


def _camgirls_media_slugs(root: str) -> list[str]:
    media_root = os.path.join(root, "static", "camgirls", "media")
    if not os.path.isdir(media_root):
        return []
    return sorted(
        d for d in os.listdir(media_root) if os.path.isdir(os.path.join(media_root, d))
    )


def _camgirls_media_manifest():
    """Legacy listing of every media file (for --list-files / diagnostics only)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    media_root = os.path.join(root, "static", "camgirls", "media")
    out = []
    if not os.path.isdir(media_root):
        return out
    for dirpath, _dirs, filenames in os.walk(media_root):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            out.append(rel)
    return sorted(out)


def _merge_manifest_files(manifest_names):
    """Merge file lists from multiple manifests, preserving order and deduplicating.

    ``camgirls`` is slim (code/data/UI). Media (~2k files) is uploaded separately via
    the ``camgirls_media`` manifest as tar batches — do not expand into this list.
    """
    files = []
    seen = set()
    for name in manifest_names:
        if name == "camgirls_media":
            continue
        for path in MANIFESTS[name]:
            if path not in seen:
                seen.add(path)
                files.append(path)
    return files


def run_camgirls_media(*, server_pass=None, upload_only: bool = False) -> bool:
    """Upload static/camgirls/media (+ brand-pack zips) as tar.gz batches over SFTP."""
    if not server_pass:
        server_pass = require_deploy_pass()
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(base)
    slugs = _camgirls_media_slugs(base)
    batch_size = _camgirls_media_batch_size()
    zip_dir = os.path.join(base, "content", "digital_goods", "camgirls")
    zip_names = (
        sorted(fn for fn in os.listdir(zip_dir) if fn.endswith(".zip"))
        if os.path.isdir(zip_dir)
        else []
    )

    print("=" * 60)
    print("DEPLOY: camgirls_media (tar batches)")
    print(f"  slugs={len(slugs)} batch_size={batch_size} brand_zips={len(zip_names)}")
    print("=" * 60)
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print()

    ssh = None
    sftp = None
    try:
        print("[1/3] Connecting...")
        ssh, auth_method, _ = connect_deploy_ssh(server_pass)
        sftp = ssh.open_sftp()
        print(f"  [OK] Connected ({auth_method})")
        print()

        remote_tmp = "/tmp/camgirls_media_batches"
        ssh.exec_command(f"mkdir -p {remote_tmp} '{REMOTE_BASE}/static/camgirls/media' "
                         f"'{REMOTE_BASE}/content/digital_goods/camgirls'", timeout=15)
        time.sleep(0.3)

        print("[2/3] Uploading media batches...")
        batches = [slugs[i : i + batch_size] for i in range(0, len(slugs), batch_size)] or [[]]
        for idx, batch in enumerate(batches, start=1):
            if not batch:
                print("  [SKIP] no media slugs locally")
                break
            local_tar = os.path.join(tempfile.gettempdir(), f"camgirls_media_{idx:02d}.tar.gz")
            media_root = os.path.join(base, "static", "camgirls", "media")
            with tarfile.open(local_tar, "w:gz") as tar:
                for slug in batch:
                    slug_path = os.path.join(media_root, slug)
                    tar.add(slug_path, arcname=slug)
            remote_tar = f"{remote_tmp}/batch_{idx:02d}.tar.gz"
            size_mb = os.path.getsize(local_tar) / (1024 * 1024)
            print(f"  [{idx}/{len(batches)}] {len(batch)} slugs ({size_mb:.1f} MiB) → {remote_tar}")
            sftp.put(local_tar, remote_tar)
            extract_cmd = (
                f"tar -xzf {remote_tar} -C {REMOTE_BASE}/static/camgirls/media && "
                f"rm -f {remote_tar} && echo OK_BATCH_{idx}"
            )
            _, stdout, stderr = ssh.exec_command(extract_cmd, timeout=180)
            stdout.channel.settimeout(180)
            out = (stdout.read() or b"").decode(errors="replace").strip()
            err = (stderr.read() or b"").decode(errors="replace").strip()
            try:
                os.remove(local_tar)
            except OSError:
                pass
            if "OK_BATCH_" not in out:
                print(f"  [ERROR] extract batch {idx}: {out or err}"[:300])
                return False
            print(f"  [OK] batch {idx}/{len(batches)}")

        if zip_names:
            print()
            print("  Brand-pack zips...")
            zip_batches = [zip_names[i : i + batch_size] for i in range(0, len(zip_names), batch_size)]
            for idx, batch in enumerate(zip_batches, start=1):
                local_tar = os.path.join(tempfile.gettempdir(), f"camgirls_zips_{idx:02d}.tar.gz")
                with tarfile.open(local_tar, "w:gz") as tar:
                    for fn in batch:
                        tar.add(os.path.join(zip_dir, fn), arcname=fn)
                remote_tar = f"{remote_tmp}/zips_{idx:02d}.tar.gz"
                size_mb = os.path.getsize(local_tar) / (1024 * 1024)
                print(f"  [zip {idx}/{len(zip_batches)}] {len(batch)} files ({size_mb:.1f} MiB)")
                sftp.put(local_tar, remote_tar)
                extract_cmd = (
                    f"tar -xzf {remote_tar} -C {REMOTE_BASE}/content/digital_goods/camgirls && "
                    f"rm -f {remote_tar} && echo OK_ZIP_{idx}"
                )
                _, stdout, stderr = ssh.exec_command(extract_cmd, timeout=180)
                stdout.channel.settimeout(180)
                out = (stdout.read() or b"").decode(errors="replace").strip()
                err = (stderr.read() or b"").decode(errors="replace").strip()
                try:
                    os.remove(local_tar)
                except OSError:
                    pass
                if "OK_ZIP_" not in out:
                    print(f"  [ERROR] extract zips {idx}: {out or err}"[:300])
                    return False
                print(f"  [OK] zip batch {idx}/{len(zip_batches)}")

        print()
        if upload_only:
            print("=" * 60)
            print("UPLOAD COMPLETE (camgirls_media, no nginx reload)")
            print("=" * 60)
        else:
            print("[3/3] Reloading nginx (static assets)...")
            ssh.exec_command("nginx -t 2>&1 || true", timeout=10)
            ssh.exec_command(
                "systemctl reload nginx 2>&1 || systemctl restart nginx 2>&1 || true",
                timeout=15,
            )
            print("  [OK] Nginx reloaded")
            print("=" * 60)
            print("DEPLOY COMPLETE (camgirls_media)")
            print("=" * 60)
        ssh.close()
        return True
    except Exception as e:
        print(f"[ERROR] {e}")
        import traceback
        traceback.print_exc()
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass
        return False


def _resolve_restart_services(manifest_names, upload_only):
    names = set(manifest_names)
    if names & RESTART_APP_FOR:
        print("(Restart: gunicorn-masternoder + gunicorn-masternoder-5001)")
        return list(GUNICORN_UNITS)
    if names & RESTART_NGINX_ONLY_FOR and not upload_only:
        print("(Restart: nginx reload only — static HTML/CSS/JS)")
        return ["__nginx_static__"]
    return None


def _restart_gunicorn_stack(ssh, wait_s=8):
    """Restart Gunicorn primaries; keep uWSGI stopped so it cannot steal :5000/:5001."""
    for uwsgi_unit in (
        "uwsgi-vidgenerator",
        "uwsgi-vidgenerator-5001",
        "uwsgi",
    ):
        ssh.exec_command(
            f"systemctl stop {uwsgi_unit} 2>/dev/null || true; "
            f"systemctl disable {uwsgi_unit} 2>/dev/null || true",
            timeout=15,
        )
    for svc in GUNICORN_UNITS:
        ssh.exec_command(f"systemctl restart {svc} 2>&1 || true", timeout=30)
        time.sleep(wait_s)


def run(files, upload_only=False, restart_services=None, manifest_name=None, manifest_names=None, server_pass=None):
    if not server_pass:
        server_pass = require_deploy_pass()
    _manifests = set(manifest_names or ([] if manifest_name is None else [manifest_name]))
    ssh = None
    sftp = None
    try:
        print("=" * 60)
        print("DEPLOY:", " ".join(files[:3]) + (" ..." if len(files) > 3 else ""))
        if upload_only:
            print("(upload only — no cache clear, no restart)")
        print("=" * 60)
        print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        print()

        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        os.chdir(base)

        step = "[1/2]" if upload_only else "[1/4]"
        print(f"{step} Connecting...")
        ssh, auth_method, _ = connect_deploy_ssh(server_pass)
        sftp = ssh.open_sftp()
        print(f"  [OK] Connected ({auth_method})")
        print()

        step = "[2/2]" if upload_only else "[2/4]"
        print(f"{step} Uploading files...")
        deployed = 0
        for local in files:
            if not os.path.exists(local):
                print(f"  [SKIP] {local} (missing)")
                continue
            remote = f"{REMOTE_BASE}/{local.replace(os.sep, '/')}"
            remote_dir = os.path.dirname(remote)
            try:
                ssh.exec_command(f"mkdir -p '{remote_dir}'", timeout=5)
                time.sleep(0.2)
            except Exception:
                pass
            try:
                # Binary-safe upload: text mode + UTF-8 replace corrupts ico/gif/png/webp.
                _bin_ext = (
                    ".ico", ".gif", ".png", ".jpg", ".jpeg", ".webp", ".svgz",
                    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp4", ".webm",
                    ".mp3", ".wav", ".pdf", ".zip", ".gz", ".tgz", ".bz2",
                    ".7z", ".wasm", ".bin", ".sqlite", ".db",
                )
                use_binary = local.lower().endswith(_bin_ext)
                if use_binary:
                    with open(local, "rb") as f:
                        content = f.read()
                    with sftp.file(remote, "wb") as rf:
                        rf.write(content)
                else:
                    with open(local, "r", encoding="utf-8", errors="replace") as f:
                        content = f.read()
                    with sftp.file(remote, "w") as rf:
                        rf.write(content)
                print(f"  [OK] {local}")
                deployed += 1
            except Exception as e:
                print(f"  [ERROR] {local}: {e}")
        sftp.close()
        print(f"  [SUMMARY] {deployed} files uploaded")
        print()

        if _needs_well_known_webroot_sync(files, _manifests):
            print("[2a] Well-known web root sync...")
            _sync_well_known_webroot(ssh)
            print()

        if "create_app_release" in _manifests and not upload_only:
            print("[2aa] Create App writable data permissions...")
            for rel in (
                "data/encoder_v2_progress.json",
                "data/encoder_v2_ops_metrics.json",
                "data/encoder_orders.json",
                "data/discord_customer_index.json",
                "data/encoder_customer_fulfillment.json",
                "data/ledger_customer_controls.json",
                "data/ledger_customer_index.json",
            ):
                ssh.exec_command(
                    f"chown www-data:www-data {REMOTE_BASE}/{rel} "
                    f"&& chmod 664 {REMOTE_BASE}/{rel} 2>/dev/null || true",
                    timeout=10,
                )
            ssh.exec_command(
                f"mkdir -p {REMOTE_BASE}/logs/unified_points "
                f"&& chown -R www-data:www-data {REMOTE_BASE}/logs/unified_points "
                f"&& chmod 775 {REMOTE_BASE}/logs/unified_points 2>/dev/null || true",
                timeout=15,
            )
            print("  [OK] encoder/discord writable data -> www-data")
            print()

        # If we uploaded systemd units, install them so EnvironmentFile=.env is used
        systemd_units = [f for f in files if f.replace("\\", "/").startswith("systemd/") and f.endswith(".service")]
        if systemd_units and not upload_only:
            print("[2b] Installing systemd units...")
            for unit in (
                "gunicorn-masternoder.service",
                "gunicorn-masternoder-5001.service",
                "uwsgi-vidgenerator.service",
                "uwsgi-vidgenerator-5001.service",
            ):
                ssh.exec_command(f"cp {REMOTE_BASE}/systemd/{unit} /etc/systemd/system/ 2>/dev/null && echo OK", timeout=5)
                time.sleep(0.5)
            ssh.exec_command("systemctl daemon-reload", timeout=10)
            print("  [OK] systemd units installed and daemon-reloaded")
            print()

        # MN2 deposit scanner: executable + /etc/cron.d/ (manifest mn2_env)
        if "mn2_env" in _manifests and not upload_only:
            print("[2c] MN2 scanner cron...")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/mn2_scan_deposits.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-mn2-scan.cron.d /etc/cron.d/masternoder-mn2-scan && chmod 644 /etc/cron.d/masternoder-mn2-scan",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command("test -f /etc/cron.d/masternoder-mn2-scan && echo OK", timeout=5)
            out = (stdout.read() or b"").decode().strip()
            if out == "OK":
                print("  [OK] /etc/cron.d/masternoder-mn2-scan (every 5 min)")
            else:
                print("  [WARN] cron.d install may have failed — check root and /etc/cron.d/")

            # MN2 staking reward accrual cron (hourly)
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/mn2_accrue_rewards.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-mn2-accrue.cron.d /etc/cron.d/masternoder-mn2-accrue && chmod 644 /etc/cron.d/masternoder-mn2-accrue",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command("test -f /etc/cron.d/masternoder-mn2-accrue && echo OK", timeout=5)
            out2 = (stdout.read() or b"").decode().strip()
            print("  [OK] /etc/cron.d/masternoder-mn2-accrue (hourly)" if out2 == "OK"
                  else "  [WARN] staking accrual cron.d install may have failed")
            print()

        if "mn2_staking" in _manifests and not upload_only:
            print("[2e] System logbook cron...")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/system_log_check.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-system-log-check.cron.d "
                f"/etc/cron.d/masternoder-system-log-check 2>/dev/null && "
                f"chmod 644 /etc/cron.d/masternoder-system-log-check 2>/dev/null || true",
                timeout=10,
            )
            ssh.exec_command(
                f"mkdir -p {REMOTE_BASE}/logs/system && "
                f"chown -R www-data:www-data {REMOTE_BASE}/logs/system && "
                f"chmod -R u+rwX,g+rwX {REMOTE_BASE}/logs/system",
                timeout=10,
            )
            time.sleep(0.2)
            stdin, stdout, stderr = ssh.exec_command(
                "test -f /etc/cron.d/masternoder-system-log-check && echo OK", timeout=5
            )
            out_log = (stdout.read() or b"").decode().strip()
            print("  [OK] /etc/cron.d/masternoder-system-log-check (every 5 min)" if out_log == "OK"
                  else "  [WARN] system logbook cron.d install may have failed")

            print("[2f] MN2 masternode hosting post-deploy...")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/mn2_masternode_provision.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-mn2-masternode-provision.cron.d "
                f"/etc/cron.d/masternoder-mn2-masternode-provision 2>/dev/null && "
                f"chmod 644 /etc/cron.d/masternoder-mn2-masternode-provision 2>/dev/null || true",
                timeout=10,
            )
            seed_cmd = (
                f"cd {REMOTE_BASE} && "
                "SECRET=$(grep -E '^(MN2_OPS_SECRET|MN2_SCAN_SECRET)=' .env | head -1 | cut -d= -f2- | tr -d '\\r\"') && "
                "for n in 2 3 4 5; do "
                "curl -s -X POST -H 'Content-Type: application/json' -H \"X-Ops-Secret: $SECRET\" "
                "-d \"{\\\"id\\\":\\\"platform-mn-$n\\\",\\\"label\\\":\\\"Masternoder.dk fleet #$n\\\","
                "\\\"status\\\":\\\"queued\\\",\\\"notes\\\":\\\"Platform expansion slot\\\"}\" "
                "http://127.0.0.1:5000/api/mn2/masternode/hosts; echo; done && "
                "curl -s http://127.0.0.1:5000/api/mn2/masternode/service | head -c 800"
            )
            stdin, stdout, stderr = ssh.exec_command(seed_cmd, timeout=60)
            out = (stdout.read() or b"").decode(errors="replace").strip()
            if out:
                print(f"  {out[:600]}")
            print("  [OK] masternode provision cron + fleet seed (platform-mn-2..5)")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/discord_game_fanout.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-discord-game.cron.d /etc/cron.d/masternoder-discord-game "
                f"&& chmod 644 /etc/cron.d/masternoder-discord-game",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command(
                "test -f /etc/cron.d/masternoder-discord-game && echo OK", timeout=5
            )
            out_dg = (stdout.read() or b"").decode().strip()
            print("  [OK] /etc/cron.d/masternoder-discord-game (every 15 min)" if out_dg == "OK"
                  else "  [WARN] discord game cron.d install may have failed")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/discord_market_fanout.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-discord-market.cron.d /etc/cron.d/masternoder-discord-market "
                f"&& chmod 644 /etc/cron.d/masternoder-discord-market",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command(
                "test -f /etc/cron.d/masternoder-discord-market && echo OK", timeout=5
            )
            out_dm = (stdout.read() or b"").decode().strip()
            print("  [OK] /etc/cron.d/masternoder-discord-market (every 15 min)" if out_dm == "OK"
                  else "  [WARN] discord market cron.d install may have failed")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/monetization_cron.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-monetization.cron.d /etc/cron.d/masternoder-monetization "
                f"&& chmod 644 /etc/cron.d/masternoder-monetization",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command(
                "test -f /etc/cron.d/masternoder-monetization && echo OK", timeout=5
            )
            out_mon = (stdout.read() or b"").decode().strip()
            print("  [OK] /etc/cron.d/masternoder-monetization (daily 09:00 UTC)" if out_mon == "OK"
                  else "  [WARN] monetization cron.d install may have failed")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/revenue_pulse_cron.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-revenue-pulse.cron.d /etc/cron.d/masternoder-revenue-pulse "
                f"&& chmod 644 /etc/cron.d/masternoder-revenue-pulse",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command(
                "test -f /etc/cron.d/masternoder-revenue-pulse && echo OK", timeout=5
            )
            out_rp = (stdout.read() or b"").decode().strip()
            print("  [OK] /etc/cron.d/masternoder-revenue-pulse (Mon 10:00 UTC)" if out_rp == "OK"
                  else "  [WARN] revenue pulse cron.d install may have failed")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/margin_report_cron.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-margin-report.cron.d /etc/cron.d/masternoder-margin-report "
                f"&& chmod 644 /etc/cron.d/masternoder-margin-report",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command(
                "test -f /etc/cron.d/masternoder-margin-report && echo OK", timeout=5
            )
            out_mr = (stdout.read() or b"").decode().strip()
            print("  [OK] /etc/cron.d/masternoder-margin-report (Tue 10:00 UTC)" if out_mr == "OK"
                  else "  [WARN] margin report cron.d install may have failed")
            _mn2_apply_config_permissions(ssh)

        if "config" in _manifests and not upload_only:
            _mn2_apply_config_permissions(ssh)

        if "knowledge_cron_env" in _manifests and not upload_only:
            print("[2d] Knowledge-sharing report cron (reporter_agent)...")
            ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/knowledge_sharing_report.sh 2>/dev/null || true", timeout=5)
            ssh.exec_command(
                f"cp {REMOTE_BASE}/cron/masternoder-knowledge-report.cron.d /etc/cron.d/masternoder-knowledge-report && chmod 644 /etc/cron.d/masternoder-knowledge-report",
                timeout=10,
            )
            time.sleep(0.3)
            stdin, stdout, stderr = ssh.exec_command(
                "test -f /etc/cron.d/masternoder-knowledge-report && echo OK", timeout=5
            )
            out = (stdout.read() or b"").decode().strip()
            if out == "OK":
                print("  [OK] /etc/cron.d/masternoder-knowledge-report (daily)")
            else:
                print("  [WARN] knowledge cron.d install may have failed")
            print()

        if "agents_cron_env" in _manifests and not upload_only:
            print("[2e] Agent platform crons (daily / weekly / monthly + blueprint/API)...")
            for sh in (
                "agents_cron_daily.sh",
                "agents_cron_weekly.sh",
                "agents_cron_monthly.sh",
                "agents_blueprint_route_fixer.sh",
                "agents_api_service_skill.sh",
                "agents_trader.sh",
            ):
                ssh.exec_command(f"chmod +x {REMOTE_BASE}/cron/{sh} 2>/dev/null || true", timeout=5)
            for cd, remote_name in (
                ("masternoder-agents-daily.cron.d", "masternoder-agents-daily"),
                ("masternoder-agents-weekly.cron.d", "masternoder-agents-weekly"),
                ("masternoder-agents-monthly.cron.d", "masternoder-agents-monthly"),
                ("masternoder-agents-blueprint-route.cron.d", "masternoder-agents-blueprint-route"),
                ("masternoder-agents-api-service.cron.d", "masternoder-agents-api-service"),
                ("masternoder-agents-trader.cron.d", "masternoder-agents-trader"),
            ):
                ssh.exec_command(
                    f"cp {REMOTE_BASE}/cron/{cd} /etc/cron.d/{remote_name} && chmod 644 /etc/cron.d/{remote_name}",
                    timeout=10,
                )
                time.sleep(0.15)
            print("  [OK] /etc/cron.d/masternoder-agents-* (daily, weekly, monthly, blueprint-route, api-service, trader)")
            print()

        if "camgirls" in _manifests and not upload_only:
            print("[2g] Camgirls post-deploy (venv deps + script perms)...")
            ssh.exec_command(
                f"chmod +x {REMOTE_BASE}/scripts/camgirls_py.sh 2>/dev/null || true",
                timeout=5,
            )
            dep_cmd = (
                f"cd {REMOTE_BASE} && "
                "if [ -x ./.venv/bin/python ]; then "
                "./.venv/bin/python -m ensurepip --upgrade 2>/dev/null || true; "
                "./.venv/bin/python -m pip install -q 'requests>=2.32.0,<2.34' 2>/dev/null || "
                "SITE=$(./.venv/bin/python -c 'import site; print(site.getsitepackages()[0])' 2>/dev/null) && "
                "[ -n \"$SITE\" ] && python3 -m pip install -q -t \"$SITE\" 'requests>=2.32.0,<2.34' 2>/dev/null || true; "
                "fi"
            )
            stdin, stdout, stderr = ssh.exec_command(dep_cmd, timeout=120)
            stdout.channel.recv_exit_status()
            err = (stderr.read() or b"").decode(errors="replace").strip()
            if err and "error" in err.lower():
                print(f"  [WARN] pip install requests: {err[:200]}")
            else:
                print("  [OK] .venv requests (MN2 payout RPC)")
            # Catalog sync is fast; media generation for a large roster can exceed SSH
            # channel timeouts — media ships via the camgirls media manifest instead.
            sync_cmd = (
                f"cd {REMOTE_BASE} && bash scripts/camgirls_py.sh "
                "scripts/camgirls_sync_catalog_db.py 2>&1 | tail -5"
            )
            _, sync_out, sync_err = ssh.exec_command(sync_cmd, timeout=180)
            sync_out.channel.settimeout(180)
            try:
                sync_text = (sync_out.read() or b"").decode(errors="replace").strip()
            except Exception as exc:
                sync_text = f"(sync read failed: {exc})"
            if sync_text:
                print(f"  [catalog-db] {sync_text.split(chr(10))[-1][:160]}")
            gen_mode = (os.environ.get("CAMGIRLS_DEPLOY_GENERATE_MEDIA") or "").strip().lower()
            if gen_mode in ("1", "true", "yes"):
                gen_cmd = (
                    f"cd {REMOTE_BASE} && bash scripts/camgirls_py.sh "
                    "scripts/camgirls_generate_performer_media.py --skip-preview 2>&1 | tail -5"
                )
                _, gen_out, _ = ssh.exec_command(gen_cmd, timeout=900)
                gen_out.channel.settimeout(900)
                try:
                    gen_text = (gen_out.read() or b"").decode(errors="replace").strip()
                except Exception as exc:
                    gen_text = f"(media read failed: {exc})"
                if gen_text:
                    print(f"  [media] {gen_text.split(chr(10))[-1][:120]}")
            else:
                print("  [media] skipped (set CAMGIRLS_DEPLOY_GENERATE_MEDIA=1 to run on server)")
            provision_cmd = (
                f"cd {REMOTE_BASE} && bash scripts/camgirls_py.sh "
                "scripts/camgirls_provision_payout_addresses.py 2>&1 | tail -12"
            )
            _, prov_out, _ = ssh.exec_command(provision_cmd, timeout=300)
            prov_out.channel.settimeout(300)
            try:
                prov_text = (prov_out.read() or b"").decode(errors="replace").strip()
            except Exception as exc:
                prov_text = f"(payout read failed: {exc})"
            if prov_text:
                print(f"  [payout] {prov_text.split(chr(10))[-1][:160]}")
            print()

        if upload_only:
            print("=" * 60)
            print("UPLOAD COMPLETE (no restart)")
            print("=" * 60)
            ssh.close()
            return True

        print("[3/4] Clearing cache...")
        ssh.exec_command(
            f"find {REMOTE_BASE} -type d -name __pycache__ -exec rm -rf {{}} + 2>/dev/null || true",
            timeout=30,
        )
        ssh.exec_command(
            f"find {REMOTE_BASE} -type f -name '*.pyc' -delete 2>/dev/null || true",
            timeout=30,
        )
        ssh.exec_command("rm -rf /var/cache/nginx/* 2>/dev/null || true", timeout=10)
        print("  [OK] Cache cleared")
        print()

        print("[4/4] Restarting services...")
        wait_s = 8
        if restart_services is not None and restart_services == ["__nginx_static__"]:
            ssh.exec_command("nginx -t 2>&1 || true", timeout=10)
            ssh.exec_command("systemctl reload nginx 2>&1 || systemctl restart nginx 2>&1 || true", timeout=15)
            print("  [OK] Nginx reloaded (static_pages deploy; gunicorn not restarted)")
        elif restart_services is not None:
            # Explicit app-unit list (usually GUNICORN_UNITS) — still keep uWSGI off ports.
            for uwsgi_unit in (
                "uwsgi-vidgenerator",
                "uwsgi-vidgenerator-5001",
                "uwsgi",
            ):
                ssh.exec_command(
                    f"systemctl stop {uwsgi_unit} 2>/dev/null || true; "
                    f"systemctl disable {uwsgi_unit} 2>/dev/null || true",
                    timeout=15,
                )
            for svc in restart_services:
                ssh.exec_command(f"systemctl restart {svc} 2>&1 || true", timeout=30)
                time.sleep(wait_s)
        else:
            ssh.exec_command("systemctl restart python-proxy 2>&1 || true", timeout=20)
            time.sleep(2)
            _restart_gunicorn_stack(ssh, wait_s=wait_s)
        for port in (5000, 5001):
            for _ in range(6):
                try:
                    stdin, stdout, stderr = ssh.exec_command(
                        f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{port}/casino/ 2>/dev/null || echo 000",
                        timeout=10,
                    )
                    out = (stdout.read() or b"").decode().strip()
                    if out and out != "000":
                        try:
                            c = int(out)
                            if 200 <= c < 600 or c in (301, 302):
                                print(f"  [OK] Upstream :{port}/casino/ -> {c}")
                                break
                        except Exception:
                            pass
                except Exception:
                    pass
                time.sleep(3)
            else:
                print(f"  [WARN] Upstream :{port} not ready (or /casino/ check timed out)")
        ssh.exec_command("nginx -t 2>&1 || true", timeout=10)
        ssh.exec_command("systemctl reload nginx 2>&1 || systemctl restart nginx 2>&1 || true", timeout=15)
        print("  [OK] Services restarted")
        print()
        print("=" * 60)
        print("DEPLOY COMPLETE")
        print("=" * 60)
        ssh.close()
        return True
    except Exception as e:
        print(f"[ERROR] {e}")
        import traceback
        traceback.print_exc()
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass
        return False


def _print_file_list(files, manifest_names=None):
    """Print merged upload set (missing local paths marked SKIP)."""
    if manifest_names:
        print(f"Manifests: {', '.join(manifest_names)}")
    print(f"Files ({len(files)}):")
    missing = 0
    for path in files:
        if os.path.exists(path):
            print(f"  {path}")
        else:
            print(f"  {path}  [missing locally]")
            missing += 1
    present = len(files) - missing
    print(f"Summary: {present} present, {missing} missing, {len(files)} total")


def main():
    args = sys.argv[1:]
    ask_pass = "--ask-pass" in args
    if ask_pass:
        args = [a for a in args if a != "--ask-pass"]
    upload_only = "--upload-only" in args
    if upload_only:
        args = [a for a in args if a != "--upload-only"]
    list_files = "--list-files" in args
    if list_files:
        args = [a for a in args if a != "--list-files"]
    with_disk = "--with-disk" in args
    if with_disk:
        args = [a for a in args if a != "--with-disk"]
    if not args:
        print("Usage: python scripts/deploy.py <manifest> [manifest ...] [--ask-pass] [--upload-only] [--list-files]")
        print("       python scripts/deploy.py --files path1 path2 [--ask-pass] [--upload-only] [--list-files]")
        print("  --ask-pass     Prompt for SSH password (ignores DEPLOY_PASS in .env and environment)")
        print("  --upload-only  SFTP files to the server only (no cache clear, no systemd/cron hooks, no service restart).")
        print("  --list-files   Print the merged file list and exit (no SSH).")
        print("Manifests:", ", ".join(MANIFESTS))
        sys.exit(1)
    hub_rollout = False
    if args and args[0].lower() == "hub_rollout":
        hub_rollout = True
        args = list(HUB_ROLLOUT_COMPONENTS) + [a for a in args[1:] if a.lower() != "hub_rollout"]

    manifest_names = None
    if args[0] == "--files":
        files = args[1:]
        if not files:
            print("--files requires at least one path")
            sys.exit(1)
        restart_services = None
    else:
        manifest_names = []
        for a in args:
            name = a.lower()
            if name not in MANIFESTS:
                print("Unknown manifest:", name, "| known:", ", ".join(MANIFESTS))
                sys.exit(1)
            manifest_names.append(name)
        if len(manifest_names) > 1:
            print(f"(Manifests: {', '.join(manifest_names)})")
        files = _merge_manifest_files(manifest_names)
        if hub_rollout:
            seen = set(files)
            for path in HUB_ROLLOUT_EXTRAS + _hub_rollout_category_gifs() + _hub_rollout_nav_svgs():
                if path not in seen:
                    seen.add(path)
                    files.append(path)
            print("(hub_rollout: merged static_pages + trophies + nft_market + fix_404 + nav assets)")
        restart_services = _resolve_restart_services(
            [n for n in manifest_names if n != "camgirls_media"],
            upload_only,
        )
    if list_files:
        _print_file_list(files, manifest_names)
        if manifest_names and "camgirls_media" in manifest_names:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            slugs = _camgirls_media_slugs(root)
            bs = _camgirls_media_batch_size()
            n_batches = (len(slugs) + bs - 1) // bs if slugs else 0
            print(
                f"camgirls_media: {len(slugs)} slugs → {n_batches} tar batches "
                f"(batch_size={bs}); not expanded into per-file SFTP list"
            )
        sys.exit(0)
    server_pass = require_deploy_pass(force_prompt=ask_pass)
    if args and args[0].lower() == "server_prune":
        ok = run_server_prune(server_pass=server_pass, with_disk=with_disk)
        sys.exit(0 if ok else 1)

    want_media = bool(manifest_names and "camgirls_media" in manifest_names)
    code_manifests = [n for n in (manifest_names or []) if n != "camgirls_media"]
    ok = True
    if code_manifests:
        ok = run(
            files,
            upload_only=upload_only,
            restart_services=restart_services,
            manifest_names=code_manifests,
            server_pass=server_pass,
        )
    elif files and not want_media:
        # --files path: no named manifest, still upload the explicit file list
        ok = run(
            files,
            upload_only=upload_only,
            restart_services=restart_services,
            server_pass=server_pass,
        )
    if ok and want_media:
        ok = run_camgirls_media(server_pass=server_pass, upload_only=upload_only)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
