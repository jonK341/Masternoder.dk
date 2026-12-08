#!/usr/bin/env python3
"""Read-only dry run: compare mn2_ledger.json, logs/unified_points/*.json and the user_points table.

There is no write or apply mode. The database is opened read-only. User ids are masked unless
--no-mask is given (only do that on your own machine).

  python scripts/points_ledger_reconcile.py [--points-dir DIR] [--ledger FILE] [--db FILE] [--json] [--no-mask]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only points / ledger reconcile (no writes)")
    ap.add_argument("--points-dir", default=os.path.join(_ROOT, "logs", "unified_points"))
    ap.add_argument("--ledger", default=os.path.join(_ROOT, "data", "mn2_ledger.json"))
    ap.add_argument("--db", default=os.path.join(_ROOT, "instance", "database.db"))
    ap.add_argument("--json", action="store_true", help="print JSON instead of a summary")
    ap.add_argument("--no-mask", action="store_true", help="show raw user ids")
    args = ap.parse_args(argv)

    from backend.services.points_reconcile import reconcile

    result = reconcile(args.points_dir, args.ledger, args.db, mask=not args.no_mask)
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print("counts:", result["counts"])
        for key in (
            "double_credits",
            "ledger_inflow_without_points_balance",
            "points_file_vs_user_points",
            "user_points_without_points_file",
        ):
            rows = result[key]
            print(f"{key}: {len(rows)}")
            for row in rows[:20]:
                print("  ", row)
    findings = sum(len(result[k]) for k in (
        "double_credits", "ledger_inflow_without_points_balance", "points_file_vs_user_points"))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
