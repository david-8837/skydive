"""Skydive-style ultra-clean rounded Dynamic Island for Windows.

Visual design:
- Custom glowing mint-green cloud-cursor logo overlapping the top edge of the pill
- True 4x supersampled anti-aliased capsule pill (no boxy tkinter corners!)
- Crisp status text ('Listening', 'Working', 'Paused', 'Thinking', 'Speaking')
- Circular black Stop button with white rounded-square icon inside
- Interactions:
  * Click Stop circle       -> Stop & return to Settings
  * Click status text       -> Pause / Resume
  * Right-click pill/logo   -> Open Settings window
  * Drag logo or pill       -> Move anywhere on screen
  * Ctrl + Space            -> Toggle inline text box
- Live black rounded speech bubble directly underneath for replies
"""

from __future__ import annotations

import math
import tkinter as tk
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFont, ImageTk

TRANS_KEY = "#020304"
LOGO_PATH = Path(__file__).parent / "assets" / "logo.png"

# Soft frosted mint capsule matching the user's mint-green logo
PILL_FILL = (204, 251, 241, 245)       # soft translucent mint
PILL_FILL_PAUSED = (254, 243, 199, 245) # soft amber when paused
PILL_BORDER = (153, 246, 228, 255)
PILL_BORDER_PAUSED = (252, 211, 77, 255)
PILL_TEXT_HEX = "#0F172A"
BUBBLE_BG = "#0A0A0A"
BUBBLE_TEXT = "#FFFFFF"
BLUE_CORE = "#10B981"


def _render_capsule_png(width: int, height: int, *, paused: bool = False) -> Image.Image:
    """Render a crisp 4x supersampled rounded capsule with a circular black Stop button."""
    scale = 4
    W, H = width * scale, height * scale
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    fill = PILL_FILL_PAUSED if paused else PILL_FILL
    border = PILL_BORDER_PAUSED if paused else PILL_BORDER
    d.rounded_rectangle(
        (2, 2, W - 3, H - 3),
        radius=(H - 4) // 2,
        fill=fill,
        outline=border,
        width=scale,
    )

    # Circular black Stop button on the right
    btn_d = H - 14 * scale
    bx1 = W - btn_d - 7 * scale
    by1 = (H - btn_d) // 2
    bx2 = bx1 + btn_d
    by2 = by1 + btn_d
    d.ellipse((bx1, by1, bx2, by2), fill=(10, 10, 10, 255))

    # White rounded square inside the Stop button
    sq = int(btn_d * 0.38)
    sx1 = bx1 + (btn_d - sq) // 2
    sy1 = by1 + (btn_d - sq) // 2
    d.rounded_rectangle(
        (sx1, sy1, sx1 + sq, sy1 + sq),
        radius=max(2, sq // 4),
        fill=(255, 255, 255, 255),
    )

    return img.resize((width, height), Image.Resampling.LANCZOS)


def _render_reply_pill(text: str, max_width: int = 360) -> tuple[Image.Image, int, int]:
    """Render a crisp 4x supersampled black rounded pill bubble with wrapped white text."""
    scale = 3
    try:
        font = ImageFont.truetype("segoeuib.ttf", 13 * scale)
    except Exception:
        try:
            font = ImageFont.truetype("arialbd.ttf", 13 * scale)
        except Exception:
            font = ImageFont.load_default()

    # Simple word wrap measured against max_width
    dummy = Image.new("RGBA", (10, 10))
    dd = ImageDraw.Draw(dummy)
    pad_x = 18 * scale
    pad_y = 9 * scale
    max_text_w = (max_width * scale) - 2 * pad_x

    words = (text or "").split()
    lines: list[str] = []
    cur = ""
    for word in words:
        trial = f"{cur} {word}".strip()
        bbox = dd.textbbox((0, 0), trial, font=font)
        if bbox[2] - bbox[0] <= max_text_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    if not lines:
        lines = [""]
    lines = lines[:3]  # keep pill compact

    line_sizes = [dd.textbbox((0, 0), ln, font=font) for ln in lines]
    text_w = max((b[2] - b[0]) for b in line_sizes)
    line_h = max(18 * scale, max((b[3] - b[1]) for b in line_sizes) + 6 * scale)
    text_h = line_h * len(lines)

    W = max(84 * scale, text_w + 2 * pad_x)
    H = text_h + 2 * pad_y - 4 * scale
    radius = H // 2 if len(lines) == 1 else min(22 * scale, H // 2)

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(
        (2, 2, W - 3, H - 3),
        radius=radius,
        fill=(10, 12, 14, 245),
        outline=(52, 211, 153, 70),  # subtle mint-green hairline glow
        width=scale,
    )

    y_cursor = (H - text_h) // 2 + 2 * scale
    for ln, b in zip(lines, line_sizes):
        lw = b[2] - b[0]
        lx = (W - lw) // 2 - b[0]
        ly = y_cursor - b[1]
        d.text((lx, ly), ln, font=font, fill=(255, 255, 255, 255))
        y_cursor += line_h

    out_w = max(1, W // scale)
    out_h = max(1, H // scale)
    return img.resize((out_w, out_h), Image.Resampling.LANCZOS), out_w, out_h


class DynamicIsland:
    """Ultra-clean capsule Dynamic Island with overlapping logo, circular Stop, and reply bubble."""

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

        self._w = 420
        self._h = 220
        sw = self.win.winfo_screenwidth()
        x = max(0, (sw - self._w) // 2)
        self.win.geometry(f"{self._w}x{self._h}+{x}+18")

        self.cx = self._w // 2
        self._pill_w = 148
        self._pill_h = 44
        self._pill_y = 84  # logo overlaps the top edge of the capsule!

        self._drag_origin = (0, 0)
        self._drag_moved = False
        self._status = "Listening"
        self._paused = False
        self._pulse_phase = 0.0
        self._anim_job = None
        self._bubble_hide_job = None
        self._bubble_anim_job = None
        self._bubble_img = None
        self._bubble_item = None
        self._bubble_text = ""
        self._bubble_y_offset = 0.0
        self._input_visible = False

        self.canvas = tk.Canvas(self.win, width=self._w, height=self._h, bg=TRANS_KEY, highlightthickness=0)
        self.canvas.pack()

        # Pre-render smooth anti-aliased capsule backgrounds (active + paused)
        self._pill_img_active = ImageTk.PhotoImage(_render_capsule_png(self._pill_w, self._pill_h, paused=False), master=self.win)
        self._pill_img_paused = ImageTk.PhotoImage(_render_capsule_png(self._pill_w, self._pill_h, paused=True), master=self.win)

        # Single crisp high-res mint-green cloud-cursor logo (no stepped big-small resizing!)
        self._logo_img = None
        if LOGO_PATH.exists():
            try:
                base_im = Image.open(LOGO_PATH).convert("RGBA")
                resized = base_im.resize((78, 78), Image.Resampling.LANCZOS)
                self._logo_img = ImageTk.PhotoImage(resized, master=self.win)
            except Exception:
                self._logo_img = None

        # Draw capsule behind logo so the cloud-cursor logo softly overlaps the pill top edge
        self._pill_item = self.canvas.create_image(
            self.cx, self._pill_y, image=self._pill_img_active, tags="pill"
        )
        self._status_item = self.canvas.create_text(
            self.cx - 18, self._pill_y,
            text="Listening",
            fill=PILL_TEXT_HEX,
            font=("Segoe UI", 11, "bold"),
            tags="pill_text",
        )
        self._badge_item = None
        self._draw_badge()

        # Event bindings on canvas
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda _e: self.on_open_settings())

        # Live black speech reply bubble (hidden until a reply arrives)
        self.bubble = tk.Label(
            self.win, text="", bg=BUBBLE_BG, fg=BUBBLE_TEXT,
            font=("Segoe UI", 10, "bold"), padx=16, pady=7,
            wraplength=360, justify="center"
        )

        # Optional compact inline text box (toggled by Ctrl+Space)
        self.input_frame = tk.Frame(self.win, bg=BUBBLE_BG, padx=8, pady=5)
        self.entry = tk.Entry(
            self.input_frame, bg="#1E293B", fg="#FFFFFF", insertbackground="#FFFFFF",
            relief="flat", font=("Segoe UI", 10), width=28
        )
        self.entry.pack(side="left", ipady=3, padx=(0, 6))
        self.entry.bind("<Return>", self._submit_text)
        tk.Button(
            self.input_frame, text="Send", command=self._submit_text,
            bg=BLUE_CORE, fg="#FFFFFF", relief="flat", padx=10, pady=2,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left")

        self.win.withdraw()

    def _draw_badge(self) -> None:
        cy = 44  # sits nicely overlapping the top edge of the pill
        if self._badge_item is not None:
            self.canvas.delete(self._badge_item)
        if self._logo_img is not None:
            self._badge_item = self.canvas.create_image(self.cx, cy, image=self._logo_img, tags="badge")
            return
        r = 28
        self._badge_item = self.canvas.create_oval(
            self.cx - r, cy - r, self.cx + r, cy + r, fill="#34D399", outline="", tags="badge"
        )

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
        # Check if user clicked inside the circular black Stop button on the right of the pill
        pill_right = self.cx + self._pill_w // 2
        pill_top = self._pill_y - self._pill_h // 2
        pill_bot = self._pill_y + self._pill_h // 2
        if pill_top <= event.y <= pill_bot:
            if (pill_right - 40) <= event.x <= pill_right:
                self.on_stop()
            elif (self.cx - self._pill_w // 2) <= event.x < (pill_right - 40):
                self.on_toggle_pause()

    def _animate(self) -> None:
        if not self.win.winfo_exists() or self.win.state() == "withdrawn":
            self._anim_job = None
            return
        if self._badge_item is not None:
            if self._paused or self._status == "Paused":
                self.canvas.coords(self._badge_item, self.cx, 44)
            else:
                # Silky 60fps gentle vertical float (+/- 2.2 px) — zero resizing, zero lag!
                self._pulse_phase += 0.08
                speed = 1.6 if self._status in ("Speaking", "Thinking") or self._status == "Working" else 1.0
                offset_y = math.sin(self._pulse_phase * speed) * 2.2
                self.canvas.coords(self._badge_item, self.cx, 44 + offset_y)
        self._anim_job = self.win.after(16, self._animate)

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
        # Keep the minimal pill text short & clean like 'Working', 'Listening', 'Paused'
        display = "Working" if status.startswith("Doing:") else status
        self._status = display
        self._paused = display == "Paused"
        self.canvas.itemconfigure(self._pill_item, image=self._pill_img_paused if self._paused else self._pill_img_active)
        self.canvas.itemconfigure(self._status_item, text=display)

    def _animate_bubble_in(self, step: int = 0) -> None:
        if not self._bubble_item:
            return
        total = 8
        t = min(1.0, step / total)
        # Smooth cubic ease-out slide up (starts 14px lower, glides smoothly into place)
        ease = 1.0 - (1.0 - t) ** 3
        target_y = self._pill_y + 52
        cur_y = target_y + (1.0 - ease) * 14.0
        self.canvas.coords(self._bubble_item, self.cx, cur_y)
        if step < total:
            self._bubble_anim_job = self.win.after(18, lambda s=step + 1: self._animate_bubble_in(s))
        else:
            self._bubble_anim_job = None

    def show_reply(self, text: str, auto_hide_ms: int = 8000) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        first_show = self._bubble_item is None
        self._bubble_text = clean[:180]
        pil_img, _bw, _bh = _render_reply_pill(self._bubble_text, max_width=380)
        self._bubble_img = ImageTk.PhotoImage(pil_img, master=self.win)
        target_y = self._pill_y + 52
        if self._bubble_item is None:
            self._bubble_item = self.canvas.create_image(
                self.cx, target_y + 14.0, image=self._bubble_img, tags="reply_pill"
            )
        else:
            self.canvas.itemconfigure(self._bubble_item, image=self._bubble_img)
            self.canvas.coords(self._bubble_item, self.cx, target_y)

        if first_show:
            if self._bubble_anim_job:
                try:
                    self.win.after_cancel(self._bubble_anim_job)
                except Exception:
                    pass
            self._animate_bubble_in(0)

        if self._bubble_hide_job:
            try:
                self.win.after_cancel(self._bubble_hide_job)
            except Exception:
                pass
        if auto_hide_ms > 0:
            self._bubble_hide_job = self.win.after(auto_hide_ms, self.hide_reply)

    def _animate_bubble_out(self, step: int = 0) -> None:
        if not self._bubble_item:
            return
        total = 6
        t = min(1.0, step / total)
        ease = t ** 2
        start_y = self._pill_y + 52
        self.canvas.coords(self._bubble_item, self.cx, start_y + ease * 14.0)
        if step < total:
            self._bubble_anim_job = self.win.after(16, lambda s=step + 1: self._animate_bubble_out(s))
        else:
            self.canvas.delete(self._bubble_item)
            self._bubble_item = None
            self._bubble_img = None
            self._bubble_text = ""
            self._bubble_anim_job = None

    def hide_reply(self) -> None:
        if self._bubble_hide_job:
            try:
                self.win.after_cancel(self._bubble_hide_job)
            except Exception:
                pass
            self._bubble_hide_job = None
        if self._bubble_anim_job:
            try:
                self.win.after_cancel(self._bubble_anim_job)
            except Exception:
                pass
            self._bubble_anim_job = None
        if self._bubble_item is not None:
            self._animate_bubble_out(0)

    def toggle_input(self) -> None:
        self.show()
        self._input_visible = not self._input_visible
        if self._input_visible:
            self.hide_reply()
            self.input_frame.place(x=self.cx, y=self._pill_y + 32, anchor="n")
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
