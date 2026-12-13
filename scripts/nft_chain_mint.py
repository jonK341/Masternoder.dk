#!/usr/bin/env python3
"""Pull-mint NFTs for newly final MN2 blocks (see docs/NFT_CHAIN_MINT.md).

Read-only against the daemon (getblockcount / getblockhash). Writes only the NFT
state file, under the same lock the website uses, so it is safe to run next to
gunicorn. Idempotent: running it twice mints nothing new.

    python scripts/nft_chain_mint.py --dry-run   # show tip, cadence, next mint; mint nothing
    python scripts/nft_chain_mint.py             # mint what is due (bounded per run)
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("LITE_APP", "1")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="report status only, mint nothing")
    parser.add_argument("--force", action="store_true", help="ignore the 20 s throttle")
    args = parser.parse_args()

    from backend.services import nft_chain_mint_service as chain

    if args.dry_run:
        out = chain.status(run_sync=False, latest=3)
    else:
        result = chain.sync(force=args.force)
        out = {"sync": result, "status": chain.status(run_sync=False, latest=3)}
    print(json.dumps(out, indent=2, default=str))
    sync = out.get("sync") if isinstance(out.get("sync"), dict) else {}
    return 0 if args.dry_run or sync.get("success", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
