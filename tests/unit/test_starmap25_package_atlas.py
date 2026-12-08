"""Star Map 25 system package atlas — encode, stub, creatures, modifiers."""
from backend.services import starmap25_package_service as packages


def test_terra_seed_is_encoded_with_canonical_names():
    packages.ensure_seed_packages()
    payload = packages.get_atlas_payload("terra_sol", user_id="unit_atlas")
    assert payload["success"] is True
    assert payload["status"] == "encoded"
    overview = payload["package"]["overview"]
    assert overview["host_star"] == "Sol"
    assert "Terra" in overview["planets"]
    assert payload["package"]["reality"]["sections"]
    assert len(payload["package"]["creatures"]["catalog"]) >= 1


def test_unencoded_system_returns_stub_with_canonical_name():
    packages.ensure_seed_packages()
    # Use a system unlikely to be hand-encoded in CI; re-stub if present
    store = packages.load_packages_store()
    store["packages"].pop("prospero", None)
    packages.save_packages_store(store)
    payload = packages.get_atlas_payload("prospero", user_id="unit_atlas")
    assert payload["success"] is True
    assert payload["status"] == "stub"
    assert payload["canonical"]["host_star"]
    assert "Prospero" in (payload["canonical"]["name"] or "")


def test_encode_one_system_and_collect_creature():
    packages.ensure_seed_packages()
    result = packages.encode_system("nocturne", hand_rich=True, use_generator=False, force=True)
    assert result["success"] is True
    assert result["package"]["generator"]["skipped"] is True
    payload = packages.get_atlas_payload("nocturne", user_id="unit_atlas_collect")
    assert payload["status"] == "encoded"
    creature_id = payload["package"]["creatures"]["catalog"][0]["id"]
    blocked = packages.collect_creature(
        "unit_atlas_collect", "nocturne", creature_id, investigated_ids=[]
    )
    assert blocked["success"] is False
    assert blocked["status_code"] == 403
    collected = packages.collect_creature(
        "unit_atlas_collect", "nocturne", creature_id, investigated_ids=["nocturne"]
    )
    assert collected["success"] is True
    mods = packages.get_user_creature_modifiers("unit_atlas_collect", "nocturne")
    assert isinstance(mods, dict)
    assert mods


def test_generator_hook_attaches_metadata_even_without_llm():
    packages.ensure_seed_packages()
    result = packages.encode_system("deliverance", hand_rich=True, use_generator=True, force=True)
    assert result["success"] is True
    gen = result.get("generator") or result["package"].get("generator") or {}
    assert gen.get("hooked") is True
    assert gen.get("open_url")
    assert "starmap25" in gen["open_url"]
    assert gen.get("prompt_ideas")
