"""Smooth, human-proportion hand-drawn sketch generators for MySkydive.

When users ask to draw a common picture (smiley face, heart, star, house,
flower, sun, cat, stick figure, cloud, checkmark), generating real smooth
parametric curves looks dramatically cleaner than raw LLM coordinate guesses.
Every stroke is returned on the 0-1000 screen grid so TeachOverlay animates
it live stroke-by-stroke with the AI cursor tracing the pen tip.
"""

from __future__ import annotations

import math
import random

Point = tuple[float, float]
Stroke = list[Point]


def _clamp_pt(x: float, y: float) -> Point:
    return (round(max(20.0, min(980.0, x)), 1), round(max(20.0, min(980.0, y)), 1))


def _wobble_stroke(pts: list[Point], amp: float = 1.6, seed: int = 0) -> Stroke:
    """Add ultra-subtle organic hand-drawn feel without looking messy."""
    rng = random.Random(seed)
    n = len(pts)
    out: Stroke = []
    for i, (x, y) in enumerate(pts):
        if i == 0 or i == n - 1 or amp <= 0:
            out.append(_clamp_pt(x, y))
        else:
            out.append(_clamp_pt(x + rng.uniform(-amp, amp), y + rng.uniform(-amp, amp)))
    return out


def _arc(cx: float, cy: float, rx: float, ry: float, start_deg: float, end_deg: float, steps: int = 32, wobble: float = 1.2, seed: int = 1) -> Stroke:
    pts: list[Point] = []
    for i in range(steps + 1):
        t = i / steps
        ang = math.radians(start_deg + (end_deg - start_deg) * t)
        pts.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    return _wobble_stroke(pts, amp=wobble, seed=seed)


def _line(x1: float, y1: float, x2: float, y2: float, steps: int = 8, wobble: float = 0.8, seed: int = 2) -> Stroke:
    pts = [(x1 + (x2 - x1) * (i / steps), y1 + (y2 - y1) * (i / steps)) for i in range(steps + 1)]
    return _wobble_stroke(pts, amp=wobble, seed=seed)


def _sketch_smiley(cx: float, cy: float, s: float) -> list[Stroke]:
    # Adjust Y slightly for 16:9 screens so circles look truly round
    rx, ry = s * 0.62, s * 1.0
    strokes = [
        # Outer face ring (starts near top-left like a person draws a circle)
        _arc(cx, cy, rx, ry, -100, 265, steps=44, wobble=1.5, seed=11),
        # Left eye (cute vertical oval/dot)
        _arc(cx - rx * 0.34, cy - ry * 0.22, rx * 0.08, ry * 0.11, 0, 360, steps=14, wobble=0.4, seed=12),
        # Right eye
        _arc(cx + rx * 0.34, cy - ry * 0.22, rx * 0.08, ry * 0.11, 0, 360, steps=14, wobble=0.4, seed=13),
        # Warm sweeping smile
        _arc(cx, cy + ry * 0.06, rx * 0.56, ry * 0.46, 22, 158, steps=26, wobble=1.0, seed=14),
        # Cute left & right smile dimples
        _line(cx - rx * 0.58, cy + ry * 0.18, cx - rx * 0.48, cy + ry * 0.29, steps=4, wobble=0.4, seed=15),
        _line(cx + rx * 0.58, cy + ry * 0.18, cx + rx * 0.48, cy + ry * 0.29, steps=4, wobble=0.4, seed=16),
    ]
    return strokes


def _sketch_heart(cx: float, cy: float, s: float) -> list[Stroke]:
    pts: list[Point] = []
    steps = 60
    scale_x = (s * 0.68) / 16.0
    scale_y = (s * 1.05) / 16.0
    for i in range(steps + 1):
        t = 2 * math.pi * (i / steps)
        x = 16 * (math.sin(t) ** 3)
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + x * scale_x, cy + y * scale_y))
    return [_wobble_stroke(pts, amp=0.9, seed=21)]


def _sketch_star(cx: float, cy: float, s: float) -> list[Stroke]:
    rx, ry = s * 0.66, s * 1.05
    order = [0, 2, 4, 1, 3, 0]
    verts = []
    for k in range(5):
        ang = math.radians(-90 + k * 72)
        verts.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    pts: list[Point] = []
    for a, b in zip(order, order[1:]):
        x1, y1 = verts[a]
        x2, y2 = verts[b]
        for i in range(6):
            t = i / 6.0
            pts.append((x1 + (x2 - x1) * t, y1 + (y2 - y1) * t))
    pts.append(verts[0])
    return [_wobble_stroke(pts, amp=1.0, seed=31)]


def _sketch_house(cx: float, cy: float, s: float) -> list[Stroke]:
    w, h = s * 1.05, s * 1.0
    left, right = cx - w * 0.5, cx + w * 0.5
    top_wall, bot = cy - h * 0.1, cy + h * 0.72
    roof_peak = cy - h * 0.78
    return [
        # Walls
        _wobble_stroke([(left, top_wall), (left, bot), (right, bot), (right, top_wall)], amp=1.0, seed=41),
        # Roof
        _wobble_stroke([(left - w * 0.1, top_wall + h * 0.04), (cx, roof_peak), (right + w * 0.1, top_wall + h * 0.04)], amp=1.0, seed=42),
        # Chimney
        _wobble_stroke([(cx + w * 0.18, roof_peak + h * 0.25), (cx + w * 0.18, roof_peak - h * 0.02), (cx + w * 0.30, roof_peak - h * 0.02), (cx + w * 0.30, roof_peak + h * 0.42)], amp=0.7, seed=43),
        # Door
        _wobble_stroke([(cx - w * 0.12, bot), (cx - w * 0.12, bot - h * 0.42), (cx + w * 0.12, bot - h * 0.42), (cx + w * 0.12, bot)], amp=0.7, seed=44),
        # Left window + cross
        _wobble_stroke([(left + w * 0.1, top_wall + h * 0.16), (left + w * 0.28, top_wall + h * 0.16), (left + w * 0.28, top_wall + h * 0.42), (left + w * 0.1, top_wall + h * 0.42), (left + w * 0.1, top_wall + h * 0.16)], amp=0.6, seed=45),
        _line(left + w * 0.19, top_wall + h * 0.16, left + w * 0.19, top_wall + h * 0.42, steps=4, wobble=0.3, seed=46),
        _line(left + w * 0.1, top_wall + h * 0.29, left + w * 0.28, top_wall + h * 0.29, steps=4, wobble=0.3, seed=47),
    ]


def _sketch_sun(cx: float, cy: float, s: float) -> list[Stroke]:
    rx, ry = s * 0.38, s * 0.62
    strokes = [_arc(cx, cy, rx, ry, 0, 360, steps=36, wobble=1.2, seed=51)]
    for i in range(12):
        ang = math.radians(i * 30)
        inner = 1.28
        outer = 1.72 if i % 2 == 0 else 1.52
        strokes.append(_line(
            cx + rx * inner * math.cos(ang),
            cy + ry * inner * math.sin(ang),
            cx + rx * outer * math.cos(ang),
            cy + ry * outer * math.sin(ang),
            steps=4, wobble=0.6, seed=52 + i,
        ))
    return strokes


def _sketch_flower(cx: float, cy: float, s: float) -> list[Stroke]:
    rx, ry = s * 0.22, s * 0.35
    strokes = [
        # Stem
        _wobble_stroke([(cx, cy + ry * 1.6), (cx + rx * 0.2, cy + ry * 3.0), (cx - rx * 0.15, cy + ry * 4.4)], amp=0.9, seed=61),
        # Center
        _arc(cx, cy, rx, ry, 0, 360, steps=24, wobble=0.8, seed=62),
    ]
    # 6 soft petals
    for i in range(6):
        ang = math.radians(i * 60)
        px = cx + rx * 1.8 * math.cos(ang)
        py = cy + ry * 1.8 * math.sin(ang)
        strokes.append(_arc(px, py, rx * 0.95, ry * 0.95, 0, 360, steps=18, wobble=0.8, seed=63 + i))
    return strokes


def _sketch_cat(cx: float, cy: float, s: float) -> list[Stroke]:
    rx, ry = s * 0.56, s * 0.88
    return [
        # Head
        _arc(cx, cy, rx, ry, -80, 260, steps=38, wobble=1.2, seed=71),
        # Left & right pointy ears
        _wobble_stroke([(cx - rx * 0.72, cy - ry * 0.55), (cx - rx * 0.62, cy - ry * 1.32), (cx - rx * 0.16, cy - ry * 0.92)], amp=0.8, seed=72),
        _wobble_stroke([(cx + rx * 0.16, cy - ry * 0.92), (cx + rx * 0.62, cy - ry * 1.32), (cx + rx * 0.72, cy - ry * 0.55)], amp=0.8, seed=73),
        # Eyes
        _arc(cx - rx * 0.34, cy - ry * 0.15, rx * 0.08, ry * 0.11, 0, 360, steps=12, wobble=0.3, seed=74),
        _arc(cx + rx * 0.34, cy - ry * 0.15, rx * 0.08, ry * 0.11, 0, 360, steps=12, wobble=0.3, seed=75),
        # Cute nose + 'w' mouth
        _wobble_stroke([(cx - rx * 0.1, cy + ry * 0.12), (cx + rx * 0.1, cy + ry * 0.12), (cx, cy + ry * 0.24), (cx - rx * 0.1, cy + ry * 0.12)], amp=0.3, seed=76),
        _arc(cx - rx * 0.16, cy + ry * 0.32, rx * 0.16, ry * 0.16, 0, 175, steps=12, wobble=0.4, seed=77),
        _arc(cx + rx * 0.16, cy + ry * 0.32, rx * 0.16, ry * 0.16, 5, 180, steps=12, wobble=0.4, seed=78),
        # Whiskers
        _line(cx - rx * 0.58, cy + ry * 0.12, cx - rx * 1.18, cy + ry * 0.02, steps=4, wobble=0.5, seed=79),
        _line(cx - rx * 0.58, cy + ry * 0.26, cx - rx * 1.18, cy + ry * 0.34, steps=4, wobble=0.5, seed=80),
        _line(cx + rx * 0.58, cy + ry * 0.12, cx + rx * 1.18, cy + ry * 0.02, steps=4, wobble=0.5, seed=81),
        _line(cx + rx * 0.58, cy + ry * 0.26, cx + rx * 1.18, cy + ry * 0.34, steps=4, wobble=0.5, seed=82),
    ]


def _sketch_stick_figure(cx: float, cy: float, s: float) -> list[Stroke]:
    hrx, hry = s * 0.22, s * 0.36
    head_y = cy - s * 0.85
    neck_y = head_y + hry
    hip_y = cy + s * 0.25
    return [
        # Head + smile
        _arc(cx, head_y, hrx, hry, -90, 270, steps=28, wobble=1.0, seed=91),
        _arc(cx - hrx * 0.32, head_y - hry * 0.18, hrx * 0.09, hry * 0.12, 0, 360, steps=10, wobble=0.2, seed=92),
        _arc(cx + hrx * 0.32, head_y - hry * 0.18, hrx * 0.09, hry * 0.12, 0, 360, steps=10, wobble=0.2, seed=93),
        _arc(cx, head_y + hry * 0.08, hrx * 0.45, hry * 0.35, 25, 155, steps=14, wobble=0.4, seed=94),
        # Body
        _line(cx, neck_y, cx, hip_y, steps=8, wobble=0.8, seed=95),
        # Waving arms
        _line(cx, neck_y + s * 0.2, cx - s * 0.42, neck_y - s * 0.15, steps=6, wobble=0.7, seed=96),
        _line(cx, neck_y + s * 0.2, cx + s * 0.42, neck_y + s * 0.52, steps=6, wobble=0.7, seed=97),
        # Legs
        _line(cx, hip_y, cx - s * 0.34, hip_y + s * 0.85, steps=6, wobble=0.8, seed=98),
        _line(cx, hip_y, cx + s * 0.34, hip_y + s * 0.85, steps=6, wobble=0.8, seed=99),
    ]


def _sketch_cloud(cx: float, cy: float, s: float) -> list[Stroke]:
    w, h = s * 1.1, s * 0.65
    return [
        _wobble_stroke(
            _arc(cx - w * 0.36, cy + h * 0.1, w * 0.26, h * 0.38, 120, 290, steps=14, wobble=0.8, seed=101)
            + _arc(cx - w * 0.08, cy - h * 0.2, w * 0.34, h * 0.5, 180, 360, steps=18, wobble=0.9, seed=102)
            + _arc(cx + w * 0.32, cy + h * 0.04, w * 0.28, h * 0.44, 210, 60, steps=16, wobble=0.8, seed=103)
            + _line(cx + w * 0.44, cy + h * 0.44, cx - w * 0.44, cy + h * 0.44, steps=10, wobble=0.6, seed=104),
            amp=0.5, seed=105,
        )
    ]


def _sketch_checkmark(cx: float, cy: float, s: float) -> list[Stroke]:
    return [
        _wobble_stroke(
            _line(cx - s * 0.45, cy, cx - s * 0.12, cy + s * 0.48, steps=8, wobble=0.6, seed=111)
            + _line(cx - s * 0.12, cy + s * 0.48, cx + s * 0.52, cy - s * 0.52, steps=12, wobble=0.7, seed=112),
            amp=0.4, seed=113,
        )
    ]


def _sketch_ice_cream(cx: float, cy: float, s: float) -> list[Stroke]:
    """Cute hand-drawn ice cream cone: waffle criss-cross, fluffy wavy scoop, highlight & cherry!"""
    rx, ry = s * 0.42, s * 0.62
    scoop_cy = cy - s * 0.28
    cone_top = scoop_cy + ry * 0.34
    cone_bot = cy + s * 0.92
    cone_l = cx - rx * 0.86
    cone_r = cx + rx * 0.86
    return [
        # Soft rounded top scoop dome
        _arc(cx, scoop_cy, rx, ry * 0.86, 188, 352, steps=34, wobble=1.1, seed=121),
        # Wavy scalloped cream rim along the bottom of the scoop
        _wobble_stroke(
            _arc(cx + rx * 0.62, cone_top - ry * 0.04, rx * 0.28, ry * 0.22, -10, 170, steps=12, wobble=0.5, seed=122)
            + _arc(cx + rx * 0.18, cone_top + ry * 0.04, rx * 0.24, ry * 0.20, 0, 180, steps=12, wobble=0.5, seed=123)
            + _arc(cx - rx * 0.26, cone_top + ry * 0.02, rx * 0.24, ry * 0.20, 0, 180, steps=12, wobble=0.5, seed=124)
            + _arc(cx - rx * 0.66, cone_top - ry * 0.04, rx * 0.22, ry * 0.18, 0, 190, steps=10, wobble=0.5, seed=125),
            amp=0.3, seed=126,
        ),
        # Glossy curved shine mark on the scoop
        _arc(cx - rx * 0.28, scoop_cy - ry * 0.16, rx * 0.34, ry * 0.32, 200, 260, steps=12, wobble=0.3, seed=127),
        # Cute cherry on top + curved stem
        _arc(cx + rx * 0.06, scoop_cy - ry * 0.92, rx * 0.18, ry * 0.24, 0, 360, steps=16, wobble=0.3, seed=128),
        _arc(cx + rx * 0.36, scoop_cy - ry * 1.15, rx * 0.30, ry * 0.32, 165, 255, steps=10, wobble=0.3, seed=129),
        # Waffle cone outline
        _wobble_stroke([(cone_l, cone_top + ry * 0.08), (cx, cone_bot), (cone_r, cone_top + ry * 0.08)], amp=0.9, seed=130),
        # Criss-cross waffle lines inside the cone
        _line(cone_l + rx * 0.20, cone_top + ry * 0.34, cx + rx * 0.44, cone_top + ry * 0.80, steps=6, wobble=0.4, seed=131),
        _line(cone_l + rx * 0.48, cone_top + ry * 0.72, cx + rx * 0.20, cone_top + ry * 1.12, steps=6, wobble=0.4, seed=132),
        _line(cone_r - rx * 0.20, cone_top + ry * 0.34, cx - rx * 0.44, cone_top + ry * 0.80, steps=6, wobble=0.4, seed=133),
        _line(cone_r - rx * 0.48, cone_top + ry * 0.72, cx - rx * 0.20, cone_top + ry * 1.12, steps=6, wobble=0.4, seed=134),
    ]


def _sketch_moon(cx: float, cy: float, s: float) -> list[Stroke]:
    rx, ry = s * 0.56, s * 0.92
    return [
        _arc(cx, cy, rx, ry, 48, 312, steps=36, wobble=1.0, seed=141),
        _arc(cx + rx * 0.34, cy, rx * 0.78, ry * 0.76, 118, 242, steps=28, wobble=1.0, seed=142),
    ]


def _sketch_tree(cx: float, cy: float, s: float) -> list[Stroke]:
    rx, ry = s * 0.46, s * 0.62
    top_y = cy - s * 0.28
    return [
        _wobble_stroke([(cx - s * 0.10, top_y + ry * 0.65), (cx - s * 0.12, cy + s * 0.85), (cx + s * 0.12, cy + s * 0.85), (cx + s * 0.10, top_y + ry * 0.65)], amp=0.8, seed=151),
        _arc(cx, top_y - ry * 0.28, rx * 0.78, ry * 0.68, 175, 365, steps=20, wobble=1.0, seed=152),
        _arc(cx - rx * 0.52, top_y + ry * 0.18, rx * 0.52, ry * 0.48, 70, 295, steps=18, wobble=0.9, seed=153),
        _arc(cx + rx * 0.52, top_y + ry * 0.18, rx * 0.52, ry * 0.48, -115, 110, steps=18, wobble=0.9, seed=154),
        _line(cx - rx * 0.52, top_y + ry * 0.62, cx + rx * 0.52, top_y + ry * 0.62, steps=8, wobble=0.8, seed=155),
    ]


SKETCH_BUILDERS = {
    "smiley": _sketch_smiley,
    "smile": _sketch_smiley,
    "happy": _sketch_smiley,
    "happy_face": _sketch_smiley,
    "smiley_face": _sketch_smiley,
    "heart": _sketch_heart,
    "love": _sketch_heart,
    "star": _sketch_star,
    "house": _sketch_house,
    "home": _sketch_house,
    "sun": _sketch_sun,
    "flower": _sketch_flower,
    "cat": _sketch_cat,
    "kitty": _sketch_cat,
    "stick_figure": _sketch_stick_figure,
    "person": _sketch_stick_figure,
    "human": _sketch_stick_figure,
    "cloud": _sketch_cloud,
    "checkmark": _sketch_checkmark,
    "check": _sketch_checkmark,
    "tick": _sketch_checkmark,
    "ice_cream": _sketch_ice_cream,
    "icecream": _sketch_ice_cream,
    "ice_cream_cone": _sketch_ice_cream,
    "cone": _sketch_ice_cream,
    "moon": _sketch_moon,
    "crescent": _sketch_moon,
    "tree": _sketch_tree,
}

AVAILABLE_SKETCHES = (
    "smiley", "heart", "star", "house", "sun", "flower", "cat",
    "stick_figure", "cloud", "checkmark", "ice_cream", "moon", "tree",
)


def build_sketch(name: str, cx: float = 500.0, cy: float = 520.0, size: float = 130.0) -> list[Stroke] | None:
    """Return smooth hand-drawn multi-stroke geometry for `name`, or None if unknown."""
    key = (name or "").strip().lower().replace(" ", "_").replace("-", "_")
    builder = SKETCH_BUILDERS.get(key)
    if builder is None:
        return None
    s = max(45.0, min(260.0, float(size)))
    return builder(float(cx), float(cy), s)
