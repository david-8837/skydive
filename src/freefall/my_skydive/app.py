"""My Skydive — Windows desktop floating panel, settings, and teach overlay."""

from __future__ import annotations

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
from .voice import MicRecorder, transcribe_with_gemini

BG = "#111827"
BG_CARD = "#1F2937"
FG = "#F9FAFB"
FG_MUTED = "#9CA3AF"
ACCENT = "#3B82F6"
DANGER = "#EF4444"
SUCCESS = "#10B981"
WARN = "#F59E0B"


class MySkydiveApp:
    def __init__(self, settings: AppSettings | None = None):
        self.settings = settings or load_settings()
        self._stop_event = threading.Event()
        self._input_mode = "text"  # "text" | "voice"
        self._busy = False
        self._recorder = MicRecorder()
        self._drag_origin = (0, 0)

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#334155")  # crisp 1px border around floating pill
        self.root.resizable(False, False)

        # Position floating pill at top center of the screen
        panel_w, panel_h = 740, 118
        sw = self.root.winfo_screenwidth()
        x = max(0, (sw - panel_w) // 2)
        self.root.geometry(f"{panel_w}x{panel_h}+{x}+12")

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=1, pady=1)

        self.overlay = TeachOverlay(self.root, note_color=self.settings.note_text_color)
        self._build_panel()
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
        # Top row: Drag handle, Brand, status badge, mode toggle, utility buttons
        top = tk.Frame(self.body, bg=BG, padx=12, pady=6)
        top.pack(fill="x")
        top.bind("<Button-1>", self._start_drag)
        top.bind("<B1-Motion>", self._on_drag)

        brand = tk.Label(top, text=f"●  {APP_NAME}", fg=ACCENT, bg=BG, font=("Segoe UI", 10, "bold"), cursor="fleur")
        brand.pack(side="left")
        brand.bind("<Button-1>", self._start_drag)
        brand.bind("<B1-Motion>", self._on_drag)

        self.status_var = tk.StringVar(value="Ready")
        self.status_lbl = tk.Label(
            top, textvariable=self.status_var, fg=SUCCESS, bg=BG_CARD,
            font=("Segoe UI", 9, "bold"), padx=8, pady=2
        )
        self.status_lbl.pack(side="left", padx=10)

        self.mode_btn = tk.Button(
            top, text=self._mode_label(), command=self.toggle_mode,
            bg=BG_CARD, fg=FG, relief="flat", padx=8, pady=2, font=("Segoe UI", 9)
        )
        self.mode_btn.pack(side="left", padx=4)

        tk.Button(
            top, text="×", command=self.close,
            bg=BG, fg=FG_MUTED, relief="flat", padx=6, pady=0, font=("Segoe UI", 12, "bold")
        ).pack(side="right", padx=(4, 0))
        tk.Button(
            top, text="About", command=self.open_about,
            bg=BG_CARD, fg=FG_MUTED, relief="flat", padx=7, pady=2, font=("Segoe UI", 8)
        ).pack(side="right", padx=2)
        tk.Button(
            top, text="Settings", command=self.open_settings,
            bg=BG_CARD, fg=FG, relief="flat", padx=8, pady=2, font=("Segoe UI", 9)
        ).pack(side="right", padx=4)
        tk.Button(
            top, text="Clear Marks", command=self.clear_marks,
            bg=BG_CARD, fg=FG_MUTED, relief="flat", padx=7, pady=2, font=("Segoe UI", 8)
        ).pack(side="right", padx=4)

        # Middle row: Text box, Mic / Voice-Text toggle, Mute, Send, Stop
        mid = tk.Frame(self.body, bg=BG, padx=12, pady=2)
        mid.pack(fill="x")

        self.entry = tk.Entry(
            mid, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat",
            font=("Segoe UI", 11)
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self.on_send())

        self.vt_btn = tk.Button(
            mid, text=self._vt_label(), command=self.toggle_voice_text,
            bg=BG_CARD, fg=FG, relief="flat", padx=8, pady=5, font=("Segoe UI", 9)
        )
        self.vt_btn.pack(side="left", padx=2)

        self.mic_btn = tk.Button(
            mid, text="Mic", command=self.on_mic_click,
            bg=BG_CARD, fg=FG, relief="flat", padx=8, pady=5, font=("Segoe UI", 9)
        )
        self.mic_btn.pack(side="left", padx=2)

        self.mute_btn = tk.Button(
            mid, text="Muted" if self.settings.muted else "Mute", command=self.toggle_mute,
            bg=WARN if self.settings.muted else BG_CARD,
            fg="#111827" if self.settings.muted else FG_MUTED,
            relief="flat", padx=8, pady=5, font=("Segoe UI", 9)
        )
        self.mute_btn.pack(side="left", padx=2)

        tk.Button(
            mid, text="Send", command=self.on_send,
            bg=ACCENT, fg=FG, relief="flat", padx=12, pady=5, font=("Segoe UI", 9, "bold")
        ).pack(side="left", padx=(6, 2))

        tk.Button(
            mid, text="Stop", command=self.emergency_stop,
            bg=DANGER, fg=FG, relief="flat", padx=12, pady=5, font=("Segoe UI", 9, "bold")
        ).pack(side="left", padx=2)

        # Bottom row: short reply / hint
        self.reply_var = tk.StringVar(
            value=f"{self.settings.global_shortcut}: open | {self.settings.voice_text_shortcut}: voice/text | Esc×2: stop"
        )
        tk.Label(
            self.body, textvariable=self.reply_var, fg=FG_MUTED, bg=BG,
            font=("Segoe UI", 8), anchor="w", padx=12
        ).pack(fill="x", pady=(2, 4))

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

    def show_and_focus(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.entry.focus_force()

    def toggle_mode(self) -> None:
        self.settings.mode = "show_me" if self.settings.mode == "do_it" else "do_it"
        save_settings(self.settings)
        self.mode_btn.configure(text=self._mode_label())
        self.set_status("Teach mode" if self.settings.mode == "show_me" else "Do mode", ACCENT)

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
            fg="#111827" if self.settings.muted else FG_MUTED,
        )
        if self.settings.muted:
            self.set_status("Mic muted", WARN)
        else:
            self.set_status("Ready", SUCCESS)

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

        # Stop recording & transcribe with Gemini
        self.mic_btn.configure(text="Mic", bg=BG_CARD, fg=FG)
        wav = self._recorder.stop_wav()
        if not wav:
            self.set_status("No audio", WARN)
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
                self.root.after(0, lambda: (self.set_status("Voice error", DANGER), self.reply_var.set(str(exc)[:140])))
                return
            def finish():
                if not text:
                    self.set_status("Heard nothing", WARN)
                    self.reply_var.set("Try speaking a bit closer to the mic.")
                    return
                self.entry.delete(0, "end")
                self.entry.insert(0, text)
                self.on_send()
            self.root.after(0, finish)

        threading.Thread(target=transcribe_worker, daemon=True).start()

    def clear_marks(self) -> None:
        self.overlay.clear()
        self.set_status("Marks cleared", FG_MUTED)

    def emergency_stop(self) -> None:
        self._stop_event.set()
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
        text = self.entry.get().strip()
        if not text:
            return
        if self._busy:
            self.set_status("Busy… press Stop", WARN)
            return

        # Consent before any capture or network send
        if not self._ensure_consent():
            self.set_status("Consent declined", WARN)
            self.reply_var.set("Nothing was captured or sent.")
            return

        # Safety confirmation before send / delete / buy / pay / credentials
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
        self.set_status("Thinking…", ACCENT)
        self.reply_var.set(f"Asking {self.settings.provider}:{self.settings.model}…")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        def ask_confirm(prompt_text: str) -> bool:
            done_ev = threading.Event()
            answer = [False]
            def show():
                answer[0] = messagebox.askyesno(
                    f"{APP_NAME} — Confirm Action",
                    prompt_text,
                    default="no",
                    parent=self.root,
                )
                done_ev.set()
            self.root.after(0, show)
            done_ev.wait()
            return answer[0]

        def worker():
            # Show me how: single draw turn, NEVER executes clicks or keys!
            if self.settings.mode == "show_me":
                res = run_request(
                    text,
                    self.settings,
                    is_stopped=self._stop_event.is_set,
                    capture_frame=(self.settings.provider != "fake"),
                )
                self.root.after(0, lambda: self._on_result(res))
                return

            # Do it for me: real multi-step See -> Think -> Act loop (max 6 steps)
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
                if not res.ok or res.blocked_by_stop:
                    break
                if not res.action_ops:
                    break
                self.root.after(0, lambda s=step: self.set_status(f"Acting ({s})…", WARN))
                executed, msg, saw_done = execute_actions(
                    res.action_ops,
                    screen_w=sw,
                    screen_h=sh,
                    action_delay_s=self.settings.action_delay_s(),
                    is_stopped=self._stop_event.is_set,
                    on_cursor=lambda cx, cy, kind: self.root.after(
                        0, lambda: self.overlay.show_cursor(cx, cy, f"{kind}")
                    ),
                    on_say=lambda m: self.root.after(0, lambda: self.reply_var.set(m[:140])),
                    confirm_fn=ask_confirm,
                )
                if saw_done or self._stop_event.is_set():
                    break
                history += f"\nPrevious step ran {executed} action(s). Look at the new screen and continue or output done \"...\"."
            self.root.after(0, lambda: self.overlay.hide_cursor())
            self.root.after(0, lambda: self._on_result(last_res))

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
            count = self.overlay.apply(res.draw_ops, note_color=self.settings.note_text_color)
            self.set_status(f"Drew {count} mark(s)", SUCCESS)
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
        win.geometry("500x560")
        win.transient(self.root)
        win.grab_set()

        pad = {"padx": 14, "pady": 4}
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

        def row(label: str, widget_fn):
            fr = tk.Frame(win, bg=BG)
            fr.pack(fill="x", **pad)
            tk.Label(fr, text=label, fg=FG, bg=BG, width=20, anchor="w", font=("Segoe UI", 9)).pack(side="left")
            w = widget_fn(fr)
            w.pack(side="left", fill="x", expand=True)
            return w

        def on_prov_change(_e=None):
            p = prov_var.get()
            if p in DEFAULT_MODELS:
                model_var.set(DEFAULT_MODELS[p])

        cb_prov = row("Model provider", lambda f: ttk.Combobox(f, textvariable=prov_var, values=VALID_PROVIDERS, state="readonly"))
        cb_prov.bind("<<ComboboxSelected>>", on_prov_change)
        row("Model name", lambda f: tk.Entry(f, textvariable=model_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))
        row("Model speed", lambda f: ttk.Combobox(f, textvariable=mspeed_var, values=VALID_MODEL_SPEEDS, state="readonly"))
        row("Action speed", lambda f: ttk.Combobox(f, textvariable=aspeed_var, values=VALID_ACTION_SPEEDS, state="readonly"))
        row("Global shortcut", lambda f: tk.Entry(f, textvariable=hotkey_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))
        row("Voice/text shortcut", lambda f: tk.Entry(f, textvariable=vt_hotkey_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))
        row("Capture mode", lambda f: ttk.Combobox(f, textvariable=stream_var, values=VALID_STREAM_MODES, state="readonly"))
        row("Limit to app (opt.)", lambda f: tk.Entry(f, textvariable=private_var, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))

        cfr = tk.Frame(win, bg=BG)
        cfr.pack(fill="x", **pad)
        tk.Label(cfr, text="Note text color", fg=FG, bg=BG, width=20, anchor="w", font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(cfr, textvariable=color_var, bg=BG_CARD, fg=FG, width=10, relief="flat").pack(side="left")
        def pick_color():
            chosen = colorchooser.askcolor(color=color_var.get(), parent=win)
            if chosen and chosen[1]:
                color_var.set(chosen[1])
        tk.Button(cfr, text="Pick…", command=pick_color, bg=BG_CARD, fg=FG, relief="flat", padx=8).pack(side="left", padx=6)

        key_status = "Key saved" if has_api_key(prov_var.get()) else "Key missing"
        row(f"API key ({key_status})", lambda f: tk.Entry(f, textvariable=new_key_var, show="*", bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat"))

        tk.Label(win, text="Custom instructions (added to every request):", fg=FG, bg=BG, anchor="w", font=("Segoe UI", 9)).pack(fill="x", padx=14, pady=(8, 2))
        instr_box = tk.Text(win, height=5, bg=BG_CARD, fg=FG, insertbackground=FG, relief="flat", font=("Segoe UI", 9))
        instr_box.pack(fill="x", padx=14, pady=2)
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
            self.set_status("Settings saved", SUCCESS)
            self.reply_var.set(
                f"{self.settings.global_shortcut}: open | {self.settings.voice_text_shortcut}: voice/text | Esc×2: stop"
            )
            win.destroy()

        bfr = tk.Frame(win, bg=BG, pady=12)
        bfr.pack(fill="x", padx=14)
        tk.Button(bfr, text="Save", command=on_save, bg=ACCENT, fg=FG, relief="flat", padx=18, pady=6, font=("Segoe UI", 9, "bold")).pack(side="right", padx=4)
        tk.Button(bfr, text="Cancel", command=win.destroy, bg=BG_CARD, fg=FG_MUTED, relief="flat", padx=12, pady=6).pack(side="right", padx=4)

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
        try:
            self.hotkeys.stop()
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
