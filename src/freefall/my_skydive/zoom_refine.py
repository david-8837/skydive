"""Zoomed second-look click refinement and fast post-action visual verification.

Used ONLY when Windows UI Automation misses a target (e.g. custom canvas apps,
unlabeled icons, video thumbnails) and to check after every action whether the
screen actually changed.
"""

from __future__ import annotations

import base64
import io
import json
import re
from typing import Callable

import httpx
from PIL import Image, ImageChops, ImageDraw

CROP_SIZE = 320
DEFAULT_REFINE_MODEL = "gemini-3.1-flash-lite"


def compute_crop_box(
    cx: int,
    cy: int,
    screen_w: int,
    screen_h: int,
    crop_size: int = CROP_SIZE,
    origin_x: int = 0,
    origin_y: int = 0,
) -> tuple[int, int, int, int]:
    """Return clamped (left, top, width, height) physical-pixel crop box around (cx, cy)."""
    w = min(crop_size, max(40, int(screen_w)))
    h = min(crop_size, max(40, int(screen_h)))
    left = int(cx) - w // 2
    top = int(cy) - h // 2
    left = max(int(origin_x), min(int(origin_x) + int(screen_w) - w, left))
    top = max(int(origin_y), min(int(origin_y) + int(screen_h) - h, top))
    return left, top, w, h


def parse_refine_response(text: str, crop_w: int, crop_h: int) -> tuple[int, int] | None:
    """Extract clamped (x, y) pixel coords inside the crop box from Gemini JSON reply."""
    raw = (text or "").strip()
    if not raw:
        return None
    m = re.search(r"\{[^{}]*\}", raw)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if data.get("found") is False:
        return None
    if "x" not in data or "y" not in data:
        return None
    try:
        rx = float(data["x"])
        ry = float(data["y"])
    except (TypeError, ValueError):
        return None
    rx = max(0.0, min(float(crop_w - 1), rx))
    ry = max(0.0, min(float(crop_h - 1), ry))
    return int(round(rx)), int(round(ry))


def refine_click_with_zoom(
    guess_sx: int,
    guess_sy: int,
    target_desc: str,
    api_key: str,
    *,
    screen_w: int = 1920,
    screen_h: int = 1080,
    origin_x: int = 0,
    origin_y: int = 0,
    model: str = DEFAULT_REFINE_MODEL,
    timeout_s: float = 5.0,
    post_fn: Callable | None = None,
) -> tuple[int, int, bool]:
    """Take a 1:1 320x320 physical crop around (guess_sx, guess_sy) and ask Gemini for the exact center.

    Returns (final_sx, final_sy, refined_ok). Never throws; falls back to the original guess on error.
    """
    clean_target = (target_desc or "").strip()
    if not clean_target or not api_key:
        return guess_sx, guess_sy, False

    try:
        import mss

        left, top, cw, ch = compute_crop_box(
            guess_sx, guess_sy, screen_w, screen_h,
            crop_size=CROP_SIZE, origin_x=origin_x, origin_y=origin_y,
        )
        with mss.mss() as sct:
            raw = sct.grab({"left": left, "top": top, "width": cw, "height": ch})
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        # Draw a very subtle crosshair at the center guess to help visual alignment
        draw = ImageDraw.Draw(img)
        gx = max(0, min(cw - 1, guess_sx - left))
        gy = max(0, min(ch - 1, guess_sy - top))
        draw.line((gx - 8, gy, gx + 8, gy), fill=(16, 185, 129), width=1)
        draw.line((gx, gy - 8, gx, gy + 8), fill=(16, 185, 129), width=1)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model.removeprefix('models/')}:generateContent"
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                        {
                            "text": (
                                f"This is a zoomed {cw}x{ch} pixel crop of a Windows screen. "
                                f"Find the EXACT pixel center of: {clean_target}. "
                                f"Reply with JSON ONLY: {{\"found\": true, \"x\": <0-{cw-1}>, \"y\": <0-{ch-1}>}} "
                                f"or {{\"found\": false}} if not clearly visible."
                            )
                        },
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": 60,
                "thinkingConfig": {"thinkingLevel": "minimal"},
            },
        }
        caller = post_fn or httpx.post
        resp = caller(url, headers={"x-goog-api-key": api_key}, json=payload, timeout=timeout_s)
        resp.raise_for_status()
        data = resp.json()
        reply_text = ""
        for cand in data.get("candidates", []):
            for part in cand.get("content", {}).get("parts", []):
                if part.get("text") and not part.get("thought"):
                    reply_text += part["text"]
        hit = parse_refine_response(reply_text, cw, ch)
        if hit is None:
            return guess_sx, guess_sy, False
        return left + hit[0], top + hit[1], True
    except Exception:
        return guess_sx, guess_sy, False


def capture_diff_thumb(region: dict[str, int] | None = None) -> Image.Image | None:
    """Capture a tiny 160x90 grayscale thumbnail for ultra-fast (~2ms) post-action verification."""
    try:
        import mss

        with mss.mss() as sct:
            mon = region or (sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0])
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            return img.convert("L").resize((160, 90), Image.Resampling.BILINEAR)
    except Exception:
        return None


def compute_screen_change(
    before: Image.Image | None,
    after: Image.Image | None,
    threshold: float = 0.05,
    pixel_delta_cutoff: int = 12,
) -> tuple[bool, float]:
    """Return (changed, mean_abs_diff) between two grayscale thumbnails.

    Detects both large window changes AND small button/hover changes (e.g. a
    tiny 48x26 button turning color on a 1920x1080 screen).
    """
    if before is None or after is None:
        return True, -1.0  # unknown -> do not falsely report failure
    if before.size != after.size:
        after = after.resize(before.size, Image.Resampling.BILINEAR)
    diff = ImageChops.difference(before, after)
    data = list(diff.get_flattened_data() if hasattr(diff, "get_flattened_data") else diff.getdata())
    n = max(1, len(data))
    mean_diff = sum(data) / n
    hot_fraction = sum(1 for v in data if v >= pixel_delta_cutoff) / n
    changed = (mean_diff >= threshold) or (hot_fraction >= 0.0004)
    return changed, round(mean_diff, 3)
