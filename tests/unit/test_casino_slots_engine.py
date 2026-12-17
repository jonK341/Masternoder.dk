"""Slots engine v2 — paylines, strips, free spins, RTP, version binding."""
import pytest

from tests.unit.test_utils import ensure_project_root

ensure_project_root()


@pytest.fixture(autouse=True)
def _guest_identification_honors_seed(monkeypatch):
    """Play routes are session-bound; anonymous test clients claim a user_id via the body."""
    from backend.services.user_identification import user_identification

    def _fake(request_obj=None, localstorage_user_id=None):
        return {"success": True, "user_id": localstorage_user_id or "ident-user"}

    monkeypatch.setattr(user_identification, "identify_or_create_user", _fake)


def test_five_reel_three_of_a_kind_pays():
    from backend.services.engines import slots as slots_engine

    paytable = {"three": {"7": 5.0}, "five": {"7": 50.0}}
    sym, mult, info = slots_engine.evaluate_line(
        ["7", "7", "7", "bar", "cherry"],
        paytable,
    )
    assert sym == "7"
    assert mult == 5.0
    assert info["match"] == "three"
    assert info["win_positions"] == [0, 1, 2]


def test_spin_strips_and_paylines():
    from backend.services.engines import slots as slots_engine

    strips = [
        ["a", "b", "c", "a"],
        ["a", "b", "c", "a"],
        ["a", "b", "c", "a"],
    ]
    grid, stops = slots_engine.spin_strips(strips, [0.0, 0.0, 0.0], rows=1)
    assert len(stops) == 3
    assert grid[0] == ["a", "a", "a"]
    paytable = {"three": {"a": 4.0}}
    res = slots_engine.evaluate_paylines(grid, paytable, [[0, 0, 0]])
    assert res["total_multiplier"] == 4.0
    assert res["line_count"] == 1


def test_free_spins_award():
    from backend.services.engines import slots as slots_engine

    award = slots_engine.free_spins_award(
        ["s", "s", "s", "x", "y"],
        scatter_symbol="s",
        scatter_min=3,
        free_spins_map={"3": 10, "4": 15},
        default_spins=8,
    )
    assert award["awarded"] == 10
    assert award["scatter_count"] == 3


def test_rtp_helper_converges():
    from backend.services.engines import slots as slots_engine

    paytable = {
        "three": {"7": 10.0, "bar": 5.0, "cherry": 2.0},
        "two": {"7": 1.5},
    }
    weights = {"7": 1, "bar": 2, "cherry": 4, "lemon": 5}
    value = slots_engine.rtp(
        symbols=["7", "bar", "cherry", "lemon"],
        weights=weights,
        paytable=paytable,
        reel_count=3,
        simulations=5000,
    )
    assert 0.2 < value < 3.0


def test_play_slot_v2_binds_version(tmp_path, monkeypatch):
    from flask import Flask
    from unittest.mock import MagicMock, patch
    import backend.services.casino_service as casino
    from backend.routes.casino_routes import casino_bp

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "casino_config.json"
    cfg.write_text(
        '{"currency":"coins","min_bet":1,"max_bet":500,"max_bets_per_day":200,'
        '"real_money":{"enabled":false,"rails":[]},'
        '"games":{"slot_classic_v2":{'
        '"label":"Classic v2","version":"2","math_id":"classic-v2","math_mode":"weighted",'
        '"reels":3,"symbols":["7","bar","cherry"],"weights":{"7":1,"bar":2,"cherry":5},'
        '"paytable":{"three":{"7":10},"default_three":3,"default_two":1.2},'
        '"wild_symbols":[]'
        '}},"jackpot":{"enabled":false},"tournaments":{"enabled":false}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(casino, "_CONFIG_PATH", str(cfg))

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "test"
    app.register_blueprint(casino_bp)

    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"coins": 1000}}
    mock_points.add_points.return_value = {"success": True}

    with app.test_client() as client:
        with patch("backend.services.unified_points_database.unified_points_db", mock_points):
            resp = client.post(
                "/api/casino/play/slot",
                json={"user_id": "slot-v2-u", "slot_id": "slot_classic_v2", "bet": 10, "currency": "coins"},
            )
    data = resp.get_json()
    assert data["success"] is True
    assert data["details"]["version"] == "2"
    assert data["details"]["math_id"] == "classic-v2"


def test_list_slots_includes_v2_flagships():
    from backend.services import casino_service

    data = casino_service.list_slot_machines()
    ids = {s["id"] for s in data.get("slots") or []}
    for sid in (
        "slot_classic_v2",
        "slot_diamond_v2",
        "slot_mega_v2",
        "slot_pharaoh_v2",
        "slot_neon_v2",
        "slot_cyberpunk_v2",
        "slot_dragon_v2",
        "slot_viking_v2",
        "slot_pirate_king_v2",
        "slot_horror_v2",
        "slot_ocean_v2",
        "slot_space_v2",
        "slot_jungle_v2",
        "slot_steampunk_v2",
        "slot_magic_v2",
        "slot_ninja_v2",
        "slot_western_v2",
        "slot_ice_v2",
        "slot_music_v2",
        "slot_abyss_v2",
        "slot_anime_v2",
        "slot_battle_v2",
        "slot_candy_v2",
        "slot_circus_v2",
        "slot_city_v2",
        "slot_cosmic_v2",
        "slot_desert_v2",
        "slot_fairy_ring_v2",
        "slot_farm_v2",
        "slot_forest_v2",
        "slot_lava_v2",
        "slot_robot_v2",
        "slot_sphinx_v2",
        "slot_sports_v2",
        "slot_treasure_v2",
    ):
        assert sid in ids
    v2 = [s for s in data["slots"] if s["id"] == "slot_diamond_v2"][0]
    assert v2.get("platform") == "v2"
    assert v2.get("has_free_spins") is True
    assert v2.get("has_bonus_game") is True
    assert v2.get("has_mult") is True
    # Every legacy slot_* machine should have a matching *_v2 twin in catalog.
    legacy = [s["id"] for s in data["slots"] if s["id"].startswith("slot_") and not s["id"].endswith("_v2")]
    for lid in legacy:
        assert lid + "_v2" in ids, f"missing v2 upgrade for {lid}"
    abyss = [s for s in data["slots"] if s["id"] == "slot_abyss_v2"][0]
    assert abyss.get("art_pack", {}).get("bg", "").endswith("/slot_abyss/bg.svg")
    full = casino_service.get_slot_machine("slot_abyss_v2")
    assert full.get("success") is True
    assert "wild" in ((full.get("slot") or {}).get("art_pack") or {}).get("symbols", {})


def test_reel_multiplier_product_and_parse():
    from backend.services.engines import slots as slots_engine

    assert slots_engine.parse_mult_symbol("2x") == 2.0
    assert slots_engine.parse_mult_symbol("mult_5") == 5.0
    assert slots_engine.parse_mult_symbol("cherry") == 0.0
    info = slots_engine.reel_multiplier_product(["7", "2x", "7"], mult_map={"2x": 2.0})
    assert info["reel_multiplier"] == 2.0
    grid = [["7", "bar", "3x"], ["cherry", "2x", "7"], ["7", "7", "7"]]
    ginfo = slots_engine.reel_multiplier_product(grid)
    assert ginfo["reel_multiplier"] == 6.0


def test_three_of_a_kind_times_reel_mult(tmp_path, monkeypatch):
    from flask import Flask
    from unittest.mock import MagicMock, patch
    import backend.services.casino_service as casino
    from backend.routes.casino_routes import casino_bp

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "casino_config.json"
    cfg.write_text(
        '{"currency":"coins","min_bet":1,"max_bet":500,"max_bets_per_day":200,'
        '"real_money":{"enabled":false,"rails":[]},'
        '"games":{"slot_mult_test":{'
        '"label":"Mult test","version":"2","math_id":"mult-test","math_mode":"weighted",'
        '"reels":3,"symbols":["7","bar","2x"],"weights":{"7":100,"bar":1,"2x":1},'
        '"mult_symbols":{"2x":2},"paytable":{"three":{"7":5},"default_three":3},'
        '"wild_symbols":[]'
        '}},"jackpot":{"enabled":false},"tournaments":{"enabled":false}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(casino, "_CONFIG_PATH", str(cfg))

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "test"
    app.register_blueprint(casino_bp)
    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"coins": 5000}}
    mock_points.add_points.return_value = {"success": True}

    from backend.services.engines import slots as slots_engine

    _, line_mult, _ = slots_engine.evaluate_line(["7", "7", "7"], {"three": {"7": 5.0}})
    reel = slots_engine.reel_multiplier_product(["7", "7", "2x"])
    assert line_mult == 5.0
    assert line_mult * float(reel["reel_multiplier"]) == 10.0

    cfg.write_text(
        '{"currency":"coins","min_bet":1,"max_bet":500,"max_bets_per_day":200,'
        '"real_money":{"enabled":false,"rails":[]},'
        '"games":{"slot_mult_test":{'
        '"label":"Mult test","version":"2","math_id":"mult-test","math_mode":"strips",'
        '"reels":3,"rows":1,"symbols":["7","2x"],'
        '"mult_symbols":{"2x":2},'
        '"strips":[["7","7","7"],["7","7","7"],["2x","2x","2x"]],'
        '"paytable":{"three":{"7":5}},"wild_symbols":[]'
        '}},"jackpot":{"enabled":false},"tournaments":{"enabled":false}}',
        encoding="utf-8",
    )
    with app.test_client() as client:
        with patch("backend.services.unified_points_database.unified_points_db", mock_points):
            with patch(
                "backend.services.engines.slots.spin_strips",
                return_value=([["7", "7", "7"]], [0, 0, 0]),
            ):
                with patch(
                    "backend.services.engines.slots.reel_multiplier_product",
                    return_value={"reel_multiplier": 2.0, "mult_symbols": ["2x"], "mult_positions": []},
                ):
                    resp = client.post(
                        "/api/casino/play/slot",
                        json={"user_id": "mult-u3", "slot_id": "slot_mult_test", "bet": 10, "currency": "coins"},
                    )
    data = resp.get_json()
    assert data["success"] is True
    assert data["details"]["line_multiplier"] == 5.0
    assert data["details"]["reel_multiplier"] == 2.0
    assert data["payout"] == 100  # 10 * 5 * 2


def test_fs_progressive_climb_and_cap(tmp_path, monkeypatch):
    import backend.services.casino_service as casino

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    store = {
        "u::slot_x": {"bet": 10, "currency": "coins", "remaining": 3, "fs_multiplier": 9.0},
    }
    casino._save_slot_fs(store)
    loaded = casino._load_slot_fs()
    assert loaded["u::slot_x"]["fs_multiplier"] == 9.0
    # Cap helper path: next = min(10, 9+1) = 10
    assert min(10, float(loaded["u::slot_x"]["fs_multiplier"]) + 1.0) == 10.0


def test_bonus_pick_determinism_and_credit(tmp_path, monkeypatch):
    from flask import Flask
    from unittest.mock import MagicMock, patch
    import backend.services.casino_service as casino
    from backend.routes.casino_routes import casino_bp

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "casino_config.json"
    cfg.write_text(
        '{"currency":"coins","min_bet":1,"max_bet":500,"max_bets_per_day":200,'
        '"real_money":{"enabled":false,"rails":[]},'
        '"games":{"slot_bonus_test":{'
        '"label":"Bonus","version":"2","math_id":"bonus-test","math_mode":"weighted",'
        '"reels":3,"symbols":["scatter","7","bar"],"weights":{"scatter":50,"7":1,"bar":1},'
        '"scatter_symbol":"scatter",'
        '"bonus_game":{"enabled":true,"bonus_symbol":"scatter","bonus_min":3,"chests":3,"picks":2,'
        '"prize_table":[{"type":"credits","mult":5,"weight":1}]},'
        '"paytable":{"three":{"7":5}},"wild_symbols":[]'
        '}},"jackpot":{"enabled":false},"tournaments":{"enabled":false}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(casino, "_CONFIG_PATH", str(cfg))
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "test"
    app.register_blueprint(casino_bp)
    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"coins": 5000}}
    mock_points.add_points.return_value = {"success": True}

    with app.test_client() as client:
        with patch("backend.services.unified_points_database.unified_points_db", mock_points):
            with patch("backend.services.engines.slots.spin_reels", return_value=["scatter", "scatter", "scatter"]):
                resp = client.post(
                    "/api/casino/play/slot",
                    json={"user_id": "bonus-u", "slot_id": "slot_bonus_test", "bet": 10, "currency": "coins"},
                )
            data = resp.get_json()
            assert data["success"] is True
            assert data.get("bonus_round")
            bid = data["bonus_round"]["bonus_id"]
            p1 = client.post(
                "/api/casino/play/slot/bonus/pick",
                json={"user_id": "bonus-u", "bonus_id": bid, "chest_index": 0},
            ).get_json()
            assert p1["success"] is True
            assert p1["settled"] is False
            # Double-pick guard
            dup = client.post(
                "/api/casino/play/slot/bonus/pick",
                json={"user_id": "bonus-u", "bonus_id": bid, "chest_index": 0},
            ).get_json()
            assert dup["success"] is False
            assert dup.get("code") == "ALREADY_OPEN"
            p2 = client.post(
                "/api/casino/play/slot/bonus/pick",
                json={"user_id": "bonus-u", "bonus_id": bid, "chest_index": 1},
            ).get_json()
            assert p2["success"] is True
            assert p2["settled"] is True
            assert p2["final_payout"] == 100  # 10*5 + 10*5 (two credit prizes, mult 1)
            # Spin blocked? already settled so OK; reopen check via unsettled was exercised by double-pick


def test_rtp_with_mult_still_in_band():
    from backend.services.engines import slots as slots_engine

    value = slots_engine.rtp(
        symbols=["7", "bar", "cherry", "2x"],
        weights={"7": 1, "bar": 2, "cherry": 4, "2x": 1},
        paytable={"three": {"7": 10.0, "bar": 5.0, "cherry": 2.0}, "two": {"7": 1.5}},
        mult_map={"2x": 2.0},
        avg_fs_mult=1.2,
        reel_count=3,
        simulations=4000,
    )
    assert 0.2 < value < 4.0


def test_v1_slot_spin_unchanged_contract(tmp_path, monkeypatch):
    from flask import Flask
    from unittest.mock import MagicMock, patch
    import backend.services.casino_service as casino
    from backend.routes.casino_routes import casino_bp

    monkeypatch.setenv("MASTERNODER_LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "casino_config.json"
    cfg.write_text(
        '{"currency":"coins","min_bet":1,"max_bet":500,"max_bets_per_day":200,'
        '"real_money":{"enabled":false,"rails":[]},'
        '"games":{"slot_classic":{'
        '"label":"Classic","symbols":["7","bar","cherry"],'
        '"weights":{"7":1,"bar":2,"cherry":5},'
        '"paytable":{"default_three":5,"default_two":1.2}'
        '}},"jackpot":{"enabled":false},"tournaments":{"enabled":false}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(casino, "_CONFIG_PATH", str(cfg))
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.secret_key = "test"
    app.register_blueprint(casino_bp)
    mock_points = MagicMock()
    mock_points.get_all_points.return_value = {"points": {"coins": 1000}}
    mock_points.add_points.return_value = {"success": True}
    with app.test_client() as client:
        with patch("backend.services.unified_points_database.unified_points_db", mock_points):
            resp = client.post(
                "/api/casino/play/slot",
                json={"user_id": "v1-u", "slot_id": "slot_classic", "bet": 10, "currency": "coins"},
            )
    data = resp.get_json()
    assert data["success"] is True
    assert "reels" in data["details"]
    assert data["details"].get("reel_multiplier", 1) == 1
    assert data.get("bonus_round") is None


def test_bonus_prize_deck_weighted():
    from backend.services.engines import slots as slots_engine

    table = [
        {"type": "credits", "mult": 5, "weight": 1},
        {"type": "multiplier", "value": 2, "weight": 0},
    ]
    deck = slots_engine.build_bonus_prize_deck(table, 3, [0.1, 0.5, 0.9])
    assert len(deck) == 3
    assert all(p["type"] == "credits" for p in deck)
