#!/usr/bin/env python3
"""Verify Sander Sahk reverse sells from trades/audit + current wallet."""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

REMOTE = r'''
python3 - <<'PY'
import json, os
from datetime import datetime, timezone
base='/var/www/html'
data=f'{base}/data/crypto_exchange'
uid='Sander Sahk'
w=json.load(open(f'{data}/wallets/Sander_Sahk.json', encoding='utf-8'))
assets={k:float(v or 0) for k,v in (w.get('assets') or {}).items() if float(v or 0)!=0}
print('WALLET_NONZERO', json.dumps(assets))
# mn2 from points is separate; show volume too
print('VOLUME', w.get('volume_usd_30d'))

sells=[]
with open(f'{data}/trades.jsonl', encoding='utf-8', errors='replace') as f:
    for line in f:
        if uid not in line:
            continue
        try: o=json.loads(line)
        except: continue
        if o.get('user_id')!=uid: continue
        if o.get('side')!='sell': continue
        ts=str(o.get('ts') or '')
        if ts < '2026-11-29T12:00:00':
            continue
        sells.append(o)
print('SELL_COUNT', len(sells))
print(json.dumps(sells, indent=2)[:12000])
# also buys today for context
buys=[]
with open(f'{data}/trades.jsonl', encoding='utf-8', errors='replace') as f:
    for line in f:
        if uid not in line: continue
        try: o=json.loads(line)
        except: continue
        if o.get('user_id')!=uid: continue
        if o.get('side')!='buy': continue
        ts=str(o.get('ts') or '')
        if ts < '2026-11-29T00:00:00':
            continue
        buys.append(o)
print('BUY_COUNT_TODAY', len(buys))
print(json.dumps(buys, indent=2)[:8000])

# intents still open?
intent=json.load(open(f'{data}/multi_wallet_deposit_intents.json', encoding='utf-8'))
open_i=[i for i in (intent.get('intents') or []) if i.get('user_id')==uid and i.get('status')=='open']
print('OPEN_INTENTS', len(open_i))
for i in open_i:
    print(json.dumps({k:i.get(k) for k in ('intent_id','asset','amount','status','created_at','txid')}))
print('DONE')
PY
'''


def main() -> int:
    ssh, auth, _ = connect_deploy_ssh(require_deploy_pass())
    print(f"connected ({auth})")
    try:
        _, o, e = ssh.exec_command(REMOTE, timeout=90)
        print((o.read() or b"").decode("utf-8", errors="replace"))
        err = (e.read() or b"").decode("utf-8", errors="replace")
        if err.strip():
            print("STDERR:", err[:1000])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
