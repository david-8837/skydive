"""Skydive-style single liquid-morphing Dynamic Island for Windows.

Rendered with TRUE per-pixel alpha via Win32 UpdateLayeredWindow (AC_SRC_ALPHA)
so the rounded capsule outline, Stop circle, and glowing cloud-cursor logo are
100% silky-smooth anti-aliased on EVERY background (dark, white, or wallpaper) —
with zero jagged edges and zero black halos.
"""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFilter, ImageFont

LOGO_PATH = Path(__file__).parent / "assets" / "logo.png"

PILL_FILL = (204, 251, 241, 246)          # soft frosted mint
PILL_FILL_PAUSED = (254, 243, 199, 246)   # soft amber when paused
PILL_BORDER = (52, 211, 153, 210)         # smooth subtle mint hairline
PILL_BORDER_PAUSED = (245, 158, 11, 210)
PILL_TEXT_RGBA = (15, 23, 42, 255)
ACCENT_HEX = "#10B981"

COMPACT_W = 196
COMPACT_H = 44
MAX_EXPANDED_W = 480
PAD_LEFT = 22
STOP_ZONE = 92  # room for circular Mic Mute + Stop buttons on the right


def _load_font(size_px: int, bold: bool = True):
    candidates = ("segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")
    for name in candidates:
        try:
            return ImageFont.truetype(name, size_px)
        except Exception:
            pass
    return ImageFont.load_default()


# --- Win32 UpdateLayeredWindow (true 256-level per-pixel alpha) ---
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_ULW_ALPHA = 0x00000002
_AC_SRC_OVER = 0x00
_AC_SRC_ALPHA = 0x01
_DIB_RGB_COLORS = 0


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


def _enable_layered(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, style | _WS_EX_LAYERED)


def _update_layered_rgba(hwnd: int, rgba_img: Image.Image, win_x: int, win_y: int) -> None:
    """Blit a PIL RGBA image onto a Win32 layered window with premultiplied per-pixel alpha."""
    if sys.platform != "win32" or not hwnd:
        return
    w, h = rgba_img.size
    # Convert RGBA -> premultiplied BGRA (required by AC_SRC_ALPHA)
    raw = rgba_img.convert("RGBA").tobytes("raw", "BGRA")
    buf = bytearray(raw)
    # Fast premultiply only for semi-transparent pixels
    for i in range(0, len(buf), 4):
        a = buf[i + 3]
        if a == 255:
            continue
        if a == 0:
            buf[i] = 0
            buf[i + 1] = 0
            buf[i + 2] = 0
        else:
            buf[i] = (buf[i] * a + 127) // 255
            buf[i + 1] = (buf[i + 1] * a + 127) // 255
            buf[i + 2] = (buf[i + 2] * a + 127) // 255

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    screen_dc = user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bmi = _BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bmi.biWidth = w
    bmi.biHeight = -h  # top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0

    bits = ctypes.c_void_p()
    hbitmap = gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), _DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
    if hbitmap and bits.value:
        ctypes.memmove(bits.value, bytes(buf), len(buf))
        old_bmp = gdi32.SelectObject(mem_dc, hbitmap)
        pt_dst = _POINT(int(win_x), int(win_y))
        size = _SIZE(w, h)
        pt_src = _POINT(0, 0)
        blend = _BLENDFUNCTION(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(
            hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(size),
            mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), _ULW_ALPHA,
        )
        gdi32.SelectObject(mem_dc, old_bmp)
        gdi32.DeleteObject(hbitmap)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(0, screen_dc)


def _wrap_text(text: str, font, max_text_w: int) -> tuple[list[str], int, int]:
    dummy = Image.new("RGBA", (10, 10))
    dd = ImageDraw.Draw(dummy)
    words = (text or "").split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        bb = dd.textbbox((0, 0), trial, font=font)
        if bb[2] - bb[0] <= max_text_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:3]
    widths = [dd.textbbox((0, 0), ln, font=font)[2] - dd.textbbox((0, 0), ln, font=font)[0] for ln in lines]
    max_w = max(widths) if widths else 60
    line_h = 19
    return lines, max_w, len(lines) * line_h


def _render_morph_pill(width: int, height: int, *, paused: bool = False, muted: bool = False) -> Image.Image:
    """Render a silky 4x supersampled rounded capsule with Mic Mute + Stop circles."""
    scale = 4
    w = max(80, int(width))
    h = max(36, int(height))
    W, H = w * scale, h * scale
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    fill = PILL_FILL_PAUSED if paused else PILL_FILL
    border = PILL_BORDER_PAUSED if paused else PILL_BORDER
    radius = min((H // 2) - 4, 24 * scale)
    d.rounded_rectangle(
        (2, 2, W - 3, H - 3),
        radius=radius,
        fill=fill,
        outline=border,
        width=max(2, int(1.2 * scale)),
    )

    btn_d = 30 * scale
    by1 = (H - btn_d) // 2

    # 1) Circular black Stop button on the right edge
    sx1 = W - btn_d - 7 * scale
    d.ellipse((sx1, by1, sx1 + btn_d, by1 + btn_d), fill=(15, 15, 18, 255))
    sq = int(btn_d * 0.36)
    qx1 = sx1 + (btn_d - sq) // 2
    qy1 = by1 + (btn_d - sq) // 2
    d.rounded_rectangle(
        (qx1, qy1, qx1 + sq, qy1 + sq),
        radius=max(3, sq // 4),
        fill=(255, 255, 255, 255),
    )

    # 2) Circular one-tap Mic Mute button immediately left of Stop
    mx1 = sx1 - btn_d - 6 * scale
    mcx = mx1 + btn_d // 2
    mcy = by1 + btn_d // 2
    mic_bg = (239, 68, 68, 255) if muted else (38, 42, 48, 235)
    d.ellipse((mx1, by1, mx1 + btn_d, by1 + btn_d), fill=mic_bg)
    # Crisp vector mic capsule
    d.rounded_rectangle(
        (mcx - 3 * scale, mcy - 7 * scale, mcx + 3 * scale, mcy + 1 * scale),
        radius=3 * scale,
        fill=(255, 255, 255, 255),
    )
    # U-cradle arc & stand
    d.arc((mcx - 6 * scale, mcy - 4 * scale, mcx + 6 * scale, mcy + 5 * scale), start=0, end=180, fill=(255, 255, 255, 255), width=max(2, int(1.6 * scale)))
    d.line((mcx, mcy + 5 * scale, mcx, mcy + 8 * scale), fill=(255, 255, 255, 255), width=max(2, int(1.6 * scale)))
    d.line((mcx - 4 * scale, mcy + 8 * scale, mcx + 4 * scale, mcy + 8 * scale), fill=(255, 255, 255, 255), width=max(2, int(1.6 * scale)))
    if muted:
        # Crisp diagonal slash when muted
        d.line((mcx - 7 * scale, mcy - 7 * scale, mcx + 7 * scale, mcy + 7 * scale), fill=(255, 255, 255, 255), width=max(3, int(2.2 * scale)))

    return img.resize((w, h), Image.Resampling.LANCZOS)


class DynamicIsland:
    """Single liquid-morphing Dynamic Island with true per-pixel alpha & spring physics."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_toggle_pause: Callable[[], None],
        on_stop: Callable[[], None],
        on_open_settings: Callable[[], None],
        on_send_text: Callable[[str], None],
        on_toggle_mute: Callable[[], None] | None = None,
        muted: bool = False,
    ):
        self.on_toggle_pause = on_toggle_pause
        self.on_stop = on_stop
        self.on_open_settings = on_open_settings
        self.on_send_text = on_send_text
        self.on_toggle_mute = on_toggle_mute
        self._muted = bool(muted)

        self.win = tk.Toplevel(master)
        self.win.title("My Skydive Island")
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)

        self._w = 520
        self._h = 160
        sw = self.win.winfo_screenwidth()
        self._win_x = max(0, (sw - self._w) // 2)
        self._win_y = 14
        self.win.geometry(f"{self._w}x{self._h}+{self._win_x}+{self._win_y}")
        self.win.update_idletasks()
        self._hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        _enable_layered(self._hwnd)

        self.cx = self._w // 2
        self._pill_top = 62

        # Spring physics state
        self._cur_w = float(COMPACT_W)
        self._cur_h = float(COMPACT_H)
        self._vel_w = 0.0
        self._vel_h = 0.0
        self._target_w = float(COMPACT_W)
        self._target_h = float(COMPACT_H)
        self._last_pill_key = (0, 0, False, False)
        self._cached_pill: Image.Image | None = None

        self._display_text = "Listening"
        self._status = "Listening"
        self._paused = False
        self._showing_reply = False
        self._reply_lines: list[str] = ["Listening"]
        self._drag_origin = (0, 0)
        self._drag_moved = False
        self._anim_job = None
        self._reply_hide_job = None
        self._input_visible = False

        self._font_status = _load_font(15, bold=True)
        self._font_reply = _load_font(14, bold=True)

        # Full smooth-alpha glowing mint-green cloud-cursor logo (ZERO cutoff clipping!)
        self._logo_pil: Image.Image | None = None
        self._logo_glow: Image.Image | None = None
        if LOGO_PATH.exists():
            try:
                self._logo_pil = Image.open(LOGO_PATH).convert("RGBA").resize((76, 76), Image.Resampling.LANCZOS)
                glow = Image.new("RGBA", (84, 84), (0, 0, 0, 0))
                glow_draw = ImageDraw.Draw(glow)
                glow_draw.ellipse((14, 14, 70, 70), fill=(52, 211, 153, 34))
                self._logo_glow = glow.filter(ImageFilter.GaussianBlur(12))
            except Exception:
                self._logo_pil = None
                self._logo_glow = None

        # Hit-test bindings directly on the layered window
        self.win.bind("<ButtonPress-1>", self._on_press)
        self.win.bind("<B1-Motion>", self._on_drag)
        self.win.bind("<ButtonRelease-1>", self._on_release)
        self.win.bind("<Button-3>", lambda _e: self.on_open_settings())

        # Companion dark rounded inline text input popup (toggled by Ctrl+Space)
        self._input_win = tk.Toplevel(master)
        self._input_win.overrideredirect(True)
        self._input_win.attributes("-topmost", True)
        self._input_win.configure(bg="#0F172A")
        frame = tk.Frame(self._input_win, bg="#0F172A", padx=8, pady=6)
        frame.pack()
        self.entry = tk.Entry(
            frame, bg="#1E293B", fg="#FFFFFF", insertbackground="#FFFFFF",
            relief="flat", font=("Segoe UI", 10), width=32
        )
        self.entry.pack(side="left", ipady=3, padx=(0, 6))
        self.entry.bind("<Return>", self._submit_text)
        self.entry.bind("<Escape>", lambda _e: self.toggle_input())
        tk.Button(
            frame, text="Send", command=self._submit_text,
            bg=ACCENT_HEX, fg="#FFFFFF", relief="flat", padx=12, pady=2,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left")
        self._input_win.withdraw()

        # Smooth per-pixel alpha checklist card matching the Dynamic Island capsule.
        self._checklist_win = tk.Toplevel(master)
        self._checklist_win.overrideredirect(True)
        self._checklist_win.attributes("-topmost", True)
        self._checklist_win.geometry("360x120+0+0")
        self._checklist_win.update_idletasks()
        self._checklist_hwnd = (
            ctypes.windll.user32.GetParent(self._checklist_win.winfo_id())
            or self._checklist_win.winfo_id()
        )
        _enable_layered(self._checklist_hwnd)
        self._checklist_img: Image.Image | None = None
        self._checklist_size = (360, 120)
        self._checklist_hide_job = None
        self._checklist_visible = False
        self._checklist_win.withdraw()

        self._render_frame()
        self.win.withdraw()

    def _render_frame(self) -> None:
        iw = max(COMPACT_W, int(round(self._cur_w)))
        ih = max(COMPACT_H, int(round(self._cur_h)))
        key = (iw, ih, self._paused, self._muted)
        if key != self._last_pill_key or self._cached_pill is None:
            self._cached_pill = _render_morph_pill(iw, ih, paused=self._paused, muted=self._muted)
            self._last_pill_key = key

        frame = Image.new("RGBA", (self._w, self._h), (0, 0, 0, 0))
        px = self.cx - iw // 2
        py = self._pill_top
        frame.alpha_composite(self._cached_pill, (px, py))

        d = ImageDraw.Draw(frame)
        if self._showing_reply:
            ready = (self._cur_w >= self._target_w - 8) and (self._cur_h >= self._target_h - 4)
            if ready:
                lines = self._reply_lines
                line_h = 19
                total_h = len(lines) * line_h
                ty = py + (ih - total_h) // 2 - 1
                for ln in lines:
                    d.text((px + PAD_LEFT, ty), ln, fill=PILL_TEXT_RGBA, font=self._font_reply)
                    ty += line_h
        else:
            bb = d.textbbox((0, 0), self._display_text, font=self._font_status)
            tw = bb[2] - bb[0]
            th = bb[3] - bb[1]
            # Center inside the left portion (away from Mic Mute + Stop circles)
            avail_w = iw - 78
            tx = px + (avail_w - tw) // 2
            ty = py + (ih - th) // 2 - 2
            d.text((tx, ty), self._display_text, fill=PILL_TEXT_RGBA, font=self._font_status)

        # Keep the logo stationary; the capsule itself still animates its shape.
        if self._logo_pil is not None:
            logo = self._logo_pil
            if self._logo_glow is not None:
                gx = self.cx - self._logo_glow.width // 2
                gy = 42 - self._logo_glow.height // 2
                frame.alpha_composite(self._logo_glow, (gx, max(0, gy)))
            lx = self.cx - logo.width // 2
            ly = 42 - logo.height // 2
            frame.alpha_composite(logo, (lx, max(0, ly)))
        else:
            r = 26
            ly = 42
            d.ellipse((self.cx - r, ly - r, self.cx + r, ly + r), fill=(52, 211, 153, 255))

        _update_layered_rgba(self._hwnd, frame, self._win_x, self._win_y)

    def _animate(self) -> None:
        if not self.win.winfo_exists() or self.win.state() == "withdrawn":
            self._anim_job = None
            return

        dt = 0.016
        stiffness = 190.0
        damping = 18.0

        force_w = (self._target_w - self._cur_w) * stiffness - self._vel_w * damping
        force_h = (self._target_h - self._cur_h) * stiffness - self._vel_h * damping
        self._vel_w += force_w * dt
        self._vel_h += force_h * dt
        self._cur_w += self._vel_w * dt
        self._cur_h += self._vel_h * dt

        if abs(self._target_w - self._cur_w) < 0.4 and abs(self._vel_w) < 1.0:
            self._cur_w = self._target_w
            self._vel_w = 0.0
        if abs(self._target_h - self._cur_h) < 0.4 and abs(self._vel_h) < 1.0:
            self._cur_h = self._target_h
            self._vel_h = 0.0

        self._render_frame()
        self._anim_job = self.win.after(16, self._animate)

    def _on_press(self, event) -> None:
        self._drag_origin = (event.x_root - self._win_x, event.y_root - self._win_y)
        self._drag_moved = False

    def _on_drag(self, event) -> None:
        nx = event.x_root - self._drag_origin[0]
        ny = event.y_root - self._drag_origin[1]
        if abs(nx - self._win_x) > 3 or abs(ny - self._win_y) > 3:
            self._drag_moved = True
        self._win_x = nx
        self._win_y = ny
        self._render_frame()
        if self._input_visible:
            self._reposition_input()
        if self._checklist_visible:
            self._position_checklist()

    def _on_release(self, event) -> None:
        if self._drag_moved:
            return
        local_x = event.x_root - self._win_x
        local_y = event.y_root - self._win_y
        pill_right = self.cx + int(self._cur_w) // 2
        pill_left = self.cx - int(self._cur_w) // 2
        pill_top = self._pill_top
        pill_bot = self._pill_top + int(self._cur_h)
        if pill_top <= local_y <= pill_bot:
            if (pill_right - 40) <= local_x <= pill_right:
                self.on_stop()
            elif (pill_right - 78) <= local_x < (pill_right - 40):
                if self.on_toggle_mute:
                    self.on_toggle_mute()
            elif pill_left <= local_x < (pill_right - 78):
                self.on_toggle_pause()

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self._render_frame()

    def show(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)
        self._render_frame()
        if self._anim_job is None:
            self._animate()

    def hide(self) -> None:
        if self._anim_job:
            try:
                self.win.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        if self._input_visible:
            self._input_visible = False
            self._input_win.withdraw()
        self.hide_checklist()
        self.win.withdraw()

    def set_status(self, status: str) -> None:
        display = "Working" if status.startswith("Doing:") else status
        self._status = display
        self._paused = display == "Paused"
        if not self._showing_reply or self._paused:
            self._showing_reply = False
            self._display_text = display
            self._target_w = float(COMPACT_W)
            self._target_h = float(COMPACT_H)

    def _checklist_origin(self) -> tuple[int, int]:
        cw, _ch = self._checklist_size
        x = self._win_x + self.cx - cw // 2
        pill_bottom = self._win_y + self._pill_top + int(round(max(self._cur_h, self._target_h)))
        y = pill_bottom + 10
        return x, y

    def _position_checklist(self) -> None:
        if self._checklist_visible and self._checklist_img is not None:
            cx, cy = self._checklist_origin()
            _update_layered_rgba(self._checklist_hwnd, self._checklist_img, cx, cy)

    def _render_checklist_image(self, payload: dict) -> Image.Image:
        """Render a silky 3x supersampled rounded mint capsule matching the island."""
        scale = 3
        pad_shadow = 10
        card_w = 344
        inner_pad_x = 18
        inner_pad_y = 14
        row_gap = 4
        max_text_w = card_w - inner_pad_x * 2 - 34

        tasks = [str(t)[:90] for t in payload.get("tasks", [])[:8]]
        completed = {int(i) for i in payload.get("completed", []) if isinstance(i, int)}
        active = int(payload.get("active", -1))
        state = str(payload.get("state", "running"))
        message = str(payload.get("message", "")).strip()[:120]

        header = "Task checklist"
        header_accent = (4, 120, 87, 255)
        if state == "done":
            header = "All steps complete"
            header_accent = (5, 150, 105, 255)
        elif state == "failed":
            header = "Task paused"
            header_accent = (220, 38, 38, 255)
        completed_count = sum(1 for i in range(len(tasks)) if i in completed)

        # Measure wrapped rows at 1x first so height fits tightly with zero clipping.
        font_head = _load_font(14 * scale, bold=True)
        font_count = _load_font(11 * scale, bold=True)
        font_task = _load_font(12 * scale, bold=False)
        font_task_bold = _load_font(12 * scale, bold=True)
        font_msg = _load_font(11 * scale, bold=False)

        dummy = Image.new("RGBA", (10, 10))
        dd = ImageDraw.Draw(dummy)

        def _wrap_scaled(text: str, fnt, max_px: int) -> list[str]:
            words = (text or "").split()
            lines: list[str] = []
            cur = ""
            for word in words:
                trial = f"{cur} {word}".strip()
                bb = dd.textbbox((0, 0), trial, font=fnt)
                if (bb[2] - bb[0]) <= max_px * scale or not cur:
                    cur = trial
                else:
                    lines.append(cur)
                    cur = word
            if cur:
                lines.append(cur)
            return lines[:2] or [""]

        measured_rows: list[tuple[int, list[str], int]] = []
        for idx, task in enumerate(tasks):
            is_active = (idx == active and state in ("running", "failed"))
            fnt = font_task_bold if is_active else font_task
            lines = _wrap_scaled(task, fnt, max_text_w)
            rh = max(30, len(lines) * 16 + 12)
            measured_rows.append((idx, lines, rh))

        msg_lines: list[str] = []
        msg_h = 0
        if state == "failed" and message:
            msg_lines = _wrap_scaled(message, font_msg, card_w - inner_pad_x * 2)
            msg_h = len(msg_lines) * 14 + 8

        head_h = 22
        bar_gap_top = 9
        bar_h = 5
        bar_gap_bot = 11
        rows_h = sum(rh for _i, _l, rh in measured_rows) + max(0, len(measured_rows) - 1) * row_gap
        card_h = inner_pad_y + head_h + bar_gap_top + bar_h + bar_gap_bot + rows_h + msg_h + inner_pad_y

        out_w = card_w + pad_shadow * 2
        out_h = card_h + pad_shadow * 2
        W, H = out_w * scale, out_h * scale
        ox, oy = pad_shadow * scale, pad_shadow * scale
        cw_s, ch_s = card_w * scale, card_h * scale
        radius = 22 * scale

        # Soft ambient drop shadow (separate blurred layer)
        shadow = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle(
            (pad_shadow, pad_shadow + 2, pad_shadow + card_w - 1, pad_shadow + card_h + 1),
            radius=22,
            fill=(0, 0, 0, 58),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(6))

        # High-res 3x supersampled card body (RGBA mode blends translucent tints properly)
        hi = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(hi, "RGBA")

        fill = (254, 242, 242, 246) if state == "failed" else PILL_FILL
        border = (248, 113, 113, 195) if state == "failed" else PILL_BORDER
        d.rounded_rectangle(
            (ox, oy, ox + cw_s - 1, oy + ch_s - 1),
            radius=radius,
            fill=fill,
            outline=border,
            width=max(2, int(1.2 * scale)),
        )

        # Header status icon (crisp vector circle / check / dot / exclamation)
        cur_y = oy + inner_pad_y * scale
        ix = ox + (inner_pad_x + 8) * scale
        iy = cur_y + (head_h * scale) // 2
        ir = 8 * scale
        if state == "done":
            d.ellipse((ix - ir, iy - ir, ix + ir, iy + ir), fill=header_accent)
            d.line(
                [(ix - 4 * scale, iy), (ix - 1 * scale, iy + 3 * scale), (ix + 4 * scale, iy - 3 * scale)],
                fill=(255, 255, 255, 255),
                width=max(2, int(1.9 * scale)),
                joint="curve",
            )
        elif state == "failed":
            d.ellipse((ix - ir, iy - ir, ix + ir, iy + ir), fill=header_accent)
            d.line((ix, iy - 4 * scale, ix, iy + 1 * scale), fill=(255, 255, 255, 255), width=max(2, int(2.0 * scale)))
            d.ellipse((ix - 1.2 * scale, iy + 2.8 * scale, ix + 1.2 * scale, iy + 5.2 * scale), fill=(255, 255, 255, 255))
        else:
            d.ellipse((ix - ir, iy - ir, ix + ir, iy + ir), fill=(167, 243, 208, 255))
            dot_r = 4 * scale
            d.ellipse((ix - dot_r, iy - dot_r, ix + dot_r, iy + dot_r), fill=header_accent)

        # Header title
        title_x = ox + (inner_pad_x + 24) * scale
        tbb = d.textbbox((0, 0), header, font=font_head)
        d.text((title_x, iy - (tbb[3] - tbb[1]) // 2 - scale), header, fill=PILL_TEXT_RGBA, font=font_head)

        # Neat rounded pill counter badge (e.g. "1/4")
        count_txt = f"{completed_count}/{len(tasks)}"
        cbb = d.textbbox((0, 0), count_txt, font=font_count)
        ctw = cbb[2] - cbb[0]
        cth = cbb[3] - cbb[1]
        badge_w = ctw + 14 * scale
        badge_h = 18 * scale
        bx2 = ox + (card_w - inner_pad_x) * scale
        bx1 = bx2 - badge_w
        by1 = iy - badge_h // 2
        badge_fill = (254, 202, 202, 255) if state == "failed" else (167, 243, 208, 255)
        badge_fg = (153, 27, 27, 255) if state == "failed" else (6, 95, 70, 255)
        d.rounded_rectangle((bx1, by1, bx2, by1 + badge_h), radius=badge_h // 2, fill=badge_fill)
        d.text(
            (bx1 + (badge_w - ctw) // 2, by1 + (badge_h - cth) // 2 - scale),
            count_txt,
            fill=badge_fg,
            font=font_count,
        )

        # Rounded pill progress bar
        cur_y += (head_h + bar_gap_top) * scale
        bar_x1 = ox + inner_pad_x * scale
        bar_x2 = ox + (card_w - inner_pad_x) * scale
        bar_h_s = bar_h * scale
        track_fill = (254, 202, 202, 255) if state == "failed" else (167, 243, 208, 255)
        bar_fill = (220, 38, 38, 255) if state == "failed" else (16, 185, 129, 255)
        d.rounded_rectangle((bar_x1, cur_y, bar_x2, cur_y + bar_h_s), radius=bar_h_s // 2, fill=track_fill)
        if completed_count > 0 and tasks:
            frac = min(1.0, completed_count / len(tasks))
            fw = max(bar_h_s, int((bar_x2 - bar_x1) * frac))
            d.rounded_rectangle((bar_x1, cur_y, bar_x1 + fw, cur_y + bar_h_s), radius=bar_h_s // 2, fill=bar_fill)

        # Step rows
        cur_y += (bar_h + bar_gap_bot) * scale
        for idx, lines, rh in measured_rows:
            rh_s = rh * scale
            rx1 = ox + (inner_pad_x - 6) * scale
            rx2 = ox + (card_w - inner_pad_x + 6) * scale
            is_done = idx in completed
            is_active = (idx == active and state in ("running", "failed"))

            if is_active:
                row_fill = (254, 226, 226, 255) if state == "failed" else (167, 243, 208, 255)
                row_border = (248, 113, 113, 255) if state == "failed" else (110, 231, 183, 255)
                d.rounded_rectangle(
                    (rx1, cur_y, rx2, cur_y + rh_s),
                    radius=12 * scale,
                    fill=row_fill,
                    outline=row_border,
                    width=max(1, scale),
                )

            mid_y = cur_y + rh_s // 2
            cx_i = rx1 + 15 * scale
            r_i = 7 * scale
            if is_done:
                d.ellipse((cx_i - r_i, mid_y - r_i, cx_i + r_i, mid_y + r_i), fill=(16, 185, 129, 255))
                d.line(
                    [
                        (cx_i - 3.4 * scale, mid_y + 0.2 * scale),
                        (cx_i - 0.8 * scale, mid_y + 2.8 * scale),
                        (cx_i + 3.6 * scale, mid_y - 2.6 * scale),
                    ],
                    fill=(255, 255, 255, 255),
                    width=max(2, int(1.8 * scale)),
                    joint="curve",
                )
                txt_fill = (71, 85, 105, 255)
                fnt = font_task
            elif is_active and state == "running":
                d.ellipse((cx_i - r_i, mid_y - r_i, cx_i + r_i, mid_y + r_i), fill=(110, 231, 183, 255))
                dr = 3.5 * scale
                d.ellipse((cx_i - dr, mid_y - dr, cx_i + dr, mid_y + dr), fill=(4, 120, 87, 255))
                txt_fill = PILL_TEXT_RGBA
                fnt = font_task_bold
            elif is_active and state == "failed":
                d.ellipse((cx_i - r_i, mid_y - r_i, cx_i + r_i, mid_y + r_i), fill=(220, 38, 38, 255))
                d.line((cx_i, mid_y - 3.5 * scale, cx_i, mid_y + 1 * scale), fill=(255, 255, 255, 255), width=max(2, int(1.8 * scale)))
                d.ellipse((cx_i - 1.1 * scale, mid_y + 2.4 * scale, cx_i + 1.1 * scale, mid_y + 4.4 * scale), fill=(255, 255, 255, 255))
                txt_fill = (127, 29, 29, 255)
                fnt = font_task_bold
            else:
                d.ellipse(
                    (cx_i - r_i + scale, mid_y - r_i + scale, cx_i + r_i - scale, mid_y + r_i - scale),
                    outline=(100, 116, 139, 255),
                    width=max(1, int(1.4 * scale)),
                )
                txt_fill = (71, 85, 105, 255)
                fnt = font_task

            text_x = rx1 + 30 * scale
            line_h_s = 16 * scale
            total_th = len(lines) * line_h_s
            ty = mid_y - total_th // 2 - scale
            for ln in lines:
                d.text((text_x, ty), ln, fill=txt_fill, font=fnt)
                ty += line_h_s

            cur_y += rh_s + row_gap * scale

        if msg_lines:
            cur_y += 2 * scale
            for ln in msg_lines:
                d.text((ox + inner_pad_x * scale, cur_y), ln, fill=(185, 28, 28, 255), font=font_msg)
                cur_y += 14 * scale

        crisp = hi.resize((out_w, out_h), Image.Resampling.LANCZOS)
        shadow.alpha_composite(crisp, (0, 0))
        return shadow

    def set_checklist(self, payload: dict) -> None:
        """Show task progress as a smooth floating capsule matching the island."""
        if self._checklist_hide_job:
            try:
                self.win.after_cancel(self._checklist_hide_job)
            except Exception:
                pass
            self._checklist_hide_job = None

        img = self._render_checklist_image(payload)
        self._checklist_img = img
        self._checklist_size = img.size
        self._checklist_visible = True
        cx, cy = self._checklist_origin()
        self._checklist_win.geometry(f"{img.width}x{img.height}+{cx}+{cy}")
        self._checklist_win.deiconify()
        self._checklist_win.lift()
        self._checklist_win.attributes("-topmost", True)
        _update_layered_rgba(self._checklist_hwnd, img, cx, cy)

        state = str(payload.get("state", "running"))
        if state in {"done", "failed"}:
            delay = 6000 if state == "failed" else 4000
            self._checklist_hide_job = self.win.after(delay, self.hide_checklist)

    def hide_checklist(self) -> None:
        if self._checklist_hide_job:
            try:
                self.win.after_cancel(self._checklist_hide_job)
            except Exception:
                pass
            self._checklist_hide_job = None
        self._checklist_visible = False
        self._checklist_win.withdraw()

    def show_reply(self, text: str, auto_hide_ms: int = 7000) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        display_text = clean[:180]
        self._showing_reply = True
        self._display_text = display_text

        max_text_w = MAX_EXPANDED_W - PAD_LEFT - STOP_ZONE
        lines, text_w, text_h = _wrap_text(display_text, self._font_reply, max_text_w)
        self._reply_lines = lines
        self._target_w = float(max(COMPACT_W, min(MAX_EXPANDED_W, text_w + PAD_LEFT + STOP_ZONE)))
        self._target_h = float(max(COMPACT_H, text_h + 22))

        if self._reply_hide_job:
            try:
                self.win.after_cancel(self._reply_hide_job)
            except Exception:
                pass
        if auto_hide_ms > 0:
            self._reply_hide_job = self.win.after(auto_hide_ms, self.hide_reply)

    def hide_reply(self) -> None:
        self._reply_hide_job = None
        self._showing_reply = False
        self._display_text = "Paused" if self._paused else (self._status or "Listening")
        self._target_w = float(COMPACT_W)
        self._target_h = float(COMPACT_H)

    def _reposition_input(self) -> None:
        iw = 310
        x = self._win_x + self.cx - iw // 2
        y = self._win_y + self._pill_top + int(self._cur_h) + 10
        self._input_win.geometry(f"+{x}+{y}")

    def toggle_input(self) -> None:
        self.show()
        self._input_visible = not self._input_visible
        if self._input_visible:
            self._reposition_input()
            self._input_win.deiconify()
            self._input_win.lift()
            self.entry.focus_force()
        else:
            self._input_win.withdraw()

    def _submit_text(self, _e=None) -> None:
        txt = self.entry.get().strip()
        if not txt:
            return
        self.entry.delete(0, "end")
        self._input_win.withdraw()
        self._input_visible = False
        self.on_send_text(txt)

    def destroy(self) -> None:
        self.hide()
        try:
            self._input_win.destroy()
        except Exception:
            pass
        try:
            self._checklist_win.destroy()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
