"""scripts/users_cleanup_merge.py: dry run changes nothing; apply backs up, deletes only
unused anonymous accounts, merges confident pairs with totals conserved."""
import importlib.util
import json
import os
import sqlite3

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "users_cleanup_merge", os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "users_cleanup_merge.py"))
ucm = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ucm)

IDLE = "user_00000000000000a1"
RETURNING = "user_00000000000000a2"
WITH_POINTS = "user_00000000000000a3"
WITH_WALLET = "user_00000000000000a4"
WITH_PASSWORD = "user_00000000000000a5"
WITH_COINS_SNAPSHOT = "user_00000000000000a6"


def _w(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f)


def _engagement(root, uid, logins=1):
    base = os.path.join(root, "logs", "user_engagement", uid)
    _w(os.path.join(base, "streaks.json"), {"total_logins": logins, "bonuses_claimed": []})
    _w(os.path.join(base, "achievements.json"), {"unlocked": [], "unlocked_ids": []})
    _w(os.path.join(base, "quests.json"), {"quests": {"earn_xp": {"progress": 0, "completed": False, "claimed": False}}})
    _w(os.path.join(base, "notifications.json"), {"items": [{"category": "welcome"}]})
    _w(os.path.join(root, "logs", "user_identifiers", uid + ".json"), {"user_id": uid})
    _w(os.path.join(root, "logs", "user_saves", uid, "snapshot.json"),
       {"state": {"xp": 0, "coins": 0}, "points": {"level": 1, "xp_total": 0, "systems": {"coins": 0.0}}})


@pytest.fixture
def site(tmp_path):
    root = str(tmp_path / "site")
    os.makedirs(os.path.join(root, "instance"))
    con = sqlite3.connect(os.path.join(root, "instance", "database.db"))
    con.executescript("""
      create table user_accounts(id integer primary key, user_id text unique, username text, email text,
        password_hash text, auth_provider text, is_active integer default 1, is_premium integer default 0,
        created_at text);
      create table user_profiles(id integer primary key, user_id text unique, username text, display_name text,
        avatar_url text, bio text, preferences text);
      create table player_levels(id integer primary key, user_id text, total_xp integer);
      create table user_points(id integer primary key, user_id text);
      create table point_transactions(id integer primary key, user_id text, system_name text, transaction_type text,
        amount real, balance_before real, balance_after real, source text, reference_id text, metadata text, created_at text);
    """)
    ids = [IDLE, RETURNING, WITH_POINTS, WITH_WALLET, WITH_PASSWORD, WITH_COINS_SNAPSHOT, "Ann Lee", "ann_lee_2"]
    for uid in ids:
        con.execute("insert into user_accounts(user_id, username, created_at) values (?,?,?)", (uid, uid, "2026-12-01"))
        con.execute("insert into user_profiles(user_id, username, preferences) values (?,?, '{}')", (uid, uid))
    con.execute("update user_accounts set password_hash='x' where user_id=?", (WITH_PASSWORD,))
    con.execute("update user_accounts set email='a@x.dk' where user_id in ('Ann Lee','ann_lee_2')")
    con.execute("insert into player_levels(user_id,total_xp) values (?,100)", (WITH_POINTS,))
    con.execute("insert into player_levels(user_id,total_xp) values ('Ann Lee',5)")
    con.commit()
    con.close()
    for uid in (IDLE, WITH_POINTS, WITH_WALLET, WITH_PASSWORD, WITH_COINS_SNAPSHOT):
        _engagement(root, uid)
    _engagement(root, RETURNING, logins=3)
    _w(os.path.join(root, "logs", "user_saves", WITH_COINS_SNAPSHOT, "snapshot.json"),
       {"state": {"xp": 0}, "points": {"systems": {"coins": 5.5}}})
    _w(os.path.join(root, "data", "mn2_user_addresses.json"), {WITH_WALLET: {"primary": "Mx1"}})
    _w(os.path.join(root, "logs", "user_identifiers", "fingerprint_mappings.json"), {"fp1": IDLE, "fp2": WITH_POINTS})
    _w(os.path.join(root, "logs", "unified_points", "Ann Lee.json"), {"systems": {"mn2_balance": 2.5, "game_points": 10}})
    _w(os.path.join(root, "logs", "unified_points", "ann_lee_2.json"), {"systems": {"mn2_balance": 1.25, "game_points": 4}})
    _w(os.path.join(root, "data", "crypto_exchange", "wallets", "Ann_Lee.json"), {"assets": {"DOGE": 100.0}})
    _w(os.path.join(root, "data", "crypto_exchange", "wallets", "ann_lee_2.json"), {"assets": {"DOGE": 7.0, "OP": 1.0}})
    return root


def _snapshot(root):
    out = {}
    for dp, _d, fs in os.walk(root):
        for f in fs:
            p = os.path.join(dp, f)
            out[p] = os.path.getsize(p), os.path.getmtime(p)
    return out


def test_dry_run_changes_nothing_and_picks_only_unused_accounts(site):
    before = _snapshot(site)
    plan = ucm.run(site)
    assert _snapshot(site) == before
    assert plan["cleanup"]["candidates"] == [IDLE]
    kept = plan["cleanup"]["kept_by_reason"]
    assert kept["returned_on_more_than_one_day"] == 1
    assert kept["has_password"] == 1
    assert kept["snapshot_points_nonzero"] == 1
    assert any(k.startswith("referenced_in_sql") for k in kept)
    assert kept["referenced_in_files"] == 1  # wallet address


def test_same_name_in_sanitised_store_is_not_a_duplicate(site):
    plan = ucm.run(site)
    same = plan["merge"]["same_account_not_duplicate"]
    assert {"store": "data/crypto_exchange/wallets", "file_id": "Ann_Lee", "account": "Ann Lee"}.items() <= same[0].items()
    assert {"ids": ["Ann Lee", "ann_lee_2"], "reason": "same_email"} in [
        {"ids": p["ids"], "reason": p["reason"]} for p in plan["merge"]["confident"]]


def test_apply_backs_up_deletes_and_merges_with_totals_conserved(site, tmp_path):
    backups = str(tmp_path / "backups")
    os.makedirs(backups)
    res = ucm.run(site, apply=True, backup_root=backups)
    b = res["backup"]
    assert b["db_integrity"] == "ok" and b["db_counts"]["user_accounts"] == 8 and b["tar_files"] > 0
    assert sqlite3.connect(b["db_copy"]).execute("select count(*) from user_accounts").fetchone()[0] == 8

    assert res["cleanup_result"]["deleted"] == [IDLE]
    con = sqlite3.connect(os.path.join(site, "instance", "database.db"))
    assert con.execute("select count(*) from user_accounts where user_id=?", (IDLE,)).fetchone()[0] == 0
    assert con.execute("select count(*) from user_accounts").fetchone()[0] == 7
    assert not os.path.exists(os.path.join(site, "logs", "user_engagement", IDLE))
    assert os.path.exists(os.path.join(b["backup_dir"], "removed_files", "logs", "user_engagement", IDLE, "streaks.json"))
    fp = json.load(open(os.path.join(site, "logs", "user_identifiers", "fingerprint_mappings.json")))
    assert fp == {"fp2": WITH_POINTS}

    # merge: Ann Lee has activity, so it is canonical; ann_lee_2 stays as an inactive alias
    m = res["merge_result"][0]
    assert m["new"] == "Ann Lee" and m["old"] == "ann_lee_2"
    up_new = json.load(open(os.path.join(site, "logs", "unified_points", "Ann Lee.json")))["systems"]
    up_old = json.load(open(os.path.join(site, "logs", "unified_points", "ann_lee_2.json")))["systems"]
    assert up_new["mn2_balance"] + up_old["mn2_balance"] == pytest.approx(3.75) and up_old["mn2_balance"] == 0
    w_new = json.load(open(os.path.join(site, "data", "crypto_exchange", "wallets", "Ann_Lee.json")))["assets"]
    assert w_new == {"DOGE": 107.0, "OP": 1.0}
    assert con.execute("select is_active from user_accounts where user_id='ann_lee_2'").fetchone()[0] == 0
    rows = con.execute("select user_id, amount, reference_id from point_transactions where source='user_merge'").fetchall()
    assert rows and all(r[2] == m["reference"] for r in rows)
    assert sum(r[1] for r in rows) == pytest.approx(0)  # every debit has a matching credit
    aliases = json.load(open(os.path.join(site, "data", "user_aliases.json")))
    assert aliases["ann_lee_2"]["canonical"] == "Ann Lee"


def test_apply_requires_backup_root(site):
    with pytest.raises(SystemExit):
        ucm.run(site, apply=True)


def test_cli_defaults_to_dry_run(site, capsys):
    before = _snapshot(site)
    assert ucm.main(["--root", site, "--summary"]) == 0
    assert _snapshot(site) == before
    assert '"mode": "dry-run"' in capsys.readouterr().out
