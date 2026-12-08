#!/usr/bin/env python3
"""SSH ops check: venue/MN2 capital + deposits last 48h on production."""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from deploy_ssh_env import connect_deploy_ssh, require_deploy_pass

REMOTE_SCRIPT = r'''
python3 - <<'PY'
import json, os, time, glob, subprocess
from datetime import datetime, timezone

now = time.time()
cut = now - 48 * 3600
print("UTC_NOW", datetime.now(timezone.utc).isoformat())

def try_json(path, max_chars=2000):
    if not os.path.isfile(path):
        print("MISSING", path)
        return None
    try:
        raw = open(path, encoding="utf-8", errors="replace").read()
        print("FILE", path, "bytes", len(raw))
        print(raw[:max_chars])
        return raw
    except Exception as e:
        print("READ_ERR", path, e)
        return None

print("\n===== VENUE BALANCE CACHE =====")
try_json("/var/www/html/data/crypto_exchange/venue_balance_monitor_cache.json")

print("\n===== LIVE VENUE BALANCES API =====")
import urllib.request
try:
    with urllib.request.urlopen(
        "http://127.0.0.1:5000/api/profit-daemon/venue-balances-parallel?venues=binance,nonkyc,xeggex",
        timeout=30,
    ) as r:
        print(r.read().decode()[:3000])
except Exception as e:
    print("venue_api_err", e)

print("\n===== PROFIT STATUS FUNDING SLICE =====")
try:
    with urllib.request.urlopen("http://127.0.0.1:5000/api/profit-daemon/status", timeout=30) as r:
        st = json.loads(r.read().decode())
    keep = {
        "checked_at": st.get("checked_at"),
        "mode": st.get("mode"),
        "treasury": st.get("treasury"),
        "payout": st.get("payout"),
        "mn2_mirror": st.get("mn2_mirror"),
        "venues": st.get("venues"),
        "highlights": st.get("highlights"),
    }
    stats = {s["id"]: s.get("value") for s in (st.get("stats") or []) if s.get("id") in (
        "binance_usdc","nonkyc_usdt","nonkyc_doge_usd","live_stash","venue_cache_age","sweepable_usd"
    )}
    keep["funding_stats"] = stats
    print(json.dumps(keep, indent=2)[:4000])
except Exception as e:
    print("profit_status_err", e)

print("\n===== MN2 CLI BALANCE =====")
cli = None
for cand in [
    "masternoder2-cli", "mn2-cli",
    "/usr/local/bin/masternoder2-cli",
    "/usr/bin/masternoder2-cli",
]:
    if os.path.isfile(cand) or (os.sep not in cand and subprocess.call(["bash","-lc", f"command -v {cand}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)==0):
        cli = cand
        break
# discover
if not cli:
    for p in glob.glob("/var/www/html/**/masternoder2-cli", recursive=True)[:5]:
        if os.access(p, os.X_OK):
            cli = p
            break
    for p in glob.glob("/opt/**/masternoder2-cli", recursive=True)[:5]:
        if os.access(p, os.X_OK):
            cli = p
            break
print("CLI", cli)
conf_candidates = [
    "/root/.masternoder2/masternoder2.conf",
    "/home/masternoder2/.masternoder2/masternoder2.conf",
    "/var/www/html/config/masternoder2.conf",
]
conf = next((c for c in conf_candidates if os.path.isfile(c)), None)
print("CONF", conf)

def rpc(*args):
    if not cli:
        return None
    cmd = [cli]
    if conf:
        cmd.append(f"-conf={conf}")
    cmd.extend(args)
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, timeout=60)
        return out.decode("utf-8", errors="replace")
    except Exception as e:
        return f"ERR:{e}"

if cli:
    print("getbalance:", rpc("getbalance"))
    wi = rpc("getwalletinfo")
    print("getwalletinfo:", (wi or "")[:1500])
    txs = rpc("listtransactions", "*", "100", "0")
    print("listtransactions_raw_len", len(txs or ""))
    try:
        arr = json.loads(txs)
    except Exception:
        arr = []
        print("tx_parse_fail", (txs or "")[:500])
    receives = []
    for t in arr if isinstance(arr, list) else []:
        cat = str(t.get("category") or "")
        tim = float(t.get("time") or t.get("timereceived") or 0)
        if cat in ("receive", "generate", "stake", "immature") and tim >= cut:
            receives.append({
                "category": cat,
                "amount": t.get("amount"),
                "confirmations": t.get("confirmations"),
                "address": t.get("address"),
                "txid": t.get("txid"),
                "time": datetime.fromtimestamp(tim, timezone.utc).isoformat(),
            })
    print(json.dumps({"mn2_wallet_events_48h": len(receives), "events": receives}, indent=2)[:8000])
else:
    print("no masternoder2-cli found")

print("\n===== DEPOSIT SCANNER LOG 48H =====")
path = "/var/www/html/logs/mn2_deposit_scanner.jsonl"
runs = credits = 0
notable = []
if os.path.isfile(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            end = float(o.get("end") or o.get("start") or 0)
            if end > 1e12:
                end /= 1000.0
            if end < cut:
                continue
            runs += 1
            c = int(o.get("credits_applied") or 0)
            credits += c
            if c or o.get("error"):
                notable.append(o)
    print(json.dumps({"runs_48h": runs, "credits_applied_48h": credits, "notable_tail": notable[-25:]}, indent=2)[:6000])
else:
    print("no scanner log")

print("\n===== MN2 LEDGER DEPOSITS 48H =====")
ledger_paths = [
    "/var/www/html/data/mn2_ledger.json",
    "/var/www/html/data/mn2_ledger.jsonl",
]
ledger_paths += glob.glob("/var/www/html/data/**/*ledger*.json*", recursive=True)[:40]
seen = set()
deposits = []
for p in ledger_paths:
    if p in seen or not os.path.isfile(p):
        continue
    seen.add(p)
    try:
        if p.endswith(".jsonl"):
            rows = []
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.strip():
                        rows.append(json.loads(line))
        else:
            data = json.load(open(p, encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                rows = data.get("entries") or data.get("ledger") or data.get("transactions") or data.get("items") or []
                if isinstance(rows, dict):
                    rows = list(rows.values())
            elif isinstance(data, list):
                rows = data
            else:
                rows = []
    except Exception as e:
        print("ledger_err", p, e)
        continue
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        kind = str(r.get("type") or r.get("kind") or r.get("category") or r.get("entry_type") or "").lower()
        if "deposit" not in kind and kind not in ("receive", "credit", "onramp_purchase"):
            # also catch amount inflows labeled differently
            if kind not in ("staking_reward",):
                continue
        ts = r.get("ts") or r.get("timestamp") or r.get("created_at") or r.get("time") or 0
        try:
            if isinstance(ts, str):
                t = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
            else:
                t = float(ts)
                if t > 1e12:
                    t /= 1000.0
        except Exception:
            continue
        if t >= cut:
            deposits.append({
                "file": os.path.basename(p),
                "type": kind,
                "amount": r.get("amount") or r.get("amount_mn2") or r.get("delta"),
                "user": r.get("user_id"),
                "txid": r.get("txid"),
                "ts": ts,
            })
print(json.dumps({"deposit_like_count_48h": len(deposits), "items": deposits[-80:]}, indent=2)[:8000])

print("\n===== AGENT / TREASURY / STASH =====")
for p in [
    "/var/www/html/data/agent_treasury.json",
    "/var/www/html/data/exchange_treasury_config.json",
    "/var/www/html/data/crypto_exchange/payout_config.json",
    "/var/www/html/data/mn2_treasury_addresses.json",
]:
    try_json(p, 1200)

stash = "/var/www/html/data/crypto_exchange/treasury_stash_ledger.jsonl"
if os.path.isfile(stash):
    lines = open(stash, encoding="utf-8", errors="replace").read().splitlines()
    print("stash_ledger_lines", len(lines))
    for l in lines[-10:]:
        print(l[:500])
else:
    print("MISSING stash ledger")

print("\n===== MULTI WALLET / DEPOSIT LOGS =====")
for pat in [
    "/var/www/html/logs/*deposit*",
    "/var/www/html/logs/*wallet*",
    "/var/www/html/data/crypto_exchange/*deposit*",
    "/var/www/html/data/crypto_exchange/*wallet*",
]:
    hits = glob.glob(pat)
    print(pat, "->", hits[:20])

# Binance deposit history file if present
for p in glob.glob("/var/www/html/data/crypto_exchange/**/*", recursive=True):
    bn = os.path.basename(p).lower()
    if any(k in bn for k in ("deposit", "balance", "treasury", "wallet", "stash", "capital")):
        if os.path.isfile(p) and os.path.getsize(p) < 2_000_000:
            print("\n--", p, "size", os.path.getsize(p))
            try:
                print(open(p, encoding="utf-8", errors="replace").read()[:800])
            except Exception as e:
                print(e)

print("\n===== APP MN2 HEALTH =====")
try:
    with urllib.request.urlopen("http://127.0.0.1:5000/api/mn2/health", timeout=20) as r:
        print(r.read().decode()[:2500])
except Exception as e:
    print(e)

print("\nDONE")
PY
'''


def main() -> int:
    ssh, auth, _ = connect_deploy_ssh(require_deploy_pass())
    print(f"connected ({auth})")
    try:
        _, stdout, stderr = ssh.exec_command(REMOTE_SCRIPT, timeout=180)
        out = (stdout.read() or b"").decode("utf-8", errors="replace")
        err = (stderr.read() or b"").decode("utf-8", errors="replace")
        print(out)
        if err.strip():
            print("STDERR:", err[:2000])
        return 0
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
