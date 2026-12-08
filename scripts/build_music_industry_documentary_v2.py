#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Rebuild the 30-minute music-industry documentary with AI actor scenes.

Each 60s chapter:
  1) cinematic prompt → Pollinations image (actors on set)
  2) PIL canvas composite with scene text + MasterNoder2 knowledge
  3) MoviePy ImageClip + Neonparagraffen soundtrack loop

On success writes:
  static/audio/neonparagraffen/music-biz-30m.mp4
  static/audio/neonparagraffen/music-biz-30m.pipeline.json
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "static" / "audio" / "neonparagraffen"
FRAMES_DIR = OUT_DIR / "frames_v2"
OUT_MP4 = OUT_DIR / "music-biz-30m.mp4"
OUT_META = OUT_DIR / "music-biz-30m.pipeline.json"
AUDIO_A = OUT_DIR / "styk-1a.mp4"
AUDIO_B = OUT_DIR / "styk-1b.mp4"
TARGET_SEC = 1800
CHAPTER_SEC = 60
WIDTH, HEIGHT = 768, 768
FPS = 12

MN2_CORE = (
    "MasterNoder2 (MN2) is the native crypto coin of MasterNoder.dk: wallets, exchange, "
    "staking, shop payments, casino rails and on-site utility — not a sticker token. "
    "Holders can stake, trade on the exchange, pay for tools and fund creative work "
    "including generator documentaries and sound-system upgrades."
)

# (title, scene_for_actors, knowledge_block, on_screen_lines, tagline, actor_cast_hint)
CHAPTERS = [
    (
        "Cold Open — Neon Signal",
        "Two lead actors in a neon recording booth at night, headphones on, staring into a glowing MN2 hologram before the first beat drops.",
        "Music business starts with attention. On MasterNoder.dk the same rule applies to MN2: the coin only works when people actually use wallets, exchange and staking.",
        [
            "Hook first. Deal later.",
            "MN2 = MasterNoder2 utility coin",
            "Wallets · Exchange · Staking · Shop",
        ],
        "Signal before brand",
        "female vocalist + male producer as leads",
    ),
    (
        "What Is The Music Industry?",
        "Documentary hosts walk a glass corridor lined with floating icons for publishing, live, sync, merch and crypto ledgers.",
        "The industry is a value chain: publishing, recorded music, live, sync, merch, data and community. MN2 adds an on-site ledger so creators can price access, boosts and documentary unlocks in-coin.",
        [
            "5 pillars + community data",
            "MN2 sits beside rights cashflow",
            "Pay for tools without leaving site",
        ],
        "One culture, many ledgers",
        "two documentary presenters",
    ),
    (
        "Catalog Is Capital",
        "Actors in a vault of glowing vinyl and NFT-like song crystals; one places an MN2 coin on a catalog ledger tablet.",
        "Masters and publishing are long-term assets. MN2 staking mirrors that idea: idle coins can work while catalogs keep earning. Ownership compounds when songs — and stakes — keep working.",
        [
            "Own rights you can defend",
            "Catalog = recurring cash",
            "MN2 staking = idle capital at work",
        ],
        "Assets that keep singing",
        "archivist + artist duo",
    ),
    (
        "Labels, Indies, DIY",
        "Split-screen studio: major-label boardroom, indie loft, DIY bedroom — all three look at the same MasterNoder.dk exchange UI.",
        "Majors scale distribution; indies specialize; DIY owns the funnel. MN2 lets DIY artists fund shop SKUs, generator packs and sound-system upgrades without waiting on a label advance.",
        [
            "Pick the machine you can run",
            "DIY + MN2 = owned funnel",
            "Shop / generator / sound console",
        ],
        "Scale vs control",
        "A&R exec, indie owner, bedroom producer",
    ),
    (
        "A&R And Taste",
        "Talent scout actor listens to demos while an MN2 price ticker and battle XP pulse in the background glass.",
        "A&R is pattern recognition under uncertainty. Taste plus timing beats hype. On MasterNoder, taste also shows up as which agents, quests and generator themes you fund with MN2.",
        [
            "Find signal in noise",
            "Taste > empty virality",
            "MN2 funds the creative stack you believe in",
        ],
        "Human judgment still wins",
        "A&R scout + young artist",
    ),
    (
        "Contracts Without Panic",
        "Lawyer and artist sit across a luminous contract table; clauses morph into MN2 payment QR and staking terms.",
        "Advances, recoupment, options, territory, term. Read the exit before celebrating. MN2 shop purchases and wallet transfers are clearer rails: confirm amount, destination and entitlement before you click.",
        [
            "Clarity is leverage",
            "Read exits first",
            "MN2 rails: amount · wallet · entitlement",
        ],
        "Paper before party",
        "entertainment lawyer + artist",
    ),
    (
        "Publishing Math",
        "Songwriter actors pin lyric sheets to a wall of mechanical, performance and sync rivers that merge into an MN2 vault.",
        "Writers earn when songs move — mechanical, performance, sync. MN2 is another movement layer: tips, shop, casino and generator rewards that can recycle into more creative work.",
        [
            "Songs are rentable assets",
            "Three classic royalty rivers",
            "MN2 = fourth on-site river",
        ],
        "Cash follows usage",
        "songwriter + publisher",
    ),
    (
        "Streaming Economics",
        "Actors stand inside a translucent data pool of streaming bars; MN2 exchange candles float beside playlist gravity wells.",
        "Streaming pools, market share and fraud filters decide payouts. Volume matters; story matters more. MN2 exchange price discovery is the crypto twin: liquidity follows narrative and real use on-site.",
        [
            "Streams follow narrative",
            "Pools + fraud filters",
            "MN2 liquidity follows real use",
        ],
        "Attention has a market",
        "analyst + artist manager",
    ),
    (
        "Playlists As Shelf Space",
        "Retail-style neon shelves of playlist cards; actors stock a shelf labeled MasterNoder Sound System.",
        "Editorial, algorithmic and user playlists are merchandising for ears. The frontpage 128×128 documentary screen is shelf space for MN2 culture — place the story where people already listen.",
        [
            "Shelf space is strategy",
            "Editorial · algo · user",
            "Sound System = MN2 merchandising",
        ],
        "Place the story",
        "playlist curator + DJ",
    ),
    (
        "Live Is The Engine",
        "Concert actors command a packed club; MN2 QR tickets shimmer on wristbands in the crowd.",
        "Live still teaches artists how to lead a room. Tickets, VIP and routing pay the tour. MN2 casino and discord-play rooms are digital stages where the same leadership skill shows up.",
        [
            "Rooms train careers",
            "Live = proof of demand",
            "MN2 stages: casino · discord · hub",
        ],
        "Lead the room",
        "frontperson + tour MD",
    ),
    (
        "Touring Cashflow",
        "Tour manager actor balances cash boxes, crew calls and a tablet showing MN2 wallet balance and staking rewards.",
        "Deposits, settlement, merch splits, vans, visas — costs arrive before cash. MN2 staking rewards and shop income can buffer creative ops if you plan the float like a tour accountant.",
        [
            "Plan the float",
            "Costs early, cash late",
            "MN2 staking as ops buffer",
        ],
        "Cashflow is the tour",
        "tour manager + accountant",
    ),
    (
        "Sync And Brands",
        "Film-set actors score a commercial while MN2 brand overlays appear on product props in neon green.",
        "Sync pays when picture needs emotion on cue. Brands buy feeling. MN2 branding on MasterNoder.dk is the same idea: the coin is useful when the product moment needs a payment rail.",
        [
            "Picture pays emotion",
            "Sync = timed emotion",
            "MN2 = payment moment utility",
        ],
        "Cue the feeling",
        "music supervisor + director",
    ),
    (
        "Social Is Radio Now",
        "Actors film vertical clips on phones inside a corridor of floating social graphs and MN2 tip bubbles.",
        "Clips, stitches and challenges replaced appointment radio. Discovery is fragmented; fandom is local. MN2 tips and shop flair let fans support scenes without leaving the platform.",
        [
            "Make moments travel",
            "Fragmented discovery",
            "MN2 tips keep fandom local+paid",
        ],
        "Earn the scroll",
        "content creator duo",
    ),
    (
        "Data Without Losing Soul",
        "Data scientist and singer stand in a holographic dashboard; heart-rate waveform stays louder than vanity metrics.",
        "Dashboards help; they do not write choruses. Use metrics to edit. MN2 price, volume and staking charts are tools — the product is still wallets, exchange and creative work people feel.",
        [
            "Measure the feeling",
            "Edit with data, invent with soul",
            "MN2 charts ≠ the product",
        ],
        "Soul edits the numbers",
        "data lead + singer",
    ),
    (
        "Managers And Teams",
        "Manager, lawyer, publicist and booking agents around a round table with an MN2 multi-sig style vault hologram.",
        "Small teams win when roles are sharp. Manager, lawyer, publicist, booking, content. On MasterNoder, agents and AI helpers extend the team — fund their tools with MN2 when the workflow earns it.",
        [
            "Role clarity compounds",
            "Human team + AI agents",
            "Fund tools with MN2 when ROI is clear",
        ],
        "Sharp roles, shared mission",
        "manager + four specialists",
    ),
    (
        "Independent Revenue Stack",
        "Indie artist actors open direct-to-fan memberships while MN2 shop SKUs unlock sound-system upgrades behind them.",
        "Direct-to-fan, memberships, limited drops, workshops. Own the relationship. Sound-system shop items (Pro Deck, 128 Screen Pack, Music Biz Pass) are MN2-priced creative inventory.",
        [
            "Fans are partners",
            "Own the relationship",
            "Shop SKUs = sound upgrades",
        ],
        "Stack your own doors",
        "indie artist + merch lead",
    ),
    (
        "Pricing The Experience",
        "Ticket booth actors raise a price board; MN2 coin packs and premium generator tiers glow beside it.",
        "Price signals quality. Underpricing trains the wrong audience. MN2 packs, staking and premium generator profiles teach the same lesson: charge for craft, not for noise.",
        [
            "Charge for craft",
            "Price trains audience",
            "MN2 tiers = clear value steps",
        ],
        "Value is a message",
        "pricing strategist + artist",
    ),
    (
        "Neonparagraffen Case",
        "Actors watch portrait reels of Neonparagraffen styk 1.A and 1.B on towering phone screens in a cyber alley.",
        "Styk 1.A (~3.5m) and 1.B (~3.3m) are the sonic identity of this documentary stage. The soundtrack loops under every chapter so gameplay audio and documentary knowledge share one pulse.",
        [
            "Gameplay meets documentary",
            "1.A + 1.B = sonic identity",
            "Loop bed under 30 chapters",
        ],
        "Two reels, one pulse",
        "music supervisor + VJ",
    ),
    (
        "Gameplay Sync",
        "Actors at a mixing desk duck ambient drones while documentary audio and MN2 HUD meters take the lead.",
        "The frontpage sound system ducks Focus/Stars/Battle drones when documentary audio plays. Volume is shared. MN2 culture stays audible without fighting the ambient layer.",
        [
            "Mix for attention",
            "Ambient ducks for doc audio",
            "One volume rail for MN2 stage",
        ],
        "Lead with the story",
        "front-of-house engineer + host",
    ),
    (
        "128 Screen Stage",
        "Actors lean into a glowing 128×128 pixel stage showing a tiny cinematic frame of the MN2 hero mark.",
        "Constraint creates style. The 128×128 viewport forces one title, one beat, one fact. Perfect for MasterNoder's dense crypto+music story without dashboard clutter.",
        [
            "Constraint creates style",
            "One title · one beat · one fact",
            "MN2 story in a pocket stage",
        ],
        "Small screen, big clarity",
        "UI designer + documentary director",
    ),
    (
        "Release Strategy",
        "Actors map a release calendar on glass: single → story → body of work, with MN2 campaign badges per week.",
        "Sequence matters more than dumping a vault. Ship the arc. MN2 promotions work the same way: wallet education, then exchange, then staking and shop utility.",
        [
            "Ship the arc",
            "Single → story → body",
            "MN2: learn → trade → stake → use",
        ],
        "Order is a strategy",
        "release manager + artist",
    ),
    (
        "Marketing Without Spam",
        "Actors film a short live session instead of blasting ads; MN2 podcast and news chips orbit the set.",
        "Useful posts, short films, live sessions. Respect the feed like a stage. Sound System links to podcast, news, shop and generator keep MN2 messaging contextual, not spammy.",
        [
            "Earn the scroll",
            "Useful > loud",
            "Podcast · news · shop · generator",
        ],
        "Context beats spam",
        "marketer + host",
    ),
    (
        "Rights Hygiene",
        "Actors scrub metadata tags on a luminous wall of ISRCs, splits and MN2 transaction IDs.",
        "Samples, features, splits, ISRCs, metadata. Bad metadata is lost money. Bad wallet hygiene loses MN2 the same way — verify addresses, amounts and inventory grants.",
        [
            "Clean data, clean cash",
            "ISRC · splits · samples",
            "MN2: verify wallet + inventory",
        ],
        "Hygiene is revenue",
        "rights admin + engineer",
    ),
    (
        "Global Routes",
        "Actors stand on a star-map floor connecting local scenes to MasterNoder.dk nodes across the globe.",
        "Local scenes feed global platforms. Translate culture without erasing it. MN2 is local to MasterNoder.dk but usable wherever the site reaches — export the culture, keep the coin's home base clear.",
        [
            "Local first, export next",
            "Protect cultural signal",
            "MN2 home base = MasterNoder.dk",
        ],
        "Routes with roots",
        "international booker + local artist",
    ),
    (
        "Crisis And Reputation",
        "Actors in a dim ops room manage a reputation storm; calm MN2 proof-of-use charts stay on the wall.",
        "Speed, honesty, boundaries. The timeline remembers behavior under heat. MN2 credibility comes from working wallets, exchange and staking — not from empty promises.",
        [
            "Protect the long game",
            "Honesty under heat",
            "MN2 proof = real on-site use",
        ],
        "Reputation compounds",
        "crisis lead + founder",
    ),
    (
        "Learning Loops",
        "Actors annotate a wall of release post-mortems next to generator documentary pipelines and MN2 experiment logs.",
        "Every release is a lab. Keep notes on what moved people. MasterNoder's generator pipeline, sound-system upgrades and shop SKUs are the same loop: ship, measure, refine, restake attention.",
        [
            "Iterate loudly",
            "Ship → measure → refine",
            "Generator + shop + sound loop",
        ],
        "Lab mindset",
        "producer + analyst",
    ),
    (
        "Podcast Companion",
        "Actors record a podcast under neon mics with a lower-third reading MasterNoder Podcast + MN2 news.",
        "Extended commentary lives in the podcast lane — interviews, deal talk, scene notes. Pair this documentary with /podcast for deeper MN2 and music-business conversation.",
        [
            "Listen deeper",
            "Interviews · deals · scenes",
            "Open /podcast beside Sound System",
        ],
        "Long-form companions",
        "podcast host + guest artist",
    ),
    (
        "News Pulse",
        "Newsroom actors flip holographic cards: deals, tours, tech, MN2 staking updates, casino traffic.",
        "Industry news feeds the sound console. Deals, tours, tech and culture shifts. MN2 news belongs next to music news because the coin funds the creative surface.",
        [
            "Stay current",
            "Deals · tours · tech · culture",
            "MN2 news beside music news",
        ],
        "Pulse of the week",
        "news anchor + researcher",
    ),
    (
        "Shop Upgrades",
        "Actors unlock glowing shop inventory cards: Pro Deck, 128 Screen Pack, Music Biz 30m Pass, Paper Like Token — paid in MN2.",
        "Sound-system inventory unlocks decks, screen packs and documentary boosts. Paper likes stay local; paid upgrades sit in shop inventory and can be priced in MN2.",
        [
            "Upgrade the stage",
            "Pro Deck · 128 Pack · 30m Pass",
            "MN2 prices creative inventory",
        ],
        "Inventory is power",
        "shopkeeper + collector",
    ),
    (
        "Finale — Own The Room",
        "Full cast of music and crypto actors raise a shared MN2 neon sigil as Neonparagraffen plays out the final chorus.",
        "From zero attention to a working catalog: keep the beat, keep the books, keep the people. MasterNoder2 is the coin that lets that creative economy settle on MasterNoder.dk.",
        [
            "We own the craft",
            "Beat · books · people",
            "MN2 settles the creative economy",
        ],
        "Own the room",
        "full ensemble cast",
    ),
]


def _wrap(text: str, width: int = 42) -> list[str]:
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
    return lines


def _fetch_actor_scene(prompt: str, dest: Path, seed: int) -> bool:
    encoded = urllib.parse.quote(prompt[:450], safe="")
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width={WIDTH}&height={HEIGHT}&nologo=true&enhance=true&seed={seed}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "MasterNoderDoc/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = resp.read()
        if len(data) < 2000:
            return False
        dest.write_bytes(data)
        return True
    except Exception as exc:
        print(f"  [warn] image fetch failed: {exc}")
        return False


def _compose_canvas(
    idx: int,
    base_path: Path | None,
    title: str,
    knowledge: str,
    lines: list[str],
    tagline: str,
    out_path: Path,
) -> None:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageFilter

    if base_path and base_path.is_file():
        try:
            base = Image.open(base_path).convert("RGB").resize((WIDTH, HEIGHT))
            base = ImageEnhance.Brightness(base).enhance(0.72)
            base = ImageEnhance.Contrast(base).enhance(1.15)
        except Exception:
            base = Image.new("RGB", (WIDTH, HEIGHT), (8, 10, 22))
    else:
        base = Image.new("RGB", (WIDTH, HEIGHT), (8, 10, 22))
        draw0 = ImageDraw.Draw(base)
        for y in range(0, HEIGHT, 4):
            draw0.line([(0, y), (WIDTH, y)], fill=(12 + (y % 20), 14, 28 + (y % 30)))

    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # bottom knowledge panel
    draw.rectangle([0, int(HEIGHT * 0.42), WIDTH, HEIGHT], fill=(0, 0, 0, 168))
    # top badge
    draw.rectangle([18, 18, WIDTH - 18, 78], fill=(0, 0, 0, 180))
    try:
        font_title = ImageFont.truetype("arial.ttf", 28)
        font_body = ImageFont.truetype("arial.ttf", 18)
        font_small = ImageFont.truetype("arial.ttf", 15)
        font_tiny = ImageFont.truetype("arial.ttf", 13)
    except OSError:
        font_title = ImageFont.load_default()
        font_body = font_title
        font_small = font_title
        font_tiny = font_title

    accent = (0, 255, 136) if idx % 2 == 0 else (0, 212, 255)
    draw.text((32, 28), f"{idx + 1:02d}/30  ·  MN2 DOCUMENTARY", fill=accent + (255,), font=font_small)
    draw.text((32, 48), "MasterNoder2 · Music Industry & Business", fill=(220, 230, 245, 255), font=font_tiny)

    y = int(HEIGHT * 0.45) + 12
    for line in _wrap(title, 34)[:2]:
        draw.text((28, y), line, fill=(255, 255, 255, 255), font=font_title)
        y += 32
    y += 4
    for line in _wrap(knowledge, 48)[:5]:
        draw.text((28, y), line, fill=(210, 220, 235, 255), font=font_body)
        y += 22
    y += 8
    for bullet in lines[:4]:
        draw.text((28, y), f"▸ {bullet}", fill=accent + (255,), font=font_small)
        y += 22
    draw.text((28, HEIGHT - 48), tagline, fill=(180, 255, 220, 255), font=font_small)
    bar_w = int((WIDTH - 56) * ((idx + 1) / len(CHAPTERS)))
    draw.rectangle([28, HEIGHT - 22, WIDTH - 28, HEIGHT - 14], fill=(40, 40, 55, 220))
    draw.rectangle([28, HEIGHT - 22, 28 + bar_w, HEIGHT - 14], fill=accent + (255,))

    composed = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    # subtle scanlines
    scan = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(scan)
    for yy in range(0, HEIGHT, 3):
        sdraw.line([(0, yy), (WIDTH, yy)], fill=(0, 0, 0, 28))
    composed = Image.alpha_composite(composed.convert("RGBA"), scan).convert("RGB")
    composed.save(out_path, format="JPEG", quality=88)


def _build_prompt(title: str, scene: str, knowledge: str, cast: str, idx: int) -> str:
    return (
        f"Cinematic documentary still, photoreal movie actors, {cast}, "
        f"scene: {scene}. Subject: {title}. "
        f"Include subtle MasterNoder2 MN2 crypto coin holograms and neon green cyan UI. "
        f"Knowledge context: {knowledge[:220]}. "
        f"{MN2_CORE} "
        f"Dramatic lighting, shallow depth of field, film still, no watermark, no illegible gibberish text. "
        f"Chapter {idx + 1} of 30."
    )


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
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)
    for required in (AUDIO_A, AUDIO_B):
        if not required.is_file():
            raise SystemExit(f"missing soundtrack {required}")

    print("[docv2] composing knowledge canvases over actor scenes…", flush=True)
    frame_paths = []
    ok_images = 0
    for i, (title, scene, knowledge, lines, tagline, cast) in enumerate(CHAPTERS):
        raw = FRAMES_DIR / f"raw_{i:02d}.jpg"
        if not raw.is_file():
            alt = FRAMES_DIR / f"raw_{i:02d}.png"
            raw = alt if alt.is_file() else raw
        canvas = FRAMES_DIR / f"canvas_{i:02d}.jpg"
        print(f"  [{i + 1}/30] {title}", flush=True)
        if raw.is_file():
            ok_images += 1
            base = raw
        else:
            print(f"  [warn] missing actor frame {raw.name}; fetching fallback", flush=True)
            prompt = _build_prompt(title, scene, knowledge, cast, i)
            got = _fetch_actor_scene(prompt, raw, seed=2100 + i * 17)
            base = raw if got else None
            if got:
                ok_images += 1
        _compose_canvas(i, base, title, knowledge, lines, tagline, canvas)
        frame_paths.append(canvas)

    if ok_images < 20:
        print(f"[docv2] abort: only {ok_images}/30 actor scenes available", flush=True)
        return 2

    from moviepy import ImageClip, concatenate_videoclips

    print("[docv2] concatenating 30×60s clips…", flush=True)
    clips = [ImageClip(str(p)).with_duration(CHAPTER_SEC) for p in frame_paths]
    video = concatenate_videoclips(clips, method="compose").with_fps(FPS)
    print("[docv2] Neonparagraffen audio bed…", flush=True)
    audio = _build_audio_loop(float(TARGET_SEC))
    video = video.with_audio(audio)
    tmp = Path(tempfile.mkdtemp(prefix="mn_docv2_"))
    print(f"[docv2] encoding {OUT_MP4}…", flush=True)
    video.write_videofile(
        str(OUT_MP4),
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        bitrate="900k",
        audio_bitrate="160k",
        threads=4,
        logger=None,
        temp_audiofile=str(tmp / "temp-audio.m4a"),
        remove_temp=True,
    )

    meta = {
        "type": "video_pipeline",
        "version": "v2-actors-canvas",
        "title": "Music Industry & Business — 30 Minute Documentary (Actors + MN2)",
        "theme": "documentary",
        "duration_sec": TARGET_SEC,
        "actor_scenes_generated": ok_images,
        "mn2_core": MN2_CORE,
        "chapters": [
            {
                "index": i + 1,
                "title": t,
                "scene": s,
                "knowledge": k,
                "lines": lines,
                "tagline": g,
                "cast": cast,
                "duration": CHAPTER_SEC,
                "prompt": _build_prompt(t, s, k, cast, i),
                "frame": f"frames_v2/canvas_{i:02d}.jpg",
            }
            for i, (t, s, k, lines, g, cast) in enumerate(CHAPTERS)
        ],
        "soundtrack": [
            "/static/audio/neonparagraffen/styk-1a.mp4",
            "/static/audio/neonparagraffen/styk-1b.mp4",
        ],
        "output": "/static/audio/neonparagraffen/music-biz-30m.mp4",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "generator": "scripts/build_music_industry_documentary_v2.py",
    }
    OUT_META.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    size_mb = OUT_MP4.stat().st_size / (1024 * 1024)
    print(f"[docv2] done {OUT_MP4} ({size_mb:.1f} MB) scenes={ok_images}/30", flush=True)
    try:
        video.close()
        audio.close()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
