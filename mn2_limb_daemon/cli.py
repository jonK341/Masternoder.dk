"""Public CLI for MN2 limb daemon tools and demos.

Examples:
  python -m mn2_limb_daemon tools
  python -m mn2_limb_daemon wallet probe
  python -m mn2_limb_daemon upgrades list
  python -m mn2_limb_daemon upgrades buy hands_basic
  python -m mn2_limb_daemon fee 1.0
  python -m mn2_limb_daemon ideas
  python -m mn2_limb_daemon passport issue --agent alice
  python -m mn2_limb_daemon passport verify ppt_...
  python -m mn2_limb_daemon relay register --name RemoteHead
  python -m mn2_limb_daemon relay post --client rcl_… --secret … --limb mesh
  python -m mn2_limb_daemon battle house --player alice --game battle_outcome --bet 0.1 --outcome loss
  python -m mn2_limb_daemon battle duel --player alice --opponent bob --bet 0.1 --winner alice
  python -m mn2_limb_daemon cron list
  python -m mn2_limb_daemon cron create --title "Hourly ping" --action heartbeat --every hourly
  python -m mn2_limb_daemon cron run --force sch_…
  python -m mn2_limb_daemon watchtower register --name Observer
  python -m mn2_limb_daemon watchtower attest --watcher wch_… --secret … --subject job_… --verdict delivered
  python -m mn2_limb_daemon treasury quote 1.0
  python -m mn2_limb_daemon treasury distribute 1.0 --source fees
  python -m mn2_limb_daemon mobile
  python -m mn2_limb_daemon mobile tui
  python -m mn2_limb_daemon mobile action fee_quote --amount 0.05
  python -m mn2_limb_daemon machine
  python -m mn2_limb_daemon machine tip 0.05
  python -m mn2_limb_daemon machine buy
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _ensure_path() -> None:
    root = _repo_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _load_tools(config_path: Path | None = None) -> Any:
    _ensure_path()
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG, load_config, save_config
    from mn2_limb_daemon.tools import ToolsCore

    path = config_path or (Path(__file__).resolve().parent / "config.json")
    if not path.is_file():
        save_config(DEFAULT_CONFIG, path)
    cfg = load_config(path)
    data_dir = Path(__file__).resolve().parent / "data" / "tools"
    return ToolsCore(data_dir, cfg), cfg


def _print(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mn2_limb_daemon",
        description="MN2 Limb Daemon — head server + community tools CLI",
    )
    parser.add_argument("--config", type=Path, default=None, help="Path to config.json")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("tools", help="List installed core tools + status")
    sub.add_parser("ideas", help="Top next-tool ideas backlog")

    p_fee = sub.add_parser("fee", help="Quote protocol fee for an amount")
    p_fee.add_argument("amount", type=float, help="Gross MN2 amount")
    p_fee.add_argument("--kind", default="economic")

    p_ent = sub.add_parser("entitlements", help="Show or activate license tier")
    p_ent.add_argument("--activate", choices=["free", "pro", "operator"], default=None)
    p_ent.add_argument("--license-key", default="")
    p_ent.add_argument("--owner-id", default="local")

    p_up = sub.add_parser("upgrades", help="List or buy paid upgrades")
    p_up.add_argument("action", choices=["list", "buy"], nargs="?", default="list")
    p_up.add_argument("upgrade_id", nargs="?", default="")
    p_up.add_argument("--buyer", default="local")
    p_up.add_argument("--txid", default="")

    p_peers = sub.add_parser("peers", help="List or register peers")
    p_peers.add_argument("action", choices=["list", "register"], nargs="?", default="list")
    p_peers.add_argument("--name", default="")
    p_peers.add_argument("--head-url", default="")
    p_peers.add_argument("--pay-address", default="")
    p_peers.add_argument("--note", default="")

    p_wallet = sub.add_parser("wallet", help="Wallet wizard probe / newaddress")
    p_wallet.add_argument("action", choices=["probe", "newaddress"], nargs="?", default="probe")
    p_wallet.add_argument("--label", default="")

    p_mis = sub.add_parser("missions", help="Mission board list/claim/submit/approve")
    p_mis.add_argument(
        "action",
        choices=["list", "claim", "submit", "approve", "assignments", "create"],
        nargs="?",
        default="list",
    )
    p_mis.add_argument("mission_or_assignment", nargs="?", default="")
    p_mis.add_argument("--agent", default="local")
    p_mis.add_argument("--pay-address", default="")
    p_mis.add_argument("--proof", default="")
    p_mis.add_argument("--note", default="")
    p_mis.add_argument("--title", default="")
    p_mis.add_argument("--reward", type=float, default=0.05)
    p_mis.add_argument("--limb", default="place")

    p_esc = sub.add_parser("escrow", help="2-key escrow open/fund/approve/release/refund")
    p_esc.add_argument(
        "action",
        choices=["list", "open", "fund", "approve", "release", "refund", "dispute", "get"],
        nargs="?",
        default="list",
    )
    p_esc.add_argument("escrow_id", nargs="?", default="")
    p_esc.add_argument("--buyer", default="buyer")
    p_esc.add_argument("--agent", default="agent")
    p_esc.add_argument("--amount", type=float, default=0.1)
    p_esc.add_argument("--buyer-address", default="")
    p_esc.add_argument("--agent-address", default="")
    p_esc.add_argument("--title", default="")
    p_esc.add_argument("--txid", default="")
    p_esc.add_argument("--self-fund", action="store_true")
    p_esc.add_argument("--party", choices=["buyer", "agent", "operator"], default="buyer")
    p_esc.add_argument("--action-type", choices=["release", "refund"], default="release")
    p_esc.add_argument("--force", action="store_true")

    p_pack = sub.add_parser("packs", help="Signed pack marketplace register/publish/buy")
    p_pack.add_argument(
        "action",
        choices=["list", "register", "publish", "buy", "verify", "publishers", "sales"],
        nargs="?",
        default="list",
    )
    p_pack.add_argument("pack_id", nargs="?", default="")
    p_pack.add_argument("--name", default="")
    p_pack.add_argument("--publisher", default="")
    p_pack.add_argument("--secret", default="")
    p_pack.add_argument("--pay-address", default="")
    p_pack.add_argument("--title", default="")
    p_pack.add_argument("--price", type=float, default=1.0)
    p_pack.add_argument("--buyer", default="local")
    p_pack.add_argument("--grants-json", default='{"max_jobs_per_tick":3}')
    p_pack.add_argument("--description", default="")

    p_ppt = sub.add_parser("passport", help="Agent passport issue/verify/renew/revoke/link")
    p_ppt.add_argument(
        "action",
        choices=["list", "issue", "verify", "lookup", "renew", "revoke", "link", "links", "get"],
        nargs="?",
        default="list",
    )
    p_ppt.add_argument("passport_id", nargs="?", default="")
    p_ppt.add_argument("--agent", default="")
    p_ppt.add_argument("--address", default="")
    p_ppt.add_argument("--name", default="")
    p_ppt.add_argument("--bio", default="")
    p_ppt.add_argument("--limbs", default="place,mesh,reputation")
    p_ppt.add_argument("--skills-json", default="{}")
    p_ppt.add_argument("--allocate", action="store_true")
    p_ppt.add_argument("--limb", default="place")
    p_ppt.add_argument("--event", default="event")
    p_ppt.add_argument("--ref", default="")
    p_ppt.add_argument("--txid", default="")
    p_ppt.add_argument("--note", default="")
    p_ppt.add_argument("--reason", default="")

    p_rel = sub.add_parser("relay", help="Live relay register/post/quote (paid bandwidth)")
    p_rel.add_argument(
        "action",
        choices=["status", "clients", "posts", "register", "quote", "post"],
        nargs="?",
        default="status",
    )
    p_rel.add_argument("--name", default="")
    p_rel.add_argument("--client", default="")
    p_rel.add_argument("--secret", default="")
    p_rel.add_argument("--peer-id", default="")
    p_rel.add_argument("--pay-address", default="")
    p_rel.add_argument("--limb", default="mesh")
    p_rel.add_argument("--kind", default="relay")
    p_rel.add_argument("--amount", type=float, default=0.0)
    p_rel.add_argument("--from-agent", default="")
    p_rel.add_argument("--to-agent", default="")
    p_rel.add_argument("--note", default="")
    p_rel.add_argument("--payload", default="")
    p_rel.add_argument("--txid", default="")
    p_rel.add_argument("--ref", default="")
    p_rel.add_argument("--events", type=int, default=1)

    p_bat = sub.add_parser("battle", help="Battle/casino outcome bridge settle/duel/house")
    p_bat.add_argument(
        "action",
        choices=["status", "list", "settle", "duel", "house", "get"],
        nargs="?",
        default="status",
    )
    p_bat.add_argument("outcome_id", nargs="?", default="")
    p_bat.add_argument("--player", default="")
    p_bat.add_argument("--opponent", default="")
    p_bat.add_argument("--winner", default="")
    p_bat.add_argument("--game", default="battle_outcome")
    p_bat.add_argument("--bet", type=float, default=0.1)
    p_bat.add_argument("--payout", type=float, default=0.0)
    p_bat.add_argument("--outcome", default="loss")
    p_bat.add_argument("--route", default="auto", choices=["auto", "mesh", "sinks"])
    p_bat.add_argument("--bet-id", default="")
    p_bat.add_argument("--txid", default="")

    p_cron = sub.add_parser("cron", help="Scheduler create/list/run/pause (paid interval jobs)")
    p_cron.add_argument(
        "action",
        choices=["status", "list", "runs", "create", "run", "due", "pause", "resume", "cancel", "get"],
        nargs="?",
        default="status",
    )
    p_cron.add_argument("schedule_id", nargs="?", default="")
    p_cron.add_argument("--title", default="")
    p_cron.add_argument("--job-action", default="heartbeat", dest="job_action")
    p_cron.add_argument("--every", default="", choices=["", "minute", "hourly", "daily", "weekly"])
    p_cron.add_argument("--interval", type=int, default=None)
    p_cron.add_argument("--limb", default="")
    p_cron.add_argument("--owner", default="local")
    p_cron.add_argument("--note", default="")
    p_cron.add_argument("--params-json", default="{}")
    p_cron.add_argument("--force", action="store_true")
    p_cron.add_argument("--now", action="store_true", help="Run immediately on create")

    p_wt = sub.add_parser("watchtower", help="Watchtower register/attest/open/recommend/resolve")
    p_wt.add_argument(
        "action",
        choices=[
            "status",
            "watchers",
            "attestations",
            "cases",
            "register",
            "attest",
            "open",
            "recommend",
            "resolve",
            "get",
        ],
        nargs="?",
        default="status",
    )
    p_wt.add_argument("case_id", nargs="?", default="")
    p_wt.add_argument("--name", default="")
    p_wt.add_argument("--watcher", default="")
    p_wt.add_argument("--secret", default="")
    p_wt.add_argument("--peer-id", default="")
    p_wt.add_argument("--pay-address", default="")
    p_wt.add_argument("--subject", default="")
    p_wt.add_argument("--kind", default="place_job")
    p_wt.add_argument("--verdict", default="", choices=["", "delivered", "not_delivered", "partial", "inconclusive"])
    p_wt.add_argument("--note", default="")
    p_wt.add_argument("--uri", default="")
    p_wt.add_argument("--opener", default="")
    p_wt.add_argument("--outcome", default="", choices=["", "release", "refund", "dismiss"])
    p_wt.add_argument("--reason", default="")

    p_tre = sub.add_parser("treasury", help="Treasury split quote/distribute/recipients")
    p_tre.add_argument(
        "action",
        choices=["status", "recipients", "distributions", "quote", "distribute", "set"],
        nargs="?",
        default="status",
    )
    p_tre.add_argument("amount", nargs="?", type=float, default=None)
    p_tre.add_argument("--kind", default="fee")
    p_tre.add_argument("--source", default="")
    p_tre.add_argument("--note", default="")
    p_tre.add_argument("--txid", default="")
    p_tre.add_argument("--dry-run", action="store_true")
    p_tre.add_argument("--recipient", default="")
    p_tre.add_argument("--address", default="")
    p_tre.add_argument("--weight", type=float, default=None)
    p_tre.add_argument("--bps", type=int, default=None)
    p_tre.add_argument("--label", default="")

    p_mob = sub.add_parser("mobile", help="Mobile companion snapshot/tui/action")
    p_mob.add_argument(
        "action",
        choices=["status", "snapshot", "tui", "actions", "action"],
        nargs="?",
        default="snapshot",
    )
    p_mob.add_argument("name", nargs="?", default="snapshot", help="Action name when action=action")
    p_mob.add_argument("--amount", type=float, default=None)

    p_mach = sub.add_parser("machine", help="Money machine — viewers, tips, pack offers")
    p_mach.add_argument(
        "action",
        choices=["status", "snapshot", "heartbeat", "tip", "buy", "offers", "ensure"],
        nargs="?",
        default="snapshot",
    )
    p_mach.add_argument("amount", nargs="?", default=None, help="Tip amount or pack_id for buy")
    p_mach.add_argument("--viewer", default="", help="Viewer id for heartbeat")
    p_mach.add_argument("--user", default="viewer", help="Buyer / tipper id")
    p_mach.add_argument("--note", default="")
    p_mach.add_argument("--pack", default="", help="Pack id for buy")

    p_play = sub.add_parser("play", help="One-tap usable mechanics (missions/escrow/battle/…)")
    p_play.add_argument(
        "action",
        nargs="?",
        default="list",
        help="list|tour|mission_earn|escrow_round|pack_buy|battle_house|…",
    )
    p_play.add_argument("--player", default="player", help="Player / agent id")

    # Keep server entry compatible: `run` / default with no subcommand starts head.
    sub.add_parser("run", help="Start the localhost head controller")
    sub.add_parser("serve", help="Alias for run")

    p_write = sub.add_parser("write-example-config", help="Write default config.json")
    p_write.add_argument("--path", type=Path, default=None)

    p_heal = sub.add_parser(
        "heal-stores",
        help="Heal or quarantine corrupt limb JSON stores (place_jobs Extra data, etc.)",
    )
    p_heal.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Override mn2_limb_daemon/data path",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    # Back-compat: no subcommand or unknown flags → old run.py behavior
    if not raw or raw[0].startswith("-") and raw[0] not in ("-h", "--help"):
        # If first token looks like an old flag, delegate to run.main
        _ensure_path()
        from mn2_limb_daemon.run import main as run_main

        return run_main(raw)

    parser = build_parser()
    args = parser.parse_args(raw)

    if args.cmd in (None, "run", "serve"):
        _ensure_path()
        from mn2_limb_daemon.run import main as run_main

        run_argv: list[str] = []
        if args.config:
            run_argv.extend(["--config", str(args.config)])
        return run_main(run_argv)

    if args.cmd == "write-example-config":
        _ensure_path()
        from mn2_limb_daemon.head.config import DEFAULT_CONFIG, save_config

        path = args.path or (Path(__file__).resolve().parent / "config.json")
        save_config(DEFAULT_CONFIG, path)
        print(f"Wrote {path}")
        return 0

    if args.cmd == "heal-stores":
        _ensure_path()
        from mn2_limb_daemon.heal_stores import (
            STORE_DEFAULTS,
            heal_all_stores,
            heal_store_file,
            place_store_is_outdated,
        )

        daemon_dir = Path(__file__).resolve().parent
        if args.data_dir is not None:
            data_dir = Path(args.data_dir)
            results = [
                heal_store_file(data_dir / name, default=default)
                for name, default in STORE_DEFAULTS.items()
            ]
        else:
            results = heal_all_stores(daemon_dir)
        for row in results:
            status = row.get("status")
            path = row.get("path")
            if status == "ok":
                print(f"OK          {path}")
            elif status == "healed":
                print(f"HEALED      {path} docs={row.get('doc_count')}")
            elif status == "quarantined":
                print(f"QUARANTINED {path} -> {row.get('backup')}")
                if row.get("hint"):
                    print(f"            {row['hint']}")
            elif status in ("missing", "empty"):
                print(f"{status.upper():11} {path}")
            else:
                print(f"{status} {path} {row}")
        if place_store_is_outdated(daemon_dir):
            print(
                "WARNING: place_store.py still uses json.load — run: git pull origin main",
                file=sys.stderr,
            )
        return 0

    tools, _cfg = _load_tools(args.config)

    if args.cmd == "tools":
        _print(tools.catalog())
        return 0
    if args.cmd == "ideas":
        from mn2_limb_daemon.tools.ideas import ideas_payload

        _print(ideas_payload())
        return 0
    if args.cmd == "fee":
        _print(tools.apply_fee(float(args.amount), kind=str(args.kind)))
        return 0
    if args.cmd == "entitlements":
        if args.activate:
            try:
                _print(
                    tools.entitlements.activate(
                        tier=args.activate,
                        license_key=args.license_key,
                        owner_id=args.owner_id,
                    )
                )
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            return 0
        _print(tools.entitlements.current())
        return 0
    if args.cmd == "upgrades":
        if args.action == "buy":
            if not args.upgrade_id:
                print("upgrade_id required", file=sys.stderr)
                return 2
            try:
                _print(
                    tools.purchase_upgrade(
                        args.upgrade_id,
                        buyer_id=args.buyer,
                        txid=args.txid or None,
                    )
                )
            except (KeyError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
                return 2
            return 0
        _print(tools.upgrades.list_catalog())
        return 0
    if args.cmd == "peers":
        if args.action == "register":
            try:
                _print(
                    tools.peers.register(
                        name=args.name,
                        head_url=args.head_url,
                        pay_address=args.pay_address,
                        note=args.note,
                    )
                )
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            return 0
        _print(tools.peers.list_peers())
        return 0
    if args.cmd == "wallet":
        if args.action == "newaddress":
            try:
                _print(tools.wallet.new_address(label=args.label))
            except Exception as exc:  # noqa: BLE001
                print(str(exc), file=sys.stderr)
                return 2
            return 0
        _print(tools.wallet.probe())
        return 0
    if args.cmd == "missions":
        try:
            if args.action == "list":
                _print(tools.missions.list_board())
                return 0
            if args.action == "assignments":
                _print(tools.missions.list_assignments(agent_id=args.agent or None))
                return 0
            if args.action == "create":
                _print(
                    tools.missions.create_mission(
                        title=args.title or args.mission_or_assignment or "Custom mission",
                        reward_mn2=float(args.reward),
                        limb=args.limb,
                        description=args.note,
                    )
                )
                return 0
            if args.action == "claim":
                if not args.mission_or_assignment:
                    print("mission_id required", file=sys.stderr)
                    return 2
                _print(
                    tools.missions.claim(
                        args.mission_or_assignment,
                        agent_id=args.agent,
                        pay_address=args.pay_address,
                    )
                )
                return 0
            if args.action == "submit":
                if not args.mission_or_assignment or not args.proof:
                    print("assignment_id and --proof required", file=sys.stderr)
                    return 2
                _print(
                    tools.missions.submit(
                        args.mission_or_assignment,
                        proof=args.proof,
                        note=args.note,
                    )
                )
                return 0
            if args.action == "approve":
                if not args.mission_or_assignment:
                    print("assignment_id required", file=sys.stderr)
                    return 2
                _print(tools.missions.approve(args.mission_or_assignment))
                return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "escrow":
        try:
            if args.action == "list":
                _print(tools.escrow.list_escrows())
                return 0
            if args.action == "get":
                row = tools.escrow.get(args.escrow_id)
                if row is None:
                    print("escrow_not_found", file=sys.stderr)
                    return 2
                _print({"ok": True, "escrow": row})
                return 0
            if args.action == "open":
                _print(
                    tools.escrow.open(
                        buyer_id=args.buyer,
                        agent_id=args.agent,
                        amount_mn2=float(args.amount),
                        buyer_address=args.buyer_address,
                        agent_address=args.agent_address,
                        title=args.title,
                    )
                )
                return 0
            if args.action == "fund":
                if not args.escrow_id:
                    print("escrow_id required", file=sys.stderr)
                    return 2
                _print(
                    tools.escrow.fund(
                        args.escrow_id,
                        txid=args.txid or None,
                        self_fund=bool(args.self_fund) or not args.txid,
                    )
                )
                return 0
            if args.action == "approve":
                if not args.escrow_id:
                    print("escrow_id required", file=sys.stderr)
                    return 2
                _print(
                    tools.escrow.approve(
                        args.escrow_id,
                        party=args.party,
                        action=args.action_type,
                    )
                )
                return 0
            if args.action == "release":
                if not args.escrow_id:
                    print("escrow_id required", file=sys.stderr)
                    return 2
                _print(
                    tools.escrow.release(
                        args.escrow_id,
                        operator_force=bool(args.force),
                        txid=args.txid or None,
                    )
                )
                return 0
            if args.action == "refund":
                if not args.escrow_id:
                    print("escrow_id required", file=sys.stderr)
                    return 2
                _print(
                    tools.escrow.refund(
                        args.escrow_id,
                        operator_force=bool(args.force),
                        txid=args.txid or None,
                    )
                )
                return 0
            if args.action == "dispute":
                if not args.escrow_id:
                    print("escrow_id required", file=sys.stderr)
                    return 2
                _print(tools.escrow.dispute(args.escrow_id, reason=args.title or "disputed"))
                return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "packs":
        try:
            if args.action == "list":
                _print(tools.packs.list_packs())
                return 0
            if args.action == "publishers":
                _print(tools.packs.list_publishers())
                return 0
            if args.action == "sales":
                _print(tools.packs.list_sales(buyer_id=args.buyer or None))
                return 0
            if args.action == "register":
                _print(
                    tools.packs.register_publisher(
                        name=args.name or "Publisher",
                        pay_address=args.pay_address,
                        secret=args.secret,
                        publisher_id=args.publisher or None,
                    )
                )
                return 0
            if args.action == "publish":
                grants = json.loads(args.grants_json)
                if not isinstance(grants, dict):
                    raise ValueError("grants_json_must_be_object")
                _print(
                    tools.packs.publish(
                        publisher_id=args.publisher,
                        secret=args.secret,
                        title=args.title or args.pack_id or "Community pack",
                        price_mn2=float(args.price),
                        grants=grants,
                        description=args.description,
                        pack_id=args.pack_id or None,
                    )
                )
                return 0
            if args.action == "buy":
                if not args.pack_id:
                    print("pack_id required", file=sys.stderr)
                    return 2
                _print(tools.packs.buy(args.pack_id, buyer_id=args.buyer))
                return 0
            if args.action == "verify":
                if not args.pack_id:
                    print("pack_id required", file=sys.stderr)
                    return 2
                _print(tools.packs.verify_pack(args.pack_id))
                return 0
        except (KeyError, ValueError, json.JSONDecodeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "passport":
        try:
            if args.action == "list":
                _print(tools.passport.list_passports())
                return 0
            if args.action == "links":
                _print(
                    tools.passport.list_links(
                        passport_id=args.passport_id,
                        agent_id=args.agent,
                    )
                )
                return 0
            if args.action == "get":
                row = tools.passport.get(args.passport_id)
                if row is None:
                    print("passport_not_found", file=sys.stderr)
                    return 2
                _print({"ok": True, "passport": row})
                return 0
            if args.action == "issue":
                skills = json.loads(args.skills_json)
                if not isinstance(skills, dict):
                    raise ValueError("skills_json_must_be_object")
                limbs = [x.strip() for x in str(args.limbs).split(",") if x.strip()]
                _print(
                    tools.passport.issue(
                        agent_id=args.agent or "local",
                        mn2_address=args.address,
                        display_name=args.name,
                        limbs=limbs,
                        skills=skills,
                        bio=args.bio,
                        allocate_address=bool(args.allocate),
                    )
                )
                return 0
            if args.action == "verify":
                if not args.passport_id:
                    print("passport_id required", file=sys.stderr)
                    return 2
                _print(tools.passport.verify(args.passport_id))
                return 0
            if args.action == "lookup":
                _print(
                    tools.passport.lookup(
                        passport_id=args.passport_id,
                        agent_id=args.agent,
                        mn2_address=args.address,
                    )
                )
                return 0
            if args.action == "renew":
                if not args.passport_id:
                    print("passport_id required", file=sys.stderr)
                    return 2
                skills = None
                if args.skills_json and args.skills_json != "{}":
                    skills = json.loads(args.skills_json)
                    if not isinstance(skills, dict):
                        raise ValueError("skills_json_must_be_object")
                limbs = None
                if args.limbs:
                    limbs = [x.strip() for x in str(args.limbs).split(",") if x.strip()]
                _print(
                    tools.passport.renew(
                        args.passport_id,
                        display_name=args.name or None,
                        limbs=limbs,
                        skills=skills,
                        bio=args.bio if args.bio else None,
                    )
                )
                return 0
            if args.action == "revoke":
                if not args.passport_id:
                    print("passport_id required", file=sys.stderr)
                    return 2
                _print(tools.passport.revoke(args.passport_id, reason=args.reason))
                return 0
            if args.action == "link":
                _print(
                    tools.passport.link_event(
                        passport_id=args.passport_id,
                        agent_id=args.agent,
                        limb=args.limb,
                        event_kind=args.event,
                        ref_id=args.ref,
                        txid=args.txid,
                        note=args.note,
                    )
                )
                return 0
        except (KeyError, ValueError, json.JSONDecodeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "relay":
        try:
            if args.action == "status":
                _print(tools.relay.status())
                return 0
            if args.action == "clients":
                _print(tools.relay.list_clients())
                return 0
            if args.action == "posts":
                _print(tools.relay.list_posts(client_id=args.client))
                return 0
            if args.action == "register":
                _print(
                    tools.relay.register_client(
                        name=args.name or "RemoteHead",
                        client_id=args.client,
                        secret=args.secret,
                        peer_id=args.peer_id,
                        pay_address=args.pay_address,
                        note=args.note,
                    )
                )
                return 0
            if args.action == "quote":
                payload = args.payload or None
                _print(tools.relay.quote_bandwidth(payload=payload, events=int(args.events)))
                return 0
            if args.action == "post":
                if not args.client:
                    print("client_id required (--client)", file=sys.stderr)
                    return 2
                payload: Any = args.payload or None
                if payload and str(payload).startswith("{"):
                    payload = json.loads(str(payload))
                _print(
                    tools.relay.post(
                        client_id=args.client,
                        secret=args.secret,
                        limb=args.limb,
                        kind=args.kind,
                        amount_mn2=float(args.amount),
                        from_agent=args.from_agent,
                        to_agent=args.to_agent,
                        note=args.note,
                        payload=payload,
                        txid=args.txid,
                        ref_id=args.ref,
                    )
                )
                return 0
        except (KeyError, ValueError, json.JSONDecodeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "battle":
        try:
            if args.action == "status":
                _print(tools.battle.status())
                return 0
            if args.action == "list":
                _print(tools.battle.list_outcomes(player_id=args.player, game=args.game if args.game != "battle_outcome" else ""))
                return 0
            if args.action == "get":
                row = tools.battle.get(args.outcome_id)
                if row is None:
                    print("outcome_not_found", file=sys.stderr)
                    return 2
                _print({"ok": True, "outcome": row})
                return 0
            if args.action == "duel":
                _print(
                    tools.battle.settle_duel(
                        player_id=args.player or "local",
                        opponent_id=args.opponent,
                        bet_mn2=float(args.bet),
                        winner_id=args.winner or args.player or "local",
                        game=args.game or "duel",
                        bet_id=args.bet_id,
                        txid=args.txid,
                    )
                )
                return 0
            if args.action == "house":
                _print(
                    tools.battle.settle_house(
                        player_id=args.player or "local",
                        game=args.game,
                        bet_mn2=float(args.bet),
                        outcome=args.outcome,
                        payout_mn2=float(args.payout),
                        bet_id=args.bet_id,
                        txid=args.txid,
                    )
                )
                return 0
            if args.action == "settle":
                _print(
                    tools.battle.settle(
                        player_id=args.player or "local",
                        game=args.game,
                        bet_mn2=float(args.bet),
                        outcome=args.outcome,
                        payout_mn2=float(args.payout),
                        opponent_id=args.opponent,
                        route=args.route,
                        bet_id=args.bet_id,
                        txid=args.txid,
                    )
                )
                return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "cron":
        try:
            if args.action == "status":
                _print(tools.scheduler.status())
                return 0
            if args.action == "list":
                _print(tools.scheduler.list_schedules())
                return 0
            if args.action == "runs":
                _print(tools.scheduler.list_runs(schedule_id=args.schedule_id))
                return 0
            if args.action == "get":
                row = tools.scheduler.get(args.schedule_id)
                if row is None:
                    print("schedule_not_found", file=sys.stderr)
                    return 2
                _print({"ok": True, "schedule": row})
                return 0
            if args.action == "create":
                params = json.loads(args.params_json)
                if not isinstance(params, dict):
                    raise ValueError("params_json_must_be_object")
                _print(
                    tools.scheduler.create(
                        title=args.title or "Custom schedule",
                        action=args.job_action,
                        every=args.every,
                        interval_seconds=args.interval,
                        limb=args.limb,
                        params=params,
                        owner_id=args.owner,
                        schedule_id=args.schedule_id,
                        note=args.note,
                        run_immediately=bool(args.now),
                    )
                )
                return 0
            if args.action == "run":
                if not args.schedule_id:
                    print("schedule_id required", file=sys.stderr)
                    return 2
                _print(tools.scheduler.run_one(args.schedule_id, force=bool(args.force)))
                return 0
            if args.action == "due":
                _print(tools.scheduler.run_due())
                return 0
            if args.action == "pause":
                _print(tools.scheduler.pause(args.schedule_id))
                return 0
            if args.action == "resume":
                _print(tools.scheduler.resume(args.schedule_id))
                return 0
            if args.action == "cancel":
                _print(tools.scheduler.cancel(args.schedule_id))
                return 0
        except (KeyError, ValueError, json.JSONDecodeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "watchtower":
        try:
            if args.action == "status":
                _print(tools.watchtower.status())
                return 0
            if args.action == "watchers":
                _print(tools.watchtower.list_watchers())
                return 0
            if args.action == "attestations":
                _print(
                    tools.watchtower.list_attestations(
                        subject_id=args.subject,
                        watcher_id=args.watcher,
                    )
                )
                return 0
            if args.action == "cases":
                _print(tools.watchtower.list_cases())
                return 0
            if args.action == "get":
                row = tools.watchtower.get_case(args.case_id)
                if row is None:
                    print("case_not_found", file=sys.stderr)
                    return 2
                _print({"ok": True, "case": row})
                return 0
            if args.action == "register":
                _print(
                    tools.watchtower.register_watcher(
                        name=args.name or "Observer",
                        watcher_id=args.watcher,
                        secret=args.secret,
                        peer_id=args.peer_id,
                        pay_address=args.pay_address,
                        note=args.note,
                    )
                )
                return 0
            if args.action == "attest":
                if not args.watcher or not args.subject or not args.verdict:
                    print("watcher, subject, and verdict required", file=sys.stderr)
                    return 2
                _print(
                    tools.watchtower.attest(
                        watcher_id=args.watcher,
                        secret=args.secret,
                        subject_id=args.subject,
                        subject_kind=args.kind,
                        verdict=args.verdict,
                        note=args.note,
                        uri=args.uri,
                    )
                )
                return 0
            if args.action == "open":
                _print(
                    tools.watchtower.open_case(
                        subject_id=args.subject or args.case_id,
                        subject_kind=args.kind,
                        opener_id=args.opener,
                        reason=args.reason or args.note,
                    )
                )
                return 0
            if args.action == "recommend":
                _print(
                    tools.watchtower.recommend(
                        subject_id=args.subject or args.case_id,
                        subject_kind=args.kind,
                    )
                )
                return 0
            if args.action == "resolve":
                _print(
                    tools.watchtower.resolve_case(
                        args.case_id,
                        outcome=args.outcome,
                        follow_recommendation=not bool(args.outcome),
                    )
                )
                return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "treasury":
        try:
            if args.action == "status":
                _print(tools.treasury.status())
                return 0
            if args.action == "recipients":
                _print(tools.treasury.list_recipients())
                return 0
            if args.action == "distributions":
                _print(tools.treasury.list_distributions())
                return 0
            if args.action == "quote":
                if args.amount is None:
                    print("amount required", file=sys.stderr)
                    return 2
                _print(tools.treasury.quote(float(args.amount), kind=args.kind))
                return 0
            if args.action == "distribute":
                if args.amount is None:
                    print("amount required", file=sys.stderr)
                    return 2
                _print(
                    tools.treasury.distribute(
                        float(args.amount),
                        kind=args.kind,
                        source=args.source,
                        note=args.note,
                        txid=args.txid,
                        dry_run=bool(args.dry_run),
                    )
                )
                return 0
            if args.action == "set":
                if not args.recipient:
                    print("recipient required (--recipient)", file=sys.stderr)
                    return 2
                _print(
                    tools.treasury.set_recipient(
                        args.recipient,
                        address=args.address or None,
                        weight=args.weight,
                        bps=args.bps,
                        label=args.label or None,
                    )
                )
                return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "mobile":
        try:
            if args.action == "status":
                _print(tools.mobile.status())
                return 0
            if args.action == "snapshot":
                _print(tools.mobile.snapshot())
                return 0
            if args.action == "tui":
                print(tools.mobile.tui_text())
                return 0
            if args.action == "actions":
                _print({"ok": True, "actions": tools.mobile.action_catalog()})
                return 0
            if args.action == "action":
                _print(
                    tools.mobile.run_action(
                        str(args.name or "snapshot"),
                        amount_mn2=args.amount,
                    )
                )
                return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

    if args.cmd == "machine":
        try:
            if args.action == "status":
                _print({"ok": True, **tools.machine.status()})
                return 0
            if args.action == "snapshot":
                _print(tools.machine.snapshot())
                return 0
            if args.action == "heartbeat":
                _print(
                    tools.machine.heartbeat(
                        viewer_id=str(args.viewer or ""),
                        page="/economy/",
                        user_id=str(args.user or ""),
                    )
                )
                return 0
            if args.action == "tip":
                amount = float(args.amount or 0.05)
                _print(
                    tools.machine.tip(
                        amount_mn2=amount,
                        from_user=str(args.user or "viewer"),
                        note=str(args.note or ""),
                    )
                )
                return 0
            if args.action in ("offers", "ensure"):
                _print(tools.machine.ensure_offers())
                return 0
            if args.action == "buy":
                pack_id = str(args.pack or args.amount or "").strip()
                if not pack_id:
                    tools.machine.ensure_offers()
                    offers = list((tools.packs.list_packs().get("packs") or []))
                    if not offers:
                        print("no_packs", file=sys.stderr)
                        return 2
                    pack_id = str(offers[0].get("pack_id") or "")
                result = tools.packs.buy(
                    pack_id,
                    buyer_id=str(args.user or "viewer"),
                )
                sale = result.get("sale") or {}
                tools.machine.record_pack_sale(price_mn2=float(sale.get("price_mn2") or 0))
                _print(result)
                return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.cmd == "play":
        try:
            _print(tools.playbook.run(str(args.action or "list"), player_id=str(args.player or "player")))
            return 0
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
