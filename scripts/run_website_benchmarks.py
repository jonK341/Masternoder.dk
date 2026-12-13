#!/usr/bin/env python3
"""Run website benchmarks against a base URL (international-standard scorecard).

Examples:
  python scripts/run_website_benchmarks.py
  python scripts/run_website_benchmarks.py --base https://masternoder.dk --paths /,/news
  python scripts/run_website_benchmarks.py --json out/benchmarks.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.services.website_benchmark_service import (  # noqa: E402
    benchmark_urls,
    default_urls,
    load_standards,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Website benchmarks (CWV / SEO / news readiness)")
    parser.add_argument("--base", default="https://masternoder.dk", help="Site origin")
    parser.add_argument(
        "--paths",
        default="",
        help="Comma-separated paths (default: standards.default_paths)",
    )
    parser.add_argument("--json", dest="json_out", default="", help="Write full report JSON to path")
    parser.add_argument("--timeout", type=float, default=12.0)
    args = parser.parse_args()

    standards = load_standards()
    if args.paths.strip():
        paths = [p.strip() for p in args.paths.split(",") if p.strip()]
        urls = [args.base.rstrip("/") + (p if p.startswith("/") else f"/{p}") for p in paths]
    else:
        urls = default_urls(args.base, standards)

    report = benchmark_urls(urls, standards=standards, timeout=args.timeout)
    print(
        f"standards={report.get('standards_version')} ambition={report.get('ambition')} "
        f"overall={report.get('overall_score')} "
        f"news_ready={report.get('news_ready_pages')}/{report.get('count')}"
    )
    for page in report.get("pages") or []:
        flag = "READY" if page.get("news_ready") else "GAP"
        print(f"  {flag} {page.get('overall_score'):5.1f}  {page.get('url')}")
    print("Top improvements:")
    for item in (report.get("improvements") or [])[:10]:
        print(f"  - [{item.get('id')}] {item.get('url')}: {item.get('how_to_improve') or item.get('detail')}")

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Wrote {out}")

    # Non-zero when below ambition-ready majority — useful in CI once pages improve.
    ready = int(report.get("news_ready_pages") or 0)
    total = int(report.get("count") or 0)
    return 0 if total and ready == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
