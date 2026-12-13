#!/usr/bin/env python3
"""Clean up unused anonymous accounts and merge identical accounts.

Dry run by default: prints and (with --out) saves what WOULD change. Nothing is
written without --apply, and --apply always takes a verified backup first.

    python3 scripts/users_cleanup_merge.py --root /var/www/html --out plan.json
    python3 scripts/users_cleanup_merge.py --root /var/www/html --apply --backup-root /root/backups

Cleanup deletes an account only when ALL of these hold:
  * anonymous: user_<16hex> id, no email, no password (DB hash or password file),
    not premium, no display name / avatar / bio / chosen username
  * never active: at most one login day, no quest progress, no achievements, only the
    welcome notification, auto snapshots show zero xp/coins/points
  * zero balances and no history: no row in ANY other SQL table that mentions the id,
    and no mention in any file under data/ or logs/ other than the per-user files the
    site creates automatically on first visit (listed in AUTO_FILES)
The account and profile rows are deleted in one transaction (re-checked inside it);
the auto-created per-user files are moved into the backup folder, not deleted.

Merge only acts on confident pairs (same email, or same MN2 deposit address, between two
real accounts). Same-looking names are listed, not merged, because several stores write
ids as file names with spaces turned into "_" (for example the exchange wallet of
"Sander Sahk" is wallets/Sander_Sahk.json): those are the SAME account, not duplicates.
A merge moves points and exchange balances into the canonical id with referenced ledger
rows, records old -> new in data/user_aliases.json, deactivates (never deletes) the old
account, and checks that every total is unchanged.

Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile

ANON_RE = re.compile(r"^user_[0-9a-f]{16}$")
ANY_ANON_RE = re.compile(r"user_[0-9a-f]{16}")

# Per-user files the site writes automatically for every new visitor. They are moved to the
# backup with the account. A mention of the id anywhere else blocks deletion.
AUTO_FILES = (
    "logs/user_identifiers/{id}.json",
    "logs/user_profiles/{id}.json",
    "logs/user_agent_skills/{id}.json",
    "logs/onboarding_progress/{id}.json",
    "logs/user_engagement/{id}/achievements.json",
    "logs/user_engagement/{id}/notifications.json",
    "logs/user_engagement/{id}/quests.json",
    "logs/user_engagement/{id}/streaks.json",
    "logs/user_saves/{id}/snapshot.json",
    "logs/user_saves/{id}/history.json",
)
AUTO_DIRS = ("logs/user_engagement/{id}", "logs/user_saves/{id}", "logs/user_scraped_info/{id}")
# Shared maps that only hold identity lookups (cleaned of deleted ids, never block).
IDENTITY_MAPS = ("logs/user_identifiers/fingerprint_mappings.json", "logs/user_identifiers/creation_rate.json")
SCAN_DIRS = ("data", "logs")
SKIP_SCAN_SUFFIXES = (".lock", ".pyc")
MAX_SCAN_BYTES = 80 * 1024 * 1024

BACKUP_PATHS = (
    "logs/user_identifiers", "logs/user_profiles", "logs/user_agent_skills", "logs/onboarding_progress",
    "logs/user_engagement", "logs/user_saves", "logs/user_scraped_info", "logs/unified_points",
    "data/mn2_user_addresses.json", "data/account_sessions.json", "data/user_password_protection.json",
    "data/economy_engagement.json", "data/crypto_exchange/wallets", "data/crypto_exchange/audit_log.jsonl",
    "data/trophy_income", "data/trophy_quests", "data/ip_mac_users", "data/mn2_ledger.json",
    "data/user_aliases.json",
)

ZERO_STATE_KEYS = ("xp", "coins", "battles", "trophies", "theories", "compendium_read", "quests_done", "achievements")
SKIP_POINT_KEYS = {"level", "active_boosters", "achievements_total"}


def store_safe_id(user_id):
    """How the exchange / trophy stores turn an id into a file name."""
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(user_id))


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _now_tag():
    return _dt.datetime.now().strftime("%Y%m%d_%H%M%S")


# ---------------------------------------------------------------- context


class Ctx:
    def __init__(self, root, db_path=None):
        self.root = os.path.abspath(root)
        self.db_path = db_path or os.path.join(self.root, "instance", "database.db")

    def p(self, rel):
        return os.path.join(self.root, rel)

    def ro(self):
        return sqlite3.connect("file:%s?mode=ro" % self.db_path, uri=True, timeout=30)


def _tables(con):
    return [r[0] for r in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]


def _cols(con, table):
    return [r[1] for r in con.execute('pragma table_info("%s")' % table)]


def sql_references(con, ids, exclude=("user_accounts", "user_profiles")):
    """{id: set(tables)} for every table cell that mentions one of ids."""
    ids = set(ids)
    out = {}
    for t in _tables(con):
        if t in exclude:
            continue
        for row in con.execute('select * from "%s"' % t):
            for v in row:
                if isinstance(v, str) and "user_" in v:
                    for m in ANY_ANON_RE.findall(v):
                        if m in ids:
                            out.setdefault(m, set()).add(t)
    return out


def file_references(ctx, ids):
    """{id: set(relative paths)} for mentions outside the auto-created per-user files."""
    ids = set(ids)
    auto = {}
    for uid in ids:
        for tpl in AUTO_FILES:
            auto[tpl.format(id=uid)] = uid
    out = {}
    for base in SCAN_DIRS:
        top = ctx.p(base)
        for dp, _dn, fn in os.walk(top):
            for f in fn:
                full = os.path.join(dp, f)
                rel = os.path.relpath(full, ctx.root).replace(os.sep, "/")
                if rel.endswith(SKIP_SCAN_SUFFIXES) or rel in IDENTITY_MAPS or ".corrupt-" in rel:
                    continue
                if rel in auto:
                    continue
                try:
                    if os.path.getsize(full) > MAX_SCAN_BYTES:
                        # too big to scan: block every id rather than guess
                        for uid in ids:
                            out.setdefault(uid, set()).add(rel + " (not scanned)")
                        continue
                    with open(full, "rb") as fh:
                        text = fh.read().decode("utf-8", "ignore")
                except OSError:
                    continue
                found = set(ANY_ANON_RE.findall(rel)) | set(ANY_ANON_RE.findall(text))
                for m in found & ids:
                    out.setdefault(m, set()).add(rel)
    return out


def _has_nonzero(value, key=None):
    """True if any number (outside SKIP_POINT_KEYS) is non-zero, looking inside nested dicts/lists."""
    if key in SKIP_POINT_KEYS:
        return False
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, dict):
        return any(_has_nonzero(v, k) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_nonzero(v) for v in value) or (bool(value) and not all(isinstance(v, (int, float, dict, list)) for v in value))
    return False


def _fresh_engagement(ctx, uid):
    """None if the auto files show no activity, else the reason."""
    base = ctx.p("logs/user_engagement/%s" % uid)
    streaks = _read_json(os.path.join(base, "streaks.json"), {}) or {}
    if int(streaks.get("total_logins") or 0) > 1 or streaks.get("bonuses_claimed"):
        return "returned_on_more_than_one_day"
    ach = _read_json(os.path.join(base, "achievements.json"), {}) or {}
    if ach.get("unlocked") or ach.get("unlocked_ids"):
        return "has_achievements"
    quests = _read_json(os.path.join(base, "quests.json"), {}) or {}
    for q in (quests.get("quests") or {}).values():
        if isinstance(q, dict) and (q.get("progress") or q.get("completed") or q.get("claimed")):
            return "quest_progress"
    for q in (quests.get("weekly") or {}).values() if isinstance(quests.get("weekly"), dict) else []:
        if isinstance(q, dict) and (q.get("progress") or q.get("completed") or q.get("claimed")):
            return "quest_progress"
    notes = _read_json(os.path.join(base, "notifications.json"), {}) or {}
    for n in notes.get("items") or []:
        if isinstance(n, dict) and n.get("category") not in (None, "welcome"):
            return "non_welcome_notification"
    snap = _read_json(ctx.p("logs/user_saves/%s/snapshot.json" % uid), None)
    if isinstance(snap, dict):
        state = snap.get("state") or {}
        for k in ZERO_STATE_KEYS:
            if float(state.get(k) or 0) != 0:
                return "snapshot_%s_nonzero" % k
        if _has_nonzero(snap.get("points") or {}):
            return "snapshot_points_nonzero"
    return None


def find_cleanup_candidates(ctx):
    con = ctx.ro()
    accounts = {r[0]: r for r in con.execute(
        "select user_id, email, password_hash, is_premium, username, auth_provider from user_accounts")}
    profiles = {r[0]: r for r in con.execute(
        "select user_id, username, display_name, avatar_url, bio, preferences from user_profiles")}
    pw = set(((_read_json(ctx.p("data/user_password_protection.json"), {}) or {}).get("users") or {}).keys())
    kept = {}
    cands = []

    def keep(uid, why):
        kept.setdefault(why, []).append(uid)

    for uid, a in sorted(accounts.items()):
        if not ANON_RE.match(uid):
            keep(uid, "named_account")
            continue
        if a[1]:
            keep(uid, "has_email")
            continue
        if a[2] or uid in pw:
            keep(uid, "has_password")
            continue
        if a[3]:
            keep(uid, "premium")
            continue
        if a[4] and a[4] != uid and not str(a[4]).startswith("Player_"):
            keep(uid, "chosen_username")
            continue
        p = profiles.get(uid)
        if p:
            if p[2] or p[3] or p[4]:
                keep(uid, "display_name_avatar_or_bio")
                continue
            if p[1] and p[1] != uid and not str(p[1]).startswith("Player_"):
                keep(uid, "chosen_username")
                continue
            prefs = (p[5] or "").strip()
            if prefs not in ("", "{}", "null"):
                keep(uid, "saved_preferences")
                continue
        why = _fresh_engagement(ctx, uid)
        if why:
            keep(uid, why)
            continue
        cands.append(uid)

    sref = sql_references(con, cands)
    con.close()
    fref = file_references(ctx, [u for u in cands if u not in sref])
    final = []
    for uid in cands:
        if uid in sref:
            keep(uid, "referenced_in_sql:" + ",".join(sorted(sref[uid])))
        elif uid in fref:
            keep(uid, "referenced_in_files")
        else:
            final.append(uid)
    by_reason = {k: len(v) for k, v in sorted(kept.items(), key=lambda kv: -len(kv[1]))}
    return {
        "accounts_total": len(accounts),
        "candidates": final,
        "candidate_count": len(final),
        "kept_count": sum(len(v) for v in kept.values()),
        "kept_by_reason": by_reason,
        "file_reference_examples": {u: sorted(v)[:5] for u, v in list(fref.items())[:20]},
    }


# ---------------------------------------------------------------- merge detection


def _norm_name(uid):
    return re.sub(r"[\s_\-]+", "_", str(uid).strip().lower())


def find_merge_pairs(ctx):
    con = ctx.ro()
    accounts = {r[0]: {"email": (r[1] or "").strip().lower(), "created": r[2]} for r in con.execute(
        "select user_id, email, created_at from user_accounts")}
    con.close()
    addrs = _read_json(ctx.p("data/mn2_user_addresses.json"), {}) or {}
    confident, ambiguous, same_account = [], [], []

    # 1) same email / same deposit address between two real accounts -> confident
    by_email, by_addr = {}, {}
    for uid, a in accounts.items():
        if a["email"]:
            by_email.setdefault(a["email"], set()).add(uid)
    for uid, rec in addrs.items():
        if uid in accounts and isinstance(rec, dict):
            for addr in ([rec.get("primary")] + list(rec.get("addresses") or [])):
                if isinstance(addr, dict):
                    addr = addr.get("address")
                if addr:
                    by_addr.setdefault(str(addr), set()).add(uid)
    seen = set()
    for kind, groups in (("email", by_email), ("mn2_address", by_addr)):
        for key, ids in groups.items():
            if len(ids) == 2:
                pair = tuple(sorted(ids))
                if pair not in seen:
                    seen.add(pair)
                    confident.append({"ids": list(pair), "reason": "same_%s" % kind})
            elif len(ids) > 2:
                ambiguous.append({"ids": sorted(ids), "reason": "same_%s_more_than_two" % kind})

    # 2) same normalised name: never merged automatically
    names = set(accounts)
    store_files = []
    for rel in ("data/crypto_exchange/wallets", "data/trophy_income", "data/trophy_quests"):
        d = ctx.p(rel)
        if os.path.isdir(d):
            store_files += [(rel, f[:-5]) for f in os.listdir(d) if f.endswith(".json")]
    by_norm = {}
    for uid in names:
        by_norm.setdefault(_norm_name(uid), set()).add(uid)
    for rel, fid in store_files:
        owners = [u for u in names if store_safe_id(u) == fid]
        if owners and fid not in names:
            if any(_norm_name(o) == _norm_name(fid) for o in owners):
                same_account.append({"store": rel, "file_id": fid, "account": owners[0],
                                     "reason": "store writes the id with spaces as '_' (same account, not a duplicate)"})
    for key, ids in by_norm.items():
        if len(ids) > 1:
            pair = tuple(sorted(ids))
            if pair not in seen:
                ambiguous.append({"ids": list(pair), "reason": "same_normalised_name_only"})
    return {"confident": confident, "ambiguous": ambiguous, "same_account_not_duplicate": same_account}


def _activity_score(con, uid):
    n = 0
    for t in ("point_transactions", "user_points", "player_levels"):
        try:
            n += con.execute('select count(*) from "%s" where user_id=?' % t, (uid,)).fetchone()[0]
        except sqlite3.Error:
            pass
    return n


# ---------------------------------------------------------------- backup


def _chown_like(path, ref):
    try:
        st = os.stat(ref)
        os.chown(path, st.st_uid, st.st_gid)
    except (OSError, AttributeError):
        pass


def make_backup(ctx, backup_root):
    dest = os.path.join(backup_root, "users_cleanup_%s" % _now_tag())
    os.makedirs(dest, exist_ok=False)
    db_copy = os.path.join(dest, "database.db")
    src = ctx.ro()
    dst = sqlite3.connect(db_copy)
    src.backup(dst)
    dst.close()
    src.close()
    chk = sqlite3.connect(db_copy)
    ok = chk.execute("pragma integrity_check").fetchone()[0]
    counts = {t: chk.execute('select count(*) from "%s"' % t).fetchone()[0] for t in ("user_accounts", "user_profiles")}
    chk.close()
    if ok != "ok":
        raise RuntimeError("backup database failed integrity_check: %s" % ok)
    tar_path = os.path.join(dest, "user_stores.tar.gz")
    n_files = 0
    with tarfile.open(tar_path, "w:gz") as tar:
        for rel in BACKUP_PATHS:
            full = ctx.p(rel)
            if os.path.exists(full):
                tar.add(full, arcname=rel)
                if os.path.isdir(full):
                    n_files += sum(len(fs) for _d, _s, fs in os.walk(full))
                else:
                    n_files += 1
    with tarfile.open(tar_path, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile()]
    if len(members) != n_files:
        raise RuntimeError("backup tar has %d files, expected %d" % (len(members), n_files))
    manifest = {"backup_dir": dest, "db_copy": db_copy, "db_integrity": ok, "db_counts": counts,
                "tar": tar_path, "tar_files": len(members), "created_at": _dt.datetime.now().isoformat()}
    with open(os.path.join(dest, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    return manifest


# ---------------------------------------------------------------- apply


def apply_cleanup(ctx, ids, backup_dir):
    """Delete account+profile rows (re-checked in the transaction) and move auto files."""
    ids = sorted(set(ids))
    con = sqlite3.connect(ctx.db_path, timeout=60)
    deleted = []
    try:
        con.execute("BEGIN IMMEDIATE")
        still_ref = sql_references(con, ids)
        safe = [u for u in ids if u not in still_ref]
        for i in range(0, len(safe), 400):
            chunk = safe[i:i + 400]
            q = ",".join("?" * len(chunk))
            con.execute("delete from user_profiles where user_id in (%s)" % q, chunk)
            con.execute("delete from user_accounts where user_id in (%s)" % q, chunk)
        con.commit()
        deleted = safe
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    for suffix in ("", "-wal", "-shm"):
        p = ctx.db_path + suffix
        if os.path.exists(p):
            _chown_like(p, os.path.dirname(ctx.db_path))
    trash = os.path.join(backup_dir, "removed_files")
    moved = 0
    for uid in deleted:
        for tpl in AUTO_FILES + AUTO_DIRS:
            src = ctx.p(tpl.format(id=uid))
            if os.path.lexists(src):
                dst = os.path.join(trash, tpl.format(id=uid))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
                moved += 1
    gone = set(deleted)
    for rel in IDENTITY_MAPS:
        path = ctx.p(rel)
        data = _read_json(path, None)
        if isinstance(data, dict):
            if rel.endswith("fingerprint_mappings.json"):
                new = {k: v for k, v in data.items() if v not in gone}
            else:
                continue
            if new != data:
                tmp = "%s.%d.cleanup.tmp" % (path, os.getpid())
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(new, f, indent=2)
                _chown_like(tmp, path)
                os.replace(tmp, path)
    return {"deleted": deleted, "skipped_now_referenced": sorted(set(ids) - gone), "moved_paths": moved}


def apply_merge(ctx, old, new, backup_dir):
    """Move points and exchange balances from old into new; keep old as an alias."""
    ref = "user_merge:%s->%s:%s" % (old, new, _now_tag())
    report = {"old": old, "new": new, "reference": ref, "moved": {}}
    # unified points file
    up_old, up_new = ctx.p("logs/unified_points/%s.json" % old), ctx.p("logs/unified_points/%s.json" % new)
    before_total = {}
    a = _read_json(up_old, None)
    if isinstance(a, dict) and isinstance(a.get("systems"), dict):
        b = _read_json(up_new, {"systems": {}}) or {"systems": {}}
        b.setdefault("systems", {})
        for k, v in a["systems"].items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                before_total[k] = float(v) + float(b["systems"].get(k) or 0)
                b["systems"][k] = float(b["systems"].get(k) or 0) + float(v)
                a["systems"][k] = 0.0
                report["moved"]["points." + k] = v
        a["merged_into"] = new
        b["last_source"] = "user_merge"
        b["last_metadata"] = {"reference": ref}
        for path, data, like in ((up_new, b, up_old), (up_old, a, up_old)):
            tmp = path + ".merge.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            _chown_like(tmp, like)
            os.replace(tmp, path)
        for k, total in before_total.items():
            got = float((_read_json(up_new) or {})["systems"].get(k) or 0) + float((_read_json(up_old) or {})["systems"].get(k) or 0)
            if abs(got - total) > 1e-9:
                raise RuntimeError("points not conserved for %s" % k)
    # exchange wallet
    w_old = ctx.p("data/crypto_exchange/wallets/%s.json" % store_safe_id(old))
    w_new = ctx.p("data/crypto_exchange/wallets/%s.json" % store_safe_id(new))
    if w_old != w_new and os.path.exists(w_old):
        a = _read_json(w_old, {}) or {}
        b = _read_json(w_new, None) or {"assets": {}, "staking": {}, "bonus": {}}
        totals = {}
        for asset, amt in (a.get("assets") or {}).items():
            amt = float(amt or 0)
            totals[asset] = amt + float((b.get("assets") or {}).get(asset) or 0)
            b.setdefault("assets", {})[asset] = totals[asset]
            a["assets"][asset] = 0.0
            if amt:
                report["moved"]["exchange." + asset] = amt
        a["merged_into"] = new
        for path, data, like in ((w_new, b, w_old), (w_old, a, w_old)):
            tmp = path + ".merge.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            _chown_like(tmp, like)
            os.replace(tmp, path)
        for asset, total in totals.items():
            got = float(((_read_json(w_new) or {}).get("assets") or {}).get(asset) or 0) + \
                float(((_read_json(w_old) or {}).get("assets") or {}).get(asset) or 0)
            if abs(got - total) > 1e-9:
                raise RuntimeError("exchange balance not conserved for %s" % asset)
    # ledger rows + deactivate old account, keep it
    con = sqlite3.connect(ctx.db_path, timeout=60)
    try:
        con.execute("BEGIN IMMEDIATE")
        cols = _cols(con, "point_transactions") if "point_transactions" in _tables(con) else []
        for key, amt in report["moved"].items():
            if cols:
                for uid, sign in ((old, -1), (new, 1)):
                    con.execute(
                        "insert into point_transactions (user_id, system_name, transaction_type, amount, source, reference_id, metadata) "
                        "values (?, ?, 'merge', ?, 'user_merge', ?, ?)",
                        (uid, key, sign * float(amt), ref, json.dumps({"from": old, "to": new})))
        if "user_accounts" in _tables(con):
            con.execute("update user_accounts set is_active=0 where user_id=?", (old,))
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    aliases_path = ctx.p("data/user_aliases.json")
    aliases = _read_json(aliases_path, {}) or {}
    aliases[old] = {"canonical": new, "reference": ref, "merged_at": _dt.datetime.now().isoformat()}
    tmp = aliases_path + ".merge.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(aliases, f, indent=2)
    _chown_like(tmp, ctx.p("data"))
    os.replace(tmp, aliases_path)
    return report


# ---------------------------------------------------------------- main


def run(root, db=None, apply=False, backup_root=None, do_cleanup=True, do_merge=True):
    ctx = Ctx(root, db)
    plan = {"root": ctx.root, "mode": "apply" if apply else "dry-run", "generated_at": _dt.datetime.now().isoformat()}
    plan["cleanup"] = find_cleanup_candidates(ctx) if do_cleanup else None
    plan["merge"] = find_merge_pairs(ctx) if do_merge else None
    if plan["merge"]:
        con = ctx.ro()
        for pair in plan["merge"]["confident"]:
            a, b = pair["ids"]
            sa, sb = _activity_score(con, a), _activity_score(con, b)
            pair["canonical"] = a if sa >= sb else b
            pair["old"] = b if pair["canonical"] == a else a
        con.close()
    if not apply:
        return plan
    if not backup_root:
        raise SystemExit("--apply needs --backup-root")
    plan["backup"] = make_backup(ctx, backup_root)
    if do_cleanup:
        plan["cleanup_result"] = apply_cleanup(ctx, plan["cleanup"]["candidates"], plan["backup"]["backup_dir"])
    if do_merge:
        plan["merge_result"] = [apply_merge(ctx, p["old"], p["canonical"], plan["backup"]["backup_dir"])
                                for p in plan["merge"]["confident"]]
    con = ctx.ro()
    plan["after"] = {t: con.execute('select count(*) from "%s"' % t).fetchone()[0] for t in ("user_accounts", "user_profiles")}
    con.close()
    with open(os.path.join(plan["backup"]["backup_dir"], "result.json"), "w") as f:
        json.dump(plan, f, indent=2)
    return plan


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--db", default=None)
    ap.add_argument("--apply", action="store_true", help="really change data (default: dry run)")
    ap.add_argument("--dry-run", action="store_true", help="default; kept for clarity")
    ap.add_argument("--backup-root", default=None)
    ap.add_argument("--skip-cleanup", action="store_true")
    ap.add_argument("--skip-merge", action="store_true")
    ap.add_argument("--out", default=None, help="write the plan/result JSON here")
    ap.add_argument("--summary", action="store_true", help="print counts only, not every id")
    args = ap.parse_args(argv)
    if args.apply and args.dry_run:
        raise SystemExit("choose --apply or --dry-run")
    plan = run(args.root, args.db, args.apply, args.backup_root, not args.skip_cleanup, not args.skip_merge)
    if args.out:
        with open(args.out, "w") as f:
            json.dump(plan, f, indent=2)
    shown = plan
    if args.summary:
        shown = json.loads(json.dumps(plan))
        if shown.get("cleanup"):
            shown["cleanup"]["candidates"] = shown["cleanup"]["candidates"][:5]
        if shown.get("cleanup_result"):
            shown["cleanup_result"]["deleted"] = shown["cleanup_result"]["deleted"][:5]
    print(json.dumps(shown, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
