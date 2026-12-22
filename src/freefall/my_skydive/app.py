"""My Skydive — polished Windows desktop floating pill, settings, and teach overlay."""

from __future__ import annotations

import ctypes
import sys
import threading
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

from . import APP_CREDIT, APP_NAME, APP_VERSION, LICENSE_TEXT
from .executor import execute_actions
from .hotkeys import GlobalHotkeyListener
from .overlay import TeachOverlay
from .runner import requires_confirmation, run_request
from .settings import (
    DEFAULT_MODELS,
    VALID_ACTION_SPEEDS,
    VALID_MODEL_SPEEDS,
    VALID_PROVIDERS,
    VALID_STREAM_MODES,
    AppSettings,
    get_api_key,
    has_api_key,
    load_settings,
    save_settings,
    set_external_api_key,
)
from .voice import SILENCE_PEAK_THRESHOLD, MicRecorder, transcribe_with_gemini, wav_peak_level

# Modern dark-glass palette
BG = "#0B1120"
BG_CARD = "#1E293B"
BG_HOVER = "#334155"
BORDER = "#334155"
FG = "#F8FAFC"
FG_MUTED = "#94A3B8"
ACCENT = "#3B82F6"
ACCENT_HOVER = "#2563EB"
SKY = "#38BDF8"
DANGER = "#EF4444"
DANGER_HOVER = "#DC2626"
SUCCESS = "#10B981"
WARN = "#F59E0B"

PLACEHOLDER = "Ask My Skydive anything, or click Mic to talk…"


def _enable_dpi_awareness() -> None:
    """Keep tkinter, mss, and Win32 SendInput aligned on physical pixels."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _add_hover(widget: tk.Button, normal_bg: str, hover_bg: str) -> None:
    widget.bind("<Enter>", lambda _e: widget.configure(bg=hover_bg))
    widget.bind("<Leave>", lambda _e: widget.configure(bg=normal_bg))


class MySkydiveApp:
    def __init__(self, settings: AppSettings | None = None):
        _enable_dpi_awareness()
        self.settings = settings or load_settings()
        self._stop_event = threading.Event()
        self._confirm_events: list[threading.Event] = []
        self._input_mode = "text"  # "text" | "voice"
        self._busy = False
        self._turns = 0
        self._has_placeholder = True
        self._recorder = MicRecorder()
        self._drag_origin = (0, 0)

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BORDER)
        self.root.resizable(False, False)

        # Position sleek floating pill at top center of the screen
        panel_w, panel_h = 800, 136
        sw = self.root.winfo_screenwidth()
        x = max(0, (sw - panel_w) // 2)
        self.root.geometry(f"{panel_w}x{panel_h}+{x}+38")

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=1, pady=1)

        self.overlay = TeachOverlay(self.root, note_color=self.settings.note_text_color)
        self._build_panel()
        self.root.update_idletasks()
        needed_h = max(panel_h, self.body.winfo_reqheight() + 4)
        self.root.geometry(f"{panel_w}x{needed_h}+{x}+38")
        self._bind_local_shortcuts()
        self._start_hotkeys()

        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _start_drag(self, event) -> None:
        self._drag_origin = (event.x, event.y)

    def _on_drag(self, event) -> None:
        x = self.root.winfo_x() + (event.x - self._drag_origin[0])
        y = self.root.winfo_y() + (event.y - self._drag_origin[1])
        self.root.geometry(f"+{x}+{y}")

    def _build_panel(self) -> None:
        # Top row: drag handle, live status dot + badge, mode toggle, utility buttons
        top = tk.Frame(self.body, bg=BG, padx=14, pady=6)
        top.pack(fill="x")
        top.bind("<Button-1>", self._start_drag)
        top.bind("<B1-Motion>", self._on_drag)

        self.dot_lbl = tk.Label(top, text="●", fg=SUCCESS, bg=BG, font=("Segoe UI", 10), cursor="fleur")
        self.dot_lbl.pack(side="left", padx=(0, 5))
        self.dot_lbl.bind("<Button-1>", self._start_drag)
        self.dot_lbl.bind("<B1-Motion>", self._on_drag)

        brand = tk.Label(top, text=APP_NAME, fg=FG, bg=BG, font=("Segoe UI", 10, "bold"), cursor="fleur")
        brand.pack(side="left")
        brand.bind("<Button-1>", self._start_drag)
        brand.bind("<B1-Motion>", self._on_drag)

        self.status_var = tk.StringVar(value="Ready")
        self.status_lbl = tk.Label(
            top, textvariable=self.status_var, fg=SUCCESS, bg=BG_CARD,
            font=("Segoe UI", 8, "bold"), padx=8, pady=2
        )
        self.status_lbl.pack(side="left", padx=10)

        self.mode_btn = tk.Button(
            top, text=self._mode_label(), command=self.toggle_mode,
            bg=BG_CARD, fg=SKY if self.settings.mode == "show_me" else FG,
            activebackground=BG_HOVER, activeforeground=FG,
            relief="flat", padx=9, pady=2, font=("Segoe UI", 8, "bold"), cursor="hand2"
        )
        self.mode_btn.pack(side="left", padx=2)
        _add_hover(self.mode_btn, BG_CARD, BG_HOVER)

        btn_close = tk.Button(
            top, text="×", command=self.close,
            bg=BG, fg=FG_MUTED, activebackground=DANGER, activeforeground=FG,
            relief="flat", padx=7, pady=0, font=("Segoe UI", 11, "bold"), cursor="hand2"
        )
        btn_close.pack(side="right", padx=(6, 0))
        _add_hover(btn_close, BG, DANGER)

        for label, cmd, fg_c in (
            ("About", self.open_about, FG_MUTED),
            ("Settings", self.open_settings, FG),
            ("Clear Marks", self.clear_marks, FG_MUTED),
        ):
            b = tk.Button(
                top, text=label, command=cmd,
                bg=BG_CARD, fg=fg_c, activebackground=BG_HOVER, activeforeground=FG,
                relief="flat", padx=8, pady=2, font=("Segoe UI", 8), cursor="hand2"
            )
            b.pack(side="right", padx=3)
            _add_hover(b, BG_CARD, BG_HOVER)

        # Middle row: sleek input box, Voice/Text toggle, Mic, Mute, Send, Stop
        mid = tk.Frame(self.body, bg=BG, padx=14, pady=2)
        mid.pack(fill="x")

        entry_wrap = tk.Frame(mid, bg=BORDER, padx=1, pady=1)
        entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.entry = tk.Entry(
            entry_wrap, bg=BG_CARD, fg=FG_MUTED, insertbackground=FG,
            relief="flat", font=("Segoe UI", 10)
        )
        self.entry.pack(fill="x", ipady=6, ipadx=8)
        self.entry.insert(0, PLACEHOLDER)
        self.entry.bind("<FocusIn>", self._on_entry_focus_in)
        self.entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.entry.bind("<Return>", lambda _e: self.on_send())
        self.entry.bind("<Escape>", lambda _e: self.root.focus_set())

        self.vt_btn = tk.Button(
            mid, text=self._vt_label(), command=self.toggle_voice_text,
            bg=BG_CARD, fg=FG, activebackground=BG_HOVER, activeforeground=FG,
            relief="flat", padx=9, pady=6, font=("Segoe UI", 8, "bold"), cursor="hand2"
        )
        self.vt_btn.pack(side="left", padx=2)
        _add_hover(self.vt_btn, BG_CARD, BG_HOVER)

        self.mic_btn = tk.Button(
            mid, text="Mic", command=self.on_mic_click,
            bg=BG_CARD, fg=FG, activebackground=BG_HOVER, activeforeground=FG,
            relief="flat", padx=10, pady=6, font=("Segoe UI", 8, "bold"), cursor="hand2"
        )
        self.mic_btn.pack(side="left", padx=2)
        _add_hover(self.mic_btn, BG_CARD, BG_HOVER)

        self.mute_btn = tk.Button(
            mid, text="Muted" if self.settings.muted else "Mute", command=self.toggle_mute,
            bg=WARN if self.settings.muted else BG_CARD,
            fg="#0B1120" if self.settings.muted else FG_MUTED,
            relief="flat", padx=9, pady=6, font=("Segoe UI", 8, "bold"), cursor="hand2"
        )
        self.mute_btn.pack(side="left", padx=2)

        btn_send = tk.Button(
            mid, text="Send", command=self.on_send,
            bg=ACCENT, fg=FG, activebackground=ACCENT_HOVER, activeforeground=FG,
            relief="flat", padx=14, pady=6, font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        btn_send.pack(side="left", padx=(6, 2))
        _add_hover(btn_send, ACCENT, ACCENT_HOVER)

        btn_stop = tk.Button(
            mid, text="Stop", command=self.emergency_stop,
            bg=DANGER, fg=FG, activebackground=DANGER_HOVER, activeforeground=FG,
            relief="flat", padx=14, pady=6, font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        btn_stop.pack(side="left", padx=2)
        _add_hover(btn_stop, DANGER, DANGER_HOVER)

        # Bottom row: compact reply line + model chip on right
        bot = tk.Frame(self.body, bg=BG, padx=14, pady=4)
        bot.pack(fill="x")

        self.reply_var = tk.StringVar(
            value=f"{self.settings.global_shortcut}: open  •  {self.settings.voice_text_shortcut}: voice/text  •  Esc×2: stop"
        )
        tk.Label(
            bot, textvariable=self.reply_var, fg=FG_MUTED, bg=BG,
            font=("Segoe UI", 8), anchor="w"
        ).pack(side="left", fill="x", expand=True)

        self.chip_var = tk.StringVar(value=self._chip_text())
        tk.Label(
            bot, textvariable=self.chip_var, fg=SKY, bg=BG,
            font=("Segoe UI", 8, "bold"), anchor="e"
        ).pack(side="right", padx=(8, 0))

    def _chip_text(self) -> str:
        stream = "Live" if self.settings.stream_mode == "live" else "Shot"
        return f"{self.settings.model} • {stream} • Turns: {self._turns}"

    def _on_entry_focus_in(self, _e=None) -> None:
        if self._has_placeholder:
            self.entry.delete(0, "end")
            self.entry.configure(fg=FG)
            self._has_placeholder = False

    def _on_entry_focus_out(self, _e=None) -> None:
        if not self.entry.get().strip():
            self.entry.delete(0, "end")
            self.entry.insert(0, PLACEHOLDER)
            self.entry.configure(fg=FG_MUTED)
            self._has_placeholder = True

    def _get_query_text(self) -> str:
        if self._has_placeholder:
            return ""
        return self.entry.get().strip()

    def _set_query_text(self, value: str) -> None:
        self._has_placeholder = False
        self.entry.delete(0, "end")
        self.entry.configure(fg=FG)
        self.entry.insert(0, value)

    def _bind_local_shortcuts(self) -> None:
        self.root.bind("<Control-d>", lambda _e: self.toggle_voice_text())
        self.root.bind("<Control-D>", lambda _e: self.toggle_voice_text())

    def _start_hotkeys(self) -> None:
        if hasattr(self, "hotkeys") and self.hotkeys:
            self.hotkeys.stop()
        self.hotkeys = GlobalHotkeyListener(
            hotkeys={
                1: (self.settings.global_shortcut, lambda: self.root.after(0, self.show_and_focus)),
                2: (self.settings.voice_text_shortcut, lambda: self.root.after(0, self.toggle_voice_text)),
            },
            on_double_esc=lambda: self.root.after(0, self.emergency_stop),
        )
        self.hotkeys.start()

    def _mode_label(self) -> str:
        return "Show me how" if self.settings.mode == "show_me" else "Do it for me"

    def _vt_label(self) -> str:
        return "Voice" if self._input_mode == "voice" else "Text"

    def set_status(self, text: str, color: str = SUCCESS) -> None:
        self.status_var.set(text)
        self.status_lbl.configure(fg=color)
        self.dot_lbl.configure(fg=color)

    def show_and_focus(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.entry.focus_force()

    def toggle_mode(self) -> None:
        self.settings.mode = "show_me" if self.settings.mode == "do_it" else "do_it"
        save_settings(self.settings)
        self.mode_btn.configure(
            text=self._mode_label(),
            fg=SKY if self.settings.mode == "show_me" else FG,
        )
        self.set_status("Teach mode" if self.settings.mode == "show_me" else "Do mode", SKY if self.settings.mode == "show_me" else SUCCESS)

    def toggle_voice_text(self) -> None:
        self._input_mode = "voice" if self._input_mode == "text" else "text"
        self.vt_btn.configure(text=self._vt_label())
        if self._input_mode == "voice":
            self.set_status("Voice ready" if not self.settings.muted else "Mic muted", WARN)
        else:
            self.set_status("Ready", SUCCESS)
            self.entry.focus_force()

    def toggle_mute(self) -> None:
        self.settings.muted = not self.settings.muted
        save_settings(self.settings)
        self.mute_btn.configure(
            text="Muted" if self.settings.muted else "Mute",
            bg=WARN if self.settings.muted else BG_CARD,
            fg="#0B1120" if self.settings.muted else FG_MUTED,
        )
        self.set_status("Mic muted" if self.settings.muted else "Ready", WARN if self.settings.muted else SUCCESS)

    def on_mic_click(self) -> None:
        if self.settings.muted:
            self.set_status("Mic is muted", WARN)
            return
        if not self._recorder.recording:
            if not self._ensure_consent():
                self.set_status("Consent declined", WARN)
                return
            try:
                self._recorder.start()
                self._input_mode = "voice"
                self.vt_btn.configure(text=self._vt_label())
                self.mic_btn.configure(text="Stop Mic", bg=DANGER, fg=FG)
                self.set_status("Listening…", DANGER)
                self.reply_var.set("Speak your request, then click Stop Mic.")
            except Exception as exc:
                self.set_status("Mic error", DANGER)
                self.reply_var.set(f"Could not open microphone: {exc}")
            return

        self.mic_btn.configure(text="Mic", bg=BG_CARD, fg=FG)
        wav = self._recorder.stop_wav()
        if not wav:
            self.set_status("No audio", WARN)
            return
        peak = wav_peak_level(wav)
        if peak < SILENCE_PEAK_THRESHOLD:
            self.set_status("Mic silent", WARN)
            self.reply_var.set("No mic sound detected — check mic mute or Windows Sound > Input volume.")
            return
        key = get_api_key("gemini")
        if not key:
            self.set_status("No Gemini key", DANGER)
            self.reply_var.set("Save a Gemini API key in Settings for voice input.")
            return
        self.set_status("Transcribing…", ACCENT)
        self.reply_var.set("Converting speech to text…")

        def transcribe_worker():
            try:
                text = transcribe_with_gemini(wav, key)
            except Exception as exc:
                msg = str(exc)[:140]
                self.root.after(0, lambda m=msg: (self.set_status("Voice error", DANGER), self.reply_var.set(m)))
                return

            def finish():
                if not text:
                    self.set_status("Heard nothing", WARN)
                    self.reply_var.set("Try speaking a bit closer to the mic.")
                    return
                self._set_query_text(text)
                self.on_send()

            self.root.after(0, finish)

        threading.Thread(target=transcribe_worker, daemon=True).start()

    def clear_marks(self) -> None:
        self.overlay.clear()
        self.set_status("Marks cleared", FG_MUTED)

    def emergency_stop(self) -> None:
        self._stop_event.set()
        for ev in list(self._confirm_events):
            ev.set()
        self._confirm_events.clear()
        if self._recorder.recording:
            self._recorder.stop_wav()
            self.mic_btn.configure(text="Mic", bg=BG_CARD, fg=FG)
        self.overlay.hide_cursor()
        self.overlay.clear()
        self._busy = False
        self.set_status("Stopped (Esc×2)", DANGER)
        self.reply_var.set("Stopped safely. Nothing else will run.")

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
            f"My Skydive will send {scope}, your request text, and (if used) microphone audio "
            f"to:\n\n    {self.settings.provider_label()}\n"
            f"    Model: {self.settings.model}\n\n"
            "Do you agree to continue?"
        )
        ok = messagebox.askyesno(f"{APP_NAME} — Privacy Consent", msg, parent=self.root)
        if ok:
            self.settings.mark_consent_accepted()
            save_settings(self.settings)
        return ok

    def on_send(self) -> None:
        text = self._get_query_text()
        if not text:
            return
        if self._busy:
            self.set_status("Busy… press Stop", WARN)
            return

        if not self._ensure_consent():
            self.set_status("Consent declined", WARN)
            self.reply_var.set("Nothing was captured or sent.")
            return

        reason = requires_confirmation(text)
        if reason:
            confirmed = messagebox.askyesno(
                f"{APP_NAME} — Confirm Action",
                f"{reason}\n\nRequest: {text}\n\nAllow this request?",
                default="no",
                parent=self.root,
            )
            if not confirmed:
                self.set_status("Cancelled", WARN)
                self.reply_var.set("Sensitive action cancelled by you.")
                return

        self._stop_event.clear()
        self._busy = True
        self._turns += 1
        self.chip_var.set(self._chip_text())
        self.set_status("Thinking…", ACCENT)
        self.reply_var.set(f"Asking {self.settings.provider}:{self.settings.model}…")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        def ask_confirm(prompt_text: str) -> bool:
            done_ev = threading.Event()
            self._confirm_events.append(done_ev)
            answer = [False]

            def show():
                try:
                    answer[0] = messagebox.askyesno(
                        f"{APP_NAME} — Confirm Action",
                        prompt_text,
                        default="no",
                        parent=self.root,
                    )
                finally:
                    done_ev.set()

            self.root.after(0, show)
            done_ev.wait(timeout=120.0)
            if done_ev in self._confirm_events:
                self._confirm_events.remove(done_ev)
            return answer[0]

        def worker():
            if self.settings.mode == "show_me":
                res = run_request(
                    text,
                    self.settings,
                    is_stopped=self._stop_event.is_set,
                    capture_frame=(self.settings.provider != "fake"),
                )
                self.root.after(0, lambda r=res: self._on_result(r))
                return

            history = f"User goal: {text}"
            max_steps = 6
            last_res = None
            for step in range(1, max_steps + 1):
                if self._stop_event.is_set():
                    break
                self.root.after(0, lambda s=step: self.set_status(f"Step {s}/{max_steps}…", ACCENT))
                res = run_request(
                    history,
                    self.settings,
                    is_stopped=self._stop_event.is_set,
                    capture_frame=(self.settings.provider != "fake"),
                )
                last_res = res
                if not res.ok or res.blocked_by_stop or not res.action_ops:
                    break
                self.root.after(0, lambda s=step: self.set_status(f"Acting ({s})…", WARN))
                executed, _msg, saw_done = execute_actions(
                    res.action_ops,
                    screen_w=sw,
                    screen_h=sh,
                    action_delay_s=self.settings.action_delay_s(),
                    is_stopped=self._stop_event.is_set,
                    on_cursor=lambda cx, cy, kind: self.root.after(
                        0, lambda x=cx, y=cy, k=kind: self.overlay.show_cursor(x, y, k)
                    ),
                    on_say=lambda m: self.root.after(0, lambda msg=m: self.reply_var.set(msg[:140])),
                    confirm_fn=ask_confirm,
                )
                if saw_done or self._stop_event.is_set():
                    break
                history += f"\nPrevious step ran {executed} action(s). Look at the new screen and continue or output done \"...\"."
            self.root.after(0, self.overlay.hide_cursor)
            self.root.after(0, lambda r=last_res: self._on_result(r))

        threading.Thread(target=worker, daemon=True).start()

    def _on_result(self, res) -> None:
        self._busy = False
        if res is None or res.blocked_by_stop:
            self.set_status("Stopped", DANGER)
            return
        if not res.ok:
            self.set_status("Error", DANGER)
            self.reply_var.set((res.error or "Request failed")[:140])
            return

        if self.settings.mode == "show_me" and res.draw_ops:
            count = self.overlay.apply(res.draw_ops, note_color=self.settings.note_text_color, normalized=True)
            self.set_status(f"Drew {count} mark(s)", SKY)
        else:
            self.set_status(f"Done ({res.timing.total_ms:.0f} ms)", SUCCESS)

        single = " ".join(res.reply.splitlines()).strip()
        if single:
            self.reply_var.set(single[:140])

    def open_settings(self) -> None:
        win = tk.Toplevel(self.root)
        win.title(f"{APP_NAME} — Settings")
        win.configure(bg=BG)
        win.attributes("-topmost", True)
        win.geometry("520x590")
        win.transient(self.root)
        win.grab_set()

        tk.Label(
            win, text=f"{APP_NAME} Settings", fg=FG, bg=BG,
            font=("Segoe UI", 12, "bold"), anchor="w"
        ).pack(fill="x", padx=16, pady=(12, 6))

        pad = {"padx": 16, "pady": 4}
        prov_var = tk.StringVar(value=self.settings.provider)
        model_var = tk.StringVar(value=self.settings.model)
        mspeed_var = tk.StringVar(value=self.settings.model_speed)
        aspeed_var = tk.StringVar(value=self.settings.action_speed)
        hotkey_var = tk.StringVar(value=self.settings.global_shortcut)
        vt_hotkey_var = tk.StringVar(value=self.settings.voice_text_shortcut)
        stream_var = tk.StringVar(value=self.settings.stream_mode)
        private_var = tk.StringVar(value=self.settings.private_app)
        color_var = tk.StringVar(value=self.settings.note_text_color)
        new_key_var = tk.StringVar(value="")
        key_status_var = tk.StringVar()

        def refresh_key_status():
            ok = has_api_key(prov_var.get())
            key_status_var.set("API key (Saved)" if ok else "API key (Missing)")

        def row(label_widget, widget_fn):
            fr = tk.Frame(win, bg=BG)
            fr.pack(fill="x", **pad)
            label_widget(fr).pack(side="left")
            w = widget_fn(fr)
            w.pack(side="left", fill="x", expand=True)
            return w

        def lbl(text: str):
            return lambda f: tk.Label(f, text=text, fg=FG_MUTED, bg=BG, width=20, anchor="w", font=("Segoe UI", 9))

        def on_prov_change(_e=None):
            p = prov_var.get()
            if p in DEFAULT_MODELS:
                model_var.set(DEFAULT_MODELS[p])
            refresh_key_status()

        cb_prov = row(lbl("Model provider"), lambda f: ttk.Combobox(f, textvariable=prov_var, values=VALID_PROVIDERS, state="readonly"))
        cb_prov.bind("<<ComboboxSelected>>", on_prov_change)
        row(lbl("Model name"), lambda f: tk.Entry(f, textvariable=model_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))
        row(lbl("Model speed"), lambda f: ttk.Combobox(f, textvariable=mspeed_var, values=VALID_MODEL_SPEEDS, state="readonly"))
        row(lbl("Action speed"), lambda f: ttk.Combobox(f, textvariable=aspeed_var, values=VALID_ACTION_SPEEDS, state="readonly"))
        row(lbl("Global shortcut"), lambda f: tk.Entry(f, textvariable=hotkey_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))
        row(lbl("Voice/text shortcut"), lambda f: tk.Entry(f, textvariable=vt_hotkey_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))
        row(lbl("Capture mode"), lambda f: ttk.Combobox(f, textvariable=stream_var, values=VALID_STREAM_MODES, state="readonly"))
        row(lbl("Limit to app (opt.)"), lambda f: tk.Entry(f, textvariable=private_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))

        cfr = tk.Frame(win, bg=BG)
        cfr.pack(fill="x", **pad)
        tk.Label(cfr, text="Note text color", fg=FG_MUTED, bg=BG, width=20, anchor="w", font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(cfr, textvariable=color_var, bg=BG_CARD, fg=FG, width=10, relief="flat").pack(side="left")

        def pick_color():
            chosen = colorchooser.askcolor(color=color_var.get(), parent=win)
            if chosen and chosen[1]:
                color_var.set(chosen[1])

        tk.Button(cfr, text="Pick…", command=pick_color, bg=BG_CARD, fg=FG, relief="flat", padx=8, cursor="hand2").pack(side="left", padx=6)

        refresh_key_status()
        row(
            lambda f: tk.Label(f, textvariable=key_status_var, fg=SUCCESS if has_api_key(prov_var.get()) else WARN, bg=BG, width=20, anchor="w", font=("Segoe UI", 9)),
            lambda f: tk.Entry(f, textvariable=new_key_var, show="*", bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"),
        )

        tk.Label(
            win, text="Custom instructions (added to every request):",
            fg=FG_MUTED, bg=BG, anchor="w", font=("Segoe UI", 9)
        ).pack(fill="x", padx=16, pady=(10, 2))
        instr_box = tk.Text(win, height=5, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat", font=("Segoe UI", 9))
        instr_box.pack(fill="x", padx=16, pady=2)
        instr_box.insert("1.0", self.settings.custom_instructions)

        def on_save():
            self.settings.provider = prov_var.get()
            self.settings.model = model_var.get().strip()
            self.settings.model_speed = mspeed_var.get()
            self.settings.action_speed = aspeed_var.get()
            self.settings.global_shortcut = hotkey_var.get().strip() or "Ctrl+Space"
            self.settings.voice_text_shortcut = vt_hotkey_var.get().strip() or "Ctrl+D"
            self.settings.stream_mode = stream_var.get()
            self.settings.private_app = private_var.get().strip()
            self.settings.note_text_color = color_var.get().strip() or "#FFD60A"
            self.settings.custom_instructions = instr_box.get("1.0", "end").strip()
            save_settings(self.settings)

            if new_key_var.get().strip():
                set_external_api_key(self.settings.provider, new_key_var.get().strip())

            self.overlay.set_note_color(self.settings.note_text_color)
            self._start_hotkeys()
            self.chip_var.set(self._chip_text())
            self.set_status("Settings saved", SUCCESS)
            self.reply_var.set(
                f"{self.settings.global_shortcut}: open  •  {self.settings.voice_text_shortcut}: voice/text  •  Esc×2: stop"
            )
            win.destroy()

        bfr = tk.Frame(win, bg=BG, pady=14)
        bfr.pack(fill="x", padx=16)
        b_save = tk.Button(bfr, text="Save", command=on_save, bg=ACCENT, fg=FG, relief="flat", padx=20, pady=6, font=("Segoe UI", 9, "bold"), cursor="hand2")
        b_save.pack(side="right", padx=4)
        _add_hover(b_save, ACCENT, ACCENT_HOVER)
        b_cancel = tk.Button(bfr, text="Cancel", command=win.destroy, bg=BG_CARD, fg=FG_MUTED, relief="flat", padx=14, pady=6, cursor="hand2")
        b_cancel.pack(side="right", padx=4)
        _add_hover(b_cancel, BG_CARD, BG_HOVER)

    def open_about(self) -> None:
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME} v{APP_VERSION}\n\n"
            f"{APP_CREDIT}\n\n"
            "Safety features kept active:\n"
            "• Consent before any screen capture or send\n"
            "• Confirmation before sending, deleting, buying, or paying\n"
            "• Double-Esc emergency stop from any app\n\n"
            f"{LICENSE_TEXT}",
            parent=self.root,
        )

    def close(self) -> None:
        self._stop_event.set()
        for ev in list(self._confirm_events):
            ev.set()
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            if self._recorder.recording:
                self._recorder.stop_wav()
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
