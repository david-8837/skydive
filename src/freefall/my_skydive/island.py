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

        # Small checklist panel shown only while the AI works through a
        # multi-step request. It stays separate from the cursor overlay.
        self._checklist_win = tk.Toplevel(master)
        self._checklist_win.overrideredirect(True)
        self._checklist_win.attributes("-topmost", True)
        self._checklist_win.configure(bg="#34D399")
        self._checklist_frame = tk.Frame(
            self._checklist_win, bg="#CCFBF1", padx=14, pady=10,
            highlightthickness=1, highlightbackground="#34D399",
        )
        self._checklist_frame.pack(fill="both", expand=True)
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

    def _position_checklist(self) -> None:
        if self._checklist_visible:
            self._checklist_win.geometry(f"+{self._win_x + 30}+{self._win_y + 166}")

    def set_checklist(self, payload: dict) -> None:
        """Show task progress without exposing internal target numbers."""
        if self._checklist_hide_job:
            try:
                self.win.after_cancel(self._checklist_hide_job)
            except Exception:
                pass
            self._checklist_hide_job = None
        for child in self._checklist_frame.winfo_children():
            child.destroy()

        tasks = [str(t)[:90] for t in payload.get("tasks", [])[:8]]
        completed = {int(i) for i in payload.get("completed", []) if isinstance(i, int)}
        active = int(payload.get("active", -1))
        state = str(payload.get("state", "running"))
        header = "Task checklist"
        header_icon, header_color = "●", "#047857"
        if state == "done":
            header = "All steps complete"
            header_icon, header_color = "✓", "#059669"
        elif state == "failed":
            header = "Task paused"
            header_icon, header_color = "!", "#B91C1C"
        completed_count = sum(1 for i in range(len(tasks)) if i in completed)
        head = tk.Frame(self._checklist_frame, bg="#CCFBF1")
        head.pack(fill="x", pady=(0, 5))
        tk.Label(
            head, text=header_icon, bg="#CCFBF1", fg=header_color, font=("Segoe UI", 12, "bold")
        ).pack(side="left", padx=(0, 8))
        tk.Label(
            head, text=header, bg="#CCFBF1", fg="#0F172A",
            font=("Segoe UI", 10, "bold"), anchor="w",
        ).pack(side="left", fill="x", expand=True)
        tk.Label(
            head, text=f"{completed_count}/{len(tasks)}", bg="#CCFBF1", fg="#3F6259",
            font=("Segoe UI", 8, "bold"),
        ).pack(side="right")

        progress = tk.Canvas(self._checklist_frame, height=4, bg="#A7F3D0", bd=0, highlightthickness=0)
        progress.pack(fill="x", pady=(0, 7))
        fill_width = int(330 * completed_count / max(1, len(tasks)))
        if fill_width:
            progress.create_rectangle(0, 0, fill_width, 4, fill="#10B981", outline="")

        for index, task in enumerate(tasks):
            if index in completed:
                icon, color, row_bg, text_color = "✓", "#059669", "#CCFBF1", "#334155"
            elif index == active and state == "running":
                icon, color, row_bg, text_color = "●", "#047857", "#A7F3D0", "#0F172A"
            elif index == active and state == "failed":
                icon, color, row_bg, text_color = "!", "#B91C1C", "#FECACA", "#450A0A"
            else:
                icon, color, row_bg, text_color = "○", "#64748B", "#CCFBF1", "#334155"
            row = tk.Frame(self._checklist_frame, bg=row_bg, padx=7, pady=4)
            row.pack(fill="x", pady=1)
            tk.Label(row, text=icon, bg=row_bg, fg=color, width=2, anchor="w", font=("Segoe UI", 10, "bold")).pack(side="left")
            tk.Label(row, text=task, bg=row_bg, fg=text_color, anchor="w", justify="left", wraplength=310, font=("Segoe UI", 9)).pack(side="left", fill="x", expand=True)

        if state == "failed" and payload.get("message"):
            tk.Label(
                self._checklist_frame, text=str(payload["message"])[:120],
                bg="#CCFBF1", fg="#B91C1C", anchor="w", justify="left",
                wraplength=310, font=("Segoe UI", 8),
            ).pack(fill="x", pady=(5, 0))

        self._checklist_visible = True
        self._position_checklist()
        self._checklist_win.update_idletasks()
        self._checklist_win.geometry(
            f"360x{self._checklist_frame.winfo_reqheight() + 2}+{self._win_x + 30}+{self._win_y + 166}"
        )
        self._checklist_win.deiconify()
        self._checklist_win.lift()
        self._checklist_win.attributes("-topmost", True)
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
