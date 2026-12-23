"""Teach-mode transparent click-through overlay for Windows.

Draws pointer arrows, circles, boxes, and short text notes on top of the
screen without intercepting mouse clicks or keyboard input.
"""

from __future__ import annotations

import ctypes
import math
import re
import sys
import tkinter as tk
from dataclasses import dataclass
from ctypes import wintypes
from typing import Sequence

from PIL import Image, ImageDraw, ImageTk

TRANSPARENT_KEY = "#010203"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080


@dataclass(frozen=True)
class DrawOp:
    kind: str  # "arrow" | "circle" | "box" | "note" | "stroke" | "clear"
    args: tuple = ()
    text: str = ""
    color: str = ""
    width: int = 4


_NUM = r"(-?\d+(?:\.\d+)?)"


def parse_teach_commands(reply_text: str) -> list[DrawOp]:
    """Parse model output lines into safe Teach Mode overlay draw operations.

    Supported lines:
        arrow X1 Y1 X2 Y2
        point X Y ["optional label"]
        circle X Y R
        box X Y W H   (alias: highlight X Y W H)
        note X Y "text"
        clear
    """
    ops: list[DrawOp] = []
    for raw in (reply_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if low == "clear":
            ops.append(DrawOp(kind="clear"))
            continue
        m = re.match(rf"^arrow\s+{_NUM}\s+{_NUM}\s+{_NUM}\s+{_NUM}$", line, re.I)
        if m:
            ops.append(DrawOp(kind="arrow", args=tuple(float(x) for x in m.groups())))
            continue
        m = re.match(rf"^circle\s+{_NUM}\s+{_NUM}\s+{_NUM}$", line, re.I)
        if m:
            ops.append(DrawOp(kind="circle", args=tuple(float(x) for x in m.groups())))
            continue
        m = re.match(rf"^(?:box|highlight)\s+{_NUM}\s+{_NUM}\s+{_NUM}\s+{_NUM}$", line, re.I)
        if m:
            ops.append(DrawOp(kind="box", args=tuple(float(x) for x in m.groups())))
            continue
        m = re.match(rf'^point\s+{_NUM}\s+{_NUM}(?:\s+"([^"]*)")?$', line, re.I)
        if m:
            x, y = float(m.group(1)), float(m.group(2))
            label = m.group(3) or ""
            ops.append(DrawOp(kind="arrow", args=(x + 70, max(10, y - 70), x, y), text=label))
            continue
        m = re.match(rf'^note\s+{_NUM}\s+{_NUM}\s+"([^"]+)"$', line, re.I)
        if m:
            ops.append(DrawOp(kind="note", args=(float(m.group(1)), float(m.group(2))), text=m.group(3)))
            continue
    return ops


class TeachOverlay:
    """Click-through transparent topmost tkinter canvas for Teach Mode."""

    def __init__(self, master: tk.Misc, note_color: str = "#FFD60A"):
        self.note_color = note_color
        self.win = tk.Toplevel(master)
        self.win.title("Friday Overlay")
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-transparentcolor", TRANSPARENT_KEY)
        self.win.configure(bg=TRANSPARENT_KEY)

        self.screen_w = self.win.winfo_screenwidth()
        self.screen_h = self.win.winfo_screenheight()
        self.win.geometry(f"{self.screen_w}x{self.screen_h}+0+0")

        self.canvas = tk.Canvas(self.win, width=self.screen_w, height=self.screen_h, bg=TRANSPARENT_KEY, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.win.update_idletasks()
        self._make_click_through()
        self.win.withdraw()
        self.ops: list[DrawOp] = []
        self._cursor_pos = (self.screen_w * 0.5, self.screen_h * 0.5)
        self._cursor_item = None
        self._cursor_anim_job = None
        self._cursor_hide_job = None
        self._cursor_origin = self._cursor_pos
        self._cursor_img = self._build_green_cursor()

    def _make_click_through(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd,
                GWL_EXSTYLE,
                style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
            )
        except Exception:
            pass

    def set_note_color(self, color: str) -> None:
        if color and color.startswith("#") and len(color) == 7:
            self.note_color = color

    def clear(self) -> None:
        self._cancel_draw_anim()
        self.ops.clear()
        self.canvas.delete("all")
        self._cursor_item = None
        self.win.withdraw()

    def _cancel_draw_anim(self) -> None:
        job = getattr(self, "_draw_anim_job", None)
        if job:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
            self._draw_anim_job = None
        self._draw_queue = []

    def _build_green_cursor(self) -> ImageTk.PhotoImage:
        """Render an 8x supersampled smooth rounded-lobe AI pointer matching the Skydive logo shape."""
        s = 8
        sz = 30
        W, H = sz * s, sz * s

        def _cubic(p0, p1, p2, p3, n: int = 24):
            pts = []
            for i in range(n):
                t = i / n
                mt = 1.0 - t
                x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
                y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
                pts.append((x * s, y * s))
            return pts

        def _pointer_poly(ox: float = 0.0, oy: float = 0.0):
            # Exact smooth rounded organic triangle with concave inner notch (tip near 4,4)
            segs = [
                ((4.0, 9.2), (3.1, 4.4), (5.5, 2.8), (10.4, 4.2)),      # rounded top-left tip
                ((10.4, 4.2), (16.5, 5.9), (21.6, 7.6), (23.6, 9.4)),   # top sweeping edge
                ((23.6, 9.4), (26.2, 11.7), (25.1, 15.8), (21.2, 16.5)),# rounded right lobe
                ((21.2, 16.5), (17.2, 17.2), (15.4, 18.6), (14.4, 22.3)),# smooth inner curve
                ((14.4, 22.3), (13.3, 26.2), (9.3, 26.9), (7.6, 22.8)), # rounded bottom lobe
                ((7.6, 22.8), (6.0, 18.9), (4.8, 13.7), (4.0, 9.2)),    # left sweeping edge
            ]
            out = []
            for p0, p1, p2, p3 in segs:
                out.extend(_cubic(
                    (p0[0] + ox, p0[1] + oy),
                    (p1[0] + ox, p1[1] + oy),
                    (p2[0] + ox, p2[1] + oy),
                    (p3[0] + ox, p3[1] + oy),
                ))
            return out

        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        # Crisp white outer border + vibrant mint-green organic body (no semi-transparent shadow
        # because TeachOverlay uses 1-bit colorkey transparency where partial black renders as a halo!)
        main_poly = _pointer_poly(0.0, 0.0)
        d.polygon(main_poly, fill=(255, 255, 255, 255))

        # Build slightly inset mint-green mask with subtle vertical emerald gradient
        mask = Image.new("L", (W, H), 0)
        md = ImageDraw.Draw(mask)
        inner_poly = _pointer_poly(0.0, 0.0)
        md.polygon(inner_poly, fill=255)
        md.line(inner_poly + [inner_poly[0]], fill=0, width=int(2.4 * s), joint="curve")

        grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gp = grad.load()
        for y in range(H):
            t = y / max(1, H - 1)
            r = int(16 * (1 - t) + 6 * t)
            g = int(185 * (1 - t) + 95 * t)
            b = int(129 * (1 - t) + 70 * t)
            for x in range(W):
                gp[x, y] = (r, g, b, 255)
        img.paste(grad, (0, 0), mask)

        # Resize with LANCZOS, then hard-clean low-alpha fringe pixels so zero black halo ever appears
        out = img.resize((sz, sz), Image.Resampling.LANCZOS)
        opx = out.load()
        for y in range(sz):
            for x in range(sz):
                r, g, b, a = opx[x, y]
                if a < 170:
                    opx[x, y] = (0, 0, 0, 0)
                else:
                    opx[x, y] = (r, g, b, 255)
        return ImageTk.PhotoImage(out, master=self.win)

    def show_cursor(self, x: float, y: float, label: str = "", auto_hide_ms: int = 2400) -> None:
        """Glide to an action, return to the user's pointer, then disappear."""
        self.win.deiconify()
        self.win.lift()

        if self._cursor_anim_job:
            try:
                self.win.after_cancel(self._cursor_anim_job)
            except Exception:
                pass
            self._cursor_anim_job = None
        native = wintypes.POINT()
        if sys.platform == "win32" and ctypes.windll.user32.GetCursorPos(ctypes.byref(native)):
            sx, sy = float(native.x), float(native.y)
        else:
            sx, sy = self._cursor_pos
        self._cursor_origin = (sx, sy)
        self._cursor_pos = (sx, sy)
        # Offset by exact rounded tip position inside sprite (4, 4)
        if self._cursor_item is None:
            self._cursor_item = self.canvas.create_image(sx - 4, sy - 4, anchor="nw", image=self._cursor_img, tags="agent_cursor")
        else:
            self.canvas.coords(self._cursor_item, sx - 4, sy - 4)

        def _pulse_ripple(cx: float, cy: float, step: int = 0) -> None:
            self.canvas.delete("agent_ripple")
            if step > 8:
                return
            r = 5 + step * 3.0
            self.canvas.create_oval(
                cx - r, cy - r, cx + r, cy + r,
                outline="#34D399", width=max(1, 3 - step // 4), tags="agent_ripple",
            )
            self.win.after(22, lambda s=step + 1: _pulse_ripple(cx, cy, s))

        total = 6  # snappy ~80ms glide so cursor tip lands right as the click ripple fires!
        def _glide(step: int = 0) -> None:
            t = min(1.0, step / total)
            ease = 1.0 - (1.0 - t) ** 3
            cx = sx + (x - sx) * ease
            cy = sy + (y - sy) * ease
            self._cursor_pos = (cx, cy)
            if self._cursor_item is not None:
                self.canvas.coords(self._cursor_item, cx - 4, cy - 4)
                self.canvas.tag_raise(self._cursor_item)
            if step < total:
                self._cursor_anim_job = self.win.after(12, lambda s=step + 1: _glide(s))
            else:
                self._cursor_anim_job = None
                _pulse_ripple(x, y, 0)

        _glide(0)

        if self._cursor_hide_job:
            try:
                self.win.after_cancel(self._cursor_hide_job)
            except Exception:
                pass
        if auto_hide_ms > 0:
            self._cursor_hide_job = self.win.after(auto_hide_ms, self.hide_cursor)

    def return_cursor(self) -> None:
        """Return the AI cursor after its action finishes, then hide it."""
        if self._cursor_item is None:
            return
        if self._cursor_anim_job:
            try:
                self.win.after_cancel(self._cursor_anim_job)
            except Exception:
                pass
            self._cursor_anim_job = None
        if self._cursor_hide_job:
            try:
                self.win.after_cancel(self._cursor_hide_job)
            except Exception:
                pass
            self._cursor_hide_job = None

        start_x, start_y = self._cursor_pos
        end_x, end_y = self._cursor_origin
        steps = 7

        def _glide_back(step: int = 0) -> None:
            t = min(1.0, step / steps)
            ease = 1.0 - (1.0 - t) ** 3
            cx = start_x + (end_x - start_x) * ease
            cy = start_y + (end_y - start_y) * ease
            self._cursor_pos = (cx, cy)
            if self._cursor_item is not None:
                self.canvas.coords(self._cursor_item, cx - 4, cy - 4)
                self.canvas.tag_raise(self._cursor_item)
            if step < steps:
                self._cursor_anim_job = self.win.after(12, lambda s=step + 1: _glide_back(s))
            else:
                self._cursor_anim_job = None
                self._cursor_pos = (end_x, end_y)
                self._cursor_hide_job = self.win.after(220, self.hide_cursor)

        _glide_back(0)

    def hide_cursor(self) -> None:
        if self._cursor_anim_job:
            try:
                self.win.after_cancel(self._cursor_anim_job)
            except Exception:
                pass
            self._cursor_anim_job = None
        self._cursor_hide_job = None
        self.canvas.delete("agent_cursor")
        self.canvas.delete("agent_ripple")
        self._cursor_item = None
        if not self.ops:
            self.win.withdraw()

    def _to_px(self, x: float, y: float, normalized: bool) -> tuple[float, float]:
        if not normalized:
            return x, y
        px = (max(0.0, min(1000.0, x)) / 1000.0) * max(1, self.screen_w - 1)
        py = (max(0.0, min(1000.0, y)) / 1000.0) * max(1, self.screen_h - 1)
        return px, py

    def draw_strokes_animated(
        self,
        strokes: Sequence[Sequence[tuple[float, float]]],
        *,
        color: str | None = None,
        width: int = 4,
        label: str = "",
        normalized: bool = True,
    ) -> int:
        """Actually DRAW freehand strokes live segment-by-segment with the AI cursor tracing the pen tip."""
        c = color if (color and color.startswith("#") and len(color) == 7) else self.note_color
        w = max(2, min(14, int(width)))
        segments: list[tuple[float, float, float, float]] = []
        last_pt: tuple[float, float] | None = None
        for stroke in strokes:
            pts = [self._to_px(float(p[0]), float(p[1]), normalized) for p in stroke if len(p) >= 2]
            if len(pts) == 1:
                px, py = pts[0]
                segments.append((px, py, px + 1.0, py + 1.0))
                last_pt = (px, py)
                continue
            for i in range(len(pts) - 1):
                x1, y1 = pts[i]
                x2, y2 = pts[i + 1]
                # Subdivide long straight lines so the pen motion looks genuinely hand-drawn
                dist = math.hypot(x2 - x1, y2 - y1)
                steps = max(1, min(18, int(dist / 22)))
                for k in range(steps):
                    t0 = k / steps
                    t1 = (k + 1) / steps
                    sx = x1 + (x2 - x1) * t0
                    sy = y1 + (y2 - y1) * t0
                    ex = x1 + (x2 - x1) * t1
                    ey = y1 + (y2 - y1) * t1
                    segments.append((sx, sy, ex, ey))
                last_pt = (x2, y2)

        if not segments:
            return 0
        self.win.deiconify()
        self.win.lift()
        self.ops.append(DrawOp(kind="stroke", args=(len(strokes),), text=label, color=c, width=w))

        queue_list = getattr(self, "_draw_queue", [])
        for seg in segments:
            queue_list.append((seg, c, w))
        self._draw_queue = queue_list

        if label and last_pt is not None:
            self._draw_label(last_pt[0] + 12, last_pt[1] + 12, label, c)

        if getattr(self, "_draw_anim_job", None) is None:
            self._step_draw_anim()
        return len(segments)

    def _step_draw_anim(self) -> None:
        if not self.win.winfo_exists():
            self._draw_anim_job = None
            return
        q = getattr(self, "_draw_queue", [])
        if not q:
            self._draw_anim_job = None
            return
        # Draw 2 tiny segments per tick (~60fps) for crisp fluid hand-drawn feel
        for _ in range(min(2, len(q))):
            (x1, y1, x2, y2), c, w = q.pop(0)
            self.canvas.create_line(
                x1, y1, x2, y2,
                fill=c, width=w, capstyle="round", joinstyle="round", tags="live_draw",
            )
            if self._cursor_item is None:
                self._cursor_item = self.canvas.create_image(
                    x2 - 4, y2 - 4, anchor="nw", image=self._cursor_img, tags="agent_cursor"
                )
            else:
                self.canvas.coords(self._cursor_item, x2 - 4, y2 - 4)
                self.canvas.tag_raise(self._cursor_item)
        if q:
            self._draw_anim_job = self.win.after(14, self._step_draw_anim)
        else:
            self._draw_anim_job = None
            if self._cursor_hide_job:
                try:
                    self.win.after_cancel(self._cursor_hide_job)
                except Exception:
                    pass
            self._cursor_hide_job = self.win.after(900, self.hide_cursor)

    def _rounded_rect_pts(self, x0: float, y0: float, x1: float, y1: float, r: float = 12.0) -> list[float]:
        r = max(2.0, min(r, abs(x1 - x0) / 2.0, abs(y1 - y0) / 2.0))
        return [
            x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
            x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
            x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
        ]

    def apply(self, ops: Sequence[DrawOp], note_color: str | None = None, *, normalized: bool = True) -> int:
        if note_color:
            self.set_note_color(note_color)
        drawn = 0
        for op in ops:
            if op.kind == "clear":
                self.clear()
                continue
            self.win.deiconify()
            self.win.lift()
            c = op.color if (op.color and op.color.startswith("#") and len(op.color) == 7) else self.note_color
            if op.kind == "stroke" and op.args:
                self.draw_strokes_animated(op.args, color=c, width=op.width, label=op.text, normalized=normalized)
                drawn += 1
            elif op.kind == "arrow" and len(op.args) == 4:
                x1, y1, x2, y2 = op.args
                if normalized:
                    x1, y1 = self._to_px(x1, y1, True)
                    x2, y2 = self._to_px(x2, y2, True)
                    if y2 < 45 and y1 < y2:
                        y1 = min(self.screen_h - 20, y2 + 90)
                # Subtle dark contrast outline so arrows pop on BOTH light & dark wallpapers.
                self.canvas.create_line(
                    x1, y1, x2, y2,
                    fill="#0F172A", width=8, capstyle="round", arrow=tk.LAST, arrowshape=(18, 22, 9), tags="live_draw",
                )
                self.canvas.create_line(
                    x1, y1, x2, y2,
                    fill=c, width=4, capstyle="round", arrow=tk.LAST, arrowshape=(16, 20, 7), tags="live_draw",
                )
                if op.text:
                    label_y = y1 + 10 if y1 < 42 else y1 - 36
                    self._draw_label(x1, label_y, op.text, c)
                self.ops.append(op)
                drawn += 1
            elif op.kind == "circle" and len(op.args) == 3:
                x, y, r = op.args
                px, py = self._to_px(x, y, normalized)
                pr = (r / 1000.0) * min(self.screen_w, self.screen_h) if normalized else r
                pr = max(14.0, pr)
                # Animate circle as a smooth 40-point hand-drawn ring with clean label.
                ring = [
                    (px + pr * math.cos(2 * math.pi * i / 40), py + pr * math.sin(2 * math.pi * i / 40))
                    for i in range(41)
                ]
                self.draw_strokes_animated([ring], color=c, width=4, label=op.text, normalized=False)
                drawn += 1
            elif op.kind == "box" and len(op.args) == 4:
                x, y, w, h = op.args
                px, py = self._to_px(x, y, normalized)
                pw = (w / 1000.0) * self.screen_w if normalized else w
                ph = (h / 1000.0) * self.screen_h if normalized else h
                pts = self._rounded_rect_pts(px, py, px + pw, py + ph, r=10.0)
                self.canvas.create_line(
                    pts + pts[:2], smooth=True, fill="#0F172A", width=8, capstyle="round", joinstyle="round", tags="live_draw",
                )
                self.canvas.create_line(
                    pts + pts[:2], smooth=True, fill=c, width=4, capstyle="round", joinstyle="round", tags="live_draw",
                )
                if op.text:
                    label_y = py + ph + 10 if (py < 48) else (py - 38)
                    self._draw_label(px, label_y, op.text, c)
                self.ops.append(op)
                drawn += 1
            elif op.kind == "note" and len(op.args) == 2 and op.text:
                x, y = op.args
                px, py = self._to_px(x, y, normalized)
                self._draw_label(px, py, op.text, c)
                self.ops.append(op)
                drawn += 1
        return drawn

    def _draw_label(self, x: float, y: float, text: str, color: str) -> None:
        lx = max(14.0, min(self.screen_w - 280.0, x))
        ly = max(14.0, min(self.screen_h - 60.0, y))
        tid = self.canvas.create_text(
            lx, ly, text=text, fill="#F8FAFC", font=("Segoe UI", 11, "bold"),
            anchor="nw", width=260, tags="live_draw",
        )
        bbox = self.canvas.bbox(tid)
        if bbox:
            pad_x, pad_y = 11, 6
            x0, y0 = bbox[0] - pad_x, bbox[1] - pad_y
            x1, y1 = bbox[2] + pad_x, bbox[3] + pad_y
            pts = self._rounded_rect_pts(x0, y0, x1, y1, r=10.0)
            pill = self.canvas.create_polygon(
                pts, smooth=True, fill="#0F172A", outline=color, width=2, tags="live_draw",
            )
            # Small glowing color dot indicator on the left edge inside the pill
            self.canvas.tag_lower(pill, tid)

    def show_number_labels(self, targets: Sequence) -> None:
        """Draw crisp mint-green numbered badges on top of clickable UI elements."""
        self.hide_number_labels()
        if not targets:
            return
        self.win.deiconify()
        self.win.lift()
        for t in targets:
            px, py = self._to_px(float(t.x), float(t.y), True)
            num_txt = str(int(t.number))
            w = 24 if len(num_txt) == 1 else 30
            h = 20
            x0, y0 = max(2.0, px - w / 2), max(2.0, py - h / 2)
            x1, y1 = min(self.screen_w - 2.0, x0 + w), min(self.screen_h - 2.0, y0 + h)
            r = 8
            pts = [
                x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
                x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
                x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
            ]
            self.canvas.create_polygon(
                pts, smooth=True, fill="#0D9488", outline="#ECFDF5", width=1.5, tags="number_labels"
            )
            self.canvas.create_text(
                (x0 + x1) / 2, (y0 + y1) / 2,
                text=num_txt, fill="#FFFFFF", font=("Segoe UI", 9, "bold"), tags="number_labels",
            )

    def hide_number_labels(self) -> None:
        self.canvas.delete("number_labels")
        if not self.ops and self._cursor_item is None:
            self.win.withdraw()

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass
