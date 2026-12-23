"""Hidden Set-of-Mark (SoM) annotator for MySkydive.

Draws tiny numbered pills ONLY on the in-memory JPEG copy sent to Gemini —
NEVER on the user's real screen. Maps each hidden mark number back to its
exact screen coordinates so Gemini can pick an item accurately without the
user ever seeing or hearing a number.
"""

from __future__ import annotations

import io
import threading
import time
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

from ..providers.base import Frame


@dataclass(frozen=True)
class HiddenMark:
    mark_id: int
    name: str
    x: float  # 0-1000 normalized inside screen/region
    y: float
    control_type: str = ""


class HiddenMarkStore:
    """Thread-safe map of the latest hidden Set-of-Mark numbers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._marks: dict[int, HiddenMark] = {}
        self._updated_at: float = 0.0

    def replace(self, raw_items: list[dict]) -> list[HiddenMark]:
        """Update marks while keeping existing mark IDs stable so clicks never drift."""
        parsed: list[tuple[str, float, float, str]] = []
        for item in raw_items:
            try:
                nm = str(item.get("name", "")).strip()[:80]
                x = max(0.0, min(1000.0, float(item.get("x", 0.0))))
                y = max(0.0, min(1000.0, float(item.get("y", 0.0))))
                ct = str(item.get("type", ""))
            except (TypeError, ValueError):
                continue
            parsed.append((nm, x, y, ct))

        def _key(nm: str, x: float, y: float) -> tuple[str, int, int]:
            return (nm.casefold(), round(x / 16.0), round(y / 16.0))

        marks: list[HiddenMark] = []
        with self._lock:
            existing_by_key: dict[tuple[str, int, int], int] = {
                _key(m.name, m.x, m.y): mid for mid, m in self._marks.items()
            }
            new_map: dict[int, HiddenMark] = {}
            used_ids: set[int] = set()
            pending_new: list[tuple[str, float, float, str]] = []

            # Pass 1: keep the exact same mark_id for every unchanged item.
            for nm, x, y, ct in parsed:
                prev_id = existing_by_key.get(_key(nm, x, y))
                if prev_id is not None and prev_id not in used_ids:
                    used_ids.add(prev_id)
                    m = HiddenMark(mark_id=prev_id, name=nm, x=x, y=y, control_type=ct)
                    new_map[prev_id] = m
                    marks.append(m)
                else:
                    pending_new.append((nm, x, y, ct))

            # Pass 2: assign lowest unused IDs only to genuinely new items.
            next_id = 1
            for nm, x, y, ct in pending_new:
                while next_id in used_ids:
                    next_id += 1
                used_ids.add(next_id)
                m = HiddenMark(mark_id=next_id, name=nm, x=x, y=y, control_type=ct)
                new_map[next_id] = m
                marks.append(m)

            self._marks = new_map
            self._updated_at = time.monotonic()
        marks.sort(key=lambda m: m.mark_id)
        return marks

    def get(self, mark_id: int) -> HiddenMark | None:
        with self._lock:
            return self._marks.get(int(mark_id))

    def nearest(self, norm_x: float, norm_y: float, max_dist: float = 120.0) -> HiddenMark | None:
        """Find the closest clickable item to a normalized (x, y) position (e.g. user's mouse)."""
        with self._lock:
            best: HiddenMark | None = None
            best_d2 = max_dist * max_dist
            for m in self._marks.values():
                dx = m.x - norm_x
                dy = m.y - norm_y
                d2 = dx * dx + dy * dy
                if d2 <= best_d2:
                    best_d2 = d2
                    best = m
            return best

    def all(self) -> list[HiddenMark]:
        with self._lock:
            return [self._marks[k] for k in sorted(self._marks)]

    def clear(self) -> None:
        with self._lock:
            self._marks.clear()
            self._updated_at = 0.0


def _load_badge_font(size_px: int = 11):
    for name in ("segoeuib.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size_px)
        except Exception:
            pass
    return ImageFont.load_default()


def annotate_frame_with_marks(frame: Frame, marks: list[HiddenMark], quality: int = 78) -> Frame:
    """Return a NEW JPEG Frame copy with tiny hidden numbered pills drawn on top.

    The user's real screen is never modified.
    """
    if not marks:
        return frame
    try:
        img = Image.open(io.BytesIO(frame.jpeg)).convert("RGB")
        w, h = img.size
        d = ImageDraw.Draw(img)
        font = _load_badge_font(11)
        for m in marks:
            px = int(round((max(0.0, min(1000.0, m.x)) / 1000.0) * max(1, w - 1)))
            py = int(round((max(0.0, min(1000.0, m.y)) / 1000.0) * max(1, h - 1)))
            txt = str(m.mark_id)
            bb = d.textbbox((0, 0), txt, font=font)
            tw = bb[2] - bb[0]
            th = bb[3] - bb[1]
            bw = max(16, tw + 6)
            bh = max(14, th + 4)
            x0 = max(1, min(w - bw - 1, px - bw // 2))
            y0 = max(1, min(h - bh - 1, py - bh // 2))
            d.rounded_rectangle((x0, y0, x0 + bw, y0 + bh), radius=4, fill=(13, 148, 136), outline=(255, 255, 255), width=1)
            d.text((x0 + (bw - tw) // 2, y0 + (bh - th) // 2 - 1), txt, fill=(255, 255, 255), font=font)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return Frame(jpeg=buf.getvalue(), width=w, height=h, t=frame.t)
    except Exception:
        return frame


def describe_screen_position(norm_x: float, norm_y: float) -> str:
    """Convert normalized (0-1000) coords into plain English ('top-left', 'middle', 'bottom-right')."""
    if norm_y < 333:
        v = "top"
    elif norm_y < 667:
        v = "middle"
    else:
        v = "bottom"

    if norm_x < 333:
        h = "left"
    elif norm_x < 667:
        h = "center"
    else:
        h = "right"

    if v == "middle" and h == "center":
        return "center"
    return f"{v}-{h}"


def find_matching_marks(query: str, marks: list[HiddenMark]) -> list[HiddenMark]:
    """Return all HiddenMarks matching `query` (exact first, then starts-with, then contains)."""
    q = (query or "").strip().lower()
    if not q or not marks:
        return []
    exact = [m for m in marks if m.name.lower() == q]
    if exact:
        return exact
    starts = [m for m in marks if m.name.lower().startswith(q)]
    if starts:
        return starts
    return [m for m in marks if q in m.name.lower()]


def format_ambiguous_question(query: str, matches: list[HiddenMark]) -> str:
    """Build a plain-words question when more than one item matches (never mentions mark numbers)."""
    parts = [f"'{m.name}' ({describe_screen_position(m.x, m.y)})" for m in matches[:4]]
    return f"I found {len(matches)} matching items for '{query}': " + ", ".join(parts) + ". Which one should I click?"


def get_mouse_norm_position(screen_w: int, screen_h: int, origin_x: int = 0, origin_y: int = 0) -> tuple[float, float] | None:
    """Return the user's real mouse cursor in 0-1000 coords inside the given region."""
    import ctypes
    import sys

    if sys.platform != "win32":
        return None

    class _PT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    pt = _PT()
    if not ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return None
    nx = ((pt.x - origin_x) / max(1, screen_w - 1)) * 1000.0
    ny = ((pt.y - origin_y) / max(1, screen_h - 1)) * 1000.0
    return (max(0.0, min(1000.0, nx)), max(0.0, min(1000.0, ny)))
