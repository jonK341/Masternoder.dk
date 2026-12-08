#!/usr/bin/env python3
"""Apply platform DB enhancements + run ledger sync / error retention.

Usage:
  .venv/bin/python scripts/platform_db_enhance.py
  .venv/bin/python scripts/platform_db_enhance.py --sync-only
  .venv/bin/python scripts/platform_db_enhance.py --retain-only
  .venv/bin/python scripts/platform_db_enhance.py --no-deferred
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.chdir(_ROOT)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_ROOT, ".env"))
except Exception:
    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Platform DB enhance / sync / retain")
    parser.add_argument("--sync-only", action="store_true", help="Only flush points JSON → ledger")
    parser.add_argument("--retain-only", action="store_true", help="Only archive/trim error_logs")
    parser.add_argument("--no-deferred", action="store_true", help="Skip background jobs during apply")
    parser.add_argument("--keep-days", type=int, default=14)
    parser.add_argument("--max-rows", type=int, default=2000)
    args = parser.parse_args()

    from src.app import create_app
    from src.db.models import db

    app = create_app()
    with app.app_context():
        results = {}
        if args.sync_only:
            from backend.services.points_ledger_sync_service import sync_unified_points_ledger
            results["ledger_sync"] = sync_unified_points_ledger(db.engine)
        elif args.retain_only:
            from backend.services.error_log_retention_service import archive_and_trim_error_logs
            results["error_retention"] = archive_and_trim_error_logs(
                db.engine, keep_days=args.keep_days, max_rows=args.max_rows
            )
        else:
            from backend.services.platform_db_enhancements import apply_platform_db_enhancements
            from backend.services.points_ledger_sync_service import sync_unified_points_ledger
            from backend.services.error_log_retention_service import archive_and_trim_error_logs

            results["enhance"] = apply_platform_db_enhancements(
                db.engine, run_deferred_jobs=not args.no_deferred
            )
            results["ledger_sync"] = sync_unified_points_ledger(db.engine)
            results["error_retention"] = archive_and_trim_error_logs(
                db.engine, keep_days=args.keep_days, max_rows=args.max_rows
            )

        print(json.dumps(results, indent=2, default=str))
        ok = all(
            (v.get("ok") if isinstance(v, dict) and "ok" in v else True)
            for v in results.values()
        )
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
