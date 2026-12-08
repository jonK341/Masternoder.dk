#!/usr/bin/env python3
"""
Check system errors and changes (logbook).

Usage:
  python scripts/system_log_check.py
  python scripts/system_log_check.py --json
  python scripts/system_log_check.py --seed
  python scripts/system_log_check.py --no-probe
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def main() -> int:
    p = argparse.ArgumentParser(description="MasterNoder system log check")
    p.add_argument("--json", action="store_true", help="Print JSON digest")
    p.add_argument("--seed", action="store_true", help="Seed known backlog items from Dec 7 scan")
    p.add_argument("--no-probe", action="store_true", help="Skip live HTTP probes")
    p.add_argument("--resolve", metavar="ID", help="Resolve an open item id")
    p.add_argument("--note", default="", help="Note when resolving")
    args = p.parse_args()

    from backend.services.system_logbook import (
        format_text_report,
        resolve_open_item,
        run_check,
        seed_known_backlog,
    )

    if args.seed:
        n = seed_known_backlog()
        print(f"Seeded {n} backlog items")
    if args.resolve:
        ok = resolve_open_item(args.resolve, note=args.note)
        print("resolved" if ok else "not found", args.resolve)
        return 0 if ok else 1

    digest = run_check(probe=not args.no_probe, record=True)
    if args.json:
        print(json.dumps(digest, indent=2))
    else:
        print(format_text_report(digest))

    critical = int((digest.get("summary") or {}).get("critical") or 0)
    errors = int((digest.get("summary") or {}).get("error") or 0)
    return 2 if critical else (1 if errors else 0)


if __name__ == "__main__":
    raise SystemExit(main())
