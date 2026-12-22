"""Skydive-style Dynamic Island floating widget for Windows.

Features:
- Glowing blue cloud-cursor badge at top center (pulses gently when Listening)
- Sleek compact frosted pill with live status, Pause/Play button, Stop button, and Settings gear
- Live black speech bubble directly underneath showing My Skydive's replies
- Optional inline text input toggled with Ctrl+Space (or clicking the status text)
"""

from __future__ import annotations

import math
import tkinter as tk
from pathlib import Path
from typing import Callable

from PIL import Image, ImageTk

TRANS_KEY = "#020304"
LOGO_PATH = Path(__file__).parent / "assets" / "logo.png"

# Light frosted pill palette matching the real Skydive aesthetic
PILL_BG = "#E2E8F0"
PILL_BORDER = "#CBD5E1"
PILL_TEXT = "#0F172A"
BUBBLE_BG = "#0A0A0A"
BUBBLE_TEXT = "#FFFFFF"
BTN_DARK = "#0F172A"
BTN_DARK_HOVER = "#1E293B"
BLUE_CORE = "#2563EB"
BLUE_GLOW = "#60A5FA"
BLUE_SOFT = "#93C5FD"


class DynamicIsland:
    """Floating top-center Dynamic Island with animated badge, controls, and reply bubble."""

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
        self._h = 190
        sw = self.win.winfo_screenwidth()
        x = max(0, (sw - self._w) // 2)
        self.win.geometry(f"{self._w}x{self._h}+{x}+24")

        self._drag_origin = (0, 0)
        self._status = "Listening"
        self._paused = False
        self._pulse_phase = 0.0
        self._anim_job = None
        self._bubble_hide_job = None
        self._input_visible = False

        self.canvas = tk.Canvas(self.win, width=self._w, height=self._h, bg=TRANS_KEY, highlightthickness=0)
        self.canvas.pack()

        # Pre-render a few pulse sizes of the custom My Skydive logo for smooth animation
        self._logo_frames: list[ImageTk.PhotoImage] = []
        if LOGO_PATH.exists():
            try:
                base_im = Image.open(LOGO_PATH).convert("RGBA")
                for sz in (64, 67, 70, 73):
                    resized = base_im.resize((sz, sz), Image.Resampling.LANCZOS)
                    self._logo_frames.append(ImageTk.PhotoImage(resized, master=self.win))
            except Exception:
                self._logo_frames = []

        # Draw custom glowing mint-green cloud-arrow badge (centered at top)
        self.cx = self._w // 2
        self._draw_badge(0.0)

        # Compact frosted pill directly below badge
        self.pill = tk.Frame(self.win, bg=PILL_BG, highlightbackground=PILL_BORDER, highlightthickness=1)
        self.pill.place(x=self.cx, y=82, anchor="n")
        self.pill.bind("<Button-1>", self._start_drag)
        self.pill.bind("<B1-Motion>", self._on_drag)

        self.status_lbl = tk.Label(
            self.pill, text="Listening", bg=PILL_BG, fg=PILL_TEXT,
            font=("Segoe UI", 10, "bold"), padx=12, pady=5, cursor="fleur"
        )
        self.status_lbl.pack(side="left")
        self.status_lbl.bind("<Button-1>", self._start_drag)
        self.status_lbl.bind("<B1-Motion>", self._on_drag)

        # Pause / Play button
        self.pause_btn = tk.Button(
            self.pill, text="II", command=self.on_toggle_pause,
            bg=BTN_DARK, fg="#FFFFFF", activebackground=BTN_DARK_HOVER, activeforeground="#FFFFFF",
            relief="flat", width=3, font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        self.pause_btn.pack(side="left", padx=(2, 3), pady=4)

        # Stop square button
        self.stop_btn = tk.Button(
            self.pill, text="■", command=self.on_stop,
            bg=BTN_DARK, fg="#FFFFFF", activebackground="#DC2626", activeforeground="#FFFFFF",
            relief="flat", width=2, font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        self.stop_btn.pack(side="left", padx=(0, 3), pady=4)

        # Settings gear button
        self.gear_btn = tk.Button(
            self.pill, text="⚙", command=self.on_open_settings,
            bg=PILL_BG, fg="#334155", activebackground=PILL_BORDER, activeforeground=PILL_TEXT,
            relief="flat", width=2, font=("Segoe UI", 10), cursor="hand2"
        )
        self.gear_btn.pack(side="left", padx=(0, 6), pady=4)

        # Live black speech reply bubble (hidden until a reply arrives)
        self.bubble = tk.Label(
            self.win, text="", bg=BUBBLE_BG, fg=BUBBLE_TEXT,
            font=("Segoe UI", 11, "bold"), padx=16, pady=7,
            wraplength=370, justify="center"
        )

        # Optional compact inline text box (toggled by Ctrl+Space)
        self.input_frame = tk.Frame(self.win, bg=BUBBLE_BG, padx=8, pady=5)
        self.entry = tk.Entry(
            self.input_frame, bg="#1E293B", fg="#FFFFFF", insertbackground="#FFFFFF",
            relief="flat", font=("Segoe UI", 10), width=30
        )
        self.entry.pack(side="left", ipady=3, padx=(0, 6))
        self.entry.bind("<Return>", self._submit_text)
        tk.Button(
            self.input_frame, text="Send", command=self._submit_text,
            bg=BLUE_CORE, fg="#FFFFFF", relief="flat", padx=10, pady=2,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left")

        self.win.withdraw()

    def _draw_badge(self, pulse: float) -> None:
        self.canvas.delete("badge")
        cy = 44
        if self._logo_frames:
            idx = min(len(self._logo_frames) - 1, max(0, int(round(pulse * (len(self._logo_frames) - 1)))))
            self.canvas.create_image(self.cx, cy, image=self._logo_frames[idx], tags="badge")
            return
        r_outer = 26 + pulse * 4
        # Fallback drawn silhouette if logo asset is missing
        for i in range(6):
            angle = i * (math.pi / 3.0)
            ox = self.cx + math.cos(angle) * 14
            oy = cy + math.sin(angle) * 12
            self.canvas.create_oval(
                ox - 16, oy - 16, ox + 16, oy + 16,
                fill=BLUE_SOFT, outline="", tags="badge"
            )
        self.canvas.create_oval(
            self.cx - r_outer, cy - r_outer * 0.85,
            self.cx + r_outer, cy + r_outer * 0.85,
            fill=BLUE_GLOW, outline="", tags="badge"
        )
        self.canvas.create_polygon(
            self.cx - 8, cy - 10,
            self.cx + 12, cy - 1,
            self.cx + 2, cy + 3,
            self.cx - 1, cy + 12,
            fill="#0F172A", outline="#1E293B", width=1, tags="badge"
        )

    def _animate(self) -> None:
        if not self.win.winfo_exists() or self.win.state() == "withdrawn":
            self._anim_job = None
            return
        if self._paused or self._status == "Paused":
            self._draw_badge(0.0)
        else:
            self._pulse_phase += 0.22
            speed = 2.0 if self._status in ("Speaking", "Thinking") else 1.0
            pulse = (math.sin(self._pulse_phase * speed) + 1.0) * 0.5
            self._draw_badge(pulse)
        self._anim_job = self.win.after(60, self._animate)

    def _start_drag(self, event) -> None:
        self._drag_origin = (event.x, event.y)

    def _on_drag(self, event) -> None:
        x = self.win.winfo_x() + (event.x - self._drag_origin[0])
        y = self.win.winfo_y() + (event.y - self._drag_origin[1])
        self.win.geometry(f"+{x}+{y}")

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
        self._status = status
        self._paused = status == "Paused"
        self.status_lbl.configure(text=status)
        self.pause_btn.configure(text="▸" if self._paused else "II")

    def show_reply(self, text: str, auto_hide_ms: int = 8000) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        self.bubble.configure(text=clean[:180])
        if self._input_visible:
            self.bubble.place(x=self.cx, y=126, anchor="n")
        else:
            self.bubble.place(x=self.cx, y=126, anchor="n")
        if self._bubble_hide_job:
            try:
                self.win.after_cancel(self._bubble_hide_job)
            except Exception:
                pass
        if auto_hide_ms > 0:
            self._bubble_hide_job = self.win.after(auto_hide_ms, self.hide_reply)

    def hide_reply(self) -> None:
        self.bubble.place_forget()
        self._bubble_hide_job = None

    def toggle_input(self) -> None:
        self.show()
        self._input_visible = not self._input_visible
        if self._input_visible:
            self.bubble.place_forget()
            self.input_frame.place(x=self.cx, y=126, anchor="n")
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
