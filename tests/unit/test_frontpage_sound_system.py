from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[2]  # pragma: allowlist secret

FILM_SOUND_MODES = (
    "harbour",
    "storm",
    "rain",
    "ocean",
    "fog",
    "focus",
    "voice_soft",
    "voice_bright",
    "voice_deep",
    "drone",
    "stars",
    "market",
)


def test_frontpage_sound_system_keeps_film_pipeline_modes():
    home = (PROJECT_DIR / "static/js/frontpage-home.js").read_text(encoding="utf-8")
    film = (PROJECT_DIR / "static/js/frontpage-film-monitor.js").read_text(encoding="utf-8")
    index = (PROJECT_DIR / "index.html").read_text(encoding="utf-8")

    assert "applyFilmSound(mode, forceStart)" in home
    assert "listModes()" in home
    assert "mn-film-fx-sound" in home
    assert "window.MnFrontpageSound = sound" in home
    for mode in FILM_SOUND_MODES:
        assert f"{mode}:" in home
        assert f"'{mode}'" in film

    assert "applyFilmSound" in film
    assert "DOC_REELS" in home
    assert 'id="fp-sound-title"' in index
    assert "frontpage-home.js?v=20261220sound" in index
