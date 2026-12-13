"""Chain-driven NFT mints: determinism, idempotency, multi-process safety, claim, routes."""
import json
import multiprocessing
import os
import xml.etree.ElementTree as ET

import pytest

H = "ab" * 32  # fake 64-hex block hash


def _hash_for(height: int) -> str:
    return f"{height:064x}"


@pytest.fixture
def chain(tmp_path, monkeypatch):
    from backend.services import nft_chain_mint_service as svc
    from backend.services import nft_exchange_service as nft

    catalog = tmp_path / "nft_catalog.json"
    catalog.write_text(json.dumps({"skus": [{"sku": "nft-test", "name": "T", "supply": 3, "price_coins": 100}]}), encoding="utf-8")
    monkeypatch.setattr(nft, "_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(nft, "_CATALOG", str(catalog))
    monkeypatch.setenv("NFT_CHAIN_MINT_INTERVAL", "100")
    monkeypatch.setenv("NFT_CHAIN_MILESTONE_INTERVAL", "1000")
    monkeypatch.delenv("NFT_CHAIN_MINT_START_HEIGHT", raising=False)
    monkeypatch.delenv("NFT_CHAIN_MINT_ENABLED", raising=False)
    tip = {"h": 1234}
    monkeypatch.setattr(svc, "chain_tip", lambda: (tip["h"], "test"))
    monkeypatch.setattr(svc, "block_hash_at", _hash_for)
    monkeypatch.setattr(svc, "avg_block_seconds", lambda: 50.0)
    svc._tip = tip
    return svc


@pytest.fixture
def points_db(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from backend.services import unified_points_database as upd

    @contextmanager
    def _noop_ctx():
        yield

    monkeypatch.setattr(upd, "_unified_points_db_context", _noop_ctx)
    db = upd.UnifiedPointsDatabase(base_dir=str(tmp_path))
    monkeypatch.setattr(upd, "unified_points_db", db)
    monkeypatch.setattr(db, "get_all_points", lambda uid: {"success": True, "points": db._points_payload_from_file(uid)})
    return db


# ---------------------------------------------------------------- generation --

def test_generate_is_deterministic_and_hash_dependent(chain):
    a = chain.generate(1000, H, milestone_interval=10000)
    b = chain.generate(1000, H, milestone_interval=10000)
    c = chain.generate(1000, "cd" * 32, milestone_interval=10000)
    d = chain.generate(1100, H, milestone_interval=10000)
    assert a == b
    assert a["seed"] != c["seed"] and a["seed"] != d["seed"]
    assert a["traits"]["pattern_bits"] != c["traits"]["pattern_bits"] or a["name"] != c["name"]


def test_rarity_distribution_and_milestones(chain):
    counts = {r: 0 for r in chain.RARITIES}
    for h in range(1, 4001):
        counts[chain.generate(h * 7, _hash_for(h), milestone_interval=10**9)["rarity"]] += 1
    assert counts["common"] > counts["uncommon"] > counts["rare"] > counts["epic"] > 0
    assert 5 <= counts["legendary"] <= 90  # about 1% of 4000
    for h in (10000, 20000, 30000):
        assert chain.RARITIES.index(chain.generate(h, _hash_for(h), milestone_interval=10000)["rarity"]) >= 3
    assert chain.generate(100000, H, milestone_interval=10000)["rarity"] == "legendary"


def test_svg_is_valid_xml_and_stable(chain):
    row = {"block_height": 1000, **{k: v for k, v in chain.generate(1000, H).items() if k in ("rarity", "traits")}}
    svg = chain.render_svg(row)
    assert svg == chain.render_svg(row)
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")


# ---------------------------------------------------------------------- sync --

def test_first_sync_mints_latest_eligible_only(chain):
    out = chain.sync(force=True)
    assert out["success"] and out["minted_count"] == 1
    assert out["minted"][0]["edition_id"] == "nft-chain-block#1200"  # 1234 - 6 confirmations = 1228 -> 1200
    assert out["minted"][0]["block_hash"] == _hash_for(1200)
    assert out["minted"][0]["owner_id"] == chain.HOUSE_OWNER


def test_sync_is_idempotent(chain):
    chain.sync(force=True)
    again = chain.sync(force=True)
    assert again["minted_count"] == 0
    rows = chain.mints()
    assert rows["total"] == 1


def test_waits_for_confirmations_then_mints_as_chain_grows(chain):
    chain.sync(force=True)
    chain._tip["h"] = 1303  # 1303 - 6 = 1297 < 1300
    assert chain.sync(force=True)["minted_count"] == 0
    chain._tip["h"] = 1306
    out = chain.sync(force=True)
    assert [m["block_height"] for m in out["minted"]] == [1300]
    chain._tip["h"] = 1606
    out = chain.sync(force=True)
    assert [m["block_height"] for m in out["minted"]] == [1400, 1500, 1600]
    heights = [m["block_height"] for m in chain.mints(limit=50)["mints"]]
    assert heights == sorted(set(heights), reverse=True)
    assert [m["serial"] for m in reversed(chain.mints(limit=50)["mints"])] == [1, 2, 3, 4, 5]


def test_catch_up_is_bounded_per_call_oldest_first(chain):
    chain.sync(force=True)  # 1200
    chain._tip["h"] = 2606  # 13 eligible heights since 1200
    first = chain.sync(force=True)
    assert [m["block_height"] for m in first["minted"]] == [1300, 1400, 1500, 1600, 1700]
    assert first["pending"] == 9
    second = chain.sync(force=True)
    assert [m["block_height"] for m in second["minted"]][0] == 1800


def test_missing_block_hash_never_skips_a_height(chain, monkeypatch):
    chain.sync(force=True)
    chain._tip["h"] = 1506
    monkeypatch.setattr(chain, "block_hash_at", lambda h: None)
    out = chain.sync(force=True)
    assert out["minted_count"] == 0 and out["error"] == "block_hash_unavailable"
    monkeypatch.setattr(chain, "block_hash_at", _hash_for)
    out = chain.sync(force=True)
    assert [m["block_height"] for m in out["minted"]] == [1300, 1400, 1500]


def test_no_chain_height_is_reported_not_raised(chain, monkeypatch):
    monkeypatch.setattr(chain, "chain_tip", lambda: (None, "none"))
    out = chain.sync(force=True)
    assert out["success"] is False and out["error"] == "chain_height_unavailable"
    assert chain.status(run_sync=False)["success"] is True


def test_throttle_and_disable(chain, monkeypatch):
    assert chain.sync()["minted_count"] == 1
    assert chain.sync().get("skipped") == "throttled"
    monkeypatch.setenv("NFT_CHAIN_MINT_ENABLED", "0")
    assert chain.sync(force=True).get("enabled") is False


def test_status_countdown(chain):
    st = chain.status()
    assert st["next_mint_height"] == 1300
    assert st["blocks_remaining"] == 1300 + 6 - 1234  # 72
    assert st["eta_seconds"] == 72 * 50
    assert st["total_minted"] == 1 and st["latest"][0]["block_height"] == 1200


def _child_sync(q):
    try:
        q.put(chain_sync_result())
    except Exception as exc:  # pragma: no cover
        q.put({"error": repr(exc)})


_CHAIN_FOR_CHILD = {}


def chain_sync_result():
    return _CHAIN_FOR_CHILD["svc"].sync(force=True)


def test_parallel_processes_do_not_duplicate_mints(chain):
    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("needs fork")
    chain._tip["h"] = 1206
    _CHAIN_FOR_CHILD["svc"] = chain
    ctx = multiprocessing.get_context("fork")
    q = ctx.Queue()
    procs = [ctx.Process(target=_child_sync, args=(q,)) for _ in range(6)]
    for p in procs:
        p.start()
    results = [q.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(timeout=30)
    assert not [r for r in results if r.get("error") and r["error"] != "block_hash_unavailable"]
    rows = chain.mints(limit=50)["mints"]
    assert [r["edition_id"] for r in rows] == ["nft-chain-block#1200"]
    from backend.services import nft_exchange_service as nft

    assert len(nft._read_state()["editions"]) == 1


_CHILD = r'''
import sys
sys.path.insert(0, sys.argv[1])
from backend.services import nft_exchange_service as nft
nft._STATE, nft._CATALOG = sys.argv[2], sys.argv[3]
print("started", flush=True)
print("done", nft.mint_agent_edition("agent1", "nft-test", source="t").get("success"), flush=True)
'''


def test_state_lock_blocks_other_processes(chain):
    """The old threading-only lock let a second worker read-modify-write at the same time."""
    import queue
    import subprocess
    import sys
    import threading
    import time

    from backend.services import nft_exchange_service as nft

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    lines = queue.Queue()
    with nft._LOCK:
        proc = subprocess.Popen(
            [sys.executable, "-c", _CHILD, root, nft._STATE, nft._CATALOG],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        threading.Thread(target=lambda: [lines.put(l.strip()) for l in proc.stdout], daemon=True).start()
        assert lines.get(timeout=90) == "started"
        time.sleep(0.7)
        assert lines.empty(), "another process got into the critical section while the lock was held"
    assert lines.get(timeout=30) == "done True"
    proc.wait(timeout=30)
    assert nft.agent_nft_wallet("agent1")["edition_count"] == 1


def test_only_if_empty_bootstrap_is_not_duplicated(chain):
    from backend.services import nft_exchange_service as nft

    assert nft.mint_agent_edition("a1", "nft-test", only_if_empty=True)["success"]
    again = nft.mint_agent_edition("a1", "nft-test", only_if_empty=True)
    assert again["error"] == "already_has_edition"


# ----------------------------------------------------------- state robustness --

def test_corrupt_state_is_not_treated_as_empty(chain, tmp_path):
    from backend.services import nft_exchange_service as nft

    chain.sync(force=True)
    chain._tip["h"] = 1306
    chain.sync(force=True)  # second write creates the .bak
    with open(nft._STATE, "w", encoding="utf-8") as fh:
        fh.write("{ not json")
    state = nft._read_state()
    assert len(state["editions"]) >= 1  # recovered from .bak, not wiped
    assert any(n.startswith("state.json.corrupt-") for n in os.listdir(tmp_path))


# --------------------------------------------------------------------- claim --

def test_claim_spends_coins_once_and_transfers(chain, points_db):
    from backend.services import nft_exchange_service as nft

    chain.sync(force=True)
    eid = "nft-chain-block#1200"
    price = chain.mints()["mints"][0]["claim_price_coins"]
    assert chain.claim("guest", eid)["success"] is False
    assert chain.claim("buyer", eid)["error"] == "insufficient_coins"
    points_db.add_points("buyer", "coins", price + 40, source="seed", metadata={"reference": "seed-c1"})
    points_db.add_points("rich", "coins", 10**6, source="seed", metadata={"reference": "seed-c2"})
    got = chain.claim("buyer", eid)
    assert got["success"] and got["edition"]["owner_id"] == "buyer"
    assert float(points_db.get_all_points("buyer")["points"]["coins"]) == pytest.approx(40.0)
    assert chain.claim("rich", eid)["error"] == "already_claimed"
    assert chain.claim("buyer", "nft-test#1")["error"] == "unknown_edition"
    # a claimed chain NFT trades on the normal resale book
    listed = nft.list_for_sale("buyer", eid, 500)
    assert listed["success"]
    assert nft.holdings("buyer")["editions"][0]["avatar_url"] == "/api/nft/chain/art/1200.svg"


def test_regular_primary_buy_uses_atomic_spend(chain, points_db):
    from backend.services import nft_exchange_service as nft

    points_db.add_points("poor", "coins", 50, source="seed", metadata={"reference": "seed-p"})
    assert nft.buy_with_coins("poor", "nft-test")["error"] == "insufficient_coins"
    assert float(points_db.get_all_points("poor")["points"]["coins"]) == pytest.approx(50.0)


# -------------------------------------------------------------------- routes --

@pytest.fixture
def client(chain, points_db):
    from flask import Flask

    from backend.routes.nft_routes import nft_bp

    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(nft_bp)
    with app.test_client() as c:
        yield c


def test_status_art_and_gallery_routes(client):
    body = client.get("/api/nft/chain/status").get_json()
    assert body["success"] and body["blocks_remaining"] == 72 and body["total_minted"] == 1
    art = client.get("/api/nft/chain/art/1200.svg")
    assert art.status_code == 200 and art.mimetype == "image/svg+xml" and b"<svg" in art.data
    assert client.get("/api/nft/chain/art/1300.svg").status_code == 404
    gal = client.get("/api/nft/chain/mints?limit=abc&rarity=zzz").get_json()
    assert gal["success"] and gal["total"] == 1
    assert client.get("/api/nft/chain/mint/1200").get_json()["mint"]["claimable"] is True
    assert client.get("/api/nft/listings?limit=junk").status_code == 200


def test_coin_routes_need_session_and_refuse_impersonation(client, points_db):
    points_db.add_points("victim", "coins", 5000, source="seed", metadata={"reference": "seed-v"})
    client.get("/api/nft/chain/status")
    forged = client.post("/api/nft/buy-coins", json={"user_id": "victim", "sku": "nft-test"})
    assert forged.status_code == 401
    assert client.post("/api/nft/chain/claim", json={"user_id": "victim", "edition_id": "nft-chain-block#1200"}).status_code == 401
    with client.session_transaction() as s:
        s["user_id"] = "attacker"
    mismatch = client.post("/api/nft/buy-coins", json={"user_id": "victim", "sku": "nft-test"})
    assert mismatch.status_code == 403
    assert float(points_db.get_all_points("victim")["points"]["coins"]) == pytest.approx(5000.0)
    with client.session_transaction() as s:
        s["user_id"] = "victim"
    ok = client.post("/api/nft/chain/claim", json={"edition_id": "nft-chain-block#1200"})
    assert ok.status_code == 200 and ok.get_json()["edition"]["owner_id"] == "victim"
    with client.session_transaction() as s:
        s["user_id"] = "house:chain"
    assert client.post("/api/nft/list", json={"edition_id": "nft-chain-block#1200", "price_coins": 50}).status_code == 403

def test_public_gallery_masks_owner_ids_and_ignores_arbitrary_owner_filter(client, points_db):
    """User ids double as log-in handles: the public gallery must not print them or let anyone filter by one."""
    points_db.add_points("victim-account-id", "coins", 5000, source="seed", metadata={"reference": "seed-m"})
    client.get("/api/nft/chain/status")
    with client.session_transaction() as s:
        s["user_id"] = "victim-account-id"
    assert client.post("/api/nft/chain/claim", json={"edition_id": "nft-chain-block#1200"}).status_code == 200
    mine = client.get("/api/nft/chain/mints?owner=me").get_json()
    assert mine["total"] == 1 and mine["mints"][0]["mine"] is True
    assert mine["mints"][0]["owner_id"] == "victim-account-id"  # the owner sees their own id
    with client.session_transaction() as s:
        s.pop("user_id", None)
    anon = client.get("/api/nft/chain/mints").get_json()
    assert "victim-account-id" not in json.dumps(anon)
    assert anon["mints"][0]["mine"] is False and anon["mints"][0]["owner_id"].startswith("vict")
    assert "victim-account-id" not in json.dumps(client.get("/api/nft/chain/status").get_json())
    assert "victim-account-id" not in json.dumps(client.get("/api/nft/chain/mint/1200").get_json())
    # an arbitrary owner id is not a filter (no enumeration); "me" without a session matches nothing
    assert client.get("/api/nft/chain/mints?owner=victim-account-id").get_json()["total"] == 1
    assert client.get("/api/nft/chain/mints?owner=me").get_json()["total"] == 0
