"""My Skydive — macOS/Muelle-style sidebar Settings window + Dynamic Island + Real-time Live voice."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, messagebox, ttk

from PIL import Image, ImageDraw, ImageTk

from . import APP_CREDIT, APP_NAME, APP_VERSION, LICENSE_TEXT
from .autostart import is_autostart_enabled, set_autostart
from .executor import execute_actions
from .history import clear_history, load_history
from .hotkeys import GlobalHotkeyListener
from .icons import make_card_icon, make_sidebar_badge
from .island import DynamicIsland
from .live_session import RealTimeLiveSession
from .logger import default_log_path, log_error
from .memory import add_memory, load_memories, remove_memory
from .overlay import TeachOverlay
from .routines import add_routine, load_routines, remove_routine
from .runner import requires_confirmation, run_request
from .updater import check_for_updates
from .settings import (
    DEFAULT_MODELS,
    VALID_PROVIDERS,
    VALID_VOICES,
    VOICE_FROM_LABEL,
    VOICE_LABELS,
    AppSettings,
    has_api_key,
    load_settings,
    save_settings,
    set_external_api_key,
)
from .voice import list_input_devices, resolve_input_device
from .voice_preview import preview_voice_async
from .wake import LocalWakeWordListener
from .theme import (
    AMBER,
    BLUE,
    BLUE_HOVER,
    CARD_BG,
    CARD_SELECTED_BG,
    CONTENT_BG,
    DIVIDER,
    FG,
    FG_MUTED,
    GREEN,
    INPUT_BG,
    NAV_ITEMS,
    SIDEBAR_BG,
    _apply_rounded_corners,
    _enable_dpi_awareness,
    _round_rect_img,
    _smooth_circle_img,
)


class MySkydiveApp:
    """Muelle-style sidebar Settings window; Start launches the top-center Dynamic Island."""

    def __init__(self, settings: AppSettings | None = None):
        _enable_dpi_awareness()
        self.settings = settings or load_settings()
        self._live: RealTimeLiveSession | None = None
        self._active = False
        self._current_tab = "general"

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)  # remove Windows title bar completely
        self.root.configure(bg=DIVIDER)   # subtle 1px outer frame border
        w, h = 920, 740
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self._normal_geom = f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}"
        self.root.geometry(self._normal_geom)
        self._maximized = False
        self._drag_origin = (0, 0)

        self._shell = tk.Frame(self.root, bg=CONTENT_BG)
        self._shell.pack(fill="both", expand=True, padx=1, pady=1)
        _apply_rounded_corners(self.root)

        # Apply custom mint-green cloud-cursor logo as window/taskbar icon
        self._app_icon = None
        self._sidebar_logo = None
        logo_png = Path(__file__).parent / "assets" / "logo.png"
        if logo_png.exists():
            try:
                im = Image.open(logo_png).convert("RGBA")
                self._app_icon = ImageTk.PhotoImage(im.resize((64, 64), Image.Resampling.LANCZOS), master=self.root)
                self._sidebar_logo = ImageTk.PhotoImage(im.resize((24, 24), Image.Resampling.LANCZOS), master=self.root)
                self.root.iconphoto(True, self._app_icon)
            except Exception:
                pass

        # Shared form state variables across all sidebar tabs
        self.prov_var = tk.StringVar(value=self.settings.provider)
        self.model_var = tk.StringVar(value=self.settings.model)
        self.mode_var = tk.StringVar(value=self.settings.mode)
        self.stream_var = tk.StringVar(value=self.settings.stream_mode)
        self.mspeed_var = tk.StringVar(value=self.settings.model_speed)
        self.aspeed_var = tk.StringVar(value=self.settings.action_speed)
        self.cspeed_var = tk.StringVar(value=self.settings.click_speed)
        self.voice_var = tk.StringVar(value=VOICE_LABELS.get(self.settings.voice_name, VOICE_LABELS["Aoede"]))
        self.sound_cues_var = tk.BooleanVar(value=self.settings.sound_cues)
        self.hotkey_var = tk.StringVar(value=self.settings.global_shortcut)
        self.vt_hotkey_var = tk.StringVar(value=self.settings.voice_text_shortcut)
        self.private_var = tk.StringVar(value=self.settings.private_app)
        self.color_var = tk.StringVar(value=self.settings.note_text_color)
        self.new_key_var = tk.StringVar(value="")
        self.user_name_var = tk.StringVar(value=self.settings.user_name)
        self.user_role_var = tk.StringVar(value=self.settings.user_role)
        self.user_bio_text = self.settings.user_bio
        self.confirm_close_var = tk.BooleanVar(value=self.settings.confirm_close_shortcuts)
        self.mic_device_var = tk.StringVar(value=self.settings.mic_device or "System Default")
        self.wake_word_var = tk.BooleanVar(value=self.settings.wake_word_enabled)
        self.double_space_var = tk.BooleanVar(value=self.settings.double_space_wake)
        self._mic_test_stream = None
        self._mic_test_running = False
        self._wake_listener: LocalWakeWordListener | None = None
        self._bio_widget: tk.Text | None = None
        self.custom_instructions_text = self.settings.custom_instructions
        self.status_var = tk.StringVar(value="Ready to launch")

        self.overlay = TeachOverlay(self.root, note_color=self.settings.note_text_color)
        self.island = DynamicIsland(
            self.root,
            on_toggle_pause=self.toggle_pause,
            on_stop=self.stop_session,
            on_open_settings=self.open_settings_window,
            on_send_text=self.send_text_to_live,
            on_toggle_mute=self.toggle_mute,
            muted=self.settings.muted,
        )

        self._nav_buttons: dict[str, tk.Frame] = {}
        self._nav_labels: dict[str, list[tk.Label]] = {}
        self._card_groups: dict[str, list[tuple[str, tk.Frame, tk.Label]]] = {}
        self._instr_widget: tk.Text | None = None

        self._build_shell()
        self._pages: dict[str, tk.Frame] = {}
        self._active_page: tk.Frame | None = None
        self._prebuild_all_pages()
        self.show_tab("profile")
        self._start_hotkeys()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _start_drag(self, event) -> None:
        if self._maximized:
            return
        if sys.platform == "win32":
            try:
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                ctypes.windll.user32.ReleaseCapture()
                # Native Windows title-bar drag (WM_NCLBUTTONDOWN = 0xA1, HTCAPTION = 2)
                ctypes.windll.user32.SendMessageW(hwnd, 0x00A1, 2, 0)
                return
            except Exception:
                pass
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag(self, event) -> None:
        if self._maximized or sys.platform == "win32":
            return
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self.root.geometry(f"+{x}+{y}")

    def _bind_drag(self, widget: tk.Misc) -> None:
        widget.bind("<ButtonPress-1>", self._start_drag, add="+")
        widget.bind("<B1-Motion>", self._on_drag, add="+")

    def _minimize_window(self) -> None:
        # Windows overrideredirect windows need temporary restore to minimize cleanly
        self.root.overrideredirect(False)
        self.root.iconify()
        self.root.bind("<Map>", self._on_restore_from_min, add="+")

    def _on_restore_from_min(self, _e=None) -> None:
        if self.root.state() == "normal":
            self.root.overrideredirect(True)
            self.root.unbind("<Map>")

    def _toggle_maximize(self) -> None:
        if not self._maximized:
            self._normal_geom = self.root.geometry()
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            self.root.geometry(f"{sw}x{sh - 40}+0+0")
            self._maximized = True
        else:
            self.root.geometry(self._normal_geom)
            self._maximized = False

    def _build_shell(self) -> None:
        # Left sidebar
        self.sidebar = tk.Frame(self._shell, bg=SIDEBAR_BG, width=215)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        # Working macOS traffic-light dots (Close / Minimize / Maximize) + drag area
        dots = tk.Frame(self.sidebar, bg=SIDEBAR_BG, padx=14, pady=14)
        dots.pack(fill="x")
        dots.bind("<ButtonPress-1>", self._start_drag)
        dots.bind("<B1-Motion>", self._on_drag)

        dot_defs = (
            ("#FF5F57", "x", "#4D0000", self.close),
            ("#FEBC2E", "-", "#5C3C00", self._minimize_window),
            ("#28C840", "+", "#004D12", self._toggle_maximize),
        )
        self._dot_imgs: list[tuple[tk.Label, ImageTk.PhotoImage, ImageTk.PhotoImage]] = []
        for fill, glyph, gcolor, cmd in dot_defs:
            img_idle = ImageTk.PhotoImage(_smooth_circle_img(14, fill, SIDEBAR_BG), master=self.root)
            img_hov = ImageTk.PhotoImage(_smooth_circle_img(14, fill, SIDEBAR_BG, glyph, gcolor), master=self.root)
            dl = tk.Label(dots, image=img_idle, bg=SIDEBAR_BG, cursor="hand2", bd=0)
            dl.pack(side="left", padx=4)
            dl.bind("<Button-1>", lambda _e, fn=cmd: fn())
            self._dot_imgs.append((dl, img_idle, img_hov))

        def _hover_dots(show: bool):
            for dl, img_idle, img_hov in self._dot_imgs:
                dl.configure(image=img_hov if show else img_idle)

        for dl, *_ in self._dot_imgs:
            dl.bind("<Enter>", lambda _e: _hover_dots(True))
            dl.bind("<Leave>", lambda _e: _hover_dots(False))

        # Sidebar nav items directly under the traffic lights (clean like Muelle)
        nav_wrap = tk.Frame(self.sidebar, bg=SIDEBAR_BG, padx=10)
        nav_wrap.pack(fill="x", pady=(4, 0))

        # Pre-render rounded active sidebar pill image
        self._nav_pill_active = ImageTk.PhotoImage(
            _round_rect_img(195, 34, 8, BLUE, None, 0, SIDEBAR_BG), master=self.root
        )
        self._nav_pill_hover = ImageTk.PhotoImage(
            _round_rect_img(195, 34, 8, "#333337", None, 0, SIDEBAR_BG), master=self.root
        )
        self._nav_pill_idle = ImageTk.PhotoImage(
            _round_rect_img(195, 34, 8, SIDEBAR_BG, None, 0, SIDEBAR_BG), master=self.root
        )
        self._nav_canvases: dict[str, tuple[tk.Canvas, int, int]] = {}
        self._nav_badge_imgs: list[ImageTk.PhotoImage] = []

        for key, label, badge_color, _glyph in NAV_ITEMS:
            cv = tk.Canvas(nav_wrap, width=195, height=34, bg=SIDEBAR_BG, highlightthickness=0, cursor="hand2")
            cv.pack(fill="x", pady=2)
            bg_id = cv.create_image(0, 0, anchor="nw", image=self._nav_pill_idle)
            badge_photo = ImageTk.PhotoImage(make_sidebar_badge(key, badge_color, size=24), master=self.root)
            self._nav_badge_imgs.append(badge_photo)
            cv.create_image(18, 17, image=badge_photo)
            tid = cv.create_text(39, 17, text=label, fill=FG, font=("Segoe UI", 10), anchor="w")
            cv.bind("<Enter>", lambda _e, k=key, c=cv, b=bg_id: c.itemconfigure(b, image=self._nav_pill_hover) if k != self._current_tab else None)
            cv.bind("<Leave>", lambda _e, k=key, c=cv, b=bg_id: c.itemconfigure(b, image=self._nav_pill_active if k == self._current_tab else self._nav_pill_idle))
            cv.bind("<ButtonPress-1>", lambda _e, k=key: self.show_tab(k))
            self._nav_canvases[key] = (cv, bg_id, tid)

        # Bottom sidebar footer card (like Muelle credit card)
        spacer = tk.Frame(self.sidebar, bg=SIDEBAR_BG)
        spacer.pack(fill="both", expand=True)
        self._bind_drag(self.sidebar)
        self._bind_drag(spacer)

        ver_row = tk.Frame(self.sidebar, bg=SIDEBAR_BG, padx=14, pady=8)
        ver_row.pack(fill="x")
        tk.Label(ver_row, text=APP_NAME, fg=FG_MUTED, bg=SIDEBAR_BG, font=("Segoe UI", 8)).pack(side="left")
        tk.Label(ver_row, text=f"v{APP_VERSION}", fg=FG_MUTED, bg=SIDEBAR_BG, font=("Segoe UI", 8)).pack(side="right")

        # Vertical hairline divider
        tk.Frame(self._shell, bg=DIVIDER, width=1).pack(side="left", fill="y")

        # Right area: top content + sticky bottom action bar
        right = tk.Frame(self._shell, bg=CONTENT_BG)
        right.pack(side="left", fill="both", expand=True)

        # Thin drag strip at top of right panel so moving the window feels effortless
        drag_bar = tk.Frame(right, bg=CONTENT_BG, height=14, cursor="fleur")
        drag_bar.pack(fill="x")
        drag_bar.bind("<ButtonPress-1>", self._start_drag)
        drag_bar.bind("<B1-Motion>", self._on_drag)

        # Sticky footer bar packed FIRST with side="bottom" so tall pages NEVER clip Save / Start!
        footer = tk.Frame(right, bg=SIDEBAR_BG, padx=24, pady=12)
        footer.pack(side="bottom", fill="x")
        tk.Frame(right, bg=DIVIDER, height=1).pack(side="bottom", fill="x")
        self._bind_drag(footer)

        # Scrollable right content area so tall pages scroll smoothly with the mouse wheel
        scroll_wrap = tk.Frame(right, bg=CONTENT_BG)
        scroll_wrap.pack(fill="both", expand=True)
        self._content_canvas = tk.Canvas(scroll_wrap, bg=CONTENT_BG, highlightthickness=0, bd=0)
        self._content_canvas.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self._content_canvas, bg=CONTENT_BG, padx=28, pady=8)
        self._content_win = self._content_canvas.create_window((0, 0), window=self.content, anchor="nw")

        def _sync_scrollregion(_e=None):
            self._content_canvas.configure(scrollregion=self._content_canvas.bbox("all"))

        def _sync_canvas_width(event):
            self._content_canvas.itemconfigure(self._content_win, width=event.width)

        self.content.bind("<Configure>", _sync_scrollregion)
        self._content_canvas.bind("<Configure>", _sync_canvas_width)
        self.root.bind_all("<MouseWheel>", self._on_content_wheel, add="+")

        status_lbl = tk.Label(footer, textvariable=self.status_var, fg=FG_MUTED, bg=SIDEBAR_BG, font=("Segoe UI", 9))
        status_lbl.pack(side="left")
        self._bind_drag(status_lbl)

        # Rounded Start/End pill button with instant pointer-down + hover feedback (apple-design §1)
        self._start_btn_img_on = ImageTk.PhotoImage(
            _round_rect_img(190, 38, 10, BLUE, None, 0, SIDEBAR_BG), master=self.root
        )
        self._start_btn_img_hover = ImageTk.PhotoImage(
            _round_rect_img(190, 38, 10, BLUE_HOVER, None, 0, SIDEBAR_BG), master=self.root
        )
        self._start_btn_img_end = ImageTk.PhotoImage(
            _round_rect_img(190, 38, 10, "#FF453A", None, 0, SIDEBAR_BG), master=self.root
        )
        self._start_btn_img_end_hover = ImageTk.PhotoImage(
            _round_rect_img(190, 38, 10, "#D70015", None, 0, SIDEBAR_BG), master=self.root
        )
        self.start_btn = tk.Canvas(footer, width=190, height=38, bg=SIDEBAR_BG, highlightthickness=0, cursor="hand2")
        self.start_btn.pack(side="right", padx=(8, 0))
        self._start_btn_bg = self.start_btn.create_image(0, 0, anchor="nw", image=self._start_btn_img_on)
        self._start_btn_txt = self.start_btn.create_text(95, 19, text="▶  Start Friday", fill="#FFFFFF", font=("Segoe UI", 10, "bold"))
        self.start_btn.bind("<Enter>", lambda _e: self.start_btn.itemconfigure(self._start_btn_bg, image=self._start_btn_img_end_hover if self._active else self._start_btn_img_hover))
        self.start_btn.bind("<Leave>", lambda _e: self._refresh_start_button())
        self.start_btn.bind("<ButtonPress-1>", lambda _e: self.start_btn.coords(self._start_btn_txt, 95, 20))
        self.start_btn.bind("<ButtonRelease-1>", lambda _e: (self.start_btn.coords(self._start_btn_txt, 95, 19), self.toggle_session()))

        # Rounded Save pill button with instant pointer-down + hover feedback
        self._save_btn_img = ImageTk.PhotoImage(
            _round_rect_img(78, 38, 10, INPUT_BG, DIVIDER, 1, SIDEBAR_BG), master=self.root
        )
        self._save_btn_img_hover = ImageTk.PhotoImage(
            _round_rect_img(78, 38, 10, "#46464B", "#525258", 1, SIDEBAR_BG), master=self.root
        )
        save_cv = tk.Canvas(footer, width=78, height=38, bg=SIDEBAR_BG, highlightthickness=0, cursor="hand2")
        save_cv.pack(side="right")
        save_bg = save_cv.create_image(0, 0, anchor="nw", image=self._save_btn_img)
        save_txt = save_cv.create_text(39, 19, text="Save", fill=FG, font=("Segoe UI", 9, "bold"))
        save_cv.bind("<Enter>", lambda _e: save_cv.itemconfigure(save_bg, image=self._save_btn_img_hover))
        save_cv.bind("<Leave>", lambda _e: save_cv.itemconfigure(save_bg, image=self._save_btn_img))
        save_cv.bind("<ButtonPress-1>", lambda _e: save_cv.coords(save_txt, 39, 20))
        save_cv.bind("<ButtonRelease-1>", lambda _e: (save_cv.coords(save_txt, 39, 19), self.save_from_form()))

    def _refresh_nav_styles(self) -> None:
        for key, (cv, bg_id, tid) in self._nav_canvases.items():
            active = key == self._current_tab
            cv.itemconfigure(bg_id, image=self._nav_pill_active if active else self._nav_pill_idle)
            cv.itemconfigure(tid, fill="#FFFFFF" if active else FG, font=("Segoe UI", 10, "bold") if active else ("Segoe UI", 10))

    def _sync_instructions_from_widget(self) -> None:
        if self._instr_widget is not None and self._instr_widget.winfo_exists():
            self.custom_instructions_text = self._instr_widget.get("1.0", "end").strip()
        if self._bio_widget is not None and self._bio_widget.winfo_exists():
            self.user_bio_text = self._bio_widget.get("1.0", "end").strip()

    def _prebuild_all_pages(self) -> None:
        """Build every screen once at startup so tab switching is instant (<1 ms) with zero flicker."""
        builders = {
            "profile": self._render_profile,
            "memory": self._render_memory,
            "general": self._render_general,
            "model": self._render_model,
            "island": self._render_island,
            "shortcuts": self._render_shortcuts,
            "privacy": self._render_privacy,
            "instructions": self._render_instructions,
            "about": self._render_about,
        }
        original_content = self.content
        for key, fn in builders.items():
            page = tk.Frame(original_content, bg=CONTENT_BG)
            self.content = page
            fn()
            # Pre-layout group boxes once while mounted off-screen
            page.pack(fill="both", expand=True)
            self.root.update_idletasks()
            page.pack_forget()
            self._pages[key] = page
        self.content = original_content

    def _on_content_wheel(self, event) -> None:
        if not hasattr(self, "_content_canvas") or not self._content_canvas.winfo_exists():
            return
        w = event.widget
        # Keep internal scrolling inside Text boxes working normally
        if isinstance(w, tk.Text):
            return
        # Only scroll when pointer is inside the right Settings panel (not sidebar or popups)
        px = event.x_root
        py = event.y_root
        cx = self._content_canvas.winfo_rootx()
        cy = self._content_canvas.winfo_rooty()
        cw = self._content_canvas.winfo_width()
        ch = self._content_canvas.winfo_height()
        if not (cx <= px <= cx + cw and cy <= py <= cy + ch):
            return
        # Only scroll if content is actually taller than the visible viewport
        bbox = self._content_canvas.bbox("all")
        if not bbox or (bbox[3] - bbox[1]) <= ch:
            return
        delta = int(-1 * (event.delta / 120))
        if delta != 0:
            self._content_canvas.yview_scroll(delta * 2, "units")

    def show_tab(self, tab_key: str) -> None:
        self._sync_instructions_from_widget()
        self._current_tab = tab_key
        self._refresh_nav_styles()

        # Instant zero-flicker swap (no destroy, no PIL re-render, no overlap!)
        if self._active_page is not None:
            self._active_page.pack_forget()
        page = self._pages.get(tab_key) or self._pages.get("general")
        if page is not None:
            page.pack(fill="both", expand=True)
            self._active_page = page
        if hasattr(self, "_content_canvas"):
            self._content_canvas.update_idletasks()
            self._content_canvas.configure(scrollregion=self._content_canvas.bbox("all"))
            self._content_canvas.yview_moveto(0.0)

    def _render_profile(self) -> None:
        self._section_title("Your Profile", "Tell Friday about yourself so it remembers your name and preferences.")

        box = self._group_box("Personal info")
        self._setting_row(
            box, "Your name",
            lambda f: self._rounded_entry(f, self.user_name_var),
            divider_after=True,
        )
        self._setting_row(
            box, "Role / what you do",
            lambda f: self._rounded_entry(f, self.user_role_var),
        )

        bbox = self._group_box("About you & preferences")
        self._bio_widget = tk.Text(
            bbox, height=6, bg=INPUT_BG, fg=FG, insertbackground=FG,
            relief="flat", font=("Segoe UI", 10), padx=10, pady=8, wrap="word"
        )
        self._bio_widget.pack(fill="both", expand=True)
        self._bio_widget.insert("1.0", self.user_bio_text)

    def _render_memory(self) -> None:
        self._section_title("Saved Memory", "Everything Friday remembers about you across restarts.")

        add_box = self._group_box("Add a memory manually")
        add_row = tk.Frame(add_box, bg=CARD_BG)
        add_row.pack(fill="x")
        self._new_mem_var = tk.StringVar(value="")
        self._rounded_entry(add_row, self._new_mem_var, width=420).pack(side="left", fill="x", expand=True, padx=(0, 8))

        def _add_mem():
            txt = self._new_mem_var.get().strip()
            if not txt:
                return
            ok, msg, _item = add_memory(txt, category="general")
            self._new_mem_var.set("")
            self.status_var.set(msg if ok else msg[:48])
            self._refresh_memories_list()

        self._rounded_button(add_row, "+ Add", _add_mem, fill=BLUE, outline=None, fg="#FFFFFF", width=76, height=34).pack(side="right")

        list_box = self._group_box("What your AI remembers")
        self._mem_count_lbl = tk.Label(list_box, text="", fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8, "bold"), anchor="w")
        self._mem_count_lbl.pack(fill="x", pady=(0, 4))

        # Scrollable list so ALL memories are visible (not capped to 5!)
        list_cv = tk.Canvas(list_box, bg=CARD_BG, highlightthickness=0, height=280)
        list_cv.pack(fill="both", expand=True)
        self._mem_list_frame = tk.Frame(list_cv, bg=CARD_BG)
        mem_win = list_cv.create_window(0, 0, anchor="nw", window=self._mem_list_frame)
        self._mem_list_frame.bind("<Configure>", lambda _e: list_cv.configure(scrollregion=list_cv.bbox("all")))
        list_cv.bind("<Configure>", lambda e: list_cv.itemconfigure(mem_win, width=e.width))
        list_cv.bind("<MouseWheel>", lambda e: list_cv.yview_scroll(int(-1 * (e.delta / 120)), "units"))
        self._refresh_memories_list()

    def _refresh_memories_list(self) -> None:
        if not hasattr(self, "_mem_list_frame") or not self._mem_list_frame.winfo_exists():
            return
        for child in self._mem_list_frame.winfo_children():
            child.destroy()
        items = load_memories()
        if hasattr(self, "_mem_count_lbl") and self._mem_count_lbl.winfo_exists():
            self._mem_count_lbl.configure(text=f"{len(items)} saved memory item(s)  •  stored in %USERPROFILE%\\.my-skydive\\memories.json")
        if not items:
            tk.Label(
                self._mem_list_frame,
                text="No memories saved yet.\nWhile talking, say 'Remember that my name is ...' or add one above.",
                fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=540
            ).pack(fill="x", pady=8)
            return
        for m in reversed(items):
            row = tk.Frame(self._mem_list_frame, bg=INPUT_BG, padx=10, pady=6)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=m.category.upper(), fg=BLUE, bg=INPUT_BG, font=("Segoe UI", 7, "bold"), width=11, anchor="w").pack(side="left")
            tk.Label(row, text=m.fact, fg=FG, bg=INPUT_BG, font=("Segoe UI", 9), anchor="w", wraplength=410, justify="left").pack(side="left", fill="x", expand=True)
            tk.Button(
                row, text="×", command=lambda mid=m.id: (remove_memory(mid), self._refresh_memories_list()),
                bg=INPUT_BG, fg=FG_MUTED, activebackground="#FF453A", activeforeground="#FFFFFF",
                relief="flat", padx=7, pady=0, font=("Segoe UI", 10, "bold"), cursor="hand2"
            ).pack(side="right")

    # --- Reusable Muelle/apple-design UI components ---
    def _section_title(self, title: str, subtitle: str = "") -> None:
        t = tk.Label(self.content, text=title, fg=FG, bg=CONTENT_BG, font=("Segoe UI", 20, "bold"), anchor="w")
        t.pack(fill="x")
        self._bind_drag(t)
        if subtitle:
            s = tk.Label(self.content, text=subtitle, fg=FG_MUTED, bg=CONTENT_BG, font=("Segoe UI", 9), anchor="w")
            s.pack(fill="x", pady=(2, 14))
            self._bind_drag(s)
        else:
            tk.Frame(self.content, bg=CONTENT_BG, height=12).pack()

    def _group_box(self, label: str = "") -> tk.Frame:
        """Smooth rounded container card using 4x anti-aliased PIL background."""
        if label:
            tk.Label(self.content, text=label, fg=FG_MUTED, bg=CONTENT_BG, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x", pady=(10, 5))
        cv = tk.Canvas(self.content, bg=CONTENT_BG, highlightthickness=0, height=56)
        cv.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(cv, bg=CARD_BG, padx=14, pady=10)
        win_id = cv.create_window(0, 0, anchor="nw", window=inner)
        bg_id = cv.create_image(0, 0, anchor="nw")
        cv.tag_lower(bg_id)
        holder: list = [None]

        def _relayout(_e=None):
            w = max(80, cv.winfo_width())
            inset_x = 12
            inset_y = 8
            h = max(40, inner.winfo_reqheight() + inset_y * 2)
            cv.configure(height=h)
            cv.itemconfigure(win_id, width=max(40, w - inset_x * 2))
            cv.coords(win_id, inset_x, inset_y)
            photo = ImageTk.PhotoImage(
                _round_rect_img(w, h, 14, CARD_BG, DIVIDER, 1, CONTENT_BG),
                master=self.root,
            )
            holder[0] = photo
            cv.itemconfigure(bg_id, image=photo)

        inner.bind("<Configure>", _relayout)
        cv.bind("<Configure>", _relayout)
        return inner

    def _option_cards(self, group_name: str, var: tk.StringVar, options: list[tuple[str, str, str, str]]) -> None:
        """Smooth anti-aliased rounded selectable cards with circular mint checkmark (like Muelle)."""
        row = tk.Frame(self.content, bg=CONTENT_BG)
        row.pack(fill="x", pady=(4, 8))
        n = max(1, len(options))
        card_w = 278 if n == 2 else 184
        card_h = 128
        entries: list[tuple[str, tk.Canvas, list[int], ImageTk.PhotoImage, ImageTk.PhotoImage]] = []
        self._card_groups[group_name] = entries

        def select(val: str):
            var.set(val)
            for v, cv, ids, img_on, img_off, ic_on, ic_off in entries:
                sel = v == val
                cv.itemconfigure(ids[0], image=img_on if sel else img_off)
                cv.itemconfigure(ids[1], image=ic_on if sel else ic_off)

        for value, _icon, title, desc in options:
            sel = var.get() == value
            img_on = ImageTk.PhotoImage(
                _round_rect_img(card_w, card_h, 14, CARD_SELECTED_BG, BLUE, 2, CONTENT_BG, check=True),
                master=self.root,
            )
            img_off = ImageTk.PhotoImage(
                _round_rect_img(card_w, card_h, 14, CARD_BG, DIVIDER, 1, CONTENT_BG, check=False),
                master=self.root,
            )
            card_ic_on = ImageTk.PhotoImage(make_card_icon(value, BLUE, size=34), master=self.root)
            card_ic_off = ImageTk.PhotoImage(make_card_icon(value, FG, size=34), master=self.root)
            cv = tk.Canvas(row, width=card_w, height=card_h, bg=CONTENT_BG, highlightthickness=0, cursor="hand2")
            cv.pack(side="left", padx=5)
            bg_id = cv.create_image(0, 0, anchor="nw", image=img_on if sel else img_off)
            ic_id = cv.create_image(card_w // 2, 34, image=card_ic_on if sel else card_ic_off)
            cv.create_text(card_w // 2, 68, text=title, fill=FG, font=("Segoe UI", 10, "bold"))
            cv.create_text(card_w // 2, 96, text=desc, fill=FG_MUTED, font=("Segoe UI", 8), width=card_w - 42, justify="center")
            cv.bind("<Button-1>", lambda _e, v=value: select(v))
            entries.append((value, cv, [bg_id, ic_id], img_on, img_off, card_ic_on, card_ic_off))

    def _rounded_entry(
        self, parent: tk.Misc, var: tk.StringVar, *, show: str = "", width: int | None = None
    ) -> tk.Canvas:
        """Smooth rounded pill text entry with mint-green focus border."""
        h = 34
        cv = tk.Canvas(parent, height=h, bg=CARD_BG, highlightthickness=0, width=width or 220)
        entry = tk.Entry(
            cv, textvariable=var, show=show, bg=INPUT_BG, fg=FG,
            insertbackground=FG, relief="flat", font=("Segoe UI", 10), bd=0,
        )
        win_id = cv.create_window(12, h // 2, anchor="w", window=entry)
        bg_id = cv.create_image(0, 0, anchor="nw")
        cv.tag_lower(bg_id)
        holder: list = [None, None]
        focused = [False]

        def _draw(_e=None):
            w = max(80, cv.winfo_width())
            cv.itemconfigure(win_id, width=max(40, w - 24))
            outline = BLUE if focused[0] else "#48484D"
            photo = ImageTk.PhotoImage(
                _round_rect_img(w, h, 8, INPUT_BG, outline, 1, CARD_BG),
                master=self.root,
            )
            holder[0] = photo
            cv.itemconfigure(bg_id, image=photo)

        entry.bind("<FocusIn>", lambda _e: (focused.__setitem__(0, True), _draw()))
        entry.bind("<FocusOut>", lambda _e: (focused.__setitem__(0, False), _draw()))
        cv.bind("<Configure>", _draw)
        holder[1] = entry
        cv._holder = holder  # keep GC alive
        return cv

    def _rounded_button(
        self, parent: tk.Misc, text: str, command, *, fill: str = INPUT_BG,
        outline: str | None = "#48484D", fg: str = FG, width: int = 120, height: int = 34,
    ) -> tk.Canvas:
        """Smooth anti-aliased rounded button with hover and pointer-down feedback."""
        cv = tk.Canvas(parent, width=width, height=height, bg=CARD_BG, highlightthickness=0, cursor="hand2")
        img_idle = ImageTk.PhotoImage(_round_rect_img(width, height, 8, fill, outline, 1 if outline else 0, CARD_BG), master=self.root)
        hover_fill = BLUE_HOVER if fill == BLUE else "#46464B"
        img_hov = ImageTk.PhotoImage(_round_rect_img(width, height, 8, hover_fill, outline, 1 if outline else 0, CARD_BG), master=self.root)
        bg_id = cv.create_image(0, 0, anchor="nw", image=img_idle)
        tid = cv.create_text(width // 2, height // 2, text=text, fill=fg, font=("Segoe UI", 9, "bold"))
        cv.bind("<Enter>", lambda _e: cv.itemconfigure(bg_id, image=img_hov))
        cv.bind("<Leave>", lambda _e: cv.itemconfigure(bg_id, image=img_idle))
        cv.bind("<ButtonPress-1>", lambda _e: cv.coords(tid, width // 2, height // 2 + 1))
        cv.bind("<ButtonRelease-1>", lambda _e: (cv.coords(tid, width // 2, height // 2), command()))
        cv._imgs = (img_idle, img_hov)
        return cv

    def _dark_dropdown(self, parent: tk.Frame, var: tk.StringVar, values: tuple[str, ...], on_change=None) -> tk.Canvas:
        """Sleek rounded pill dropdown with custom rounded macOS-style floating popover menu."""
        h = 34
        cv = tk.Canvas(parent, height=h, bg=CARD_BG, highlightthickness=0, cursor="hand2", width=220)
        bg_id = cv.create_image(0, 0, anchor="nw")
        lbl_id = cv.create_text(14, h // 2, text=var.get(), fill=FG, font=("Segoe UI", 10), anchor="w")
        chev_id = cv.create_line(0, 0, 0, 0, 0, 0, fill=FG_MUTED, width=2, capstyle="round", joinstyle="round")
        holder: list = [None, None, 0.0]  # [pill_photo, active_popup, closed_at]

        def _draw(_e=None):
            w = max(100, cv.winfo_width())
            photo = ImageTk.PhotoImage(_round_rect_img(w, h, 8, INPUT_BG, "#48484D", 1, CARD_BG), master=self.root)
            holder[0] = photo
            cv.itemconfigure(bg_id, image=photo)
            cv.coords(chev_id, w - 22, h // 2 - 3, w - 17, h // 2 + 2, w - 12, h // 2 - 3)

        def _set_chevron(opened: bool):
            w = max(100, cv.winfo_width())
            if opened:
                cv.coords(chev_id, w - 22, h // 2 + 2, w - 17, h // 2 - 3, w - 12, h // 2 + 2)
            else:
                cv.coords(chev_id, w - 22, h // 2 - 3, w - 17, h // 2 + 2, w - 12, h // 2 - 3)

        def _close_popup():
            import time
            pop = holder[1]
            if pop is None:
                return
            holder[1] = None
            holder[2] = time.monotonic()
            _set_chevron(False)
            # Symmetric ease-in fold-up + fade-out
            def _fade_out(step: int = 0):
                try:
                    if not pop.winfo_exists():
                        return
                    t = min(1.0, step / 4.0)
                    ease = t * t
                    pop.attributes("-alpha", max(0.0, 1.0 - ease))
                    cur_h = max(12, int(pop._target_h * (1.0 - ease * 0.35)))
                    pop.geometry(f"{pop._target_w}x{cur_h}+{pop._target_x}+{pop._target_y}")
                    if step < 4:
                        self.root.after(14, lambda s=step + 1: _fade_out(s))
                    else:
                        pop.destroy()
                except Exception:
                    try:
                        pop.destroy()
                    except Exception:
                        pass
            _fade_out(0)

        def _pick(val: str):
            var.set(val)
            cv.itemconfigure(lbl_id, text=val)
            _close_popup()
            if on_change:
                on_change(val)

        def _open(_e=None):
            import time
            if holder[1] is not None:
                _close_popup()
                return
            # Prevent FocusOut-then-click from immediately re-opening on the same tap
            if (time.monotonic() - holder[2]) < 0.25:
                return
            w = max(180, cv.winfo_width())
            row_h = 30
            pad_y = 6
            pop_h = len(values) * row_h + pad_y * 2
            x = cv.winfo_rootx()
            y = cv.winfo_rooty() + cv.winfo_height() + 4

            pop = tk.Toplevel(self.root)
            pop.overrideredirect(True)
            pop.attributes("-topmost", True)
            pop.attributes("-alpha", 0.0)
            pop.configure(bg=CARD_BG)
            pop._target_w = w
            pop._target_h = pop_h
            pop._target_x = x
            pop._target_y = y
            start_h = max(24, int(pop_h * 0.65))
            pop.geometry(f"{w}x{start_h}+{x}+{y - 4}")
            _apply_rounded_corners(pop)
            holder[1] = pop
            _set_chevron(True)

            def _anim_in(step: int = 0):
                try:
                    if not pop.winfo_exists() or holder[1] is not pop:
                        return
                    t = min(1.0, step / 6.0)
                    ease = 1.0 - (1.0 - t) ** 3  # smooth cubic ease-out
                    cur_h = int(start_h + (pop_h - start_h) * ease)
                    cur_y = int((y - 4) + 4 * ease)
                    pop.geometry(f"{w}x{cur_h}+{x}+{cur_y}")
                    pop.attributes("-alpha", min(1.0, 0.2 + 0.8 * ease))
                    if step < 6:
                        self.root.after(14, lambda s=step + 1: _anim_in(s))
                except Exception:
                    pass
            _anim_in(0)

            pcv = tk.Canvas(pop, width=w, height=pop_h, bg=CARD_BG, highlightthickness=0)
            pcv.pack(fill="both", expand=True)
            bg_img = ImageTk.PhotoImage(_round_rect_img(w, pop_h, 10, "#242427", "#48484D", 1, "#242427"), master=pop)
            hover_img = ImageTk.PhotoImage(_round_rect_img(w - 12, row_h - 4, 6, BLUE, None, 0, "#242427"), master=pop)
            pcv._imgs = (bg_img, hover_img)
            pcv.create_image(0, 0, anchor="nw", image=bg_img)

            hover_pill = pcv.create_image(6, -100, anchor="nw", image=hover_img)
            row_texts: list[tuple[int, int, str]] = []
            for idx, v in enumerate(values):
                cy = pad_y + idx * row_h + row_h // 2
                chk = "✓" if v == var.get() else ""
                cid = pcv.create_text(14, cy, text=chk, fill=BLUE, font=("Segoe UI", 9, "bold"), anchor="w")
                tid = pcv.create_text(34, cy, text=v, fill=FG, font=("Segoe UI", 10), anchor="w")
                row_texts.append((cid, tid, v))

            def _on_move(ev):
                idx = (ev.y - pad_y) // row_h
                if 0 <= idx < len(values):
                    ry = pad_y + idx * row_h + 2
                    pcv.coords(hover_pill, 6, ry)
                    for i, (cid, tid, _v) in enumerate(row_texts):
                        pcv.itemconfigure(tid, fill="#FFFFFF" if i == idx else FG)
                        pcv.itemconfigure(cid, fill="#FFFFFF" if i == idx else BLUE)

            def _on_click(ev):
                idx = (ev.y - pad_y) // row_h
                if 0 <= idx < len(values):
                    _pick(values[idx])

            pcv.bind("<Motion>", _on_move)
            pcv.bind("<Button-1>", _on_click)
            pop.bind("<FocusOut>", lambda _ev: _close_popup())
            pop.bind("<Escape>", lambda _ev: _close_popup())
            pop.focus_force()

        cv.bind("<Configure>", _draw)
        cv.bind("<Button-1>", _open)
        cv._holder = holder
        return cv

    def _setting_row(self, parent: tk.Frame, label: str, make_widget, divider_after: bool = False) -> tk.Widget:
        fr = tk.Frame(parent, bg=CARD_BG, pady=6)
        fr.pack(fill="x")
        tk.Label(fr, text=label, fg=FG, bg=CARD_BG, width=22, anchor="w", font=("Segoe UI", 10)).pack(side="left")
        w = make_widget(fr)
        w.pack(side="right", fill="x", expand=True)
        if divider_after:
            tk.Frame(parent, bg=DIVIDER, height=1).pack(fill="x", pady=2)
        return w

    # --- Tab Pages ---
    def _pill_switch(self, parent: tk.Misc, var: tk.BooleanVar, on_change=None) -> tk.Canvas:
        """Sleek macOS-style 4x supersampled pill toggle switch (zero square checkboxes)."""
        sw_cv = tk.Canvas(parent, width=44, height=24, bg=CARD_BG, highlightthickness=0, cursor="hand2")

        def _render():
            sw_cv.delete("all")
            on = bool(var.get())
            im = Image.new("RGBA", (44 * 4, 24 * 4), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((0, 0, 44 * 4 - 1, 24 * 4 - 1), radius=12 * 4, fill=GREEN if on else "#48484D")
            kx = (23 * 4) if on else (3 * 4)
            d.ellipse((kx, 3 * 4, kx + 18 * 4, 21 * 4), fill="#FFFFFF")
            photo = ImageTk.PhotoImage(im.resize((44, 24), Image.Resampling.LANCZOS), master=self.root)
            sw_cv._photo = photo
            sw_cv.create_image(0, 0, anchor="nw", image=photo)

        def _toggle(_e=None):
            var.set(not var.get())
            _render()
            if on_change is not None:
                on_change()

        sw_cv.bind("<Button-1>", _toggle)
        _render()
        return sw_cv

    def _render_general(self) -> None:
        self._section_title("General", "Choose how Friday works when you press Start.")

        mbox = self._group_box("Smart assistant mode (Do + Teach)")
        tk.Label(
            mbox,
            text="✨  Combined automatically: Ask Friday to do something and it clicks, types, and opens apps for you. Ask 'show me how' or 'teach me' and it draws arrows, boxes, and step-by-step notes right on screen without clicking.",
            fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=540
        ).pack(fill="x")

        tk.Label(self.content, text="Connection mode", fg=FG, bg=CONTENT_BG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", pady=(6, 0))
        self._option_cards(
            "stream", self.stream_var,
            [
                ("live", "🎙", "Live Voice & Screen", "Friday default: 130 hidden numbers + green cursor."),
                ("jiwa", "⚡", "Jiwa Click Engine", "Pure original: InvokePattern + direct DPI click (no numbers/zoom)."),
                ("screenshot", "🖼", "Screenshot Fallback", "Step-by-step screenshots for any provider."),
            ],
        )

        box = self._group_box("Quick info")
        tk.Label(
            box,
            text="Tap 'Start Friday' below to hide this window and launch the floating Dynamic Island at the top center of your screen.",
            fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=540
        ).pack(fill="x")

        sbox = self._group_box("Startup")
        srow = tk.Frame(sbox, bg=CARD_BG, pady=2)
        srow.pack(fill="x")
        self._autostart_var = tk.BooleanVar(value=is_autostart_enabled())
        tk.Label(srow, text="Start Friday with Windows", fg=FG, bg=CARD_BG, font=("Segoe UI", 10), anchor="w").pack(side="left")

        def _toggle_autostart():
            ok, msg = set_autostart(bool(self._autostart_var.get()))
            self.status_var.set(msg if ok else msg[:60])

        self._pill_switch(srow, self._autostart_var, on_change=_toggle_autostart).pack(side="right")

    def _render_model(self) -> None:
        self._section_title("Model & Speed", "Pick any AI provider and tune how fast it thinks and acts.")

        box = self._group_box("AI Provider")
        self._setting_row(
            box, "Provider",
            lambda f: self._dark_dropdown(
                f, self.prov_var, VALID_PROVIDERS,
                on_change=lambda p: self.model_var.set(DEFAULT_MODELS.get(p, "")),
            ),
            divider_after=True,
        )
        self._setting_row(
            box, "Model name",
            lambda f: self._rounded_entry(f, self.model_var),
        )

        tk.Label(self.content, text="Model speed", fg=FG, bg=CONTENT_BG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", pady=(10, 0))
        self._option_cards(
            "mspeed", self.mspeed_var,
            [
                ("Default", "⚖", "Default", "Balanced thinking and accuracy."),
                ("Fastest", "⚡", "Fastest", "Lowest latency replies."),
            ],
        )

        tk.Label(self.content, text="Action speed", fg=FG, bg=CONTENT_BG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", pady=(4, 0))
        self._option_cards(
            "aspeed", self.aspeed_var,
            [
                ("Deliberate", "🐢", "Deliberate", "Slow, careful pauses."),
                ("Balanced", "🎯", "Balanced", "Smooth everyday pace."),
                ("Fast", "🚀", "Fast", "Minimal delay between steps."),
            ],
        )

        tk.Label(self.content, text="Click preview", fg=FG, bg=CONTENT_BG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", pady=(4, 0))
        self._option_cards(
            "cspeed", self.cspeed_var,
            [
                ("Fast", "⚡", "Fast (0.15s)", "Snappy clicks."),
                ("Normal", "⏱", "Normal (0.4s)", "Brief cursor preview."),
                ("Safe", "🛡", "Safe (0.7s)", "Full time to see & cancel."),
            ],
        )

        sbox = self._group_box("Voice & Sound")
        vr = tk.Frame(sbox, bg=CARD_BG, pady=5)
        vr.pack(fill="x")
        tk.Label(vr, text="Friday voice", fg=FG, bg=CARD_BG, font=("Segoe UI", 10), anchor="w").pack(side="left")
        tk.Label(vr, text="Applies next time you start Friday.", fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8), anchor="w").pack(side="left", padx=(10, 0))
        self._build_voice_picker(vr).pack(side="right")

        sr = tk.Frame(sbox, bg=CARD_BG, pady=5)
        sr.pack(fill="x")
        tk.Label(sr, text="Gentle listening chime", fg=FG, bg=CARD_BG, font=("Segoe UI", 10), anchor="w").pack(side="left")
        tk.Label(sr, text="Soft tone when Friday starts listening.", fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8), anchor="w").pack(side="left", padx=(10, 0))
        self._pill_switch(sr, self.sound_cues_var).pack(side="right")

    def _build_voice_picker(self, parent: tk.Misc) -> tk.Canvas:
        """Sleek rounded dark dropdown button matching Friday's Settings theme."""
        w, h = 188, 34
        cv = tk.Canvas(parent, width=w, height=h, bg=CARD_BG, highlightthickness=0, cursor="hand2")
        bg_idle = ImageTk.PhotoImage(_round_rect_img(w, h, 9, INPUT_BG, DIVIDER, 1, CARD_BG), master=self.root)
        bg_hover = ImageTk.PhotoImage(_round_rect_img(w, h, 9, "#32343A", "#565A64", 1, CARD_BG), master=self.root)
        cv._bg_idle = bg_idle  # type: ignore[attr-defined]
        cv._bg_hover = bg_hover  # type: ignore[attr-defined]
        bg_item = cv.create_image(0, 0, anchor="nw", image=bg_idle)
        txt_item = cv.create_text(14, h // 2, text=self.voice_var.get(), fill=FG, font=("Segoe UI", 9), anchor="w")
        # Crisp vector chevron on the right
        cv.create_line(w - 22, h // 2 - 2, w - 17, h // 2 + 3, w - 12, h // 2 - 2, fill=FG_MUTED, width=1.6, capstyle="round", joinstyle="round")

        def _sync_label(*_a) -> None:
            if cv.winfo_exists():
                cv.itemconfigure(txt_item, text=self.voice_var.get())

        self.voice_var.trace_add("write", _sync_label)
        popup_ref: list[tk.Toplevel | None] = [None]

        def _close_popup(_e=None) -> None:
            pop = popup_ref[0]
            if pop is not None:
                popup_ref[0] = None
                try:
                    pop.destroy()
                except Exception:
                    pass

        def _select(label: str) -> None:
            self.voice_var.set(label)
            _close_popup()

        def _open_popup(_e=None) -> None:
            if popup_ref[0] is not None:
                _close_popup()
                return
            pop = tk.Toplevel(self.root)
            popup_ref[0] = pop
            pop.overrideredirect(True)
            pop.attributes("-topmost", True)
            pop.configure(bg="#26282E")
            pop.update_idletasks()
            try:
                _apply_rounded_corners(pop)
            except Exception:
                pass

            inner = tk.Frame(pop, bg="#26282E", padx=10, pady=10)
            inner.pack(fill="both", expand=True)

            cur = self.voice_var.get()
            females = [v for v in VALID_VOICES if "Female" in VOICE_LABELS[v]]
            males = [v for v in VALID_VOICES if "Male" in VOICE_LABELS[v]]

            for col_idx, (heading, h_color, voices) in enumerate((
                ("FEMALE", "#F9A8D4", females),
                ("MALE", "#93C5FD", males),
            )):
                col = tk.Frame(inner, bg="#26282E")
                col.grid(row=0, column=col_idx, sticky="n", padx=(0 if col_idx == 0 else 8, 0))
                tk.Label(
                    col, text=heading, fg=h_color, bg="#26282E",
                    font=("Segoe UI", 7, "bold"), anchor="w", padx=8,
                ).pack(fill="x", pady=(0, 4))
                for vname in voices:
                    lbl = VOICE_LABELS[vname]
                    is_sel = (lbl == cur)
                    row_f = tk.Frame(col, bg="#26282E")
                    row_f.pack(fill="x", pady=2)
                    rw, rh = 112, 30
                    rc = tk.Canvas(row_f, width=rw, height=rh, bg="#26282E", highlightthickness=0, cursor="hand2")
                    rc.pack(side="left")
                    img_sel = ImageTk.PhotoImage(_round_rect_img(rw, rh, 8, "#2B4666", "#3B82F6", 1, "#26282E"), master=pop)
                    img_idle = ImageTk.PhotoImage(_round_rect_img(rw, rh, 8, "#2F3239", "#2F3239", 0, "#26282E"), master=pop)
                    img_hov = ImageTk.PhotoImage(_round_rect_img(rw, rh, 8, "#3B3E47", "#4D525E", 1, "#26282E"), master=pop)
                    rc._imgs = (img_sel, img_idle, img_hov)  # type: ignore[attr-defined]
                    bi = rc.create_image(0, 0, anchor="nw", image=img_sel if is_sel else img_idle)
                    if is_sel:
                        rc.create_text(12, rh // 2, text="✓", fill="#60A5FA", font=("Segoe UI", 9, "bold"), anchor="w")
                    rc.create_text(26 if is_sel else 14, rh // 2, text=vname, fill=FG, font=("Segoe UI", 9, "bold" if is_sel else "normal"), anchor="w")
                    if not is_sel:
                        rc.bind("<Enter>", lambda _ev, c=rc, i=bi, im=img_hov: c.itemconfigure(i, image=im))
                        rc.bind("<Leave>", lambda _ev, c=rc, i=bi, im=img_idle: c.itemconfigure(i, image=im))
                    rc.bind("<Button-1>", lambda _ev, l=lbl: _select(l))

                    # Tiny instant voice preview ▶ button
                    pw_b = 26
                    pb = tk.Canvas(row_f, width=pw_b, height=rh, bg="#26282E", highlightthickness=0, cursor="hand2")
                    pb.pack(side="left", padx=(3, 0))
                    pb_idle = ImageTk.PhotoImage(_round_rect_img(pw_b, rh, 7, "#2F3239", "#2F3239", 0, "#26282E"), master=pop)
                    pb_hov = ImageTk.PhotoImage(_round_rect_img(pw_b, rh, 7, "#3B4A5E", "#60A5FA", 1, "#26282E"), master=pop)
                    pb._imgs = (pb_idle, pb_hov)  # type: ignore[attr-defined]
                    pbi = pb.create_image(0, 0, anchor="nw", image=pb_idle)
                    pbt = pb.create_text(pw_b // 2 + 1, rh // 2, text="▶", fill="#93C5FD", font=("Segoe UI", 8))

                    def _do_preview(_ev, vn=vname, btn=pb, txt_i=pbt):
                        if btn.winfo_exists():
                            btn.itemconfigure(txt_i, text="…")
                        def _done(ok: bool, _msg: str, b=btn, ti=txt_i):
                            try:
                                self.root.after(0, lambda: b.winfo_exists() and b.itemconfigure(ti, text="▶" if ok else "!"))
                            except Exception:
                                pass
                        preview_voice_async(vn, on_done=_done)

                    pb.bind("<Enter>", lambda _ev, c=pb, i=pbi, im=pb_hov: c.itemconfigure(i, image=im))
                    pb.bind("<Leave>", lambda _ev, c=pb, i=pbi, im=pb_idle: c.itemconfigure(i, image=im))
                    pb.bind("<Button-1>", _do_preview)

            pop.update_idletasks()
            pw, ph = pop.winfo_reqwidth(), pop.winfo_reqheight()
            px = cv.winfo_rootx() + w - pw
            screen_h = pop.winfo_screenheight()
            py_below = cv.winfo_rooty() + h + 6
            py = (cv.winfo_rooty() - ph - 6) if (py_below + ph > screen_h - 48) else py_below
            pop.geometry(f"{pw}x{ph}+{max(8, px)}+{max(8, py)}")
            pop.focus_force()
            pop.bind("<FocusOut>", lambda _ev: self.root.after(120, _close_popup))
            pop.bind("<Escape>", _close_popup)

        cv.bind("<Enter>", lambda _e: cv.itemconfigure(bg_item, image=bg_hover))
        cv.bind("<Leave>", lambda _e: cv.itemconfigure(bg_item, image=bg_idle))
        cv.bind("<Button-1>", _open_popup)
        return cv

    def _render_island(self) -> None:
        self._section_title("Dynamic Island", "Customize the floating top-center capsule and Teach mode marks.")

        box = self._group_box("Overlay appearance")
        cfr = tk.Frame(box, bg=CARD_BG, pady=6)
        cfr.pack(fill="x")
        tk.Label(cfr, text="Teach note text color", fg=FG, bg=CARD_BG, width=22, anchor="w", font=("Segoe UI", 10)).pack(side="left")
        self._rounded_button(cfr, "Pick Color…", self._pick_color, width=106, height=32).pack(side="right")
        self._rounded_entry(cfr, self.color_var, width=104).pack(side="right", padx=8)
        self._color_swatch = tk.Canvas(cfr, width=24, height=24, bg=CARD_BG, highlightthickness=0)
        self._color_swatch.pack(side="right", padx=(0, 4))
        self._swatch_img = ImageTk.PhotoImage(_round_rect_img(24, 24, 6, self.color_var.get(), "#48484D", 1, CARD_BG), master=self.root)
        self._swatch_item = self._color_swatch.create_image(0, 0, anchor="nw", image=self._swatch_img)

        pbox = self._group_box("Live preview")
        if self._sidebar_logo is not None:
            logo_row = tk.Frame(pbox, bg=CARD_BG)
            logo_row.pack(fill="x", pady=(0, 6))
            tk.Label(logo_row, image=self._sidebar_logo, bg=CARD_BG).pack(side="left", padx=(0, 10))
            tk.Label(
                logo_row,
                text="Frosted mint capsule with your glowing mint-green cloud-cursor logo, circular Stop button, and animated rounded reply pill.",
                fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=480
            ).pack(side="left", fill="x", expand=True)
        else:
            tk.Label(
                pbox,
                text="Frosted mint capsule with your glowing mint-green cloud-cursor logo, circular Stop button, and animated rounded reply pill.",
                fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=540
            ).pack(fill="x", pady=(0, 8))

        self._rounded_button(
            pbox, "Preview Dynamic Island",
            lambda: (self.island.show(), self.island.set_status("Listening"), self.island.show_reply("Yes, I can hear you!", auto_hide_ms=4000)),
            fill=BLUE, outline=None, fg="#FFFFFF", width=190, height=36,
        ).pack(anchor="w", pady=(6, 0))

        # --- Offline Mic Picker & Live Volume Meter ---
        mbox = self._group_box("Microphone (offline test)")
        mic_names = ["System Default"] + [name for _idx, name in list_input_devices()]
        if self.mic_device_var.get() not in mic_names:
            mic_names.append(self.mic_device_var.get())
        self._setting_row(
            mbox, "Input microphone",
            lambda f: self._dark_dropdown(f, self.mic_device_var, tuple(mic_names)),
            divider_after=True,
        )
        trow = tk.Frame(mbox, bg=CARD_BG, pady=6)
        trow.pack(fill="x")
        self._mic_meter = tk.Canvas(trow, width=220, height=12, bg=CARD_BG, highlightthickness=0)
        self._mic_meter.pack(side="left", padx=(0, 12))
        self._mic_meter.create_rectangle(0, 2, 220, 10, fill=INPUT_BG, outline="#48484D", width=1)
        self._mic_meter_fill = self._mic_meter.create_rectangle(1, 3, 2, 9, fill=GREEN, outline="")
        self._mic_status_lbl = tk.Label(trow, text="Offline — audio never leaves your PC", fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8))
        self._mic_status_lbl.pack(side="left")
        self._mic_test_btn = self._rounded_button(trow, "Test Mic", self._toggle_mic_test, width=88, height=30)
        self._mic_test_btn.pack(side="right")

        # --- Quick Wake (Local Wake Word + Double-Space) ---
        wbox = self._group_box("Quick Wake (optional)")
        for lbl, var, desc in (
            ("Local 'Hey Friday' wake word", self.wake_word_var, "Uses built-in Windows speech offline. No cloud audio."),
            ("Double-Space to wake", self.double_space_var, "Two quick Space taps open or toggle Friday."),
        ):
            wr = tk.Frame(wbox, bg=CARD_BG, pady=6)
            wr.pack(fill="x")
            copy = tk.Frame(wr, bg=CARD_BG)
            copy.pack(side="left", fill="x", expand=True, padx=(0, 12))
            tk.Label(copy, text=lbl, fg=FG, bg=CARD_BG, font=("Segoe UI", 10), anchor="w").pack(fill="x")
            tk.Label(
                copy,
                text=desc,
                fg=FG_MUTED,
                bg=CARD_BG,
                font=("Segoe UI", 8),
                anchor="w",
                justify="left",
                wraplength=460,
            ).pack(fill="x", pady=(2, 0))
            self._pill_switch(wr, var).pack(side="right", padx=(4, 0))

    def _render_shortcuts(self) -> None:
        self._section_title("Shortcuts", "Global keyboard controls that work from any Windows app.")

        box = self._group_box("Custom shortcuts")
        self._setting_row(
            box, "Open / type shortcut",
            lambda f: self._rounded_entry(f, self.hotkey_var),
            divider_after=True,
        )
        self._setting_row(
            box, "Pause / resume shortcut",
            lambda f: self._rounded_entry(f, self.vt_hotkey_var),
        )

        sbox = self._group_box("Emergency stop (always on)")
        tk.Label(
            sbox,
            text="Press Esc twice within 1 second from any app to immediately stop listening, clear overlay marks, and return to this window.",
            fg=GREEN, bg=CARD_BG, font=("Segoe UI", 9, "bold"), anchor="w", justify="left", wraplength=540
        ).pack(fill="x")

        # --- Quick Routines (1-phrase multi-app workflows) ---
        rbox = self._group_box("Quick routines (1-phrase workflows)")
        r_add = tk.Frame(rbox, bg=CARD_BG)
        r_add.pack(fill="x", pady=(0, 8))
        self._rt_name_var = tk.StringVar()
        self._rt_apps_var = tk.StringVar()
        self._rounded_entry(r_add, self._rt_name_var, width=140).pack(side="left", padx=(0, 6))
        self._rounded_entry(r_add, self._rt_apps_var, width=210).pack(side="left", padx=(0, 6))

        def _add_rt():
            apps = [a.strip() for a in self._rt_apps_var.get().split(",") if a.strip()]
            ok, msg = add_routine(self._rt_name_var.get(), apps, side_by_side=len(apps) >= 2)
            self.status_var.set(msg)
            if ok:
                self._rt_name_var.set("")
                self._rt_apps_var.set("")
                self._refresh_routines_list()

        self._rounded_button(r_add, "+ Save", _add_rt, fill=BLUE, outline=None, fg="#FFFFFF", width=78, height=32).pack(side="right")
        tk.Label(
            rbox, text="Left box: routine name (e.g. Coding mode)  •  Right box: apps (e.g. vscode, chrome)",
            fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8), anchor="w",
        ).pack(fill="x", pady=(0, 6))
        self._rt_list_frame = tk.Frame(rbox, bg=CARD_BG)
        self._rt_list_frame.pack(fill="x")
        self._refresh_routines_list()

    def _refresh_routines_list(self) -> None:
        if not hasattr(self, "_rt_list_frame") or not self._rt_list_frame.winfo_exists():
            return
        for child in self._rt_list_frame.winfo_children():
            child.destroy()
        for r in load_routines():
            row = tk.Frame(self._rt_list_frame, bg=INPUT_BG, padx=10, pady=5)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=r.name, fg=FG, bg=INPUT_BG, font=("Segoe UI", 9, "bold"), anchor="w").pack(side="left")
            detail = " + ".join(r.apps) + ("  (side by side)" if r.side_by_side and len(r.apps) >= 2 else "")
            tk.Label(row, text=detail, fg=FG_MUTED, bg=INPUT_BG, font=("Segoe UI", 8), anchor="w").pack(side="left", padx=(10, 0))
            tk.Button(
                row, text="×", command=lambda n=r.name: (remove_routine(n), self._refresh_routines_list()),
                bg=INPUT_BG, fg=FG_MUTED, activebackground="#FF453A", activeforeground="#FFFFFF",
                relief="flat", padx=7, pady=0, font=("Segoe UI", 10, "bold"), cursor="hand2"
            ).pack(side="right")

    def _render_privacy(self) -> None:
        self._section_title("Privacy & Keys", "Your API keys stay outside the project folder and are never logged.")

        ok = has_api_key(self.prov_var.get())
        kbox = self._group_box("API key")
        status_lbl = tk.Label(
            kbox,
            text=f"{self.prov_var.get().upper()} key: {'Saved ✓' if ok else 'Missing — paste below'}",
            fg=GREEN if ok else AMBER, bg=CARD_BG, font=("Segoe UI", 9, "bold"), anchor="w",
        )
        status_lbl.pack(fill="x", pady=(0, 6))
        self._setting_row(
            kbox, "New API key (optional)",
            lambda f: self._rounded_entry(f, self.new_key_var, show="*"),
        )

        pbox = self._group_box("Screen privacy")
        self._setting_row(
            pbox, "Limit capture to one app",
            lambda f: self._rounded_entry(f, self.private_var),
        )

        sbox = self._group_box("Safety checks")
        tfr = tk.Frame(sbox, bg=CARD_BG, pady=4)
        tfr.pack(fill="x")
        tk.Label(
            tfr, text="Ask before closing tabs/windows (Ctrl+W, Alt+F4)",
            fg=FG, bg=CARD_BG, anchor="w", font=("Segoe UI", 9, "bold")
        ).pack(side="left")

        # Sleek macOS-style pill toggle switch (like Muelle!)
        sw_cv = tk.Canvas(tfr, width=44, height=24, bg=CARD_BG, highlightthickness=0, cursor="hand2")
        sw_cv.pack(side="right")

        def _render_switch():
            sw_cv.delete("all")
            on = bool(self.confirm_close_var.get())
            im = Image.new("RGBA", (44 * 4, 24 * 4), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((0, 0, 44 * 4 - 1, 24 * 4 - 1), radius=12 * 4, fill=GREEN if on else "#48484D")
            kx = (24 * 4) if on else (4 * 4)
            d.ellipse((kx, 3 * 4, kx + 18 * 4, 21 * 4), fill="#FFFFFF")
            photo = ImageTk.PhotoImage(im.resize((44, 24), Image.Resampling.LANCZOS), master=self.root)
            sw_cv._photo = photo
            sw_cv.create_image(0, 0, anchor="nw", image=photo)

        def _toggle_switch(_e=None):
            self.confirm_close_var.set(not self.confirm_close_var.get())
            _render_switch()

        sw_cv.bind("<Button-1>", _toggle_switch)
        _render_switch()

        tk.Frame(sbox, bg=DIVIDER, height=1).pack(fill="x", pady=6)
        tk.Label(
            sbox,
            text="Always ON (locked for safety): confirmations before sending messages, deleting files, buying, paying, typing passwords, and double-Esc emergency stop.",
            fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8), anchor="w", justify="left", wraplength=540
        ).pack(fill="x")

    def _render_instructions(self) -> None:
        self._section_title("Custom Instructions", "These rules are added to every request sent to your AI model.")

        box = self._group_box()
        self._instr_widget = tk.Text(
            box, height=9, bg=INPUT_BG, fg=FG, insertbackground=FG,
            relief="flat", font=("Segoe UI", 10), padx=10, pady=10
        )
        self._instr_widget.pack(fill="both", expand=True)
        self._instr_widget.insert("1.0", self.custom_instructions_text)

    def _render_about(self) -> None:
        self._section_title(f"About {APP_NAME}", f"Version {APP_VERSION}")

        box = self._group_box("Credits & License")
        tk.Label(
            box, text=APP_CREDIT, fg=SKY if (SKY := "#64D2FF") else FG, bg=CARD_BG,
            font=("Segoe UI", 10, "bold"), anchor="w"
        ).pack(fill="x", pady=(0, 8))
        tk.Label(
            box, text=LICENSE_TEXT, fg=FG_MUTED, bg=CARD_BG,
            font=("Segoe UI", 9), anchor="w", justify="left", wraplength=540
        ).pack(fill="x")

        dbox = self._group_box("Diagnostics & Updates")
        tk.Label(
            dbox,
            text=f"Errors are saved locally (keys scrubbed) to:\n{default_log_path()}",
            fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=540
        ).pack(fill="x", pady=(0, 8))
        btn_row = tk.Frame(dbox, bg=CARD_BG)
        btn_row.pack(fill="x")
        self._rounded_button(btn_row, "View Log", self._open_log_file, width=106, height=32).pack(side="left", padx=(0, 8))
        self._rounded_button(btn_row, "Check for Updates", self._check_updates_async, fill=BLUE, outline=None, fg="#FFFFFF", width=148, height=32).pack(side="left")
        self._update_status_lbl = tk.Label(dbox, text="", fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8), anchor="w")
        self._update_status_lbl.pack(fill="x", pady=(6, 0))

        # --- Recent Actions History (#4) ---
        hbox = self._group_box("Recent actions")
        h_top = tk.Frame(hbox, bg=CARD_BG)
        h_top.pack(fill="x", pady=(0, 6))
        tk.Label(h_top, text="Last actions Friday ran on your PC.", fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 8), anchor="w").pack(side="left")
        self._rounded_button(h_top, "Clear", lambda: (clear_history(), self._refresh_history_list()), width=64, height=26).pack(side="right", padx=(6, 0))
        self._rounded_button(h_top, "Refresh", self._refresh_history_list, width=72, height=26).pack(side="right")
        self._history_frame = tk.Frame(hbox, bg=CARD_BG)
        self._history_frame.pack(fill="x")
        self._refresh_history_list()

    def _check_updates_async(self) -> None:
        import threading

        self._update_status_lbl.configure(text="Checking GitHub…")

        def _worker():
            avail, msg, url = check_for_updates()
            def _done():
                self._update_status_lbl.configure(text=msg, fg=GREEN if not avail else AMBER)
                if avail and url:
                    if self._show_confirm_dialog("Update Available", f"{msg}\n\nOpen the release page?", allow_text="Open", cancel_text="Later"):
                        import os
                        os.startfile(url)
            self.root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_history_list(self) -> None:
        if not hasattr(self, "_history_frame") or not self._history_frame.winfo_exists():
            return
        for child in self._history_frame.winfo_children():
            child.destroy()
        items = list(reversed(load_history()))[:10]
        if not items:
            tk.Label(self._history_frame, text="No actions recorded yet.", fg=FG_MUTED, bg=CARD_BG, font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=4)
            return
        for rec in items:
            row = tk.Frame(self._history_frame, bg=INPUT_BG, padx=8, pady=4)
            row.pack(fill="x", pady=2)
            tshort = rec.timestamp.split(" ")[-1] if " " in rec.timestamp else rec.timestamp
            tk.Label(row, text=tshort, fg=FG_MUTED, bg=INPUT_BG, font=("Segoe UI", 8), width=9, anchor="w").pack(side="left")
            tk.Label(row, text=rec.tool, fg=BLUE if rec.ok else AMBER, bg=INPUT_BG, font=("Segoe UI", 8, "bold"), width=15, anchor="w").pack(side="left")
            tk.Label(row, text=rec.summary, fg=FG, bg=INPUT_BG, font=("Segoe UI", 8), anchor="w", wraplength=320, justify="left").pack(side="left", fill="x", expand=True)

    def _open_log_file(self) -> None:
        import os

        p = default_log_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists():
                p.write_text("Friday log — no errors recorded yet.\n", encoding="utf-8")
            os.startfile(str(p))
        except Exception as exc:
            self.status_var.set(f"Could not open log: {str(exc)[:40]}")

    # --- Actions ---
    def _pick_color(self) -> None:
        chosen = colorchooser.askcolor(color=self.color_var.get(), parent=self.root)
        if chosen and chosen[1]:
            self.color_var.set(chosen[1])
            if hasattr(self, "_color_swatch") and self._color_swatch.winfo_exists():
                self._swatch_img = ImageTk.PhotoImage(_round_rect_img(24, 24, 6, chosen[1], "#48484D", 1, CARD_BG), master=self.root)
                self._color_swatch.itemconfigure(self._swatch_item, image=self._swatch_img)

    def _toggle_mic_test(self) -> None:
        if self._mic_test_running:
            self._stop_mic_test()
            return
        try:
            import struct
            import sounddevice as sd

            dev_name = self.mic_device_var.get()
            if dev_name == "System Default":
                dev_name = ""
            dev_idx = resolve_input_device(dev_name)
            peak_ref = [0]

            def _cb(indata, _frames, _t, _st):
                try:
                    pcm = bytes(indata)
                    n = len(pcm) // 2
                    if n > 0:
                        samples = struct.unpack("<" + "h" * n, pcm[: n * 2])
                        peak_ref[0] = max(abs(s) for s in samples)
                except Exception:
                    pass

            self._mic_test_stream = sd.RawInputStream(
                samplerate=16_000, channels=1, dtype="int16", device=dev_idx, blocksize=1600, callback=_cb
            )
            self._mic_test_stream.start()
            self._mic_test_running = True
            self._set_mic_test_btn_label("Stop Test")
            self._mic_status_lbl.configure(text="Speak now… (offline)")

            def _pump():
                if not self._mic_test_running:
                    return
                lvl = min(1.0, peak_ref[0] / 12000.0)
                w = max(2, int(218 * lvl))
                color = GREEN if peak_ref[0] >= 120 else AMBER
                try:
                    self._mic_meter.coords(self._mic_meter_fill, 1, 3, w, 9)
                    self._mic_meter.itemconfigure(self._mic_meter_fill, fill=color)
                    if peak_ref[0] < 120:
                        self._mic_status_lbl.configure(text="Very quiet / muted (check Windows mic)")
                    else:
                        self._mic_status_lbl.configure(text=f"Mic working! Level {int(lvl * 100)}%")
                except Exception:
                    return
                self.root.after(80, _pump)

            _pump()
        except Exception as exc:
            log_error("mic_test", exc)
            self._mic_status_lbl.configure(text=f"Mic error: {str(exc)[:40]}")

    def _set_mic_test_btn_label(self, label: str) -> None:
        try:
            for iid in self._mic_test_btn.find_all():
                if self._mic_test_btn.type(iid) == "text":
                    self._mic_test_btn.itemconfigure(iid, text=label)
        except Exception:
            pass

    def _stop_mic_test(self) -> None:
        self._mic_test_running = False
        self._set_mic_test_btn_label("Test Mic")
        st = self._mic_test_stream
        self._mic_test_stream = None
        if st is not None:
            try:
                st.stop()
                st.close()
            except Exception:
                pass
        try:
            self._mic_meter.coords(self._mic_meter_fill, 1, 3, 2, 9)
            self._mic_status_lbl.configure(text="Offline — audio never leaves your PC")
        except Exception:
            pass

    def _start_hotkeys(self) -> None:
        if hasattr(self, "hotkeys") and self.hotkeys:
            self.hotkeys.stop()
        if self._wake_listener is not None:
            self._wake_listener.stop()
            self._wake_listener = None
        self.hotkeys = GlobalHotkeyListener(
            hotkeys={
                1: (self.settings.global_shortcut, lambda: self.root.after(0, self._on_global_shortcut)),
                2: (self.settings.voice_text_shortcut, lambda: self.root.after(0, self.toggle_pause)),
            },
            on_double_esc=lambda: self.root.after(0, self.stop_session),
            on_double_space=lambda: self.root.after(0, self._on_wake_trigger),
            double_space_enabled=self.settings.double_space_wake,
        )
        self.hotkeys.start()
        if self.settings.wake_word_enabled:
            self._wake_listener = LocalWakeWordListener(
                on_wake=lambda: self.root.after(0, self._on_wake_trigger),
            )
            self._wake_listener.start()

    def _on_wake_trigger(self) -> None:
        if not self._active:
            self.start_session()
        else:
            self.island.toggle_input()

    def _on_global_shortcut(self) -> None:
        if self._active:
            self.island.toggle_input()
        else:
            self.open_settings_window()

    def save_from_form(self) -> None:
        self._sync_instructions_from_widget()
        self.settings.provider = self.prov_var.get()
        self.settings.model = self.model_var.get().strip()
        self.settings.mode = "do_it"
        self.settings.stream_mode = self.stream_var.get()
        self.settings.model_speed = self.mspeed_var.get()
        self.settings.action_speed = self.aspeed_var.get()
        self.settings.click_speed = self.cspeed_var.get()
        self.settings.voice_name = VOICE_FROM_LABEL.get(self.voice_var.get(), self.voice_var.get())
        self.settings.sound_cues = bool(self.sound_cues_var.get())
        self.settings.global_shortcut = self.hotkey_var.get().strip() or "Ctrl+Space"
        self.settings.voice_text_shortcut = self.vt_hotkey_var.get().strip() or "Ctrl+D"
        self.settings.private_app = self.private_var.get().strip()
        self.settings.note_text_color = self.color_var.get().strip() or "#FFD60A"
        self.settings.custom_instructions = self.custom_instructions_text
        self.settings.user_name = self.user_name_var.get().strip()
        self.settings.user_role = self.user_role_var.get().strip()
        self.settings.user_bio = self.user_bio_text
        self.settings.confirm_close_shortcuts = bool(self.confirm_close_var.get())
        mic_sel = self.mic_device_var.get().strip()
        self.settings.mic_device = "" if mic_sel == "System Default" else mic_sel
        self.settings.wake_word_enabled = bool(self.wake_word_var.get())
        self.settings.double_space_wake = bool(self.double_space_var.get())
        save_settings(self.settings)

        if self.new_key_var.get().strip():
            set_external_api_key(self.settings.provider, self.new_key_var.get().strip())
            self.new_key_var.set("")

        self.overlay.set_note_color(self.settings.note_text_color)
        self._start_hotkeys()
        self.status_var.set("Settings saved ✓")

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
            f"Friday will stream {scope}, your request text, and real-time microphone audio "
            f"to:\n\n    {self.settings.provider_label()}\n"
            f"    Model: gemini-4-live (Real-time)\n\n"
            "Do you agree to continue?"
        )
        ok = self._show_confirm_dialog("Privacy Consent", msg, allow_text="I Agree", cancel_text="Cancel")
        if ok:
            self.settings.mark_consent_accepted()
            save_settings(self.settings)
        return ok

    def _refresh_start_button(self) -> None:
        if self._active:
            self.start_btn.itemconfigure(self._start_btn_bg, image=self._start_btn_img_end)
            self.start_btn.itemconfigure(self._start_btn_txt, text="■  End Friday")
        else:
            self.start_btn.itemconfigure(self._start_btn_bg, image=self._start_btn_img_on)
            self.start_btn.itemconfigure(self._start_btn_txt, text="▶  Start Friday")

    def toggle_session(self) -> None:
        if self._active:
            self.stop_session()
        else:
            self.start_session()

    def _show_confirm_dialog(self, title: str, message: str, *, allow_text: str = "Allow", cancel_text: str = "Cancel") -> bool:
        """Sleek dark macOS-style rounded confirmation dialog that auto-sizes cleanly."""
        from PIL import ImageFont

        result = [False]
        dlg = tk.Toplevel(self.root)
        dlg.overrideredirect(True)
        dlg.attributes("-topmost", True)
        dlg.configure(bg=DIVIDER)
        dw = 430
        _apply_rounded_corners(dlg)

        card = tk.Frame(dlg, bg="#242427", padx=24, pady=20)
        card.pack(fill="both", expand=True, padx=1, pady=1)

        hdr = tk.Frame(card, bg="#242427")
        hdr.pack(fill="x")
        badge = Image.new("RGBA", (32 * 4, 32 * 4), (0, 0, 0, 0))
        bd = ImageDraw.Draw(badge)
        bd.ellipse((2, 2, 32 * 4 - 3, 32 * 4 - 3), fill=BLUE)
        try:
            q_font = ImageFont.truetype("segoeuib.ttf", 19 * 4)
        except Exception:
            q_font = ImageFont.load_default()
        bd.text((16 * 4, 15 * 4), "?", fill="#FFFFFF", font=q_font, anchor="mm")
        badge_photo = ImageTk.PhotoImage(badge.resize((32, 32), Image.Resampling.LANCZOS), master=dlg)
        dlg._badge = badge_photo
        tk.Label(hdr, image=badge_photo, bg="#242427").pack(side="left", padx=(0, 12))
        tk.Label(hdr, text=title, fg=FG, bg="#242427", font=("Segoe UI", 13, "bold"), anchor="w").pack(side="left")

        tk.Label(
            card, text=message, fg=FG_MUTED, bg="#242427",
            font=("Segoe UI", 10), anchor="w", justify="left", wraplength=380
        ).pack(fill="x", pady=(14, 18))

        bfr = tk.Frame(card, bg="#242427")
        bfr.pack(fill="x")

        def choose(val: bool):
            result[0] = val
            dlg.destroy()

        # Rounded Allow (blue) & Cancel (graphite, safe default) buttons
        allow_cv = tk.Canvas(bfr, width=96, height=34, bg="#242427", highlightthickness=0, cursor="hand2")
        allow_cv.pack(side="right", padx=(8, 0))
        allow_img = ImageTk.PhotoImage(_round_rect_img(96, 34, 8, BLUE, None, 0, "#242427"), master=dlg)
        allow_cv.create_image(0, 0, anchor="nw", image=allow_img)
        allow_cv.create_text(48, 17, text=allow_text, fill="#FFFFFF", font=("Segoe UI", 9, "bold"))
        allow_cv.bind("<Button-1>", lambda _e: choose(True))

        cancel_cv = tk.Canvas(bfr, width=96, height=34, bg="#242427", highlightthickness=0, cursor="hand2")
        cancel_cv.pack(side="right")
        cancel_img = ImageTk.PhotoImage(_round_rect_img(96, 34, 8, INPUT_BG, "#48484D", 1, "#242427"), master=dlg)
        cancel_cv.create_image(0, 0, anchor="nw", image=cancel_img)
        cancel_cv.create_text(48, 17, text=cancel_text, fill=FG, font=("Segoe UI", 9, "bold"))
        cancel_cv.bind("<Button-1>", lambda _e: choose(False))
        dlg._btns = (allow_img, cancel_img)

        dlg.bind("<Escape>", lambda _e: choose(False))
        dlg.bind("<Return>", lambda _e: choose(False))  # safe default: Cancel
        dlg.update_idletasks()
        dh = max(190, dlg.winfo_reqheight() + 4)
        sw = dlg.winfo_screenwidth()
        sh = dlg.winfo_screenheight()
        dlg.geometry(f"{dw}x{dh}+{(sw - dw) // 2}+{(sh - dh) // 2}")
        _apply_rounded_corners(dlg)
        dlg.grab_set()
        dlg.focus_force()
        self.root.wait_window(dlg)
        return result[0]

    def start_session(self) -> None:
        self.save_from_form()
        if not self._ensure_consent():
            self.status_var.set("Consent declined — nothing sent.")
            return

        self.root.withdraw()
        self.island.set_status("Connecting")
        self.island.show()
        self._active = True
        self._refresh_start_button()

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        def ask_confirm(prompt_text: str) -> bool:
            import threading
            ev = threading.Event()
            ans = [False]
            def show():
                try:
                    ans[0] = self._show_confirm_dialog(
                        "Confirm Action",
                        prompt_text,
                        allow_text="Allow",
                        cancel_text="Cancel",
                    )
                finally:
                    ev.set()
            self.root.after(0, show)
            ev.wait(timeout=120.0)
            return ans[0]

        if self.settings.stream_mode == "screenshot":
            self._live = None
            self.island.set_status("Ready")
            self.island.show_reply("Screenshot mode ready — press Ctrl+Space to type a command.", auto_hide_ms=4500)
            return

        self._live = RealTimeLiveSession(
            self.settings,
            on_status=lambda s: self.root.after(0, lambda st=s: self.island.set_status(st)),
            on_reply=lambda t: self.root.after(0, lambda tx=t: self.island.show_reply(tx)),
            on_error=lambda e: self.root.after(0, lambda err=e: (self.island.set_status("Error"), self.island.show_reply(err, auto_hide_ms=10000))),
            on_cursor=lambda cx, cy, kind: self.root.after(0, lambda x=cx, y=cy, k=kind: self.overlay.show_cursor(x, y, k)),
            on_cursor_return=lambda: self.root.after(0, self.overlay.return_cursor),
            on_draw=lambda ops: self.root.after(0, lambda o=ops: self.overlay.apply(o, note_color=self.settings.note_text_color, normalized=True)),
            on_clear_marks=lambda: self.root.after(0, self.overlay.clear),
            on_task_progress=lambda p: self.root.after(0, lambda payload=p: self.island.set_checklist(payload)),
            on_show_numbers=lambda tgts: self.root.after(0, lambda t=tgts: self.overlay.show_number_labels(t)),
            on_hide_numbers=lambda: self.root.after(0, self.overlay.hide_number_labels),
            on_memory_changed=lambda: self.root.after(0, self._refresh_memories_list),
            confirm_fn=ask_confirm,
            screen_size=(sw, sh),
        )
        self._live.start()

    def toggle_mute(self) -> None:
        self.settings.muted = not self.settings.muted
        save_settings(self.settings)
        self.island.set_muted(self.settings.muted)
        self.island.show_reply("Mic muted" if self.settings.muted else "Mic unmuted", auto_hide_ms=1800)

    def toggle_pause(self) -> None:
        if not self._live:
            return
        paused = self._live.toggle_pause()
        self.island.set_status("Paused" if paused else "Listening")
        self.island.show_reply("Paused — tap Play to resume" if paused else "Listening again", auto_hide_ms=2500)

    def send_text_to_live(self, text: str) -> None:
        reason = requires_confirmation(text)
        if reason:
            ok = self._show_confirm_dialog("Confirm Action", f"{reason}\n\nRequest: {text}", allow_text="Allow", cancel_text="Cancel")
            if not ok:
                self.island.show_reply("Cancelled.", auto_hide_ms=2500)
                return
        if self._live and self._live.running:
            self._live.send_text(text)
            return

        if self._active and self.settings.stream_mode == "screenshot":
            import threading

            self.island.set_status("Thinking")
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()

            def _ask_confirm(prompt_text: str) -> bool:
                ev = threading.Event()
                ans = [False]
                def _show():
                    try:
                        ans[0] = self._show_confirm_dialog("Confirm Action", prompt_text, allow_text="Allow", cancel_text="Cancel")
                    finally:
                        ev.set()
                self.root.after(0, _show)
                ev.wait(timeout=120.0)
                return ans[0]

            def _worker():
                try:
                    res = run_request(
                        text,
                        self.settings,
                        is_stopped=lambda: not self._active,
                    )
                    if res.action_ops:
                        count, msg, _ = execute_actions(
                            res.action_ops,
                            screen_w=sw,
                            screen_h=sh,
                            action_delay_s=self.settings.action_delay_s(),
                            is_stopped=lambda: not self._active,
                            on_cursor=lambda cx, cy, kind: self.root.after(
                                0, lambda x=cx, y=cy, k=kind: self.overlay.show_cursor(x, y, k)
                            ),
                            on_cursor_return=lambda: self.root.after(0, self.overlay.return_cursor),
                            confirm_fn=_ask_confirm,
                            confirm_close_shortcuts=self.settings.confirm_close_shortcuts,
                        )
                        if msg.startswith("Stopped safely"):
                            res.ok = False
                            res.error = msg
                        elif count and not res.reply:
                            res.reply = "Done."
                    if res.draw_ops:
                        self.root.after(0, lambda o=res.draw_ops: self.overlay.apply(o, note_color=self.settings.note_text_color, normalized=True))
                    if res.ok:
                        self.root.after(0, lambda r=res.reply: (self.island.set_status("Ready"), self.island.show_reply(r or "Done.")))
                    else:
                        self.root.after(0, lambda e=res.error: (self.island.set_status("Error"), self.island.show_reply(e or "Request failed.")))
                except Exception as exc:
                    log_error("screenshot_mode", exc)
                    self.root.after(0, lambda e=str(exc)[:120]: (self.island.set_status("Error"), self.island.show_reply(e)))

            threading.Thread(target=_worker, daemon=True).start()
            return

        self.island.show_reply("Not connected — tap ⚙ and press Start.", auto_hide_ms=4000)

    def stop_session(self) -> None:
        self._active = False
        self._refresh_start_button()
        if self._live:
            self._live.stop()
            self._live = None
        self.overlay.clear()
        self.island.hide_reply()
        self.island.hide()
        self.open_settings_window()
        self.status_var.set("Stopped cleanly.")

    def open_settings_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def close(self) -> None:
        self._stop_mic_test()
        if self._wake_listener is not None:
            self._wake_listener.stop()
            self._wake_listener = None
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
