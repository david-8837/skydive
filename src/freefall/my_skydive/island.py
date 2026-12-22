"""Skydive-style single liquid-morphing Dynamic Island for Windows.

One unified capsule that fluidly expands and contracts with real spring physics:
- Idle / Listening: compact frosted mint pill ('Listening' + circular Stop button)
- Replying: the SAME pill fluidly expands wider/taller to display the live reply text
- After reply: fluidly shrinks right back down to 'Listening'
- Paused: soft amber compact pill ('Paused' + circular Stop button)

Interactions:
- Click black Stop circle  -> Stop & return to Settings
- Click pill text area     -> Pause / Resume
- Right-click pill or logo -> Open Settings window
- Drag pill or logo        -> Move anywhere on screen
- Ctrl + Space             -> Toggle inline text box
"""

from __future__ import annotations

import math
import tkinter as tk
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFont, ImageTk

TRANS_KEY = "#020304"
TRANS_KEY_RGB = (2, 3, 4)
LOGO_PATH = Path(__file__).parent / "assets" / "logo.png"


def _strip_dark_halo(img: Image.Image, alpha_cutoff: int = 185, *, use_colorkey: bool = True) -> Image.Image:
    """Prevent Tk colorkey transparency from creating black anti-alias halos.

    When `use_colorkey=True` (bottom-most pill layer): low-alpha pixels become
    pure TRANS_KEY so Windows makes them 100% transparent with zero dark fringe.
    When `use_colorkey=False` (logo drawn on top of the pill): low-alpha pixels
    stay alpha=0 so the logo's transparent corners NEVER punch a hole in the pill!
    """
    rgba = img.convert("RGBA")
    px = rgba.load()
    w, h = rgba.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a < alpha_cutoff:
                if use_colorkey:
                    px[x, y] = (TRANS_KEY_RGB[0], TRANS_KEY_RGB[1], TRANS_KEY_RGB[2], 255)
                else:
                    px[x, y] = (0, 0, 0, 0)
            else:
                px[x, y] = (r, g, b, 255)
    return rgba

PILL_FILL = (204, 251, 241, 248)        # soft frosted mint
PILL_FILL_PAUSED = (254, 243, 199, 248) # soft amber when paused
PILL_BORDER = (110, 231, 183, 255)      # crisp mint edge
PILL_BORDER_PAUSED = (252, 211, 77, 255)
PILL_TEXT_HEX = "#0F172A"
ACCENT_HEX = "#10B981"

COMPACT_W = 156
COMPACT_H = 44
MAX_EXPANDED_W = 480
PAD_LEFT = 22
STOP_ZONE = 60  # generous right margin so text NEVER touches the black Stop circle


def _load_font(size_px: int, bold: bool = True):
    candidates = ("segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")
    for name in candidates:
        try:
            return ImageFont.truetype(name, size_px)
        except Exception:
            pass
    return ImageFont.load_default()


def _measure_reply(text: str, max_w: int = MAX_EXPANDED_W) -> tuple[int, int, list[str]]:
    """Measure target capsule (width, height) and wrapped lines for `text`."""
    clean = (text or "").strip()
    if not clean:
        return COMPACT_W, COMPACT_H, ["Listening"]
    font = _load_font(15, bold=True)
    dummy = Image.new("RGBA", (10, 10))
    dd = ImageDraw.Draw(dummy)
    # Reserve space on the left (padding) + right (Stop circle button)
    pad_left = 22
    stop_zone = 48
    max_text_w = max(80, max_w - pad_left - stop_zone)

    words = clean.split()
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
    text_w = max(widths) if widths else 60
    target_w = max(COMPACT_W, min(max_w, text_w + pad_left + stop_zone))
    if len(lines) == 1:
        target_h = COMPACT_H
    else:
        target_h = max(COMPACT_H, len(lines) * 20 + 20)
    return int(target_w), int(target_h), lines


def _render_morph_pill(width: int, height: int, *, paused: bool = False) -> Image.Image:
    """Render a crisp 2x supersampled rounded capsule (fast enough for smooth 60fps morphing)."""
    scale = 2
    W, H = max(80, int(width)) * scale, max(36, int(height)) * scale
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    fill = PILL_FILL_PAUSED if paused else PILL_FILL
    border = PILL_BORDER_PAUSED if paused else PILL_BORDER
    radius = min(H // 2 - 2, 26 * scale)
    d.rounded_rectangle(
        (2, 2, W - 3, H - 3),
        radius=radius,
        fill=fill,
        outline=border,
        width=scale,
    )

    # Circular black Stop button pinned smoothly to the right edge
    btn_d = 30 * scale
    bx1 = W - btn_d - 7 * scale
    by1 = (H - btn_d) // 2
    d.ellipse((bx1, by1, bx1 + btn_d, by1 + btn_d), fill=(10, 10, 10, 255))

    sq = int(btn_d * 0.38)
    sx1 = bx1 + (btn_d - sq) // 2
    sy1 = by1 + (btn_d - sq) // 2
    d.rounded_rectangle(
        (sx1, sy1, sx1 + sq, sy1 + sq),
        radius=max(2, sq // 4),
        fill=(255, 255, 255, 255),
    )
    return _strip_dark_halo(img.resize((max(80, int(width)), max(36, int(height))), Image.Resampling.BILINEAR), alpha_cutoff=140)


class DynamicIsland:
    """Single liquid-morphing Dynamic Island with real spring physics."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_toggle_pause: Callable[[], None],
        on_stop: Callable[[], None],
        on_open_settings: Callable[[], None],
        on_send_text: Callable[[str], None],
    ):
        self.on_toggle_pause = on_toggle_pause
        self.on_stop = on_stop
        self.on_open_settings = on_open_settings
        self.on_send_text = on_send_text

        self.win = tk.Toplevel(master)
        self.win.title("My Skydive Island")
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-transparentcolor", TRANS_KEY)
        self.win.configure(bg=TRANS_KEY)

        self._w = 520
        self._h = 210
        sw = self.win.winfo_screenwidth()
        x = max(0, (sw - self._w) // 2)
        self.win.geometry(f"{self._w}x{self._h}+{x}+18")

        self.cx = self._w // 2
        self._pill_top = 64  # logo softly overlaps top edge of the pill!

        # Spring physics state (smooth liquid width & height morphing)
        self._cur_w = float(COMPACT_W)
        self._cur_h = float(COMPACT_H)
        self._vel_w = 0.0
        self._vel_h = 0.0
        self._target_w = float(COMPACT_W)
        self._target_h = float(COMPACT_H)
        self._last_rendered_size = (0, 0, False)

        self._display_text = "Listening"
        self._status = "Listening"
        self._paused = False
        self._showing_reply = False
        self._pulse_phase = 0.0
        self._drag_origin = (0, 0)
        self._drag_moved = False
        self._anim_job = None
        self._reply_hide_job = None
        self._input_visible = False

        self.canvas = tk.Canvas(self.win, width=self._w, height=self._h, bg=TRANS_KEY, highlightthickness=0)
        self.canvas.pack()

        # Single crisp high-res mint-green cloud-cursor logo (halo-free on light AND dark screens!)
        self._logo_img = None
        if LOGO_PATH.exists():
            try:
                base_im = Image.open(LOGO_PATH).convert("RGBA")
                resized = base_im.resize((78, 78), Image.Resampling.LANCZOS)
                self._logo_img = ImageTk.PhotoImage(
                    _strip_dark_halo(resized, alpha_cutoff=210, use_colorkey=False), master=self.win
                )
            except Exception:
                self._logo_img = None

        self._pill_photo = None
        self._pill_item = self.canvas.create_image(self.cx, self._pill_top + COMPACT_H // 2, tags="pill")
        self._text_item = self.canvas.create_text(
            self.cx - 18,
            self._pill_top + COMPACT_H // 2,
            text="Listening",
            fill=PILL_TEXT_HEX,
            font=("Segoe UI", 11, "bold"),
            justify="left",
            tags="pill_text",
        )
        self._badge_item = None
        self._render_current_pill()
        self._draw_badge()

        # Canvas mouse interactions
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda _e: self.on_open_settings())

        # Optional inline text input (toggled by Ctrl+Space)
        self.input_frame = tk.Frame(self.win, bg="#0F172A", padx=8, pady=5)
        self.entry = tk.Entry(
            self.input_frame, bg="#1E293B", fg="#FFFFFF", insertbackground="#FFFFFF",
            relief="flat", font=("Segoe UI", 10), width=30
        )
        self.entry.pack(side="left", ipady=3, padx=(0, 6))
        self.entry.bind("<Return>", self._submit_text)
        tk.Button(
            self.input_frame, text="Send", command=self._submit_text,
            bg=ACCENT_HEX, fg="#FFFFFF", relief="flat", padx=10, pady=2,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left")

        self.win.withdraw()

    def _draw_badge(self) -> None:
        cy = 44
        if self._badge_item is not None:
            self.canvas.delete(self._badge_item)
        if self._logo_img is not None:
            self._badge_item = self.canvas.create_image(self.cx, cy, image=self._logo_img, tags="badge")
        else:
            r = 28
            self._badge_item = self.canvas.create_oval(self.cx - r, cy - r, self.cx + r, cy + r, fill="#34D399", outline="", tags="badge")

    def _render_current_pill(self) -> None:
        iw = max(COMPACT_W, int(round(self._cur_w)))
        ih = max(COMPACT_H, int(round(self._cur_h)))
        cy = self._pill_top + ih // 2
        if (iw, ih, self._paused) != self._last_rendered_size:
            self._pill_photo = ImageTk.PhotoImage(_render_morph_pill(iw, ih, paused=self._paused), master=self.win)
            self.canvas.itemconfigure(self._pill_item, image=self._pill_photo)
            self.canvas.coords(self._pill_item, self.cx, cy)
            self._last_rendered_size = (iw, ih, self._paused)

        # Keep text nicely inside the pill; NEVER spill outside while expanding/shrinking!
        iw = max(COMPACT_W, int(round(self._cur_w)))
        ih = max(COMPACT_H, int(round(self._cur_h)))
        cy = self._pill_top + ih // 2
        if self._showing_reply:
            # Show full reply ONLY once the pill has fully bloomed open to hold it cleanly
            ready = (self._cur_w >= self._target_w - 8) and (self._cur_h >= self._target_h - 4)
            if ready:
                text_x = self.cx - (iw // 2) + PAD_LEFT
                self.canvas.itemconfigure(self._text_item, anchor="w", font=("Segoe UI", 10, "bold"), text=self._display_text)
                self.canvas.coords(self._text_item, text_x, cy)
            else:
                self.canvas.itemconfigure(self._text_item, anchor="center", font=("Segoe UI", 11, "bold"), text="")
                self.canvas.coords(self._text_item, self.cx - 18, cy)
        else:
            self.canvas.itemconfigure(self._text_item, anchor="center", font=("Segoe UI", 11, "bold"), text=self._display_text, width=0)
            self.canvas.coords(self._text_item, self.cx - 18, cy)
        if self._badge_item is not None:
            self.canvas.tag_raise(self._badge_item)

    def _animate(self) -> None:
        if not self.win.winfo_exists() or self.win.state() == "withdrawn":
            self._anim_job = None
            return

        # Under-damped liquid spring physics (slight organic bounce on expand/contract!)
        dt = 0.016
        stiffness = 190.0
        damping = 18.0

        force_w = (self._target_w - self._cur_w) * stiffness - self._vel_w * damping
        force_h = (self._target_h - self._cur_h) * stiffness - self._vel_h * damping
        self._vel_w += force_w * dt
        self._vel_h += force_h * dt
        self._cur_w += self._vel_w * dt
        self._cur_h += self._vel_h * dt

        # Snap cleanly once settled
        if abs(self._target_w - self._cur_w) < 0.4 and abs(self._vel_w) < 1.0:
            self._cur_w = self._target_w
            self._vel_w = 0.0
        if abs(self._target_h - self._cur_h) < 0.4 and abs(self._vel_h) < 1.0:
            self._cur_h = self._target_h
            self._vel_h = 0.0

        self._render_current_pill()

        # Silky 60fps gentle vertical float for logo
        if self._badge_item is not None:
            if self._paused or self._status == "Paused":
                self.canvas.coords(self._badge_item, self.cx, 44)
            else:
                self._pulse_phase += 0.08
                speed = 1.6 if self._showing_reply or self._status in ("Speaking", "Thinking", "Working") else 1.0
                self.canvas.coords(self._badge_item, self.cx, 44 + math.sin(self._pulse_phase * speed) * 2.2)

        self._anim_job = self.win.after(16, self._animate)

    def _on_press(self, event) -> None:
        self._drag_origin = (event.x, event.y)
        self._drag_moved = False

    def _on_drag(self, event) -> None:
        dx = event.x - self._drag_origin[0]
        dy = event.y - self._drag_origin[1]
        if abs(dx) > 3 or abs(dy) > 3:
            self._drag_moved = True
        x = self.win.winfo_x() + dx
        y = self.win.winfo_y() + dy
        self.win.geometry(f"+{x}+{y}")

    def _on_release(self, event) -> None:
        if self._drag_moved:
            return
        pill_right = self.cx + int(self._cur_w) // 2
        pill_left = self.cx - int(self._cur_w) // 2
        pill_top = self._pill_top
        pill_bot = self._pill_top + int(self._cur_h)
        if pill_top <= event.y <= pill_bot:
            if (pill_right - 44) <= event.x <= pill_right:
                self.on_stop()
            elif pill_left <= event.x < (pill_right - 44):
                self.on_toggle_pause()

    def show(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)
        if self._anim_job is None:
            self._animate()

    def hide(self) -> None:
        if self._anim_job:
            try:
                self.win.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        self.win.withdraw()

    def set_status(self, status: str) -> None:
        display = "Working" if status.startswith("Doing:") else status
        self._status = display
        self._paused = display == "Paused"
        if not self._showing_reply or self._paused:
            self._showing_reply = False
            self._display_text = display
            self.canvas.itemconfigure(self._text_item, width=0)
            self._target_w = float(COMPACT_W)
            self._target_h = float(COMPACT_H)

    def show_reply(self, text: str, auto_hide_ms: int = 7000) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        display_text = clean[:180]
        self._showing_reply = True
        self._display_text = display_text

        # Measure REAL rendered Tk font width off-display without flashing text outside compact pill
        max_text_w = MAX_EXPANDED_W - PAD_LEFT - STOP_ZONE
        self.canvas.itemconfigure(
            self._text_item,
            text=display_text,
            font=("Segoe UI", 10, "bold"),
            width=max_text_w,
            anchor="w",
        )
        self.win.update_idletasks()
        bbox = self.canvas.bbox(self._text_item)
        if bbox:
            real_tw = bbox[2] - bbox[0]
            real_th = bbox[3] - bbox[1]
        else:
            real_tw, real_th = 180, 20
        # Hide text immediately before the pill finishes blooming open
        self.canvas.itemconfigure(self._text_item, text="")

        self._target_w = float(max(COMPACT_W, min(MAX_EXPANDED_W, real_tw + PAD_LEFT + STOP_ZONE)))
        self._target_h = float(max(COMPACT_H, real_th + 22))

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
        self.canvas.itemconfigure(self._text_item, width=0)
        self._target_w = float(COMPACT_W)
        self._target_h = float(COMPACT_H)

    def toggle_input(self) -> None:
        self.show()
        self._input_visible = not self._input_visible
        if self._input_visible:
            self.input_frame.place(x=self.cx, y=self._pill_top + int(self._cur_h) + 10, anchor="n")
            self.entry.focus_force()
        else:
            self.input_frame.place_forget()

    def _submit_text(self, _e=None) -> None:
        txt = self.entry.get().strip()
        if not txt:
            return
        self.entry.delete(0, "end")
        self.input_frame.place_forget()
        self._input_visible = False
        self.on_send_text(txt)

    def destroy(self) -> None:
        self.hide()
        try:
            self.win.destroy()
        except Exception:
            pass
