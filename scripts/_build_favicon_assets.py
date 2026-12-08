#!/usr/bin/env python3
"""One-shot builder for MasterNoder favicon.ico / png / animated gif."""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SRC = Path(
    r"C:\Users\jonkh\.cursor\projects\c-Users-jonkh-Documents-Masternoder-dk"
    r"\assets\masternoder-favicon-base.jpg"
)
OUT_IMG = ROOT / "static" / "img"
OUT_IMG.mkdir(parents=True, exist_ok=True)


def make_rounded(im: Image.Image, radius_ratio: float = 0.22) -> Image.Image:
    im = im.convert("RGBA")
    w, h = im.size
    r = int(min(w, h) * radius_ratio)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=255)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(im, (0, 0))
    out.putalpha(mask)
    return out


def draw_frame(size: int, angle_deg: float, pulse: float) -> Image.Image:
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for y in range(size):
        t = y / max(size - 1, 1)
        r = int(124 * (1 - t) + 26 * t)
        g = int(58 * (1 - t) + 16 * t)
        b = int(237 * (1 - t) + 53 * t)
        d.line([(0, y), (size, y)], fill=(r, g, b, 255))

    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for i in range(size):
        a = int(40 * (i / size))
        od.line([(0, i), (size, i)], fill=(10, 14, 20, a))
    im = Image.alpha_composite(im, overlay)
    d = ImageDraw.Draw(im)

    rr = int(size * 0.22)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=rr, fill=255)

    cx = cy = size / 2
    core_r = size * 0.28 * (1 + 0.04 * math.sin(pulse))
    orbit_rx = size * 0.40
    orbit_ry = size * 0.18
    orbit_tilt = math.radians(-35)
    spin = math.radians(angle_deg)

    pts = []
    for i in range(72):
        a = math.radians(i * 5)
        x = orbit_rx * math.cos(a)
        y = orbit_ry * math.sin(a)
        xr = x * math.cos(orbit_tilt) - y * math.sin(orbit_tilt)
        yr = x * math.sin(orbit_tilt) + y * math.cos(orbit_tilt)
        xs = xr * math.cos(spin) - yr * math.sin(spin)
        ys = xr * math.sin(spin) + yr * math.cos(spin)
        pts.append((cx + xs, cy + ys))
    d.line(pts + [pts[0]], fill=(0, 212, 255, 240), width=max(1, size // 32))

    a = math.radians(angle_deg)
    x = orbit_rx * math.cos(a)
    y = orbit_ry * math.sin(a)
    xr = x * math.cos(orbit_tilt) - y * math.sin(orbit_tilt)
    yr = x * math.sin(orbit_tilt) + y * math.cos(orbit_tilt)
    xs = xr * math.cos(spin) - yr * math.sin(spin)
    ys = xr * math.sin(spin) + yr * math.cos(spin)
    nr = max(1.5, size * 0.035)
    d.ellipse(
        [cx + xs - nr, cy + ys - nr, cx + xs + nr, cy + ys + nr],
        fill=(0, 212, 255, 255),
    )

    green = (57, 255, 20, 255)
    d.ellipse(
        [cx - core_r, cy - core_r, cx + core_r, cy + core_r],
        fill=(10, 14, 20, 255),
        outline=green,
        width=max(2, size // 24),
    )
    pr = core_r * (1.15 + 0.12 * (0.5 + 0.5 * math.sin(pulse)))
    alpha = int(120 * (0.5 + 0.5 * math.cos(pulse)))
    d.ellipse(
        [cx - pr, cy - pr, cx + pr, cy + pr],
        outline=(57, 255, 20, alpha),
        width=max(1, size // 40),
    )

    try:
        font = ImageFont.truetype("arialbd.ttf", int(size * 0.28))
    except OSError:
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", int(size * 0.28))
        except OSError:
            font = ImageFont.load_default()
    text = "MN"
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text((cx - tw / 2, cy - th / 2 - size * 0.02), text, font=font, fill=green)

    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(im, (0, 0))
    out.putalpha(mask)
    bg = Image.new("RGB", (size, size), (26, 16, 53))
    bg.paste(out, mask=out.split()[-1])
    return bg


def main() -> None:
    base = Image.open(SRC).convert("RGBA")
    rounded = make_rounded(base.resize((256, 256), Image.Resampling.LANCZOS), 0.22)

    rounded.resize((32, 32), Image.Resampling.LANCZOS).save(OUT_IMG / "favicon.png")
    rounded.resize((48, 48), Image.Resampling.LANCZOS).save(OUT_IMG / "favicon-48.png")
    rounded.resize((180, 180), Image.Resampling.LANCZOS).save(
        OUT_IMG / "apple-touch-icon.png"
    )
    rounded.save(OUT_IMG / "favicon-256.png")

    ico_sizes = [(16, 16), (32, 32), (48, 48)]
    ico_images = [rounded.resize(s, Image.Resampling.LANCZOS) for s in ico_sizes]
    ico_path = OUT_IMG / "favicon.ico"
    ico_images[0].save(
        ico_path, format="ICO", sizes=ico_sizes, append_images=ico_images[1:]
    )
    (ROOT / "favicon.ico").write_bytes(ico_path.read_bytes())

    frames = []
    n = 24
    for i in range(n):
        angle = i * (360 / n)
        pulse = i * (2 * math.pi / n)
        frames.append(draw_frame(64, angle, pulse))

    gif_path = OUT_IMG / "favicon.gif"
    frames[0].save(
        gif_path,
        save_all=True,
        append_images=frames[1:],
        duration=80,
        loop=0,
        optimize=False,
        disposal=2,
    )

    print(f"ICO {ico_path} ({ico_path.stat().st_size} bytes)")
    print(f"GIF {gif_path} ({gif_path.stat().st_size} bytes)")
    print(f"PNG {OUT_IMG / 'favicon.png'}")
    print(f"Root {ROOT / 'favicon.ico'}")


if __name__ == "__main__":
    main()
