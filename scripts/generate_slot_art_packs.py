#!/usr/bin/env python3
"""Generate SVG art packs for casino slot cabinets (bg + symbol tiles)."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "data" / "casino_config.json"
OUT = ROOT / "static" / "img" / "casino" / "slots"

# Shared specials get a consistent glyph even when a machine lacks display map.
SPECIAL_GLYPHS = {
    "wild": "★",
    "scatter": "✦",
    "mystery": "?",
    "cash": "$",
    "hold": "H",
    "2x": "2×",
    "3x": "3×",
    "5x": "5×",
    "10x": "10×",
}


def theme_key(slot_id: str) -> str:
    return slot_id[:-3] if slot_id.endswith("_v2") else slot_id


def safe_name(sym: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", str(sym)).strip("_") or "sym"


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = (h or "#888888").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return 136, 136, 136


def mix(a: str, b: str, t: float) -> str:
    ar, ag, ab = hex_to_rgb(a)
    br, bg, bb = hex_to_rgb(b)
    r = int(ar + (br - ar) * t)
    g = int(ag + (bg - ag) * t)
    bl = int(ab + (bb - ab) * t)
    return f"#{r:02x}{g:02x}{bl:02x}"


def glyph_for(sym: str, display: dict) -> str:
    if sym in SPECIAL_GLYPHS:
        return SPECIAL_GLYPHS[sym]
    raw = str(display.get(sym) or sym)
    # Prefer first non-space char / emoji cluster for tile center.
    return raw[:2] if len(raw) <= 2 else raw[0]


def bg_svg(theme: str, accent: str, label: str) -> str:
    deep = mix(theme, "#05070d", 0.72)
    mid = mix(theme, "#0b1020", 0.45)
    rim = mix(accent, "#ffffff", 0.15)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500" role="img" aria-label="{label} cabinet">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{mid}"/>
      <stop offset="55%" stop-color="{deep}"/>
      <stop offset="100%" stop-color="#05070d"/>
    </linearGradient>
    <radialGradient id="glow" cx="28%" cy="18%" r="55%">
      <stop offset="0%" stop-color="{theme}" stop-opacity="0.55"/>
      <stop offset="100%" stop-color="{theme}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glow2" cx="78%" cy="82%" r="50%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.42"/>
      <stop offset="100%" stop-color="{accent}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
      <path d="M40 0H0V40" fill="none" stroke="{rim}" stroke-opacity="0.12" stroke-width="1"/>
    </pattern>
  </defs>
  <rect width="800" height="500" fill="url(#g)"/>
  <rect width="800" height="500" fill="url(#glow)"/>
  <rect width="800" height="500" fill="url(#glow2)"/>
  <rect width="800" height="500" fill="url(#grid)"/>
  <rect x="28" y="28" width="744" height="444" rx="28" fill="none" stroke="{theme}" stroke-opacity="0.45" stroke-width="3"/>
  <rect x="48" y="48" width="704" height="404" rx="20" fill="none" stroke="{accent}" stroke-opacity="0.28" stroke-width="2"/>
  <circle cx="120" cy="110" r="46" fill="{theme}" fill-opacity="0.18"/>
  <circle cx="680" cy="390" r="70" fill="{accent}" fill-opacity="0.16"/>
  <path d="M80 420 C220 340, 360 460, 520 380 S720 300, 760 340" fill="none" stroke="{accent}" stroke-opacity="0.35" stroke-width="6" stroke-linecap="round"/>
  <path d="M60 160 C180 90, 300 180, 420 120 S640 60, 740 120" fill="none" stroke="{theme}" stroke-opacity="0.28" stroke-width="5" stroke-linecap="round"/>
</svg>
"""


def symbol_svg(sym: str, glyph: str, theme: str, accent: str) -> str:
    face = mix(theme, "#10131c", 0.35)
    edge = mix(accent, "#ffffff", 0.2)
    is_special = sym in SPECIAL_GLYPHS
    ring = accent if is_special else theme
    # Escape XML
    g = (
        glyph.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" role="img" aria-label="{sym}">
  <defs>
    <linearGradient id="tile" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{mix(face, '#ffffff', 0.12)}"/>
      <stop offset="100%" stop-color="{face}"/>
    </linearGradient>
    <radialGradient id="shine" cx="35%" cy="28%" r="60%">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0.35"/>
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect x="8" y="8" width="112" height="112" rx="22" fill="url(#tile)" stroke="{ring}" stroke-width="4"/>
  <rect x="18" y="18" width="92" height="92" rx="16" fill="none" stroke="{edge}" stroke-opacity="0.35" stroke-width="2"/>
  <circle cx="64" cy="64" r="34" fill="{ring}" fill-opacity="0.14"/>
  <rect x="8" y="8" width="112" height="112" rx="22" fill="url(#shine)"/>
  <text x="64" y="74" text-anchor="middle" font-family="Segoe UI Emoji, Apple Color Emoji, Noto Color Emoji, sans-serif" font-size="42" fill="#f8fafc">{g}</text>
</svg>
"""


def collect_themes(cfg: dict) -> dict:
    games = cfg.get("games") or {}
    themes: dict[str, dict] = {}
    for sid, game in games.items():
        if not str(sid).startswith("slot_") or not isinstance(game, dict):
            continue
        key = theme_key(sid)
        row = themes.setdefault(
            key,
            {
                "label": game.get("label") or key,
                "theme": game.get("theme_color") or "#ffd700",
                "accent": game.get("accent") or "#ff6b35",
                "display": {},
                "symbols": set(),
                "slot_ids": [],
            },
        )
        row["slot_ids"].append(sid)
        # Prefer v2 cosmetics when available
        if str(sid).endswith("_v2") or str(game.get("version") or "").startswith("2"):
            row["label"] = game.get("label") or row["label"]
            row["theme"] = game.get("theme_color") or row["theme"]
            row["accent"] = game.get("accent") or row["accent"]
        disp = game.get("symbol_display") if isinstance(game.get("symbol_display"), dict) else {}
        row["display"].update(disp)
        for s in game.get("symbols") or []:
            row["symbols"].add(str(s))
        for s in disp.keys():
            row["symbols"].add(str(s))
        for strip in game.get("strips") or []:
            if isinstance(strip, list):
                for s in strip:
                    row["symbols"].add(str(s))
        # Always include common specials for UI placeholders
        row["symbols"].update(SPECIAL_GLYPHS.keys())
    return themes


def main() -> int:
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    themes = collect_themes(cfg)
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {"version": 1, "themes": {}}
    total_syms = 0
    for key, meta in sorted(themes.items()):
        tdir = OUT / key
        sdir = tdir / "symbols"
        sdir.mkdir(parents=True, exist_ok=True)
        (tdir / "bg.svg").write_text(
            bg_svg(meta["theme"], meta["accent"], meta["label"]),
            encoding="utf-8",
        )
        files = {}
        for sym in sorted(meta["symbols"]):
            name = safe_name(sym)
            path = sdir / f"{name}.svg"
            path.write_text(
                symbol_svg(sym, glyph_for(sym, meta["display"]), meta["theme"], meta["accent"]),
                encoding="utf-8",
            )
            files[sym] = f"/static/img/casino/slots/{key}/symbols/{name}.svg"
            total_syms += 1
        manifest["themes"][key] = {
            "bg": f"/static/img/casino/slots/{key}/bg.svg",
            "symbols": files,
            "theme_color": meta["theme"],
            "accent": meta["accent"],
            "slot_ids": meta["slot_ids"],
        }
        print(f"{key}: bg + {len(files)} symbols")
    man_path = OUT / "manifest.json"
    man_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(themes)} themes, {total_syms} symbol tiles -> {OUT}")
    print(f"manifest {man_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
