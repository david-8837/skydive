"""My Skydive — Full Settings home window + Skydive-style Dynamic Island + Real-time Live voice."""

from __future__ import annotations

import ctypes
import sys
import threading
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

from . import APP_CREDIT, APP_NAME, APP_VERSION, LICENSE_TEXT
from .hotkeys import GlobalHotkeyListener
from .island import DynamicIsland
from .live_session import RealTimeLiveSession
from .overlay import TeachOverlay
from .runner import requires_confirmation
from .settings import (
    DEFAULT_MODELS,
    VALID_ACTION_SPEEDS,
    VALID_MODES,
    VALID_MODEL_SPEEDS,
    VALID_PROVIDERS,
    VALID_STREAM_MODES,
    AppSettings,
    has_api_key,
    load_settings,
    save_settings,
    set_external_api_key,
)

BG = "#0B1120"
BG_CARD = "#111827"
BG_INPUT = "#1E293B"
BORDER = "#334155"
FG = "#F8FAFC"
FG_MUTED = "#94A3B8"
ACCENT = "#2563EB"
ACCENT_HOVER = "#1D4ED8"
SKY = "#38BDF8"
SUCCESS = "#10B981"
WARN = "#F59E0B"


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


class MySkydiveApp:
    """Starts as a full Settings window; Start launches the top-center Dynamic Island."""

    def __init__(self, settings: AppSettings | None = None):
        _enable_dpi_awareness()
        self.settings = settings or load_settings()
        self._live: RealTimeLiveSession | None = None
        self._active = False

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.configure(bg=BG)
        self.root.geometry("620x710")
        self.root.resizable(False, False)

        # Center main window on screen
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"620x710+{max(0, (sw - 620) // 2)}+{max(0, (sh - 710) // 2)}")

        self.overlay = TeachOverlay(self.root, note_color=self.settings.note_text_color)
        self.island = DynamicIsland(
            self.root,
            on_toggle_pause=self.toggle_pause,
            on_stop=self.stop_session,
            on_open_settings=self.open_settings_window,
            on_send_text=self.send_text_to_live,
        )

        self._build_home_window()
        self._start_hotkeys()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_home_window(self) -> None:
        # Header
        hdr = tk.Frame(self.root, bg=BG, padx=26, pady=18)
        hdr.pack(fill="x")

        title_row = tk.Frame(hdr, bg=BG)
        title_row.pack(fill="x")
        tk.Label(title_row, text="●", fg=SKY, bg=BG, font=("Segoe UI", 14)).pack(side="left", padx=(0, 8))
        tk.Label(title_row, text=APP_NAME, fg=FG, bg=BG, font=("Segoe UI", 20, "bold")).pack(side="left")
        tk.Button(
            title_row, text="About", command=self.open_about,
            bg=BG_INPUT, fg=FG_MUTED, relief="flat", padx=12, pady=4,
            font=("Segoe UI", 9), cursor="hand2"
        ).pack(side="right")

        tk.Label(
            hdr,
            text="Configure your model, voice, and safety settings below, then tap Start to launch the Dynamic Island.",
            fg=FG_MUTED, bg=BG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=560
        ).pack(fill="x", pady=(6, 0))

        # Settings card
        card = tk.Frame(self.root, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=20, pady=14)
        card.pack(fill="both", expand=True, padx=26, pady=(0, 12))

        self.prov_var = tk.StringVar(value=self.settings.provider)
        self.model_var = tk.StringVar(value=self.settings.model)
        self.mode_var = tk.StringVar(value=self.settings.mode)
        self.stream_var = tk.StringVar(value=self.settings.stream_mode)
        self.mspeed_var = tk.StringVar(value=self.settings.model_speed)
        self.aspeed_var = tk.StringVar(value=self.settings.action_speed)
        self.hotkey_var = tk.StringVar(value=self.settings.global_shortcut)
        self.vt_hotkey_var = tk.StringVar(value=self.settings.voice_text_shortcut)
        self.private_var = tk.StringVar(value=self.settings.private_app)
        self.color_var = tk.StringVar(value=self.settings.note_text_color)
        self.new_key_var = tk.StringVar(value="")
        self.key_status_var = tk.StringVar()

        def row(label: str, make_widget, label_var: tk.StringVar | None = None, label_fg: str = FG_MUTED):
            fr = tk.Frame(card, bg=BG_CARD)
            fr.pack(fill="x", pady=4)
            if label_var is not None:
                lbl = tk.Label(fr, textvariable=label_var, fg=label_fg, bg=BG_CARD, width=22, anchor="w", font=("Segoe UI", 9))
            else:
                lbl = tk.Label(fr, text=label, fg=label_fg, bg=BG_CARD, width=22, anchor="w", font=("Segoe UI", 9))
            lbl.pack(side="left")
            w = make_widget(fr)
            w.pack(side="left", fill="x", expand=True)
            return w, lbl

        def on_prov_change(_e=None):
            p = self.prov_var.get()
            if p in DEFAULT_MODELS:
                self.model_var.set(DEFAULT_MODELS[p])
            self._refresh_key_label()

        cb_prov, _ = row("Model provider", lambda f: ttk.Combobox(f, textvariable=self.prov_var, values=VALID_PROVIDERS, state="readonly"))
        cb_prov.bind("<<ComboboxSelected>>", on_prov_change)
        row("Model name", lambda f: tk.Entry(f, textvariable=self.model_var, bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat"))
        row("Mode", lambda f: ttk.Combobox(f, textvariable=self.mode_var, values=VALID_MODES, state="readonly"))
        row("Capture mode", lambda f: ttk.Combobox(f, textvariable=self.stream_var, values=VALID_STREAM_MODES, state="readonly"))
        row("Model speed", lambda f: ttk.Combobox(f, textvariable=self.mspeed_var, values=VALID_MODEL_SPEEDS, state="readonly"))
        row("Action speed", lambda f: ttk.Combobox(f, textvariable=self.aspeed_var, values=VALID_ACTION_SPEEDS, state="readonly"))
        row("Global shortcut", lambda f: tk.Entry(f, textvariable=self.hotkey_var, bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat"))
        row("Voice / text shortcut", lambda f: tk.Entry(f, textvariable=self.vt_hotkey_var, bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat"))
        row("Limit to one app (opt.)", lambda f: tk.Entry(f, textvariable=self.private_var, bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat"))

        # Color picker row
        cfr = tk.Frame(card, bg=BG_CARD)
        cfr.pack(fill="x", pady=4)
        tk.Label(cfr, text="Teach note text color", fg=FG_MUTED, bg=BG_CARD, width=22, anchor="w", font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(cfr, textvariable=self.color_var, bg=BG_INPUT, fg=FG, width=10, relief="flat").pack(side="left")
        tk.Button(
            cfr, text="Pick…", command=self._pick_color,
            bg=BG_INPUT, fg=FG, relief="flat", padx=10, cursor="hand2"
        ).pack(side="left", padx=8)

        # API key row
        _, self._key_lbl = row(
            "",
            lambda f: tk.Entry(f, textvariable=self.new_key_var, show="*", bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat"),
            label_var=self.key_status_var,
        )
        self._refresh_key_label()

        # Custom instructions
        tk.Label(
            card, text="Custom instructions (added to every request):",
            fg=FG_MUTED, bg=BG_CARD, anchor="w", font=("Segoe UI", 9)
        ).pack(fill="x", pady=(10, 3))
        self.instr_box = tk.Text(
            card, height=4, bg=BG_INPUT, fg=FG, insertbackground=FG,
            relief="flat", font=("Segoe UI", 9), padx=8, pady=6
        )
        self.instr_box.pack(fill="x")
        self.instr_box.insert("1.0", self.settings.custom_instructions)

        # Footer buttons: Save + big Start My Skydive button
        ftr = tk.Frame(self.root, bg=BG, padx=26, pady=16)
        ftr.pack(fill="x")

        self.save_status = tk.StringVar(value=f"Esc×2 emergency stop active  •  {APP_CREDIT.split('—')[0].strip()}")
        tk.Label(ftr, textvariable=self.save_status, fg=FG_MUTED, bg=BG, font=("Segoe UI", 8)).pack(side="top", anchor="w", pady=(0, 8))

        btn_row = tk.Frame(ftr, bg=BG)
        btn_row.pack(fill="x")

        tk.Button(
            btn_row, text="Save Settings", command=self.save_from_form,
            bg=BG_INPUT, fg=FG, activebackground=BORDER, activeforeground=FG,
            relief="flat", padx=18, pady=10, font=("Segoe UI", 10, "bold"), cursor="hand2"
        ).pack(side="left")

        start_btn = tk.Button(
            btn_row, text="▶  Start My Skydive", command=self.start_session,
            bg=ACCENT, fg=FG, activebackground=ACCENT_HOVER, activeforeground=FG,
            relief="flat", padx=26, pady=10, font=("Segoe UI", 11, "bold"), cursor="hand2"
        )
        start_btn.pack(side="right", fill="x", expand=True, padx=(12, 0))

    def _pick_color(self) -> None:
        chosen = colorchooser.askcolor(color=self.color_var.get(), parent=self.root)
        if chosen and chosen[1]:
            self.color_var.set(chosen[1])

    def _refresh_key_label(self) -> None:
        ok = has_api_key(self.prov_var.get())
        self.key_status_var.set("API key (Saved)" if ok else "API key (Missing)")
        self._key_lbl.configure(fg=SUCCESS if ok else WARN)

    def _start_hotkeys(self) -> None:
        if hasattr(self, "hotkeys") and self.hotkeys:
            self.hotkeys.stop()
        self.hotkeys = GlobalHotkeyListener(
            hotkeys={
                1: (self.settings.global_shortcut, lambda: self.root.after(0, self._on_global_shortcut)),
                2: (self.settings.voice_text_shortcut, lambda: self.root.after(0, self.toggle_pause)),
            },
            on_double_esc=lambda: self.root.after(0, self.stop_session),
        )
        self.hotkeys.start()

    def _on_global_shortcut(self) -> None:
        if self._active:
            self.island.toggle_input()
        else:
            self.open_settings_window()

    def save_from_form(self) -> None:
        self.settings.provider = self.prov_var.get()
        self.settings.model = self.model_var.get().strip()
        self.settings.mode = self.mode_var.get()
        self.settings.stream_mode = self.stream_var.get()
        self.settings.model_speed = self.mspeed_var.get()
        self.settings.action_speed = self.aspeed_var.get()
        self.settings.global_shortcut = self.hotkey_var.get().strip() or "Ctrl+Space"
        self.settings.voice_text_shortcut = self.vt_hotkey_var.get().strip() or "Ctrl+D"
        self.settings.private_app = self.private_var.get().strip()
        self.settings.note_text_color = self.color_var.get().strip() or "#FFD60A"
        self.settings.custom_instructions = self.instr_box.get("1.0", "end").strip()
        save_settings(self.settings)

        if self.new_key_var.get().strip():
            set_external_api_key(self.settings.provider, self.new_key_var.get().strip())
            self.new_key_var.set("")
            self._refresh_key_label()

        self.overlay.set_note_color(self.settings.note_text_color)
        self._start_hotkeys()
        self.save_status.set("Settings saved.")

    def _ensure_consent(self) -> bool:
        if not self.settings.needs_consent():
            return True
        scope = (
            f"only the '{self.settings.private_app}' app window"
            if self.settings.private_app
            else "your primary screen"
        )
        msg = (
            f"Before anything is captured or sent:\n\n"
            f"My Skydive will stream {scope}, your request text, and real-time microphone audio "
            f"to:\n\n    {self.settings.provider_label()}\n"
            f"    Model: gemini-4-live (Real-time)\n\n"
            "Do you agree to continue?"
        )
        ok = messagebox.askyesno(f"{APP_NAME} — Privacy Consent", msg, parent=self.root)
        if ok:
            self.settings.mark_consent_accepted()
            save_settings(self.settings)
        return ok

    def start_session(self) -> None:
        self.save_from_form()
        if not self._ensure_consent():
            self.save_status.set("Consent declined — nothing was captured or sent.")
            return

        # Hide full Settings window and show the Skydive-style Dynamic Island
        self.root.withdraw()
        self.island.set_status("Connecting")
        self.island.show()
        self._active = True

        self._live = RealTimeLiveSession(
            self.settings,
            on_status=lambda s: self.root.after(0, lambda st=s: self.island.set_status(st)),
            on_reply=lambda t: self.root.after(0, lambda tx=t: self.island.show_reply(tx)),
            on_error=lambda e: self.root.after(0, lambda err=e: (self.island.set_status("Error"), self.island.show_reply(err, auto_hide_ms=10000))),
        )
        self._live.start()

    def toggle_pause(self) -> None:
        if not self._live:
            return
        paused = self._live.toggle_pause()
        self.island.set_status("Paused" if paused else "Listening")
        self.island.show_reply("Paused — tap Play to resume" if paused else "Listening again", auto_hide_ms=2500)

    def send_text_to_live(self, text: str) -> None:
        reason = requires_confirmation(text)
        if reason:
            ok = messagebox.askyesno(f"{APP_NAME} — Confirm Action", f"{reason}\n\nRequest: {text}", default="no", parent=self.island.win)
            if not ok:
                self.island.show_reply("Cancelled.", auto_hide_ms=2500)
                return
        if self._live and self._live.running:
            self._live.send_text(text)
        else:
            self.island.show_reply("Not connected — tap ⚙ and press Start.", auto_hide_ms=4000)

    def stop_session(self) -> None:
        self._active = False
        if self._live:
            self._live.stop()
            self._live = None
        self.overlay.clear()
        self.island.hide_reply()
        self.island.hide()
        self.open_settings_window()
        self.save_status.set("Stopped cleanly. Ready to start again.")

    def open_settings_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def open_about(self) -> None:
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME} v{APP_VERSION}\n\n"
            f"{APP_CREDIT}\n\n"
            "Safety features kept active:\n"
            "• Consent before any screen capture or live audio\n"
            "• Confirmation before sending, deleting, buying, or paying\n"
            "• Double-Esc emergency stop from any app\n\n"
            f"{LICENSE_TEXT}",
            parent=self.root,
        )

    def close(self) -> None:
        if self._live:
            self._live.stop()
            self._live = None
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            self.island.destroy()
        except Exception:
            pass
        try:
            self.overlay.destroy()
        except Exception:
            pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    app = MySkydiveApp()
    app.run()


if __name__ == "__main__":
    main()
