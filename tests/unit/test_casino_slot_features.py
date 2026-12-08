"""Unit tests for v2 slot show features (hold, cascade, expand, mystery, etc.)."""
from tests.unit.test_utils import ensure_project_root

ensure_project_root()


def test_expanding_wilds_fills_reel():
    from backend.services.engines import slot_features

    grid = [["7", "wild", "cherry"], ["bar", "lemon", "7"], ["cherry", "bar", "lemon"]]
    out, info = slot_features.apply_expanding_wilds(grid, wild_symbols=["wild"], enabled=True)
    assert info["expanded_reels"] == [1]
    assert out[0][1] == out[1][1] == out[2][1] == "wild"


def test_mystery_transform():
    from backend.services.engines import slot_features

    grid = [["mystery", "7", "mystery"]]
    out, info = slot_features.apply_mystery_transform(
        grid, mystery_symbol="mystery", candidates=["7", "bar"], rand_float=0.1, enabled=True,
    )
    assert info["transformed"] is True
    assert out[0][0] == out[0][2] == info["to"]


def test_hold_spin_trigger_and_respin():
    from backend.services.engines import slot_features

    grid = [["cash", "hold", "cash"], ["7", "7", "7"], ["bar", "bar", "bar"]]
    locked = slot_features.hold_spin_positions(grid, hold_symbols=["cash", "hold"])
    assert len(locked) == 3
    assert slot_features.hold_spin_should_trigger(3, 3)
    strips = [["7", "bar", "cherry"]] * 3
    nxt = slot_features.hold_spin_respin_grid(grid, locked, strips, rand_floats=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    assert nxt[0][0] == "cash"
    assert nxt[0][1] == "hold"
    assert nxt[0][2] == "cash"


def test_cascade_removes_winners():
    from backend.services.engines import slot_features

    grid = [["7", "7", "7"]]
    strips = [["bar", "cherry", "lemon"], ["bar", "cherry", "lemon"], ["bar", "cherry", "lemon"]]
    paytable = {"three": {"7": 5.0}}
    out, stops, extra, steps = slot_features.run_cascades(
        grid, strips, [0, 0, 0], paytable, None, max_cascades=2, rand_floats=[0.9] * 16,
    )
    assert steps
    assert steps[0]["removed"] >= 1


def test_meter_and_buy_and_ladder():
    from backend.services.engines import slot_features

    val, filled = slot_features.meter_increment(8, hits=3, step=1, capacity=10)
    assert filled is True
    assert val == 10
    assert slot_features.buy_bonus_cost(10, 50) == 500
    tier = slot_features.jackpot_ladder_tier(4, [
        {"id": "mini", "min_count": 3, "mult": 8},
        {"id": "midi", "min_count": 4, "mult": 25},
        {"id": "grand", "min_count": 5, "mult": 100},
    ])
    assert tier["id"] == "midi"


def test_v2_machines_advertise_features():
    from backend.services import casino_service

    data = casino_service.list_slot_machines()
    by_id = {s["id"]: s for s in data["slots"]}
    v2 = by_id["slot_classic_v2"]
    assert v2.get("has_cascades") is True
    assert v2.get("has_hold_spin") is True
    assert v2.get("has_buy_bonus") is True
    assert v2.get("has_expanding_wilds") is True
    assert v2.get("has_mystery") is True
    assert v2.get("has_jackpot_ladder") is True

    cyber = by_id["slot_cyberpunk_v2"]
    assert cyber.get("platform") == "v2"
    assert cyber.get("has_mystery") is True
    assert cyber.get("has_expanding_wilds") is True
    assert cyber.get("has_buy_bonus") is True

    dragon = by_id["slot_dragon_v2"]
    assert dragon.get("has_cascades") is True
    assert dragon.get("has_jackpot_ladder") is True

    viking = by_id["slot_viking_v2"]
    assert viking.get("has_hold_spin") is True
    assert viking.get("has_collect_meter") is True

    pirate = by_id["slot_pirate_king_v2"]
    assert pirate.get("has_buy_bonus") is True
    assert pirate.get("has_bonus_game") is True

    horror = by_id["slot_horror_v2"]
    assert horror.get("has_mystery") is True
    assert horror.get("has_expanding_wilds") is True

    ocean = by_id["slot_ocean_v2"]
    assert ocean.get("has_cascades") is True
    assert ocean.get("has_expanding_wilds") is True

    space = by_id["slot_space_v2"]
    assert space.get("has_mystery") is True
    assert space.get("has_mult") is True

    jungle = by_id["slot_jungle_v2"]
    assert jungle.get("has_hold_spin") is True
    assert jungle.get("has_jackpot_ladder") is True

    steam = by_id["slot_steampunk_v2"]
    assert steam.get("has_collect_meter") is True
    assert steam.get("has_buy_bonus") is True

    magic = by_id["slot_magic_v2"]
    assert magic.get("has_mystery") is True
    assert magic.get("has_bonus_game") is True

    ninja = by_id["slot_ninja_v2"]
    assert ninja.get("has_expanding_wilds") is True
    assert ninja.get("has_hold_spin") is True

    western = by_id["slot_western_v2"]
    assert western.get("has_jackpot_ladder") is True
    assert western.get("has_buy_bonus") is True

    ice = by_id["slot_ice_v2"]
    assert ice.get("has_cascades") is True

    music = by_id["slot_music_v2"]
    assert music.get("has_buy_bonus") is True
    assert music.get("has_bonus_game") is True

    abyss = by_id["slot_abyss_v2"]
    assert abyss.get("has_mystery") is True
    assert abyss.get("has_cascades") is True
    assert abyss.get("has_collect_meter") is True


def test_create_slot_race(tmp_path, monkeypatch):
    import backend.services.casino_service as casino

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    res = casino.create_slot_race("a", "b", "slot_classic_v2", target=20)
    assert res["success"] is True
    assert res["race_id"]
    assert "a" in res["race"]["players"] and "b" in res["race"]["players"]
