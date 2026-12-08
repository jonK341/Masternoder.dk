"""
Star Map 25 system package atlas: load packages, stub detection, one-system encode,
creature collect/modifiers, in-map GPRS metadata, and vidgenerator/LLM enrichment.
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from backend.services.video_ai_bridge import complete_for_stage

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACKAGES_PATH = os.path.join(BASE_DIR, "data", "starmap25_system_packages.json")
CREATURE_COLLECTIONS_PATH = os.path.join(BASE_DIR, "data", "starmap25_creature_collections.json")
STAR_MAP_25_PATH = os.path.join(BASE_DIR, "data", "star_map_25.json")
GENERATOR_OPEN_PATH = "/vidgenerator/generator"

TOC_SECTIONS = ("overview", "reality", "creatures", "images")

NEARBY_STAR_REFS = {
    "terra_sol": [
        {"name": "Proxima Centauri", "ra": "14h 29m", "dec": "−62°", "ly": 4.24, "note": "Nearest known star to Sol."},
        {"name": "Alpha Centauri A/B", "ra": "14h 39m", "dec": "−60°", "ly": 4.37, "note": "Binary neighbour system."},
        {"name": "Barnard's Star", "ra": "17h 57m", "dec": "+04°", "ly": 5.96, "note": "High proper-motion red dwarf."},
    ],
    "mars_sol": [
        {"name": "Proxima Centauri", "ra": "14h 29m", "dec": "−62°", "ly": 4.24, "note": "Same local neighbourhood as Sol."},
        {"name": "Sirius", "ra": "06h 45m", "dec": "−16°", "ly": 8.6, "note": "Brightest star in Earth's night sky."},
    ],
    "fenris": [
        {"name": "Polaris", "ra": "02h 31m", "dec": "+89°", "ly": 433, "note": "Educational polar-reference analogue for ice-world climates."},
        {"name": "Kapteyn's Star", "ra": "05h 11m", "dec": "−45°", "ly": 12.8, "note": "Cool subdwarf used for cold-habitat teaching."},
    ],
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read_json(path: str, default: Any) -> Any:
    if not os.path.exists(path):
        return deepcopy(default)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return deepcopy(default)


def _write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)


def load_packages_store() -> Dict[str, Any]:
    store = _read_json(PACKAGES_PATH, {"name": "Star Map 25 — System Packages", "packages": {}, "updated_at": None})
    if "packages" not in store or not isinstance(store["packages"], dict):
        store["packages"] = {}
    return store


def save_packages_store(store: Dict[str, Any]) -> None:
    store["updated_at"] = _utc_now_iso()
    _write_json(PACKAGES_PATH, store)


def load_creature_collections() -> Dict[str, Any]:
    store = _read_json(CREATURE_COLLECTIONS_PATH, {"users": {}})
    if "users" not in store or not isinstance(store["users"], dict):
        store["users"] = {}
    return store


def save_creature_collections(store: Dict[str, Any]) -> None:
    _write_json(CREATURE_COLLECTIONS_PATH, store)


def load_star_map_25_points() -> List[Dict[str, Any]]:
    data = _read_json(STAR_MAP_25_PATH, {"points": [], "point_metadata": {}})
    metadata = data.get("point_metadata") or {}
    points = []
    for point in data.get("points") or []:
        enriched = dict(point)
        enriched.update(metadata.get(point.get("id"), {}))
        points.append(enriched)
    return points


def get_point(point_id: str) -> Optional[Dict[str, Any]]:
    return next((p for p in load_star_map_25_points() if p.get("id") == point_id), None)


def package_status(point_id: str) -> str:
    pkg = load_packages_store().get("packages", {}).get(point_id)
    if not pkg:
        return "stub"
    if pkg.get("encoded") and pkg.get("status") == "encoded":
        return "encoded"
    return "stub"


def _creature_fit(tags: List[str], life_bearing: str, creature: Dict[str, Any]) -> Dict[str, Any]:
    preferred = set(creature.get("preferred_tags") or [])
    tag_set = set(tags or [])
    overlap = preferred & tag_set
    score = 40 + 15 * len(overlap)
    if life_bearing and creature.get("prefers_life_bearing"):
        score += 20
    if "xenos" in tag_set and creature.get("xenos_affinity"):
        score += 15
    if "forge" in tag_set and creature.get("industrial_affinity"):
        score += 10
    score = max(5, min(100, score))
    return {
        "score": score,
        "matched_tags": sorted(overlap),
        "label": "excellent" if score >= 80 else "good" if score >= 60 else "fair" if score >= 40 else "poor",
    }


def _tag_set(point: Dict[str, Any]) -> set:
    return set(point.get("tags") or [])


def _default_creatures_for_point(point: Dict[str, Any]) -> List[Dict[str, Any]]:
    tags = list(point.get("tags") or [])
    tagset = set(tags)
    life = point.get("life_bearing") or ""
    host = point.get("host_star") or point.get("name") or "Unknown"
    world = life or (point.get("name") or point.get("id"))
    pid = point.get("id")
    catalog = [
        {
            "id": f"{pid}_ice_stalker",
            "name": f"{world} Ice Stalker" if "xenos" in tagset or "legion_homeworld" in tagset else "Experimental Ice Stalker",
            "description": (
                f"Cold-adapted experimental fauna modelled for {host}. "
                f"Use it to compare insulation, metabolic rate, and radiation tolerance on tagged death/xenos worlds."
            ),
            "preferred_tags": ["xenos", "legion_homeworld"],
            "prefers_life_bearing": True,
            "xenos_affinity": True,
            "modifier": {"investigate_bonus": 0.05, "invade_bonus": 0.02},
        },
        {
            "id": f"{pid}_spore_drifter",
            "name": f"{world} Spore Drifter" if life else "Spore Drifter",
            "description": (
                f"Airborne colony that tracks humidity and UV around {world}. "
                "Teaches aerosol ecology and why open biospheres favour dispersers."
            ),
            "preferred_tags": ["life_bearing", "xenos"],
            "prefers_life_bearing": True,
            "xenos_affinity": True,
            "modifier": {"investigate_bonus": 0.03, "build_bonus": 0.02},
        },
        {
            "id": f"{pid}_forge_mite",
            "name": f"{host} Forge Mite Swarm" if "forge" in tagset else "Forge Mite Swarm",
            "description": (
                f"Heat-loving microfauna for industrial gradients near {host}. "
                "Good classroom analogy for extremophiles at hydrothermal or forge-like energy sources."
            ),
            "preferred_tags": ["forge", "fortress", "naval"],
            "industrial_affinity": True,
            "modifier": {"build_bonus": 0.06, "invade_bonus": 0.01},
        },
        {
            "id": f"{pid}_void_krill",
            "name": f"{host} Void Krill" if ("naval" in tagset or "fortress" in tagset) else "Void Krill",
            "description": (
                f"Near-vacuum filter feeders used to teach orbital ecology around {host}. "
                "Compare them with thruster exhaust, dust disks, and thin atmospheres."
            ),
            "preferred_tags": ["naval", "throne", "fortress"],
            "modifier": {"investigate_bonus": 0.02},
        },
    ]
    if "traitor" in tagset:
        catalog.append({
            "id": f"{pid}_scar_leech",
            "name": f"{world} Scar Leech",
            "description": (
                f"Experimental scavenger tied to scarred/hostile ecology tags on {world}. "
                "Useful for discussing radiation-damaged biomes and succession after catastrophe."
            ),
            "preferred_tags": ["traitor", "xenos", "fortress"],
            "xenos_affinity": True,
            "modifier": {"invade_bonus": 0.04, "investigate_bonus": 0.01},
        })
    out = []
    for creature in catalog:
        entry = dict(creature)
        entry["fit"] = _creature_fit(tags, life, creature)
        out.append(entry)
    out.sort(key=lambda c: c["fit"]["score"], reverse=True)
    return out


def _reality_sections_for_point(point: Dict[str, Any]) -> List[Dict[str, str]]:
    name = point.get("name") or point.get("id")
    host = point.get("host_star") or "the host star"
    life = point.get("life_bearing") or "no confirmed life-bearing world"
    tags = list(point.get("tags") or [])
    tagset = set(tags)
    tag_line = ", ".join(tags) or "untagged"
    coords = point.get("coordinates") or {}
    climate_focus = (
        "forge-world heat budgets and industrial aerosols"
        if "forge" in tagset
        else "fortress logistics, dust, and pressure environments"
        if "fortress" in tagset
        else "hostile/xenos ecology and radiation stress"
        if "xenos" in tagset or "traitor" in tagset
        else "temperate habitability and ocean–atmosphere coupling"
    )
    bio_focus = (
        f"Life-bearing label: {life}. Emphasise liquid solvents, energy gradients, and chemical cycles."
        if life and life != "no confirmed life-bearing world"
        else f"No strong life-bearing label ({life}). Contrast abiotic chemistry with true biospheres elsewhere on the map."
    )
    return [
        {
            "heading": f"Astronomy — {host}",
            "body": (
                f"{name} is anchored to host star {host}. Habitability in real astronomy depends on "
                f"stellar type, orbital distance, flare rate, and magnetospheres. Map coordinates "
                f"(x={coords.get('x')}, y={coords.get('y')}, z={coords.get('z')}, w={coords.get('w')}) "
                f"are a teaching scaffold — keep the canonical names while comparing physical constraints."
            ),
        },
        {
            "heading": f"Climate — {climate_focus.split()[0]}",
            "body": (
                f"Tagged profile: {tag_line}. Focus this dossier on {climate_focus}. "
                f"Real climates emerge from insolation, albedo, greenhouse gases, and axial tilt — "
                f"use those levers to explain why {name} would feel different to surveyors than Sol/Terra."
            ),
        },
        {
            "heading": "Biosphere",
            "body": (
                f"{bio_focus} Experimental creatures in this package are scored against these tags "
                f"so learners can see which designs fit icy, irradiated, naval, or industrial worlds."
            ),
        },
        {
            "heading": "Orbits, time, and GPRS",
            "body": (
                f"Orbital period and day length set seasons and radiation dose for {host}. "
                f"Earth GPS only works near Earth; in-map GPRS for {name} shows Star Map 25 coordinates "
                f"plus nearby-star sky references for educational direction-finding from Earth."
            ),
        },
    ]


def _write_svg_plate(point_id: str, plate_id: str, title: str, subtitle: str, accent: str) -> str:
    """Write a simple educational SVG plate and return its public URL path."""
    rel_dir = os.path.join("static", "img", "starmap25", "packages", point_id)
    abs_dir = os.path.join(BASE_DIR, rel_dir)
    os.makedirs(abs_dir, exist_ok=True)
    filename = f"{plate_id}.svg"
    abs_path = os.path.join(abs_dir, filename)
    safe_title = (title or plate_id).replace("<", "").replace(">", "")[:80]
    safe_sub = (subtitle or "").replace("<", "").replace(">", "")[:140]
    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540" viewBox="0 0 960 540">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0b1220"/>
      <stop offset="100%" stop-color="#142033"/>
    </linearGradient>
  </defs>
  <rect width="960" height="540" fill="url(#bg)"/>
  <circle cx="780" cy="140" r="90" fill="{accent}" fill-opacity="0.35"/>
  <circle cx="820" cy="180" r="40" fill="{accent}" fill-opacity="0.55"/>
  <rect x="48" y="48" width="864" height="444" rx="18" fill="none" stroke="{accent}" stroke-opacity="0.55" stroke-width="2"/>
  <text x="72" y="120" fill="#e8eef5" font-family="Georgia, serif" font-size="36">{safe_title}</text>
  <text x="72" y="170" fill="#9fb3c8" font-family="Segoe UI, sans-serif" font-size="18">{safe_sub}</text>
  <text x="72" y="470" fill="#6f859c" font-family="Consolas, monospace" font-size="14">Star Map 25 · {point_id} · educational plate</text>
</svg>
"""
    with open(abs_path, "w", encoding="utf-8") as handle:
        handle.write(svg)
    return f"/static/img/starmap25/packages/{point_id}/{filename}"


def materialize_package_plates(point: Dict[str, Any], package: Dict[str, Any]) -> Dict[str, Any]:
    """Turn plate prompts into concrete SVG assets linked from the package."""
    point_id = str(point.get("id") or package.get("point_id") or "unknown")
    tagset = _tag_set(point)
    accent = "#ff9f1c" if "forge" in tagset else "#8A7CFF" if "xenos" in tagset or "traitor" in tagset else "#00d4ff"
    images = package.setdefault("images", {})
    world_plates = []
    for i, plate in enumerate(images.get("world_plates") or []):
        label = plate.get("label") or f"World plate {i+1}"
        caption = plate.get("caption") or plate.get("prompt") or point.get("name") or point_id
        plate_id = str(plate.get("id") or f"{point_id}_plate_{i+1}")
        src = _write_svg_plate(point_id, plate_id, label, caption, accent)
        updated = dict(plate)
        updated["src"] = src
        updated["placeholder"] = False
        updated["media_kind"] = "svg_plate"
        world_plates.append(updated)
    if not world_plates:
        src = _write_svg_plate(
            point_id,
            f"{point_id}_climate",
            f"{point.get('name') or point_id} climate",
            f"Host {point.get('host_star')} · tags {', '.join(point.get('tags') or [])}",
            accent,
        )
        world_plates = [{
            "id": f"{point_id}_climate",
            "label": "Climate plate",
            "caption": f"Educational climate plate for {point.get('name') or point_id}",
            "src": src,
            "placeholder": False,
            "media_kind": "svg_plate",
        }]
    map_src = _write_svg_plate(
        point_id,
        f"{point_id}_map",
        f"Map capture — {point.get('name') or point_id}",
        f"In-map GPRS scaffold for host star {point.get('host_star')}",
        "#00ff88",
    )
    images["world_plates"] = world_plates
    images["map_captures"] = [{
        "id": f"{point_id}_map",
        "label": "Star Map 25 UI capture",
        "caption": f"Monitor capture plate for {point.get('name') or point_id}",
        "src": map_src,
        "placeholder": False,
        "media_kind": "svg_plate",
    }]
    return images


def build_package_from_point(point: Dict[str, Any], *, hand_rich: bool = False) -> Dict[str, Any]:
    point_id = point.get("id")
    coords = point.get("coordinates") or {}
    nearby = NEARBY_STAR_REFS.get(point_id) or [
        {"name": "Sol", "ra": "—", "dec": "—", "ly": 0, "note": "Reference: Earth's sun for educational contrast."}
    ]
    creatures = _default_creatures_for_point(point)
    overview = {
        "title": point.get("name") or point_id,
        "host_star": point.get("host_star"),
        "segmentum": point.get("segmentum"),
        "planets": list(point.get("planets") or []),
        "life_bearing": point.get("life_bearing"),
        "life_label": point.get("life_label"),
        "info": point.get("info") or "",
        "lore": point.get("lore") or "",
        "lore_long": point.get("lore_long") or "",
        "tags": list(point.get("tags") or []),
        "icon": point.get("icon") or "🌟",
    }
    package = {
        "point_id": point_id,
        "status": "encoded",
        "encoded": True,
        "hand_rich": bool(hand_rich),
        "encoded_at": _utc_now_iso(),
        "toc": list(TOC_SECTIONS),
        "overview": overview,
        "reality": {
            "title": f"Reality science — {overview['title']}",
            "summary": (
                "Real astronomy, climate, and biosphere notes hooked to this named system. "
                "Fiction labels stay canonical; science pages teach transferable concepts."
            ),
            "sections": _reality_sections_for_point(point),
        },
        "creatures": {
            "title": "Experimental creatures",
            "summary": "Catalog entries scored against this system's stats and tags.",
            "catalog": creatures,
        },
        "images": {
            "world_plates": [
                {
                    "id": f"{point_id}_climate",
                    "label": "Climate plate",
                    "caption": f"Conceptual climate plate for {overview['title']}.",
                    "src": None,
                    "placeholder": True,
                },
                {
                    "id": f"{point_id}_creature",
                    "label": "Creature study",
                    "caption": "Experimental fauna study plate.",
                    "src": None,
                    "placeholder": True,
                },
            ],
            "map_captures": [
                {
                    "id": f"{point_id}_map",
                    "label": "Star Map 25 UI capture",
                    "caption": f"Monitor capture slot for {overview['title']}.",
                    "src": None,
                    "placeholder": True,
                }
            ],
        },
        "gprs": {
            "in_map": {
                "point_id": point_id,
                "coordinates": {
                    "x": coords.get("x"),
                    "y": coords.get("y"),
                    "z": coords.get("z"),
                    "w": coords.get("w"),
                },
                "host_star": point.get("host_star"),
                "system_name": point.get("name"),
            },
            "nearby_stars": nearby,
            "earth_gps": {
                "supported": True,
                "opt_in": True,
                "note": "Browser geolocation is opt-in; denial must not block the dossier.",
            },
        },
        "specials": {
            "investigate_gated_archive": False,
            "education_first_reality": False,
        },
    }
    return package


def get_atlas_payload(
    point_id: str,
    *,
    user_id: str = "default_user",
    specials: Optional[Dict[str, bool]] = None,
) -> Dict[str, Any]:
    point = get_point(point_id)
    if not point:
        return {"success": False, "error": "Unknown point_id", "status_code": 404}

    store = load_packages_store()
    package = store.get("packages", {}).get(point_id)
    status = "encoded" if package and package.get("encoded") else "stub"

    specials = specials or {}
    investigate_gated = bool(specials.get("investigate_gated_archive"))
    education_first = bool(specials.get("education_first_reality"))

    investigated = False
    try:
        inv_path = os.path.join(BASE_DIR, "data", "star_map_25_investigations.json")
        inv = _read_json(inv_path, {})
        investigated = point_id in set(inv.get(user_id, []) or [])
    except Exception:
        investigated = False

    collections = load_creature_collections().get("users", {}).get(user_id, {})
    collected_ids = set((collections.get("by_point") or {}).get(point_id, []) or [])

    if status == "stub" or not package:
        return {
            "success": True,
            "status": "stub",
            "point_id": point_id,
            "canonical": {
                "name": point.get("name"),
                "host_star": point.get("host_star"),
                "planets": point.get("planets") or [],
                "segmentum": point.get("segmentum"),
                "icon": point.get("icon") or "🌟",
            },
            "message": "Encoding in progress — system package not ready yet.",
            "specials": {
                "investigate_gated_archive": investigate_gated,
                "education_first_reality": education_first,
            },
            "gprs": {
                "in_map": {
                    "point_id": point_id,
                    "coordinates": point.get("coordinates") or {},
                    "host_star": point.get("host_star"),
                    "system_name": point.get("name"),
                },
                "nearby_stars": NEARBY_STAR_REFS.get(point_id, []),
                "earth_gps": {"supported": True, "opt_in": True},
            },
        }

    pkg = deepcopy(package)
    pkg["specials"] = {
        "investigate_gated_archive": investigate_gated,
        "education_first_reality": education_first,
    }
    for creature in (pkg.get("creatures") or {}).get("catalog") or []:
        creature["collected"] = creature.get("id") in collected_ids
        if "fit" not in creature:
            creature["fit"] = _creature_fit(point.get("tags") or [], point.get("life_bearing") or "", creature)

    gated_locked = investigate_gated and not investigated
    return {
        "success": True,
        "status": "encoded",
        "point_id": point_id,
        "package": pkg,
        "progress": {
            "investigated": investigated,
            "collected_creature_ids": sorted(collected_ids),
            "creature_rewards_locked": gated_locked,
        },
        "toc": list(pkg.get("toc") or TOC_SECTIONS),
        "education_first": education_first,
    }


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    raw = (raw_text or "").strip()
    if not raw:
        return None
    if raw.startswith("```"):
        raw = raw.replace("```json", "").replace("```", "").strip()
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(raw[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


def _generator_topic_for_point(point: Dict[str, Any]) -> str:
    name = point.get("name") or point.get("id")
    host = point.get("host_star") or "unknown star"
    tags = ", ".join(point.get("tags") or []) or "untagged"
    life = point.get("life_bearing") or "none"
    return (
        f"Star Map 25 educational film about {name} (host star {host}). "
        f"Keep canonical names exact. Teach real astronomy, climate, and biosphere science "
        f"using map tags [{tags}] and life-bearing label {life}. Beautiful documentary plates."
    )


def _generator_open_url(point_id: str, topic: str) -> str:
    return (
        f"{GENERATOR_OPEN_PATH}?source=starmap25"
        f"&point_id={quote(point_id)}"
        f"&topic={quote(topic[:240])}"
    )


def _apply_generator_json(package: Dict[str, Any], point: Dict[str, Any], payload: Dict[str, Any]) -> None:
    reality = payload.get("reality") or {}
    summary = str(reality.get("summary") or "").strip()
    sections = reality.get("sections")
    if summary:
        package.setdefault("reality", {})["summary"] = summary[:600]
    if isinstance(sections, list) and sections:
        cleaned = []
        for block in sections[:6]:
            if not isinstance(block, dict):
                continue
            heading = str(block.get("heading") or "").strip()[:120]
            body = str(block.get("body") or "").strip()[:1200]
            if heading and body:
                cleaned.append({"heading": heading, "body": body})
        if cleaned:
            package.setdefault("reality", {})["sections"] = cleaned

    creature_updates = payload.get("creatures") or payload.get("creature_updates") or []
    catalog = ((package.get("creatures") or {}).get("catalog") or [])
    if isinstance(creature_updates, list) and catalog:
        by_id = {c.get("id"): c for c in catalog}
        for upd in creature_updates:
            if not isinstance(upd, dict):
                continue
            cid = upd.get("id")
            target = by_id.get(cid) if cid else None
            if not target and catalog:
                # Match by index if model omitted ids
                idx = upd.get("index")
                if isinstance(idx, int) and 0 <= idx < len(catalog):
                    target = catalog[idx]
            if not target:
                continue
            if upd.get("name"):
                target["name"] = str(upd.get("name"))[:80]
            if upd.get("description"):
                target["description"] = str(upd.get("description"))[:400]
            target["fit"] = _creature_fit(
                point.get("tags") or [],
                point.get("life_bearing") or "",
                target,
            )

    plates = payload.get("world_plates") or payload.get("image_prompts") or []
    if isinstance(plates, list) and plates:
        world_plates = []
        for i, plate in enumerate(plates[:4]):
            if isinstance(plate, dict):
                world_plates.append({
                    "id": f"{point.get('id')}_gen_plate_{i+1}",
                    "label": str(plate.get("label") or f"Generator plate {i+1}")[:80],
                    "caption": str(plate.get("caption") or plate.get("prompt") or "")[:300],
                    "prompt": str(plate.get("prompt") or plate.get("caption") or "")[:400],
                    "src": None,
                    "placeholder": True,
                    "from_generator": True,
                })
            elif isinstance(plate, str) and plate.strip():
                world_plates.append({
                    "id": f"{point.get('id')}_gen_plate_{i+1}",
                    "label": f"Generator plate {i+1}",
                    "caption": plate.strip()[:300],
                    "prompt": plate.strip()[:400],
                    "src": None,
                    "placeholder": True,
                    "from_generator": True,
                })
        if world_plates:
            package.setdefault("images", {})["world_plates"] = world_plates

    map_prompt = str(payload.get("map_capture_prompt") or "").strip()
    if map_prompt:
        package.setdefault("images", {})["map_captures"] = [{
            "id": f"{point.get('id')}_map_gen",
            "label": "Generator map UI capture brief",
            "caption": map_prompt[:300],
            "prompt": map_prompt[:400],
            "src": None,
            "placeholder": True,
            "from_generator": True,
        }]


def enrich_package_with_generator(point: Dict[str, Any], package: Dict[str, Any]) -> Dict[str, Any]:
    """
    Hook the vidgenerator AI bridge to enrich one system package.
    Falls back gracefully when no LLM provider is configured.
    """
    point_id = point.get("id") or package.get("point_id")
    topic = _generator_topic_for_point(point)
    generator_meta: Dict[str, Any] = {
        "hooked": True,
        "enriched": False,
        "provider_available": False,
        "fallback": False,
        "topic": topic,
        "open_url": _generator_open_url(str(point_id), topic),
        "prompt_ideas": [],
        "video_prompt": topic,
        "error": None,
    }

    system_prompt = (
        "You enrich Star Map 25 system packages for education. "
        "Keep host_star and planet names exactly as given. "
        "Reality sections must be real science (astronomy, climate, biosphere, orbits), "
        "not only fiction lore. Output strict JSON only."
    )
    prompt = (
        f"Encode a rich Star Map 25 package for this system.\n"
        f"point_id: {point_id}\n"
        f"name: {point.get('name')}\n"
        f"host_star: {point.get('host_star')}\n"
        f"planets: {json.dumps(point.get('planets') or [])}\n"
        f"life_bearing: {point.get('life_bearing')}\n"
        f"tags: {json.dumps(point.get('tags') or [])}\n"
        f"info: {point.get('info')}\n"
        f"lore: {point.get('lore')}\n"
        f"Existing creature ids: {json.dumps([c.get('id') for c in ((package.get('creatures') or {}).get('catalog') or [])])}\n\n"
        "Return JSON with keys:\n"
        "reality: {summary, sections:[{heading, body}] } (4 science sections),\n"
        "creatures: [{id, name, description}] matching existing ids when possible,\n"
        "world_plates: [{label, prompt, caption}] (2-3 beautiful educational plate prompts),\n"
        "map_capture_prompt: string for a Starmap25 UI capture brief,\n"
        "video_prompt: 1-2 sentence documentary prompt for /vidgenerator.\n"
    )

    try:
        response = complete_for_stage(
            "starmap_package",
            prompt,
            system_prompt=system_prompt,
            temperature=0.55,
            max_tokens=2200,
            timeout=90,
        )
        if response and getattr(response, "success", False) and getattr(response, "content", None):
            generator_meta["provider_available"] = True
            parsed = _extract_json_object(getattr(response, "content", "") or "")
            if parsed:
                _apply_generator_json(package, point, parsed)
                if parsed.get("video_prompt"):
                    generator_meta["video_prompt"] = str(parsed.get("video_prompt"))[:500]
                    generator_meta["open_url"] = _generator_open_url(
                        str(point_id), str(parsed.get("video_prompt"))
                    )
                generator_meta["enriched"] = True
                generator_meta["provider"] = getattr(response, "provider", None)
            else:
                generator_meta["error"] = "Generator returned non-JSON content"
                generator_meta["fallback"] = True
        else:
            err = getattr(response, "error", None) if response else "LLM unavailable"
            generator_meta["error"] = str(err or "LLM unavailable")
            generator_meta["fallback"] = True
    except Exception as exc:
        generator_meta["error"] = str(exc)
        generator_meta["fallback"] = True

    # Prompt ideas via the same generator bridge used by vidgenerator
    try:
        ideas_response = complete_for_stage(
            "prompt_ideas",
            (
                f"Topic: {topic[:300]}\n\n"
                "Generate exactly 3 different short educational video ideas for this Star Map 25 system.\n"
                'Return strict JSON only: {"ideas":[{"title":"...","prompt":"...","angle":"..."}]}'
            ),
            system_prompt="You are a creative director for educational space films. JSON only.",
            temperature=0.8,
            max_tokens=700,
            timeout=60,
        )
        if ideas_response and getattr(ideas_response, "success", False):
            ideas_obj = _extract_json_object(getattr(ideas_response, "content", "") or "")
            ideas = (ideas_obj or {}).get("ideas")
            if isinstance(ideas, list):
                generator_meta["prompt_ideas"] = [
                    {
                        "title": str(i.get("title") or "")[:100],
                        "prompt": str(i.get("prompt") or "")[:400],
                        "angle": str(i.get("angle") or "")[:60],
                    }
                    for i in ideas[:3]
                    if isinstance(i, dict)
                ]
                generator_meta["provider_available"] = True
    except Exception:
        pass

    if not generator_meta["prompt_ideas"]:
        generator_meta["prompt_ideas"] = [
            {
                "title": f"{point.get('name') or point_id} — Reality plate",
                "prompt": topic[:400],
                "angle": "educational documentary",
            }
        ]

    package["generator"] = generator_meta
    package["hand_rich"] = bool(package.get("hand_rich") or generator_meta.get("enriched"))
    return generator_meta


def encode_system(
    point_id: str,
    *,
    hand_rich: bool = False,
    force: bool = False,
    use_generator: bool = True,
) -> Dict[str, Any]:
    point = get_point(point_id)
    if not point:
        return {"success": False, "error": "Unknown point_id", "status_code": 404}
    store = load_packages_store()
    existing = store["packages"].get(point_id)
    if existing and existing.get("encoded") and not force:
        return {
            "success": True,
            "already_encoded": True,
            "point_id": point_id,
            "package": existing,
            "generator": existing.get("generator"),
        }
    package = build_package_from_point(point, hand_rich=hand_rich)
    generator_meta = None
    if use_generator:
        generator_meta = enrich_package_with_generator(point, package)
    else:
        package["generator"] = {
            "hooked": False,
            "enriched": False,
            "skipped": True,
            "open_url": _generator_open_url(point_id, _generator_topic_for_point(point)),
        }
    materialize_package_plates(point, package)
    store["packages"][point_id] = package
    save_packages_store(store)
    return {
        "success": True,
        "already_encoded": False,
        "point_id": point_id,
        "package": package,
        "generator": generator_meta or package.get("generator"),
    }


def list_package_index() -> Dict[str, Any]:
    points = load_star_map_25_points()
    store = load_packages_store()
    packages = store.get("packages") or {}
    items = []
    for point in points:
        pid = point.get("id")
        pkg = packages.get(pid)
        items.append({
            "point_id": pid,
            "name": point.get("name"),
            "host_star": point.get("host_star"),
            "segmentum": point.get("segmentum"),
            "status": "encoded" if pkg and pkg.get("encoded") else "stub",
            "hand_rich": bool(pkg.get("hand_rich")) if pkg else False,
            "encoded_at": (pkg or {}).get("encoded_at"),
        })
    encoded_count = sum(1 for item in items if item["status"] == "encoded")
    return {
        "success": True,
        "total": len(items),
        "encoded_count": encoded_count,
        "stub_count": len(items) - encoded_count,
        "systems": items,
    }


def collect_creature(user_id: str, point_id: str, creature_id: str, investigated_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    point = get_point(point_id)
    if not point:
        return {"success": False, "error": "Unknown point_id", "status_code": 404}
    store = load_packages_store()
    package = store.get("packages", {}).get(point_id)
    if not package or not package.get("encoded"):
        return {"success": False, "error": "System package not encoded", "status_code": 409}
    catalog = ((package.get("creatures") or {}).get("catalog") or [])
    creature = next((c for c in catalog if c.get("id") == creature_id), None)
    if not creature:
        return {"success": False, "error": "Unknown creature_id", "status_code": 404}
    investigated = set(investigated_ids or [])
    if point_id not in investigated:
        return {
            "success": False,
            "error": "Investigate this system before collecting creatures",
            "status_code": 403,
        }
    collections = load_creature_collections()
    user = collections["users"].setdefault(user_id, {"by_point": {}, "modifiers": {}})
    by_point = user["by_point"].setdefault(point_id, [])
    if creature_id not in by_point:
        by_point.append(creature_id)
    mods = user["modifiers"].setdefault(point_id, {})
    for key, value in (creature.get("modifier") or {}).items():
        mods[key] = round(float(mods.get(key, 0)) + float(value), 4)
    save_creature_collections(collections)
    return {
        "success": True,
        "point_id": point_id,
        "creature_id": creature_id,
        "collected": by_point,
        "modifiers": mods,
        "fit": creature.get("fit"),
    }


def get_user_creature_modifiers(user_id: str, point_id: str) -> Dict[str, float]:
    collections = load_creature_collections()
    user = collections.get("users", {}).get(user_id) or {}
    return dict((user.get("modifiers") or {}).get(point_id) or {})


def ensure_seed_packages() -> Tuple[int, List[str]]:
    """Ensure at least Terra is hand-rich encoded; encode nothing else automatically."""
    store = load_packages_store()
    seeded = []
    terra = get_point("terra_sol")
    if terra and not (store.get("packages", {}).get("terra_sol") or {}).get("encoded"):
        store["packages"]["terra_sol"] = build_package_from_point(terra, hand_rich=True)
        # Richer Reality copy for Terra seed
        store["packages"]["terra_sol"]["reality"]["sections"] = [
            {
                "heading": "Astronomy — Sol",
                "body": (
                    "Sol is a G2V yellow dwarf about 4.6 billion years old. Earth orbits in the "
                    "conservative habitable zone; lunar tides and a protective magnetosphere shaped "
                    "long-term surface conditions. On Star Map 25 the Sol→Terra label stays canonical "
                    "while these facts teach real stellar classification."
                ),
            },
            {
                "heading": "Climate",
                "body": (
                    "Earth's climate is a coupled ocean–atmosphere system driven by insolation, "
                    "greenhouse gases, and albedo. Comparing Terra's life-bearing tag with forge or "
                    "death-world tags elsewhere on the map highlights how atmosphere and heat budgets differ."
                ),
            },
            {
                "heading": "Biosphere",
                "body": (
                    "A real biosphere recycles carbon, nitrogen, and water. Experimental creatures in "
                    "this package are scored against life_bearing and throne/fortress/naval tags so "
                    "learners can see why temperate, liquid-water worlds favour different designs than ice or forge worlds."
                ),
            },
            {
                "heading": "Orbits and GPRS",
                "body": (
                    "Earth GPS works only near Earth. In-map GPRS for Sol uses Star Map 25 coordinates "
                    "and nearby-star references (Proxima Centauri, Alpha Centauri, Barnard's Star) for "
                    "sky-direction education—not deep-space navigation hardware."
                ),
            },
        ]
        seeded.append("terra_sol")
        save_packages_store(store)
    return len(seeded), seeded
