"""Crisp 8x supersampled SF-Symbols-style vector icons for My Skydive.

Draws rounded-square sidebar badges and clean card icons using PIL at 8x
resolution, then downsamples with LANCZOS for razor-sharp anti-aliasing.
"""

from __future__ import annotations

import math
from PIL import Image, ImageDraw


def _canvas(size: int, s: int = 8) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    S = size * s
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img), S


def make_sidebar_badge(key: str, color: str, size: int = 24) -> Image.Image:
    """Render a macOS-style rounded-square icon badge with a crisp white vector glyph."""
    s = 8
    img, d, S = _canvas(size, s)
    # Squircle background
    r = int(S * 0.28)
    d.rounded_rectangle((s, s, S - s - 1, S - s - 1), radius=r, fill=color)

    c = S // 2
    w = max(2, int(1.8 * s))
    white = (255, 255, 255, 255)

    if key == "general":
        # Crisp lightning bolt polygon
        pts = [
            (c + 1.2 * s, c - 6.0 * s),
            (c - 4.4 * s, c + 0.8 * s),
            (c - 0.4 * s, c + 0.8 * s),
            (c - 1.6 * s, c + 6.0 * s),
            (c + 4.4 * s, c - 1.0 * s),
            (c + 0.4 * s, c - 1.0 * s),
        ]
        d.polygon(pts, fill=white)
    elif key == "model":
        # Clean CPU / AI chip icon
        box = int(3.8 * s)
        d.rounded_rectangle((c - box, c - box, c + box, c + box), radius=int(1.2 * s), outline=white, width=w)
        core = int(1.6 * s)
        d.rounded_rectangle((c - core, c - core, c + core, c + core), radius=int(0.4 * s), fill=white)
        for off in (-2.0 * s, 0, 2.0 * s):
            d.line([(c + off, c - box - 2.2 * s), (c + off, c - box)], fill=white, width=int(1.2 * s))
            d.line([(c + off, c + box), (c + off, c + box + 2.2 * s)], fill=white, width=int(1.2 * s))
            d.line([(c - box - 2.2 * s, c + off), (c - box, c + off)], fill=white, width=int(1.2 * s))
            d.line([(c + box, c + off), (c + box + 2.2 * s, c + off)], fill=white, width=int(1.2 * s))
    elif key == "island":
        # Smooth cloud / Dynamic Island pill silhouette
        d.ellipse((c - 5.2 * s, c - 1.5 * s, c - 0.2 * s, c + 3.5 * s), fill=white)
        d.ellipse((c - 2.8 * s, c - 4.2 * s, c + 3.2 * s, c + 1.8 * s), fill=white)
        d.ellipse((c + 0.6 * s, c - 1.2 * s, c + 5.2 * s, c + 3.5 * s), fill=white)
        d.rounded_rectangle((c - 5.0 * s, c + 0.5 * s, c + 5.0 * s, c + 3.6 * s), radius=int(1.4 * s), fill=white)
    elif key == "shortcuts":
        # Clean keyboard icon
        d.rounded_rectangle((c - 6.0 * s, c - 3.8 * s, c + 6.0 * s, c + 3.8 * s), radius=int(1.2 * s), outline=white, width=int(1.4 * s))
        for kx in (-3.6 * s, -1.2 * s, 1.2 * s, 3.6 * s):
            d.rectangle((kx + c - 0.6 * s, c - 1.6 * s, kx + c + 0.6 * s, c - 0.6 * s), fill=white)
        d.rounded_rectangle((c - 3.2 * s, c + 0.8 * s, c + 3.2 * s, c + 2.0 * s), radius=int(0.4 * s), fill=white)
    elif key == "privacy":
        # Clean padlock icon
        d.arc((c - 3.0 * s, c - 5.6 * s, c + 3.0 * s, c + 0.6 * s), start=180, end=360, fill=white, width=int(1.6 * s))
        d.rounded_rectangle((c - 4.6 * s, c - 1.6 * s, c + 4.6 * s, c + 5.2 * s), radius=int(1.2 * s), fill=white)
        d.ellipse((c - 1.1 * s, c + 0.6 * s, c + 1.1 * s, c + 2.8 * s), fill=color)
    elif key == "instructions":
        # Clean lines / document icon
        d.rounded_rectangle((c - 4.8 * s, c - 5.6 * s, c + 4.8 * s, c + 5.6 * s), radius=int(1.1 * s), outline=white, width=int(1.4 * s))
        for ly in (-2.4 * s, 0.0, 2.4 * s):
            d.line([(c - 2.6 * s, c + ly), (c + 2.6 * s, c + ly)], fill=white, width=int(1.3 * s))
    elif key == "about":
        # Clean 'i' inside ring
        d.ellipse((c - 5.2 * s, c - 5.2 * s, c + 5.2 * s, c + 5.2 * s), outline=white, width=int(1.4 * s))
        d.ellipse((c - 1.0 * s, c - 3.2 * s, c + 1.0 * s, c - 1.2 * s), fill=white)
        d.rounded_rectangle((c - 0.9 * s, c - 0.2 * s, c + 0.9 * s, c + 3.4 * s), radius=int(0.5 * s), fill=white)
    elif key == "profile":
        # Clean user silhouette icon
        d.ellipse((c - 2.6 * s, c - 5.2 * s, c + 2.6 * s, c + 0.0 * s), fill=white)
        d.pieslice((c - 5.2 * s, c + 0.6 * s, c + 5.2 * s, c + 10.2 * s), start=180, end=360, fill=white)
    elif key == "memory":
        # Clean bookmark / saved-memory ribbon icon
        pts = [
            (c - 4.0 * s, c - 5.6 * s),
            (c + 4.0 * s, c - 5.6 * s),
            (c + 4.0 * s, c + 5.6 * s),
            (c, c + 2.2 * s),
            (c - 4.0 * s, c + 5.6 * s),
        ]
        d.polygon(pts, fill=white)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def make_card_icon(name: str, color: str = "#F5F5F7", size: int = 34) -> Image.Image:
    """Render a crisp 8x anti-aliased vector icon for option cards."""
    s = 8
    img, d, S = _canvas(size, s)
    c = S // 2
    w = max(2, int(2.2 * s))

    if name == "do_it":
        # Clean cursor pointer arrow
        pts = [
            (c - 5 * s, c - 9 * s),
            (c + 8 * s, c + 1 * s),
            (c + 1 * s, c + 2 * s),
            (c + 4 * s, c + 9 * s),
            (c + 1 * s, c + 10 * s),
            (c - 2 * s, c + 3 * s),
            (c - 7 * s, c + 7 * s),
        ]
        d.polygon(pts, fill=color)
    elif name == "show_me":
        # Clean pencil / draw icon
        d.line([(c - 7 * s, c + 7 * s), (c + 6 * s, c - 6 * s)], fill=color, width=int(4.2 * s))
        d.polygon([(c - 9 * s, c + 9 * s), (c - 4 * s, c + 8 * s), (c - 8 * s, c + 4 * s)], fill=color)
        d.line([(c + 4 * s, c - 8 * s), (c + 8 * s, c - 4 * s)], fill=color, width=int(3.2 * s))
    elif name == "live":
        # Clean microphone capsule
        d.rounded_rectangle((c - 3.6 * s, c - 10 * s, c + 3.6 * s, c + 2 * s), radius=int(3.6 * s), fill=color)
        d.arc((c - 7 * s, c - 5 * s, c + 7 * s, c + 6 * s), start=0, end=180, fill=color, width=w)
        d.line([(c, c + 6 * s), (c, c + 10 * s)], fill=color, width=w)
        d.line([(c - 4 * s, c + 10 * s), (c + 4 * s, c + 10 * s)], fill=color, width=w)
    elif name == "screenshot":
        # Clean screen frame
        d.rounded_rectangle((c - 10 * s, c - 7 * s, c + 10 * s, c + 5 * s), radius=int(2.2 * s), outline=color, width=w)
        d.line([(c - 4 * s, c + 9 * s), (c + 4 * s, c + 9 * s)], fill=color, width=w)
        d.line([(c, c + 5 * s), (c, c + 9 * s)], fill=color, width=w)
    elif name == "Default":
        # Balanced gauge arc
        d.arc((c - 9 * s, c - 8 * s, c + 9 * s, c + 10 * s), start=180, end=360, fill=color, width=w)
        d.line([(c, c + 2 * s), (c, c - 6 * s)], fill=color, width=w)
        d.ellipse((c - 2 * s, c, c + 2 * s, c + 4 * s), fill=color)
    elif name == "Fastest":
        # Sharp lightning bolt
        pts = [
            (c + 2 * s, c - 10 * s),
            (c - 7 * s, c + 1 * s),
            (c - 1 * s, c + 1 * s),
            (c - 2 * s, c + 10 * s),
            (c + 7 * s, c - 1 * s),
            (c + 1 * s, c - 1 * s),
        ]
        d.polygon(pts, fill=color)
    elif name == "Deliberate":
        # Clock icon
        d.ellipse((c - 9 * s, c - 9 * s, c + 9 * s, c + 9 * s), outline=color, width=w)
        d.line([(c, c), (c, c - 5 * s)], fill=color, width=w)
        d.line([(c, c), (c + 4 * s, c + 2 * s)], fill=color, width=w)
    elif name == "Balanced":
        # Clean target bullseye
        d.ellipse((c - 9 * s, c - 9 * s, c + 9 * s, c + 9 * s), outline=color, width=w)
        d.ellipse((c - 4 * s, c - 4 * s, c + 4 * s, c + 4 * s), outline=color, width=w)
        d.ellipse((c - 1.5 * s, c - 1.5 * s, c + 1.5 * s, c + 1.5 * s), fill=color)
    elif name == "Fast":
        # Double forward chevron arrows
        for ox in (-4 * s, 3 * s):
            d.line([(c + ox - 3 * s, c - 6 * s), (c + ox + 3 * s, c), (c + ox - 3 * s, c + 6 * s)], fill=color, width=w, joint="curve")

    return img.resize((size, size), Image.Resampling.LANCZOS)
