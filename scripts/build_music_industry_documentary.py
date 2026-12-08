#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Compile a 30-minute music-industry documentary for the frontpage sound system.

Uses Neonparagraffen styk 1.A + 1.B as the synchronized soundtrack (looped),
and a chaptered visual pipeline aligned with /generator documentary style.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "static" / "audio" / "neonparagraffen"
OUT_MP4 = OUT_DIR / "music-biz-30m.mp4"
OUT_META = OUT_DIR / "music-biz-30m.pipeline.json"
AUDIO_A = OUT_DIR / "styk-1a.mp4"
AUDIO_B = OUT_DIR / "styk-1b.mp4"
TARGET_SEC = 1800
CHAPTER_SEC = 60
WIDTH, HEIGHT = 480, 480
FPS = 12

CHAPTERS = [
    ("Cold Open — Neon Signal", "The room goes quiet. A beat arrives before the brand. Music business starts with attention.", "Hook first. Deal later."),
    ("What Is The Music Industry?", "Publishing, recorded music, live, sync, merch, data and community — one value chain with many ledgers.", "Five pillars, one culture."),
    ("Catalog Is Capital", "Masters and publishing are long-term assets. Ownership compounds when songs keep working.", "Own the rights you can."),
    ("Labels, Indies, DIY", "Majors scale distribution. Indies specialize. DIY owns the funnel but carries the ops load.", "Pick the machine you can run."),
    ("A&R And Taste", "A&R is pattern recognition under uncertainty. Taste plus timing beats hype alone.", "Find signal in noise."),
    ("Contracts Without Panic", "Advances, recoupment, options, territory, term. Read the exit before you celebrate the entrance.", "Clarity is leverage."),
    ("Publishing Math", "Mechanical, performance, sync. Writers eat when songs move — not only when albums ship.", "Songs are rentable assets."),
    ("Streaming Economics", "Pools, market share, fraud filters, playlist gravity. Volume matters; story matters more.", "Streams follow narrative."),
    ("Playlists As Shelf Space", "Editorial, algorithmic, user. Placement is merchandising for ears.", "Shelf space is strategy."),
    ("Live Is The Engine", "Tickets, VIP, routing, guarantees vs door deals. Live still teaches artists how to lead a room.", "Rooms train careers."),
    ("Touring Cashflow", "Deposit, settlement, merch splits, crew, vans, visas. Cash arrives late; costs arrive early.", "Plan the float."),
    ("Sync And Brands", "Film, games, ads, sports. Sync pays when the picture needs your emotion on cue.", "Picture pays emotion."),
    ("Social Is Radio Now", "Clips, stitches, challenges. Discovery is fragmented; fandom is still local and loyal.", "Make moments travel."),
    ("Data Without Losing Soul", "Dashboards help. They do not write choruses. Use metrics to edit, not to invent.", "Measure the feeling."),
    ("Managers And Teams", "Manager, lawyer, publicist, booking, content. Small teams win when roles are sharp.", "Role clarity compounds."),
    ("Independent Revenue Stack", "Direct-to-fan, memberships, limited drops, workshops. Own the relationship.", "Fans are partners."),
    ("Pricing The Experience", "Price signals quality. Underpricing trains the wrong audience.", "Charge for craft."),
    ("Neonparagraffen Case", "Two portrait reels — styk 1.A and 1.B — carry the sonic identity of this documentary stage.", "Gameplay meets documentary."),
    ("Gameplay Sync", "The frontpage sound system ducks ambient drones while documentary audio takes the lead.", "Mix for attention."),
    ("128 Screen Stage", "A 128×128 documentary viewport forces clarity: one title, one beat, one fact.", "Constraint creates style."),
    ("Release Strategy", "Single → story → body of work. Sequence matters more than dumping a vault.", "Ship the arc."),
    ("Marketing Without Spam", "Useful posts, short films, live sessions. Respect the feed like a stage.", "Earn the scroll."),
    ("Rights Hygiene", "Samples, features, splits, ISRCs, metadata. Bad metadata is lost money.", "Clean data, clean cash."),
    ("Global Routes", "Local scenes feed global platforms. Translate culture without erasing it.", "Local first, export next."),
    ("Crisis And Reputation", "Speed, honesty, boundaries. The timeline remembers how you behaved under heat.", "Protect the long game."),
    ("Learning Loops", "Every release is a lab. Keep notes on what moved people and what only moved vanity metrics.", "Iterate loudly."),
    ("Podcast Companion", "Extended commentary lives in the podcast lane — interviews, deal talk, scene notes.", "Listen deeper."),
    ("News Pulse", "Industry news feeds the sound console: deals, tours, tech, and culture shifts.", "Stay current."),
    ("Shop Upgrades", "Sound-system inventory unlocks decks, screen packs, and documentary boosts in the shop.", "Upgrade the stage."),
    ("Finale — Own The Room", "From zero attention to a working catalog: keep the beat, keep the books, keep the people.", "We own the craft."),
]


def _wrap(text: str, width: int = 34) -> list[str]:
    words = text.split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if len(trial) <= width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:7]


def _render_slide(idx: int, title: str, body: str, tagline: str, path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (WIDTH, HEIGHT), (7, 6, 15))
    draw = ImageDraw.Draw(img)
    # atmospheric bands
    for y in range(0, HEIGHT, 3):
        shade = 10 + (y % 17)
        draw.line([(0, y), (WIDTH, y)], fill=(shade, shade + 4, shade + 18))
    accent = (0, 255, 136) if idx % 2 == 0 else (0, 212, 255)
    draw.rectangle([12, 12, WIDTH - 12, HEIGHT - 12], outline=accent, width=2)
    draw.rectangle([18, 18, WIDTH - 18, 52], fill=(0, 0, 0))
    try:
        font_title = ImageFont.truetype("arial.ttf", 18)
        font_body = ImageFont.truetype("arial.ttf", 14)
        font_small = ImageFont.truetype("arial.ttf", 12)
    except OSError:
        font_title = ImageFont.load_default()
        font_body = font_title
        font_small = font_title
    draw.text((28, 26), f"{idx + 1:02d}/30  MUSIC BIZ", fill=accent, font=font_small)
    y = 70
    for line in _wrap(title, 28):
        draw.text((28, y), line, fill=(242, 251, 255), font=font_title)
        y += 24
    y += 10
    for line in _wrap(body, 36):
        draw.text((28, y), line, fill=(200, 210, 230), font=font_body)
        y += 18
    y = max(y + 16, HEIGHT - 90)
    draw.rectangle([24, y - 8, WIDTH - 24, HEIGHT - 24], fill=(0, 0, 0))
    for line in _wrap(tagline, 34):
        draw.text((34, y), line, fill=accent, font=font_small)
        y += 16
    # progress bar for chapter position
    bar_w = int((WIDTH - 48) * ((idx + 1) / len(CHAPTERS)))
    draw.rectangle([24, HEIGHT - 18, WIDTH - 24, HEIGHT - 12], fill=(30, 30, 40))
    draw.rectangle([24, HEIGHT - 18, 24 + bar_w, HEIGHT - 12], fill=accent)
    img.save(path, format="PNG")


def _build_audio_loop(total_sec: float):
    from moviepy import AudioFileClip, concatenate_audioclips

    clips = []
    for src in (AUDIO_A, AUDIO_B):
        if not src.is_file():
            raise FileNotFoundError(src)
        clips.append(AudioFileClip(str(src)))
    bed = concatenate_audioclips(clips)
    pieces = []
    filled = 0.0
    while filled < total_sec - 0.05:
        remain = total_sec - filled
        if remain >= bed.duration:
            pieces.append(bed)
            filled += bed.duration
        else:
            pieces.append(bed.subclipped(0, remain))
            filled += remain
    return concatenate_audioclips(pieces)


def main() -> int:
    if len(CHAPTERS) != 30:
        raise SystemExit(f"expected 30 chapters, got {len(CHAPTERS)}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for required in (AUDIO_A, AUDIO_B):
        if not required.is_file():
            raise SystemExit(f"missing soundtrack {required}")

    from moviepy import ImageClip, concatenate_videoclips

    tmp = Path(tempfile.mkdtemp(prefix="mn_doc_"))
    clips = []
    print(f"[doc] rendering {len(CHAPTERS)} chapter slides…")
    for i, (title, body, tagline) in enumerate(CHAPTERS):
        png = tmp / f"ch_{i:02d}.png"
        _render_slide(i, title, body, tagline, png)
        clips.append(ImageClip(str(png)).with_duration(CHAPTER_SEC))
        if (i + 1) % 5 == 0:
            print(f"  {i + 1}/{len(CHAPTERS)}")

    print("[doc] concatenating video…")
    video = concatenate_videoclips(clips, method="compose")
    video = video.with_fps(FPS)
    print("[doc] building Neonparagraffen audio bed…")
    audio = _build_audio_loop(float(TARGET_SEC))
    video = video.with_audio(audio)
    print(f"[doc] encoding {OUT_MP4} ({TARGET_SEC}s)…")
    video.write_videofile(
        str(OUT_MP4),
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        bitrate="700k",
        audio_bitrate="128k",
        threads=4,
        logger=None,
        temp_audiofile=str(tmp / "temp-audio.m4a"),
        remove_temp=True,
    )
    meta = {
        "type": "video_pipeline",
        "title": "Music Industry & Business — 30 Minute Documentary",
        "theme": "documentary",
        "duration_sec": TARGET_SEC,
        "chapters": [
            {"index": i + 1, "title": t, "description": b, "tagline": g, "duration": CHAPTER_SEC}
            for i, (t, b, g) in enumerate(CHAPTERS)
        ],
        "soundtrack": [
            "/static/audio/neonparagraffen/styk-1a.mp4",
            "/static/audio/neonparagraffen/styk-1b.mp4",
        ],
        "output": "/static/audio/neonparagraffen/music-biz-30m.mp4",
        "sync": "Neonparagraffen styk 1.A/1.B looped under chapter flow",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "generator": "scripts/build_music_industry_documentary.py",
        "pipeline": "frontpage-sound-system + /generator long-form documentary",
    }
    OUT_META.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    size_mb = OUT_MP4.stat().st_size / (1024 * 1024)
    print(f"[doc] done {OUT_MP4} ({size_mb:.1f} MB)")
    print(f"[doc] meta {OUT_META}")
    try:
        video.close()
        audio.close()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
