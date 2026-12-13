#!/usr/bin/env python3
"""Read-only audit of Masternoder user records.

Lists duplicate, orphan and inconsistent users across the SQL tables and the JSON
stores, so a cleanup can be planned from facts. It never writes: the SQLite file is
opened with mode=ro and every JSON file is only read.

Usage (on the server, from the app root):
    python3 scripts/audit_users.py                 # text report
    python3 scripts/audit_users.py --json          # machine readable
    python3 scripts/audit_users.py --root /var/www/html --limit 20

Standard library only (Python 3.8+).
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import sqlite3
import sys

PLACEHOLDERS = {"", "default_user", "undefined", "null", "none", "nan", "[object promise]", "anonymous", "guest"}
CREATABLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]{1,63}$")
ANON_RE = re.compile(r"^user_[0-9a-f]{16}$")
# Ids that are meant to exist outside user_accounts: casino/exchange/trader agents, system actors.
SYSTEM_PREFIXES = ("casino_", "exchange_agent", "trader_agent", "system", "agent_", "bot_", "prog_", "ops")
TEST_PREFIXES = ("test_", "deploy_probe", "probe_", "v_probe", "onchain_probe")
BOT_UA_RE = re.compile(
    r"(bot\b|bot/|crawl|spider|slurp|facebookexternalhit|lighthouse|headlesschrome|python-requests|"
    r"python-urllib|go-http-client|curl/|wget/|scrapy|axios/|baiduspider|sogou|yandex|semrush|ahrefs)",
    re.I,
)


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _ids_in_dir(path):
    out = set()
    for f in glob.glob(os.path.join(path, "*.json")):
        name = os.path.basename(f)[:-5]
        if name.endswith(".corrupt") or ".corrupt-" in name:
            continue
        out.add(name)
    return out


def _is_system(uid):
    low = uid.lower()
    return low.startswith(SYSTEM_PREFIXES)


def _is_test(uid):
    return uid.lower().startswith(TEST_PREFIXES)


def _dict_keys(data, key=None):
    if isinstance(data, dict):
        inner = data.get(key) if key else data
        if isinstance(inner, dict):
            return set(inner.keys())
    return set()


def _db_rows(con, sql):
    try:
        return con.execute(sql).fetchall()
    except Exception:
        return None


def audit(root, db_path=None, limit=10):
    root = os.path.abspath(root)
    db_path = db_path or os.path.join(root, "instance", "database.db")
    rep = {"root": root, "db": db_path if os.path.exists(db_path) else None, "stores": {}, "findings": {}}
    F = rep["findings"]

    def finding(name, ids, note=""):
        ids = sorted(set(ids))
        F[name] = {"count": len(ids), "sample": ids[:limit], "note": note}

    # ---- SQL -------------------------------------------------------------
    accounts, profiles, levels, points_users, wallet_users = {}, set(), set(), set(), set()
    prof_dupes, acct_dupes = [], []
    if rep["db"]:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        rows = _db_rows(con, "select user_id, email, last_ip, device_fingerprint, created_at, last_login from user_accounts") or []
        cnt = collections.Counter(r[0] for r in rows)
        acct_dupes = [u for u, c in cnt.items() if c > 1]
        for r in rows:
            accounts[r[0]] = {"email": r[1], "ip": r[2], "fp": r[3], "created": r[4], "last_login": r[5]}
        prows = _db_rows(con, "select user_id from user_profiles") or []
        pc = collections.Counter(r[0] for r in prows)
        prof_dupes = [u for u, c in pc.items() if c > 1]
        profiles = set(pc)
        levels = {r[0] for r in (_db_rows(con, "select user_id from player_levels") or [])}
        points_users = {r[0] for r in (_db_rows(con, "select distinct user_id from user_points") or [])}
        wallet_users = {r[0] for r in (_db_rows(con, "select distinct user_id from user_wallet_accounts") or [])}
        con.close()
    rep["stores"]["sql.user_accounts"] = len(accounts)
    rep["stores"]["sql.user_profiles"] = len(profiles)
    rep["stores"]["sql.player_levels"] = len(levels)
    rep["stores"]["sql.user_points"] = len(points_users)
    rep["stores"]["sql.user_wallet_accounts"] = len(wallet_users)

    # ---- files -----------------------------------------------------------
    ident_dir = os.path.join(root, "logs", "user_identifiers")
    ident_ids = _ids_in_dir(ident_dir) - {"email_mappings", "fingerprint_mappings", "social_mappings", "creation_rate"}
    file_profiles = _ids_in_dir(os.path.join(root, "logs", "user_profiles"))
    unified_files = _ids_in_dir(os.path.join(root, "logs", "unified_points"))
    data_points = _ids_in_dir(os.path.join(root, "data", "user_points"))
    data_profiles = _ids_in_dir(os.path.join(root, "data", "user_profiles"))
    fp_map = _read_json(os.path.join(ident_dir, "fingerprint_mappings.json"), {}) or {}
    email_map = _read_json(os.path.join(ident_dir, "email_mappings.json"), {}) or {}
    social_map = _read_json(os.path.join(ident_dir, "social_mappings.json"), {}) or {}
    addr_ids = _dict_keys(_read_json(os.path.join(root, "data", "mn2_user_addresses.json"), {}))
    exch_wallets = {os.path.basename(f)[:-5] for f in glob.glob(os.path.join(root, "data", "crypto_exchange", "wallets", "*.json"))}
    sessions = _dict_keys(_read_json(os.path.join(root, "data", "account_sessions.json"), {}), "users")
    pw_users = _dict_keys(_read_json(os.path.join(root, "data", "user_password_protection.json"), {}), "users")
    econ = _read_json(os.path.join(root, "data", "economy_engagement.json"), {}) or {}
    econ_users = _dict_keys(econ, "users")
    ipmac = _read_json(os.path.join(root, "data", "ip_mac_users", "user_details.json"), {}) or {}
    ipmac_ids = set(ipmac.keys()) if isinstance(ipmac, dict) else set()

    rep["stores"].update({
        "file.logs/user_identifiers": len(ident_ids), "file.logs/user_profiles": len(file_profiles),
        "file.logs/unified_points": len(unified_files), "file.data/user_points": len(data_points),
        "file.data/user_profiles": len(data_profiles), "map.fingerprint": len(fp_map), "map.email": len(email_map),
        "map.social": len(social_map), "file.mn2_user_addresses": len(addr_ids), "file.exchange_wallets": len(exch_wallets),
        "file.account_sessions": len(sessions), "file.password_protection": len(pw_users),
        "file.economy_engagement.users": len(econ_users), "file.ip_mac_users": len(ipmac_ids),
    })

    acct_ids = set(accounts)
    known = acct_ids | profiles | file_profiles | ident_ids
    for_ref = known | levels | points_users | unified_files

    # ---- duplicates --------------------------------------------------------
    finding("duplicate.account_rows_same_user_id", acct_dupes, "user_accounts.user_id should be UNIQUE")
    finding("duplicate.profile_rows_same_user_id", prof_dupes)
    by_norm = collections.defaultdict(set)
    # The exchange and trophy stores write ids as file names with spaces etc. turned into "_"
    # ("Sander Sahk" -> wallets/Sander_Sahk.json). That is the same account, not a duplicate.
    sanitised_of_accounts = {re.sub(r"[^A-Za-z0-9_-]", "_", u) for u in acct_ids}
    wallet_ids = {w for w in exch_wallets if w in acct_ids or w not in sanitised_of_accounts}
    for uid in for_ref | addr_ids | econ_users | sessions | wallet_ids | pw_users | acct_ids:
        by_norm[re.sub(r"[\s_-]+", "_", uid.strip().lower())].add(uid)
    case_dupes = ["|".join(sorted(v)) for v in by_norm.values() if len(v) > 1]
    finding("duplicate.same_id_different_case_or_spacing", case_dupes,
            "same name written with different case, spaces or underscores (e.g. 'Sander Sahk' vs 'Sander_Sahk')")
    by_email = collections.defaultdict(set)
    for uid, a in accounts.items():
        if a["email"]:
            by_email[a["email"].strip().lower()].add(uid)
    finding("duplicate.same_email_many_accounts", ["%s=%s" % (e, ",".join(sorted(u))) for e, u in by_email.items() if len(u) > 1])
    by_fp = collections.defaultdict(set)
    for uid, a in accounts.items():
        if a["fp"]:
            by_fp[a["fp"]].add(uid)
    finding("duplicate.same_device_fingerprint_many_accounts", ["%s=%s" % (f, ",".join(sorted(u))) for f, u in by_fp.items() if len(u) > 1])

    idrec = {}
    for uid in ident_ids:
        rec = _read_json(os.path.join(ident_dir, uid + ".json"), {}) or {}
        idrec[uid] = rec.get("identifiers") or {}
    by_ipua = collections.defaultdict(set)
    for uid, ident in idrec.items():
        if ident.get("ip_address") and ident.get("user_agent"):
            by_ipua[(ident["ip_address"], ident["user_agent"])].add(uid)
    multi = [u for v in by_ipua.values() if len(v) > 1 for u in v]
    finding("duplicate.same_ip_and_user_agent_many_ids", multi,
            "one browser that was given several ids (ids in groups: %d, groups: %d)" % (len(multi), sum(1 for v in by_ipua.values() if len(v) > 1)))

    # ---- orphans -----------------------------------------------------------
    finding("orphan.account_without_profile", acct_ids - profiles - file_profiles, "user_accounts row, no profile row or file")
    finding("orphan.profile_without_account", (profiles | file_profiles) - acct_ids, "profile row/file with no user_accounts row")
    real_ids = {u for u in for_ref if not _is_system(u) and not _is_test(u)}
    finding("orphan.identifier_record_without_account", ident_ids - acct_ids, "logs/user_identifiers/<id>.json but no user_accounts row")
    finding("orphan.points_or_levels_without_account", {u for u in (levels | points_users | unified_files) - acct_ids if not _is_system(u) and not _is_test(u)})
    finding("orphan.wallet_address_without_account", {u for u in addr_ids - acct_ids if not _is_system(u) and not _is_test(u)})
    finding("orphan.exchange_wallet_without_account", {u for u in exch_wallets - acct_ids - sanitised_of_accounts if not _is_system(u) and not _is_test(u)})
    finding("orphan.session_entries_without_account", sessions - acct_ids)
    finding("orphan.password_entries_without_account", pw_users - acct_ids)
    finding("orphan.economy_users_without_account", {u for u in econ_users - acct_ids if not _is_test(u)}, "economy ids are client minted (v_...) until the visitor signs in")
    finding("orphan.fingerprint_map_target_missing", {v for v in fp_map.values() if v not in acct_ids and v not in ident_ids})
    finding("orphan.email_map_target_missing", {v for v in email_map.values() if v not in acct_ids and v not in file_profiles})

    anon = {u for u in acct_ids if ANON_RE.match(u)}
    active = levels | points_users | unified_files | addr_ids | exch_wallets | pw_users
    idle_anon = anon - active
    finding("orphan.anonymous_account_never_active", idle_anon,
            "user_<16hex> accounts with no points, level, wallet or password: %d of %d anonymous" % (len(idle_anon), len(anon)))
    bots = {u for u in anon if BOT_UA_RE.search((idrec.get(u) or {}).get("user_agent", "") or "")}
    finding("orphan.anonymous_account_from_crawler", bots, "created from a crawler/script user agent")
    ips = collections.Counter(a["ip"] for u, a in accounts.items() if u in anon and a["ip"])
    F["orphan.anonymous_accounts_per_ip_top"] = {"count": len(ips), "sample": ["%s=%d" % kv for kv in ips.most_common(limit)], "note": ""}
    finding("orphan.fingerprint_map_lost_updates", ident_ids - set(fp_map.values()) - set(email_map.values()),
            "identifier records whose fingerprint is missing from fingerprint_mappings.json (map has %d entries for %d records)" % (len(fp_map), len(ident_ids)))

    # ---- inconsistent --------------------------------------------------------
    finding("inconsistent.placeholder_ids", {u for u in (known | levels | points_users | addr_ids | econ_users | sessions) if u.strip().lower() in PLACEHOLDERS},
            "ids that the client treats as 'not signed in'")
    finding("inconsistent.not_a_creatable_id", {u for u in acct_ids if not CREATABLE_RE.match(u) and u.strip().lower() not in PLACEHOLDERS},
            "legacy ids that the new creation rules would refuse (kept for lookups)")
    finding("inconsistent.test_ids_in_prod_data", {u for u in (acct_ids | data_points | levels | points_users | unified_files | addr_ids) if _is_test(u)}, "test fixtures that leaked into production data")
    finding("inconsistent.point_files_not_in_sql", {u for u in unified_files & acct_ids if u not in levels and u not in points_users},
            "points kept only in logs/unified_points/<id>.json, absent from player_levels/user_points")
    ns = collections.Counter()
    for u in acct_ids | econ_users | addr_ids:
        ns[re.sub(r"[0-9a-f]{6,}", "<hex>", u)[:14]] += 1
    F["inconsistent.id_namespaces"] = {"count": len(ns), "sample": ["%s=%d" % kv for kv in ns.most_common(limit)],
                                       "note": "more than one id scheme in use (user_<16hex>, v_<hex>, legacy names)"}
    cov = collections.Counter()
    for u in acct_ids:
        cov[(u in profiles, u in levels or u in points_users or u in unified_files, u in addr_ids, u in exch_wallets)] += 1
    F["inconsistent.store_coverage_of_accounts"] = {
        "count": len(acct_ids),
        "sample": ["profile=%s points=%s mn2_address=%s exchange_wallet=%s -> %d accounts" % (k + (v,)) for k, v in cov.most_common(limit)],
        "note": "how many accounts exist in each service",
    }
    return rep


def render(rep, limit):
    out = ["User audit (read-only)  root=%s  db=%s" % (rep["root"], rep["db"]), "", "STORES"]
    for k in sorted(rep["stores"]):
        out.append("  %-34s %6d" % (k, rep["stores"][k]))
    for group in ("duplicate", "orphan", "inconsistent"):
        out.append("")
        out.append(group.upper())
        for name in sorted(rep["findings"]):
            if not name.startswith(group + "."):
                continue
            f = rep["findings"][name]
            out.append("  %-58s %6d" % (name.split(".", 1)[1], f["count"]))
            if f["note"]:
                out.append("      %s" % f["note"])
            for s in f["sample"][:limit]:
                out.append("      - %s" % s)
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only audit of duplicate, orphan and inconsistent users.")
    ap.add_argument("--root", default=os.getcwd(), help="app root (contains instance/, logs/, data/)")
    ap.add_argument("--db", default=None, help="SQLite file (default <root>/instance/database.db)")
    ap.add_argument("--limit", type=int, default=5, help="examples per finding")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    rep = audit(args.root, args.db, args.limit)
    print(json.dumps(rep, indent=2) if args.json else render(rep, args.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
