#!/usr/bin/env python3
"""Trace Sander Sahk BTC swap that created the 30 BTC ledger balance."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

REMOTE = r'''
python3 - <<'PY'
import json, os, glob
from datetime import datetime, timezone
base="/var/www/html"
data=f"{base}/data/crypto_exchange"
print("UTC", datetime.now(timezone.utc).isoformat())

# Find trade / swap records for the trade_id
tid="ex-swap:6ab4be69e4da4cbf:e70ef68b"
for pat in [f"{data}/**/*", f"{base}/logs/**/*"]:
    for p in glob.glob(pat, recursive=True):
        if not os.path.isfile(p):
            continue
        try:
            sz=os.path.getsize(p)
        except Exception:
            continue
        if sz>80_000_000 or sz==0:
            continue
        bn=os.path.basename(p).lower()
        if not any(k in bn for k in ("audit","trade","swap","order","ledger","fill","history")) and "jsonl" not in bn:
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if tid in line or ("Sander Sahk" in line and "BTC" in line and "30" in line):
                        print("HIT", p.replace(base,""), line[:700])
        except Exception:
            pass

# wallet MN2 balance / points
w=json.load(open(f"{data}/wallets/Sander_Sahk.json",encoding="utf-8"))
print("wallet_assets_nonzero", {k:v for k,v in (w.get("assets") or {}).items() if float(v or 0)})

# recent swaps in audit
audit=f"{data}/audit_log.jsonl"
if not os.path.isfile(audit):
    audit=f"{base}/logs/audit_log.jsonl"
print("AUDIT", audit, os.path.isfile(audit))
if os.path.isfile(audit):
    rows=[]
    with open(audit,encoding="utf-8",errors="replace") as f:
        for line in f:
            if "Sander Sahk" not in line: continue
            try: o=json.loads(line)
            except: continue
            rows.append(o)
    print("SANDER_AUDIT_COUNT", len(rows))
    for o in rows[-30:]:
        print(json.dumps({k:o.get(k) for k in ("ts","action","amount_usd","data","user_id")}, default=str)[:500])

print("DONE")
PY
'''


def main() -> int:
    ssh, auth, _ = connect_deploy_ssh(require_deploy_pass())
    print(f"connected ({auth})")
    try:
        _, out, err = ssh.exec_command(REMOTE, timeout=120)
        print((out.read() or b"").decode("utf-8", errors="replace"))
        e = (err.read() or b"").decode("utf-8", errors="replace")
        if e.strip():
            print("STDERR:", e[:2000])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
