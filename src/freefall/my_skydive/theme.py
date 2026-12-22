"""Shared Muelle/macOS dark theme palette, anti-aliased shape helpers, and Win32 utilities."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk

from PIL import Image, ImageDraw

# Exact Muelle / macOS System Settings dark palette (Apple Blue accent)
SIDEBAR_BG = "#28282B"
CONTENT_BG = "#1E1E20"
CARD_BG = "#2B2B2E"
CARD_SELECTED_BG = "#1F2D3D"
INPUT_BG = "#3A3A3E"
DIVIDER = "#3C3C40"
BLUE = "#0A84FF"
BLUE_HOVER = "#0070E0"
FG = "#F5F5F7"
FG_MUTED = "#98989D"
GREEN = "#30D158"
AMBER = "#FFD60A"

NAV_ITEMS = (
    ("profile", "Profile", "#5E5CE6", "👤"),
    ("memory", "Memory", "#FF2D55", "★"),
    ("general", "General", "#0A84FF", "⚡"),
    ("model", "Model & Speed", "#BF5AF2", "🧠"),
    ("island", "Island", "#FF375F", "☁"),
    ("shortcuts", "Shortcuts", "#FF9F0A", "⌨"),
    ("privacy", "Privacy & Keys", "#30D158", "🔒"),
    ("instructions", "Instructions", "#64D2FF", "✎"),
    ("about", "About", "#8E8E93", "ⓘ"),
)


def _smooth_circle_img(size: int, fill: str, bg: str, glyph: str = "", glyph_color: str = "#000000") -> Image.Image:
    """Render an 8x supersampled silky anti-aliased circle (optional hover glyph)."""
    s = 8
    S = size * s
    img = Image.new("RGB", (S, S), bg)
    d = ImageDraw.Draw(img)
    pad = s // 2
    d.ellipse((pad, pad, S - pad - 1, S - pad - 1), fill=fill)
    if glyph:
        c = S // 2
        lw = max(2, int(1.4 * s))
        if glyph == "x":
            o = int(2.6 * s)
            d.line([(c - o, c - o), (c + o, c + o)], fill=glyph_color, width=lw)
            d.line([(c + o, c - o), (c - o, c + o)], fill=glyph_color, width=lw)
        elif glyph == "-":
            o = int(3.0 * s)
            d.line([(c - o, c), (c + o, c)], fill=glyph_color, width=lw)
        elif glyph == "+":
            o = int(2.6 * s)
            d.polygon([(c - o, c - o), (c + o - 2 * s, c - o), (c - o, c + o - 2 * s)], fill=glyph_color)
            d.polygon([(c + o, c + o), (c - o + 2 * s, c + o), (c + o, c - o + 2 * s)], fill=glyph_color)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def _round_rect_img(
    width: int,
    height: int,
    radius: int,
    fill: str,
    outline: str | None = None,
    border_w: int = 1,
    bg: str = CONTENT_BG,
    check: bool = False,
) -> Image.Image:
    """Render a crisp 4x supersampled rounded rectangle (with optional checkmark circle)."""
    s = 4
    W, H = max(1, width) * s, max(1, height) * s
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    pad = border_w * s
    d.rounded_rectangle(
        (pad // 2, pad // 2, W - pad // 2 - 1, H - pad // 2 - 1),
        radius=radius * s,
        fill=fill,
        outline=outline or fill,
        width=pad if outline else 0,
    )
    if check:
        cr = 9 * s
        cx = W - 18 * s
        cy = H - 18 * s
        d.ellipse((cx - cr, cy - cr, cx + cr, cy + cr), fill=BLUE)
        d.line(
            [(cx - 4 * s, cy), (cx - 1 * s, cy + 3 * s), (cx + 4 * s, cy - 3 * s)],
            fill="#FFFFFF",
            width=max(2, 2 * s),
            joint="curve",
        )
    return img.resize((max(1, width), max(1, height)), Image.Resampling.LANCZOS)


def _apply_rounded_corners(win: tk.Misc) -> None:
    """Apply native Windows 11 smooth rounded corners + drop shadow to a borderless window."""
    if sys.platform != "win32":
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        border_bgr = ctypes.c_uint(0x00403C3C)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_bgr), ctypes.sizeof(border_bgr))
    except Exception:
        pass


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
