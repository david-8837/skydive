"""Real-time bidirectional Gemini Live voice + screen session for My Skydive.

Streams 16 kHz mono PCM16 microphone audio AND periodic screen frames over a
single persistent WebSocket (`BidiGenerateContent`) to `gemini-4-live`, receives
live spoken replies + text transcription simultaneously, and supports instant
Pause / Play and Stop / Esc-twice cancellation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import ssl
import threading
import time
from typing import Callable

import certifi
from websockets.asyncio.client import connect

from ..providers.base import ToolSpec
from ..providers.gemini_live import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    LiveSessionConfig,
    build_setup_message,
    build_ws_url,
)
from .executor import (
    ActionOp,
    _win32_clipboard_get_text,
    _win32_clipboard_set_text,
    execute_actions,
    norm_to_screen,
)
from .hinglish import normalize_hinglish_command
from .history import record_action
from .labels import NumberLabelStore
from .logger import log_error, log_info
from .memory import add_memory, build_memories_block, remove_memory
from .overlay import DrawOp
from .retry_guard import RetryTracker
from .pc_tools import (
    open_file_or_folder,
    pc_power_action,
    read_selected_text,
    set_dark_mode,
    video_player_control,
)
from .routines import find_routine
from .runner import build_profile_block, capture_screen_jpeg, get_last_capture_rect, requires_confirmation
from .settings import AppSettings, get_api_key
from .som import (
    HiddenMarkStore,
    annotate_frame_with_marks,
    find_matching_marks,
    format_ambiguous_question,
    get_mouse_norm_position,
)
from .shortcuts import find_exact_app_shortcut
from .sketches import AVAILABLE_SKETCHES, build_sketch
from .sounds import play_cue
from .system_controls import get_system_info, media_control, open_quick_setting, set_brightness, set_volume
from .timers import TimerManager
from .uia_helper import find_element_center, invoke_element, list_interactive_elements, stop_uia, warm_up_uia
from .voice import resolve_input_device
from .zoom_refine import capture_diff_thumb, compute_screen_change, refine_click_with_zoom
from .window_tools import (
    arrange_side_by_side,
    browser_tab_combo,
    focus_exact_window,
    get_active_window_title,
    perform_browser_tab_action,
    perform_window_action,
    save_screenshot_png,
)

MIC_SAMPLE_RATE = 16_000
OUT_SAMPLE_RATE = 24_000
FRAME_INTERVAL_S = 1.0
MARKS_REFRESH_INTERVAL_S = 2.0


def _normalize_reply_key(text: str) -> str:
    """Normalize a reply for cross-turn duplicate suppression."""
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").casefold()))


def _append_stream_text(existing: str, chunk: str) -> str:
    """Merge incremental or cumulative provider text without repeating overlap."""
    if not chunk or not chunk.strip():
        return existing
    old = existing or ""
    old_key = old.casefold()
    chunk_key = chunk.casefold()
    if not old_key:
        return chunk
    if chunk_key.startswith(old_key):
        return chunk
    if old_key.endswith(chunk_key):
        return old
    max_overlap = min(len(old_key), len(chunk_key))
    for size in range(max_overlap, 2, -1):
        if old_key[-size:] == chunk_key[:size]:
            return old + chunk[size:]
    return old + chunk


def build_live_tools(mode: str) -> list[ToolSpec]:
    """Tool declarations exposed to Gemini Live. Show-me mode gets draw tools ONLY."""
    draw_tools = [
        ToolSpec(
            name="draw_mark",
            description="Draw an animated visual guide mark (arrow, circle, box, note) on the screen overlay using 0-1000 coordinates. For a labeled mark, put x,y at the center of the visible control; the app will align it to the matching Windows control when possible. Box x,y is its center, not its top-left corner.",
            parameters={
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["arrow", "circle", "box", "note"]},
                    "x": {"type": "number", "description": "0-1000 X coordinate"},
                    "y": {"type": "number", "description": "0-1000 Y coordinate"},
                    "w": {"type": "number", "description": "radius (for circle) or width (for box) in 0-1000"},
                    "h": {"type": "number", "description": "height (for box) in 0-1000"},
                    "label": {"type": "string", "description": "Short text label or note"},
                },
                "required": ["kind", "x", "y"],
            },
        ),
        ToolSpec(
            name="draw_sketch",
            description=(
                "Draw a smooth, natural hand-drawn picture live stroke-by-stroke with the AI cursor! "
                "Best for common requests like: " + ", ".join(AVAILABLE_SKETCHES) + ". "
                "ALWAYS prefer draw_sketch over draw_path for any of these subjects so the proportions look human and crisp."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Sketch name: smiley, heart, star, house, sun, flower, cat, stick_figure, cloud, checkmark"},
                    "x": {"type": "number", "description": "Center X (0-1000, default 500)"},
                    "y": {"type": "number", "description": "Center Y (0-1000, default 520)"},
                    "size": {"type": "number", "description": "Size (60-240, default 130)"},
                    "color": {"type": "string", "description": "Optional hex color like '#FFD60A' or '#34D399'"},
                },
                "required": ["name"],
            },
        ),
        ToolSpec(
            name="draw_path",
            description=(
                "ACTUALLY DRAW freehand pictures, sketches, smiley faces, hearts, stars, stick figures, diagrams, "
                "or custom shapes live stroke-by-stroke with the AI cursor tracing each line! "
                "Pass `strokes` as a list of polylines, where each polyline is a list of [x, y] points on the 0-1000 screen grid."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "strokes": {
                        "type": "array",
                        "description": "List of strokes. Each stroke is an array of [x, y] points (0-1000).",
                        "items": {
                            "type": "array",
                            "items": {
                                "type": "array",
                                "items": {"type": "number"},
                            },
                        },
                    },
                    "color": {"type": "string", "description": "Optional hex color like '#34D399' or '#FFD60A'"},
                    "width": {"type": "integer", "description": "Line width 2-12 (default 4)"},
                    "label": {"type": "string", "description": "Optional short label"},
                },
                "required": ["strokes"],
            },
        ),
        ToolSpec(
            name="clear_marks",
            description="Erase all drawn marks on the screen overlay.",
            parameters={"type": "object", "properties": {}},
        ),
        ToolSpec(
            name="remember_fact",
            description="Save a fact about the user permanently when they say 'remember this', 'my name is...', 'I prefer...', etc. Never store passwords or API keys.",
            parameters={
                "type": "object",
                "properties": {
                    "fact": {"type": "string", "description": "Clear short fact, e.g. 'User name is Thongam David'"},
                    "category": {"type": "string", "enum": ["name", "preference", "workflow", "general"]},
                },
                "required": ["fact"],
            },
        ),
        ToolSpec(
            name="forget_fact",
            description="Forget a saved memory matching a keyword when the user asks you to forget something.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        ),
        ToolSpec(
            name="show_numbers",
            description="Show numbered green badges on clickable buttons, links, tabs, and inputs in the foreground window so the user can say 'click 5'.",
            parameters={"type": "object", "properties": {}},
        ),
        ToolSpec(
            name="hide_numbers",
            description="Hide the numbered overlay badges.",
            parameters={"type": "object", "properties": {}},
        ),
    ]
    if mode == "show_me":
        return draw_tools

    return draw_tools + [
        ToolSpec(
            name="open_exact_app",
            description="FAST exact-only app opener (0.5-1.5s). Checks if the EXACT requested app is already open and focuses only that window, or launches ONLY an exact Desktop/Start Menu shortcut or built-in Windows app (never fuzzy-guesses or touches other apps). Returns ok=true with active_window once confirmed, or fallback='start_menu' if no exact match exists.",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Exact app name (e.g. 'YouTube', 'Notepad', 'Calculator', 'Chrome', 'Blender')"}},
                "required": ["name"],
            },
        ),
        ToolSpec(
            name="open_start_menu",
            description="Open the Windows Start menu by clicking the taskbar Start button (with the green AI cursor) or pressing the Windows key if the taskbar is hidden. ALWAYS call this FIRST whenever the user asks to open any app, file, setting, or website (unless that app is already open on screen). Then type the name with type_text.",
            parameters={"type": "object", "properties": {}},
        ),
        ToolSpec(
            name="click_at",
            description="Click a confirmed target. ALWAYS provide target as a short visible name or clear description (for example 'Search', 'Address and search bar', 'Back', 'the blue folder icon named Reports'). The app first resolves target to the exact center with Windows UI Automation, then uses a zoomed image to verify the location if needed. Never click from coordinates alone. x and y are the approximate 0-1000 normalized screen-grid location used only to help locate the named target. Always prefer click_mark(mark_id) whenever a private numbered badge is visible on the target.",
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "button": {"type": "string", "enum": ["left", "right", "double"]},
                    "target": {"type": "string", "description": "Required: visible name or clear description of the exact thing to click"},
                },
                "required": ["x", "y", "target"],
            },
        ),
        ToolSpec(
            name="type_text",
            description="Type text into the currently focused window/field.",
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        ),
        ToolSpec(
            name="press_key",
            description="Press a keyboard key or combo (e.g. 'enter', 'tab', 'ctrl+l', 'ctrl+c', 'ctrl+v', 'win', 'alt+tab').",
            parameters={
                "type": "object",
                "properties": {"combo": {"type": "string"}},
                "required": ["combo"],
            },
        ),
        ToolSpec(
            name="scroll_screen",
            description="Scroll the active window smoothly up or down. Use amount='little' for 'scroll a little/a bit', 'medium' for normal scroll, 'large' for 'scroll a lot/way down'.",
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "0-1000 X (default 500 center)"},
                    "y": {"type": "number", "description": "0-1000 Y (default 500 center)"},
                    "direction": {"type": "string", "enum": ["up", "down"]},
                    "amount": {"type": "string", "enum": ["little", "medium", "large"]},
                },
                "required": ["direction"],
            },
        ),
        ToolSpec(
            name="manage_window",
            description="Arrange, minimize, maximize, restore, or close a window directly (e.g. snap Chrome left, minimize Notepad, put windows side by side). Target is 'active' or an app name like 'chrome', 'notepad'.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["snap_left", "snap_right", "minimize", "maximize", "restore", "close"],
                    },
                    "target": {"type": "string", "description": "'active' or app name (e.g. 'chrome', 'notepad')"},
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="save_screenshot",
            description="Save a PNG screenshot of the current screen to Pictures\\Friday.",
            parameters={"type": "object", "properties": {}},
        ),
        ToolSpec(
            name="click_number",
            description="Click the exact UI control shown with a numbered overlay badge after show_numbers().",
            parameters={
                "type": "object",
                "properties": {
                    "number": {"type": "integer", "description": "Badge number to click"},
                    "button": {"type": "string", "enum": ["left", "right", "double"]},
                },
                "required": ["number"],
            },
        ),
        ToolSpec(
            name="click_mark",
            description=(
                "INTERNAL Set-of-Mark click: click a tiny hidden number badge visible ONLY on the screenshot copy sent to you. "
                "NEVER mention or show mark numbers to the user in voice, chat, or on screen."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "mark_id": {"type": "integer", "description": "Hidden mark number from the screenshot copy"},
                    "button": {"type": "string", "enum": ["left", "right", "double"]},
                },
                "required": ["mark_id"],
            },
        ),
        ToolSpec(
            name="browser_tab",
            description="Manage browser tabs directly: new_tab, next_tab, previous_tab, close_tab, reopen_tab.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["new_tab", "next_tab", "previous_tab", "close_tab", "reopen_tab"],
                    },
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="arrange_side_by_side",
            description="Snap two apps side by side (left half and right half) in one step, e.g. Chrome and Notepad.",
            parameters={
                "type": "object",
                "properties": {
                    "left_app": {"type": "string"},
                    "right_app": {"type": "string"},
                },
                "required": ["left_app", "right_app"],
            },
        ),
        ToolSpec(
            name="run_routine",
            description="Look up a saved quick routine and return its app list and window layout. This does not launch apps; open each app through visible Start search and perform the routine step by step.",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        ),
        ToolSpec(
            name="wait_for_ui",
            description="Wait briefly (0.2 to 3.0 seconds) for an app, page, or search results to finish loading before taking the next step in a multi-step task.",
            parameters={
                "type": "object",
                "properties": {"seconds": {"type": "number", "description": "Seconds to wait (default 1.0, max 3.0)"}},
                "required": [],
            },
        ),
        ToolSpec(
            name="task_progress",
            description=(
                "Update the user's visible checklist for a multi-step request. Call once before the first action, "
                "then after each step. Keep task wording short and user-friendly. Use zero-based indexes. "
                "Set state='running' with the current active index while working; add successful indexes to completed. "
                "Set state='done' only after all requested tasks succeeded, or state='failed' with the failed step still incomplete."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "tasks": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8},
                    "completed": {"type": "array", "items": {"type": "integer"}},
                    "active": {"type": "integer", "description": "Current zero-based task index, or -1 when no task is active."},
                    "state": {"type": "string", "enum": ["running", "done", "failed"]},
                    "message": {"type": "string", "description": "Short failure detail when state='failed'."},
                },
                "required": ["tasks", "completed", "active", "state"],
            },
        ),
        ToolSpec(
            name="set_volume",
            description="Control Windows master volume: increase/decrease (a little, medium, a lot), set an exact percentage (0-100), mute, or unmute.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["set", "up", "down", "mute", "unmute"]},
                    "percent": {"type": "number", "description": "Exact volume 0-100 when action='set'"},
                    "amount": {"type": "string", "enum": ["little", "medium", "lot"]},
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="set_brightness",
            description="Control Windows screen brightness: increase/decrease (a little, medium, a lot) or set an exact percentage (0-100).",
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["set", "up", "down"]},
                    "percent": {"type": "number", "description": "Exact brightness 0-100 when action='set'"},
                    "amount": {"type": "string", "enum": ["little", "medium", "lot"]},
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="media_control",
            description="Control music/video playback in any app (YouTube, Spotify, VLC): play_pause, next_track, previous_track, stop.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["play_pause", "next_track", "previous_track", "stop"]},
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="system_info",
            description="Check native Windows system info like battery percentage/charging state or current date/time.",
            parameters={
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "enum": ["battery", "time", "all"]},
                },
                "required": [],
            },
        ),
        ToolSpec(
            name="quick_setting",
            description="Open Windows quick settings (wifi, bluetooth, night_light, display, sound, battery) or lock the screen.",
            parameters={
                "type": "object",
                "properties": {
                    "setting": {"type": "string", "enum": ["wifi", "bluetooth", "night_light", "display", "sound", "battery", "lock"]},
                },
                "required": ["setting"],
            },
        ),
        ToolSpec(
            name="read_clipboard",
            description="Read the text currently copied on the user's clipboard (e.g. to summarize, translate, or fix grammar).",
            parameters={"type": "object", "properties": {}},
        ),
        ToolSpec(
            name="copy_to_clipboard",
            description="Copy improved/summarized text onto the user's clipboard.",
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        ),
        ToolSpec(
            name="set_timer",
            description="Set a countdown timer or reminder with a gentle notification chime when time is up.",
            parameters={
                "type": "object",
                "properties": {
                    "seconds": {"type": "number", "description": "Duration in seconds (e.g. 300 for 5 minutes)"},
                    "label": {"type": "string", "description": "Short label or reminder text"},
                },
                "required": ["seconds"],
            },
        ),
        ToolSpec(
            name="cancel_timers",
            description="Cancel all active timers.",
            parameters={"type": "object", "properties": {}},
        ),
        ToolSpec(
            name="set_dark_mode",
            description="Turn Windows dark mode on, off (light mode), or toggle it immediately.",
            parameters={
                "type": "object",
                "properties": {"mode": {"type": "string", "enum": ["dark", "light", "toggle"]}},
                "required": ["mode"],
            },
        ),
        ToolSpec(
            name="open_file_or_folder",
            description="Find and open a user file or folder (e.g. 'downloads', 'documents', 'pictures', 'latest screenshot', 'resume').",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        ),
        ToolSpec(
            name="pc_power_action",
            description="Run a basic PC action: 'lock', 'sleep' (asks confirmation), 'empty_recycle_bin' (asks confirmation), or 'screenshot_open' (capture and open).",
            parameters={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["lock", "sleep", "empty_recycle_bin", "screenshot_open"]}},
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="video_player_control",
            description="Control active video player (YouTube/VLC/browser): forward_10, back_10, forward_30, back_30, fullscreen, mute_video, captions, theater, speed_up, speed_down.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "forward_10", "back_10", "forward_30", "back_30",
                            "fullscreen", "mute_video", "captions", "theater",
                            "speed_up", "speed_down",
                        ],
                    }
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="read_selected_text",
            description="Read the text currently highlighted/selected by the user in any app so you can summarize, translate, fix grammar, or rewrite it.",
            parameters={"type": "object", "properties": {}},
        ),
    ]


class RealTimeLiveSession:
    """Runs a real-time Gemini Live audio + screen session in a background thread."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        on_status: Callable[[str], None],
        on_reply: Callable[[str], None],
        on_error: Callable[[str], None],
        on_turn_text: Callable[[str], None] | None = None,
        on_cursor: Callable[[int, int, str], None] | None = None,
        on_cursor_return: Callable[[], None] | None = None,
        on_draw: Callable[[list[DrawOp]], None] | None = None,
        on_clear_marks: Callable[[], None] | None = None,
        on_task_progress: Callable[[dict], None] | None = None,
        on_show_numbers: Callable[[list], None] | None = None,
        on_hide_numbers: Callable[[], None] | None = None,
        on_memory_changed: Callable[[], None] | None = None,
        confirm_fn: Callable[[str], bool] | None = None,
        screen_size: tuple[int, int] = (1920, 1080),
        api_key: str | None = None,
        model: str = DEFAULT_MODEL,
    ):
        self.settings = settings
        self.on_status = on_status
        self.on_reply = on_reply
        self.on_error = on_error
        self.on_turn_text = on_turn_text
        self.on_cursor = on_cursor
        self.on_cursor_return = on_cursor_return
        self.on_draw = on_draw
        self.on_clear_marks = on_clear_marks
        self.on_task_progress = on_task_progress
        self.on_show_numbers = on_show_numbers
        self.on_hide_numbers = on_hide_numbers
        self.on_memory_changed = on_memory_changed
        self.confirm_fn = confirm_fn
        self.screen_w, self.screen_h = screen_size
        self._api_key = api_key or get_api_key("gemini") or ""
        self.model = model
        self._stop_event = threading.Event()
        self._paused = threading.Event()
        self._force_frame = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending_text: asyncio.Queue[str] | None = None
        self._running = False
        self._labels = NumberLabelStore()
        self._hidden_marks = HiddenMarkStore()
        self._retry_tracker = RetryTracker(max_retries=2)
        self._timers = TimerManager(on_fire=lambda msg: self.on_reply(msg))
        self._task_active = False
        self._last_task_ts = 0.0
        self._expected_app = ""
        self._task_items: list[str] = []
        self._task_completed: list[int] = []

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not self._api_key:
            self.on_error("No Gemini API key found. Add one in Settings.")
            return
        self._stop_event.clear()
        self._paused.clear()
        self._running = True
        warm_up_uia()  # start persistent UIA worker once in background
        self._thread = threading.Thread(target=self._thread_main, daemon=True)
        self._thread.start()

    def pause(self) -> None:
        self._paused.set()
        self.on_status("Paused")

    def resume(self) -> None:
        self._paused.clear()
        self.on_status("Listening")

    def toggle_pause(self) -> bool:
        if self._paused.is_set():
            self.resume()
            return False
        self.pause()
        return True

    def send_text(self, text: str) -> None:
        clean = normalize_hinglish_command((text or "").strip())
        if not clean or not self._loop or not self._pending_text:
            return
        self._loop.call_soon_threadsafe(self._pending_text.put_nowait, clean)

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        stop_uia()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run())
        except Exception as exc:
            if not self._stop_event.is_set():
                self.on_error(str(exc)[:140])
        finally:
            self._running = False

    def _execute_tool_call(self, name: str, args: dict) -> dict:
        """Execute a single Gemini Live tool call safely and return a JSON result dict."""
        if self._stop_event.is_set() or self._paused.is_set():
            return {"ok": False, "error": "Stopped or paused by user."}

        # Hard code-level guard: Show-me mode can only draw, manage memories, or show/hide number labels.
        _show_me_allowed = ("draw_mark", "draw_sketch", "draw_path", "clear_marks", "remember_fact", "forget_fact", "show_numbers", "hide_numbers")
        if self.settings.mode == "show_me" and name not in _show_me_allowed:
            return {"ok": False, "error": "Blocked: Show me how mode is draw-only."}

        if name == "clear_marks":
            if self.on_clear_marks:
                self.on_clear_marks()
            return {"ok": True, "result": "Cleared all marks."}

        if name == "task_progress":
            raw_tasks = args.get("tasks")
            if not isinstance(raw_tasks, list) or not raw_tasks:
                return {"ok": False, "error": "Checklist needs at least one task."}
            tasks = [str(task).strip()[:90] for task in raw_tasks[:8]]
            try:
                completed = sorted({int(i) for i in args.get("completed", []) if 0 <= int(i) < len(tasks)})
                active = int(args.get("active", -1))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Invalid checklist progress."}
            state = str(args.get("state", "running")).lower()
            if state not in {"running", "done", "failed"} or active < -1 or active >= len(tasks):
                return {"ok": False, "error": "Invalid checklist state or active task."}
            remaining = [tasks[i] for i in range(len(tasks)) if i not in completed]
            # Code-level multi-step guard: never allow marking a checklist "done" while steps remain unfinished.
            if state == "done" and remaining:
                self._task_active = True
                self._last_task_ts = time.monotonic()
                self._task_items = tasks
                self._task_completed = completed
                return {
                    "ok": False,
                    "cannot_finish_yet": True,
                    "remaining_steps": remaining,
                    "error": (
                        f"Cannot mark task done yet! Unfinished step(s): {', '.join(remaining)}. "
                        f"Do NOT tell the user it is done — execute '{remaining[0]}' now."
                    ),
                }
            payload = {
                "tasks": tasks,
                "completed": completed,
                "active": active,
                "state": state,
                "message": str(args.get("message", "")).strip()[:120],
            }
            if state == "running":
                self._task_active = True
                self._last_task_ts = time.monotonic()
                self._task_items = tasks
                self._task_completed = completed
            else:
                self._task_active = False
                self._expected_app = ""
                self._task_items = []
                self._task_completed = []
            if self.on_task_progress:
                self.on_task_progress(payload)
            return {"ok": True, "result": "Checklist updated.", "remaining_steps": remaining}

        if name == "show_numbers":
            raw_items = list_interactive_elements(screen_w=self.screen_w, screen_h=self.screen_h, max_items=130)
            targets = self._labels.set_targets(raw_items)
            if self.on_show_numbers:
                self.on_show_numbers(targets)
            if not targets:
                return {"ok": False, "result": "No clickable controls found in this window."}
            summary = ", ".join(f"{t.number}={t.name}" for t in targets[:18] if t.name)
            return {"ok": True, "result": f"Showing {len(targets)} numbered badges. {summary}"}

        if name == "hide_numbers":
            self._labels.clear()
            if self.on_hide_numbers:
                self.on_hide_numbers()
            return {"ok": True, "result": "Hid number badges."}

        if name == "remember_fact":
            fact = str(args.get("fact", "")).strip()
            cat = str(args.get("category", "general")).strip().lower()
            ok, msg, _item = add_memory(fact, category=cat)
            if ok and self.on_memory_changed:
                self.on_memory_changed()
            return {"ok": ok, "result": msg}

        if name == "forget_fact":
            q = str(args.get("query", "")).strip()
            removed = remove_memory(query=q)
            if removed > 0 and self.on_memory_changed:
                self.on_memory_changed()
            return {"ok": True, "result": f"Forgot {removed} matching memory item(s)."}

        if name == "draw_sketch":
            sketch_name = str(args.get("name", "")).strip()
            cx = float(args.get("x", 500))
            cy = float(args.get("y", 520))
            sz = float(args.get("size", 130))
            color = str(args.get("color", "")).strip()
            strokes = build_sketch(sketch_name, cx=cx, cy=cy, size=sz)
            if not strokes:
                return {
                    "ok": False,
                    "error": f"Unknown sketch '{sketch_name}'. Available: {', '.join(AVAILABLE_SKETCHES)}. Use draw_path for custom sketches.",
                }
            if self.on_draw:
                self.on_draw([DrawOp(kind="stroke", args=tuple(tuple(s) for s in strokes), color=color, width=4)])
            return {"ok": True, "result": f"Drawing a hand-drawn {sketch_name} live on screen."}

        if name == "draw_path":
            raw_strokes = args.get("strokes") or []
            parsed: list[tuple[tuple[float, float], ...]] = []
            for st in raw_strokes[:30]:
                if not isinstance(st, list):
                    continue
                pts = []
                for p in st[:120]:
                    if isinstance(p, (list, tuple)) and len(p) >= 2:
                        try:
                            pts.append((float(p[0]), float(p[1])))
                        except (TypeError, ValueError):
                            continue
                # Smooth sharp polygon corners into natural hand-drawn curves (Chaikin pass)
                if len(pts) >= 3:
                    sm = [pts[0]]
                    for i in range(len(pts) - 1):
                        x0, y0 = pts[i]
                        x1, y1 = pts[i + 1]
                        sm.append((0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1))
                        sm.append((0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1))
                    sm.append(pts[-1])
                    pts = sm
                if pts:
                    parsed.append(tuple(pts))
            if not parsed:
                return {"ok": False, "error": "No valid stroke points provided."}
            color = str(args.get("color", "")).strip()
            try:
                width = max(2, min(12, int(args.get("width", 4))))
            except (TypeError, ValueError):
                width = 4
            label = str(args.get("label", "")).strip()
            if self.on_draw:
                self.on_draw([DrawOp(kind="stroke", args=tuple(parsed), text=label, color=color, width=width)])
            return {"ok": True, "result": f"Drawing {len(parsed)} animated stroke(s) live on screen."}

        if name == "draw_mark":
            kind = str(args.get("kind", "circle")).lower()
            x = float(args.get("x", 500))
            y = float(args.get("y", 500))
            w = float(args.get("w", 40))
            h = float(args.get("h", 40))
            label = str(args.get("label", ""))
            # Align labeled help marks to the real visible control instead of
            # trusting a rough model coordinate that may drift on dense screens.
            if label:
                try:
                    target = find_element_center(label, screen_w=self.screen_w, screen_h=self.screen_h)
                    if target is not None:
                        x, y, _matched_name = target
                except Exception as exc:
                    log_error("draw_mark_target", exc)
            if kind == "arrow":
                op = DrawOp(kind="arrow", args=(x + 70, max(10, y - 70), x, y), text=label)
            elif kind == "box":
                op = DrawOp(kind="box", args=(x - w / 2, y - h / 2, w, h), text=label)
            elif kind == "note":
                op = DrawOp(kind="note", args=(x, y), text=label or "Look here")
            else:
                op = DrawOp(kind="circle", args=(x, y, max(12.0, w)))
            if self.on_draw:
                self.on_draw([op])
            return {"ok": True, "result": f"Drew {kind} at ({x:.0f}, {y:.0f})."}

        if name == "save_screenshot":
            ok, path_or_err = save_screenshot_png()
            return {"ok": ok, "result": f"Saved screenshot to {path_or_err}." if ok else path_or_err}

        if name == "browser_tab":
            action = str(args.get("action", "")).strip().lower()
            mapped = browser_tab_combo(action)
            if mapped is None:
                return {"ok": False, "error": f"Unknown browser tab action: {action}"}
            if action == "close_tab" and self.settings.confirm_close_shortcuts and self.confirm_fn:
                if not self.confirm_fn("Close the current tab?"):
                    return {"ok": False, "error": "Cancelled by user."}
            ok, msg = perform_browser_tab_action(action)
            if ok:
                time.sleep(0.25)
                self._force_frame.set()
            return {"ok": ok, "result": msg}

        if name == "arrange_side_by_side":
            left_app = str(args.get("left_app", "")).strip()
            right_app = str(args.get("right_app", "")).strip()
            ok, msg = arrange_side_by_side(left_app, right_app)
            if ok:
                time.sleep(0.3)
                self._force_frame.set()
            return {"ok": ok, "result": msg}

        if name == "set_volume":
            action = str(args.get("action", "set")).strip().lower()
            pct = args.get("percent")
            amount = str(args.get("amount", "medium")).strip().lower()
            ok, msg = set_volume(action, percent=(float(pct) if pct is not None else None), amount=amount)
            return {"ok": ok, "result": msg}

        if name == "set_brightness":
            action = str(args.get("action", "set")).strip().lower()
            pct = args.get("percent")
            amount = str(args.get("amount", "medium")).strip().lower()
            ok, msg = set_brightness(action, percent=(float(pct) if pct is not None else None), amount=amount)
            return {"ok": ok, "result": msg}

        if name == "media_control":
            ok, msg = media_control(str(args.get("action", "play_pause")))
            return {"ok": ok, "result": msg}

        if name == "system_info":
            ok, msg = get_system_info(str(args.get("topic", "all")))
            return {"ok": ok, "result": msg}

        if name == "quick_setting":
            setting = str(args.get("setting", "")).strip().lower()
            if setting in ("lock", "lock_screen", "lock screen") and self.confirm_fn:
                if not self.confirm_fn("Lock your Windows screen now?"):
                    return {"ok": False, "error": "Cancelled by user."}
            ok, msg = open_quick_setting(setting)
            return {"ok": ok, "result": msg}

        if name == "read_clipboard":
            txt = _win32_clipboard_get_text() or ""
            if not txt:
                return {"ok": False, "error": "Clipboard has no text."}
            return {"ok": True, "result": txt[:4000]}

        if name == "copy_to_clipboard":
            txt = str(args.get("text", ""))
            ok = _win32_clipboard_set_text(txt)
            return {"ok": ok, "result": "Copied to clipboard." if ok else "Could not copy to clipboard."}

        if name == "set_timer":
            ok, msg = self._timers.schedule(args.get("seconds", 60), str(args.get("label", "Timer")))
            return {"ok": ok, "result": msg}

        if name == "cancel_timers":
            n = self._timers.cancel_all()
            return {"ok": True, "result": f"Cancelled {n} timer(s)."}

        if name == "set_dark_mode":
            ok, msg = set_dark_mode(str(args.get("mode", "toggle")))
            return {"ok": ok, "result": msg}

        if name == "open_file_or_folder":
            ok, msg = open_file_or_folder(str(args.get("query", "")))
            if ok:
                time.sleep(0.3)
                self._force_frame.set()
            return {"ok": ok, "result": msg}

        if name == "pc_power_action":
            ok, msg = pc_power_action(str(args.get("action", "")), confirm_fn=self.confirm_fn)
            return {"ok": ok, "result": msg}

        if name == "video_player_control":
            ok, msg = video_player_control(str(args.get("action", "")))
            if ok:
                self._force_frame.set()
            return {"ok": ok, "result": msg}

        if name == "read_selected_text":
            ok, txt = read_selected_text()
            return {"ok": ok, "text": txt if ok else "", "result": txt[:1500] if ok else txt}

        if name == "wait_for_ui":
            try:
                secs = max(0.2, min(15.0, float(args.get("seconds", 1.0))))
            except (TypeError, ValueError):
                secs = 1.0
            end = time.monotonic() + secs
            while time.monotonic() < end:
                if self._stop_event.is_set() or self._paused.is_set():
                    return {"ok": False, "error": "Stopped or paused by user."}
                time.sleep(0.05)
            self._force_frame.set()
            return {"ok": True, "result": f"Waited {secs:.1f}s for UI to update."}

        if name == "run_routine":
            r_name = str(args.get("name", "")).strip()
            routine = find_routine(r_name)
            if routine is None:
                return {"ok": False, "error": f"No saved routine named '{r_name}'."}
            return {
                "ok": True,
                "routine": routine.name,
                "apps": list(routine.apps),
                "side_by_side": bool(routine.side_by_side),
                "result": f"Routine plan for {routine.name}: open {', '.join(routine.apps)} through Start search, then arrange windows side by side if requested.",
            }

        if name == "click_mark":
            try:
                mid = int(args.get("mark_id", 0))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Invalid internal mark."}
            mark = self._hidden_marks.get(mid)
            if mark is None:
                return {"ok": False, "needs_user_help": True, "result": "That item is no longer visible. Please ask the user to clarify."}
            btn = str(args.get("button", "left")).lower()
            kind = "double" if btn == "double" else ("right" if btn == "right" else "click")
            cap_rect = get_last_capture_rect()
            ox = cap_rect["left"] if cap_rect else 0
            oy = cap_rect["top"] if cap_rect else 0
            rw = cap_rect["width"] if cap_rect else self.screen_w
            rh = cap_rect["height"] if cap_rect else self.screen_h
            count, msg, _ = execute_actions(
                [ActionOp(kind=kind, x=mark.x, y=mark.y)],
                screen_w=rw,
                screen_h=rh,
                origin_x=ox,
                origin_y=oy,
                action_delay_s=self.settings.action_delay_s(),
                preview_delay_s=self.settings.click_preview_s(),
                is_stopped=lambda: self._stop_event.is_set() or self._paused.is_set(),
                on_cursor=self.on_cursor,
                on_cursor_return=self.on_cursor_return,
                confirm_fn=self.confirm_fn,
                confirm_close_shortcuts=self.settings.confirm_close_shortcuts,
            )
            label = mark.name or "item"
            return {
                "ok": count > 0,
                "click_method": "hidden_som",
                "result": f"Clicked '{label}'." if count > 0 else msg,
            }

        if name == "click_number":
            try:
                num = int(args.get("number", 0))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Invalid badge number."}
            target = self._labels.get(num)
            if target is None:
                return {"ok": False, "error": f"No badge #{num} is currently shown. Say 'show numbers' first."}
            btn = str(args.get("button", "left")).lower()
            kind = "double" if btn == "double" else ("right" if btn == "right" else "click")
            if self.on_hide_numbers:
                self.on_hide_numbers()
            self._labels.clear()
            count, msg, _ = execute_actions(
                [ActionOp(kind=kind, x=target.x, y=target.y)],
                screen_w=self.screen_w,
                screen_h=self.screen_h,
                action_delay_s=self.settings.action_delay_s(),
                preview_delay_s=self.settings.click_preview_s(),
                is_stopped=lambda: self._stop_event.is_set() or self._paused.is_set(),
                on_cursor=self.on_cursor,
                on_cursor_return=self.on_cursor_return,
                confirm_fn=self.confirm_fn,
                confirm_close_shortcuts=self.settings.confirm_close_shortcuts,
            )
            return {"ok": count > 0, "result": f"Clicked #{num} ({target.name or 'item'})."} if count > 0 else {"ok": False, "result": msg}

        if name == "open_exact_app":
            if self.settings.mode != "do_it":
                return {"ok": False, "error": "Disabled in Show Me How mode."}
            raw_name = str(args.get("name", "")).strip()
            if not raw_name:
                return {"ok": False, "error": "Empty app name."}
            self._expected_app = raw_name
            self._task_active = True
            self._last_task_ts = time.monotonic()
            # 1) Already open? Focus ONLY that exact window in <0.1s.
            ok_focus, focused_title = focus_exact_window(raw_name)
            if ok_focus:
                time.sleep(0.15)
                self._force_frame.set()
                return {
                    "ok": True,
                    "method": "focused_existing",
                    "active_window": focused_title,
                    "result": f"Focused open {raw_name}.",
                }
            # 2) Strict exact shortcut or built-in Windows app only (never fuzzy-guesses).
            target = find_exact_app_shortcut(raw_name)
            if not target:
                return {
                    "ok": False,
                    "fallback": "start_menu",
                    "result": f"No exact shortcut found for '{raw_name}'. Call open_start_menu() and search visibly.",
                }
            before_title = get_active_window_title()
            try:
                import os

                os.startfile(target)
            except Exception as exc:
                return {"ok": False, "error": f"Could not open '{raw_name}': {exc}"}
            # 3) Poll up to 2.5s until the exact app window actually appears.
            end_t = time.monotonic() + 2.5
            qlow = raw_name.lower()
            now_title = before_title
            while time.monotonic() < end_t:
                if self._stop_event.is_set() or self._paused.is_set():
                    return {"ok": False, "error": "Stopped safely."}
                time.sleep(0.15)
                now_title = get_active_window_title()
                if now_title and (qlow in now_title.lower() or now_title != before_title):
                    break
            self._force_frame.set()
            return {
                "ok": True,
                "method": "exact_shortcut",
                "active_window": now_title,
                "result": f"Opened {raw_name}.",
            }

        if name == "open_start_menu":
            if self.settings.mode != "do_it":
                return {"ok": False, "error": "Disabled in Show Me How mode."}
            # Locate the real Windows taskbar Start button via UIA, then click it visibly.
            start_target = None
            try:
                start_target = find_element_center("Start", screen_w=self.screen_w, screen_h=self.screen_h)
            except Exception as exc:
                log_error("start_button_uia", exc)
            if start_target is not None:
                sx_norm, sy_norm, _matched = start_target
                ops_start = [ActionOp(kind="click", x=sx_norm, y=sy_norm)]
            else:
                ops_start = [ActionOp(kind="press", text="win")]
            count, msg, _ = execute_actions(
                ops_start,
                screen_w=self.screen_w,
                screen_h=self.screen_h,
                action_delay_s=self.settings.action_delay_s(),
                preview_delay_s=self.settings.click_preview_s(),
                is_stopped=lambda: self._stop_event.is_set() or self._paused.is_set(),
                on_cursor=self.on_cursor,
                on_cursor_return=self.on_cursor_return,
                confirm_fn=self.confirm_fn,
                confirm_close_shortcuts=self.settings.confirm_close_shortcuts,
            )
            if count > 0:
                time.sleep(0.45)
                self._force_frame.set()
                return {"ok": True, "result": "Opened Start menu. Now type the app name with type_text."}
            return {"ok": False, "error": msg}

        if name == "manage_window":
            action = str(args.get("action", "")).strip().lower()
            target = str(args.get("target", "active")).strip() or "active"
            if action == "close" and self.settings.confirm_close_shortcuts and self.confirm_fn:
                label = target if target != "active" else "the active window"
                if not self.confirm_fn(f"Close {label}?"):
                    return {"ok": False, "error": "Cancelled by user."}
            ok, msg = perform_window_action(action, target)
            if ok:
                time.sleep(0.25)
                self._force_frame.set()
            return {"ok": ok, "result": msg}

        ops: list[ActionOp] = []
        used_uia_full_screen = False
        click_method = "vision"
        cap_rect_hint = get_last_capture_rect()
        if name == "click_at":
            x = float(args.get("x", 500))
            y = float(args.get("y", 500))
            target_desc = str(args.get("target", "")).strip()
            if not target_desc:
                return {
                    "ok": False,
                    "needs_user_help": True,
                    "click_method": "missing_target",
                    "result": "I need the visible name or a clear description of what to click so I can verify its exact position.",
                }
            # Pure original Jiwa Click Engine mode:
            # 1) Native UIA InvokePattern.Invoke() by element name
            # 2) Direct DPI-aware physical click at (ix, iy) or model (x, y)
            # No hidden Set-of-Mark numbers, no zoom_refine, no extra Friday layers.
            if self.settings.stream_mode == "jiwa":
                inv = invoke_element(target_desc, screen_w=self.screen_w, screen_h=self.screen_h) if target_desc else None
                if inv is not None:
                    invoked, ix, iy, matched_name = inv
                    if invoked:
                        if self.on_cursor:
                            sx, sy = norm_to_screen(ix, iy, self.screen_w, self.screen_h)
                            self.on_cursor(sx, sy, "click")
                            if self.on_cursor_return:
                                self.on_cursor_return()
                        time.sleep(0.22)
                        self._force_frame.set()
                        return {
                            "ok": True,
                            "click_method": "jiwa_invoke",
                            "result": f"Invoked '{matched_name}'.",
                        }
                    x, y = ix, iy
                    used_uia_full_screen = True
                    click_method = "jiwa_uia"
                else:
                    click_method = "jiwa_direct"
                btn = str(args.get("button", "left")).lower()
                kind = "double" if btn == "double" else ("right" if btn == "right" else "click")
                ops.append(ActionOp(kind=kind, x=x, y=y))
            else:
                # Friday Live mode: hidden Set-of-Mark numbers -> UIA -> 320x320 zoom refine.
                # 0) Check fresh hidden numbered marks first (always use exact mark when 1 matches; ask if >1!)
                if target_desc:
                    matches = find_matching_marks(target_desc, self._hidden_marks.all())
                    if len(matches) == 1:
                        x, y = matches[0].x, matches[0].y
                        used_uia_full_screen = True
                        click_method = "hidden_mark"
                    elif len(matches) > 1:
                        return {
                            "ok": False,
                            "ambiguous": True,
                            "needs_user_help": True,
                            "click_method": "ambiguous",
                            "options": [m.name for m in matches[:4]],
                            "result": format_ambiguous_question(target_desc, matches),
                        }
                # 1) Windows UI Automation fallback (Per-Monitor DPI-aware v2, filler-word cleanup, password-safe)
                if target_desc and click_method == "vision":
                    uia_hit = find_element_center(target_desc, screen_w=self.screen_w, screen_h=self.screen_h)
                    if uia_hit is not None:
                        x, y, _matched = uia_hit
                        used_uia_full_screen = True
                        click_method = "uia"
                    elif self._api_key:
                        # 2) Zoomed second look: 1:1 320x320 physical crop around initial guess
                        ox = cap_rect_hint["left"] if cap_rect_hint else 0
                        oy = cap_rect_hint["top"] if cap_rect_hint else 0
                        rw = cap_rect_hint["width"] if cap_rect_hint else self.screen_w
                        rh = cap_rect_hint["height"] if cap_rect_hint else self.screen_h
                        guess_sx, guess_sy = norm_to_screen(x, y, rw, rh, origin_x=ox, origin_y=oy)
                        ref_sx, ref_sy, refined = refine_click_with_zoom(
                            guess_sx, guess_sy, target_desc, self._api_key,
                            screen_w=rw, screen_h=rh, origin_x=ox, origin_y=oy,
                        )
                        if refined:
                            x = ((ref_sx - ox) / max(1, rw - 1)) * 1000.0
                            y = ((ref_sy - oy) / max(1, rh - 1)) * 1000.0
                            click_method = "zoom_refine"
                        else:
                            # Neither UIA nor zoomed second look confirmed the target -> ASK instead of guessing!
                            return {
                                "ok": False,
                                "needs_user_help": True,
                                "click_method": "unsure",
                                "result": (
                                    f"I'm not sure where '{target_desc}' is on the current screen. "
                                    "If the app is not open yet, call open_start_menu() first."
                                ),
                            }
                    else:
                        return {
                            "ok": False,
                            "needs_user_help": True,
                            "click_method": "unsure",
                            "result": f"I couldn't confirm '{target_desc}'. If it isn't open yet, call open_start_menu() first.",
                        }
                btn = str(args.get("button", "left")).lower()
                kind = "double" if btn == "double" else ("right" if btn == "right" else "click")
                ops.append(ActionOp(kind=kind, x=x, y=y))
        elif name == "type_text":
            txt = str(args.get("text", ""))
            reason = requires_confirmation(txt)
            if reason and self.confirm_fn and not self.confirm_fn(f"{reason}\n\nText: {txt[:60]}"):
                return {"ok": False, "error": "Cancelled by user."}
            ops.append(ActionOp(kind="type", text=txt))
        elif name == "press_key":
            combo = str(args.get("combo", "")).strip().lower()
            ops.append(ActionOp(kind="press", text=combo))
        elif name == "scroll_screen":
            x = float(args.get("x", 500))
            y = float(args.get("y", 500))
            direction = str(args.get("direction", "down")).lower()
            amount = str(args.get("amount", "medium")).lower()
            magnitude = {"little": 120, "medium": 480, "large": 960}.get(amount, 480)
            dy = magnitude if direction == "up" else -magnitude
            ops.append(ActionOp(kind="scroll", x=x, y=y, amount=dy))
        else:
            return {"ok": False, "error": f"Unknown tool: {name}"}

        cap_rect = None if used_uia_full_screen else get_last_capture_rect()
        eff_ox = cap_rect["left"] if cap_rect else 0
        eff_oy = cap_rect["top"] if cap_rect else 0
        eff_w = cap_rect["width"] if cap_rect else self.screen_w
        eff_h = cap_rect["height"] if cap_rect else self.screen_h

        count, msg, _ = execute_actions(
            ops,
            screen_w=eff_w,
            screen_h=eff_h,
            origin_x=eff_ox,
            origin_y=eff_oy,
            action_delay_s=self.settings.action_delay_s(),
            preview_delay_s=self.settings.click_preview_s(),
            is_stopped=lambda: self._stop_event.is_set() or self._paused.is_set(),
            on_cursor=self.on_cursor,
            on_cursor_return=self.on_cursor_return,
            confirm_fn=self.confirm_fn,
            confirm_close_shortcuts=self.settings.confirm_close_shortcuts,
        )
        # Settle briefly after keyboard/click so the next multi-step frame sees the updated UI
        if count > 0 and name in ("click_at", "press_key", "type_text"):
            time.sleep(0.35 if name == "press_key" else 0.25)
            self._force_frame.set()
        res = {"ok": count > 0, "result": msg or f"Ran {name} ({count} step)."}
        if name == "click_at":
            res["click_method"] = click_method
        return res

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._pending_text = asyncio.Queue()
        audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=40)

        # Give the model a private numbered map of the current screen in Friday Live mode only
        # (pure Jiwa Click Engine mode uses clean raw screenshots + InvokePattern + direct click).
        if self.settings.stream_mode != "jiwa":
            try:
                raw_items = await asyncio.to_thread(
                    list_interactive_elements, self.screen_w, self.screen_h, 130
                )
                self._hidden_marks.replace(raw_items)
            except Exception as exc:
                log_error("initial_hidden_marks", exc)

        ws_url = build_ws_url(DEFAULT_BASE_URL)
        headers = {"x-goog-api-key": self._api_key}
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())

        cfg = LiveSessionConfig(
            response_modalities=("AUDIO",),
            output_audio_transcription=True,
            input_audio_transcription=True,
            audio_sample_rate=MIC_SAMPLE_RATE,
            max_fps=1.0,
            enable_context_compression=True,
            enable_session_resumption=True,
            voice_name=self.settings.voice_name,
        )
        tools = build_live_tools(self.settings.mode)
        mode_guidance = (
            "You are in SHOW ME HOW (Teach) mode. ONLY use draw_mark and clear_marks. NEVER open apps, click, or type."
            if self.settings.mode == "show_me"
            else (
                "You are in SMART DO + TEACH mode (both abilities combined automatically)! "
                "A) WHEN THE USER ASKS TO DO SOMETHING ('open...', 'click...', 'search...', 'play...', 'pause...', 'turn on...', etc.): "
                "use your real hands via your tools (open_exact_app, "
                + ("click_at, " if self.settings.stream_mode == "jiwa" else "click_mark, ")
                + "type_text, press_key, scroll_screen, etc.) and complete the task. "
                "B) WHEN THE USER ASKS TO TEACH OR SHOW HOW ('show me how...', 'teach me...', 'how do I...', 'where is...', 'guide me...', 'point to...'): "
                "DO NOT click, type, or open apps for them! Instead, draw clear visual guidance right on their screen using draw_mark (arrow, box, circle, and short text note labels like 'Click here' or 'Step 1: Search here'). "
                "After drawing the step, briefly tell the user what to click next. When they do it or ask for the next step, call clear_marks and draw the next step on the fresh screen! "
                + (
                    "VISIBLE CURSOR RULE (JIWA MODE): For on-screen buttons, tabs, menus, links, text fields, and desktop icons, "
                    "ALWAYS call click_at(x, y, target='<exact visible name>') so Jiwa's native UIA InvokePattern clicks it directly by handle "
                    "or falls back to a direct DPI-aware physical click. Do NOT call click_mark in this mode. "
                    if self.settings.stream_mode == "jiwa"
                    else
                    "VISIBLE CURSOR RULE: For on-screen buttons, tabs, menus, links, text fields, and desktop icons, use click_mark whenever the target has a hidden number badge in your screenshot. Those badges are private to you and are never shown on the user's actual screen. click_mark still moves the green AI cursor visibly to the target before clicking. Use click_at only when no matching hidden badge is present. Do not replace visible pointer movement with a hidden action. "
                )
                + "After clicking a field, use type_text for its contents; use keyboard shortcuts when the user asks for them or they are clearly the right tool. "
                "IMPORTANT ACCURACY RULE: Every click_at call MUST include target with the exact visible label or a clear description of the control/icon. Never call click_at with coordinates alone and never guess coordinates of an app you just opened. "
                "Wait until you see the updated screen image, then aim click_at(x, y) at the EXACT center "
                "of the target icon, profile card, or text box using a 0-1000 normalized grid "
                "(x=0 is left edge, x=500 is middle horizontally, x=1000 is right edge; "
                "y=0 is top edge, y=500 is middle vertically, y=1000 is bottom edge). "
                "On Windows Desktop icons, ALWAYS use click_at with button='double' and aim directly INSIDE the middle of the icon graphic itself (never above its top edge). "
                "Only say you clicked something after the tool returns ok=true."
            )
        )
        profile_block = build_profile_block(self.settings)
        memories_block = build_memories_block()
        setup_msg = build_setup_message(
            self.model,
            cfg,
            tools=tools,
            system_instruction=(
                "You are Friday, a warm, fast, helpful real-time Windows voice desktop agent. "
                "Always reply in English unless the user asks for another language. "
                "REPLY STYLE: Stay silent while tools are working. Never narrate the plan, checklist, clicks, or intermediate progress out loud. After the final requested action, give at most ONE very short sentence of 3-8 words (for example 'Done.', 'Video started.', or 'Opened YouTube and started the video.'). Do not recap the steps or add explanations unless the user asks. "
                "Give one concise spoken reply per user request. If tools are needed, do them first and give one final reply only; do not add a separate acknowledgement or repeat the result. Never repeat a phrase or word. "
                "Say things like 'Opened YouTube for you.', 'Done.', 'Scrolled down.', 'Got it, I'll remember that.' "
                "NEVER narrate mechanics or say 'I clicked', 'I double-clicked', 'I used the tool', 'the shortcut will open shortly', or mention coordinates. "
                "Call the matching tool immediately without narration. "
                "MULTI-STEP EXECUTION RULES (VERY IMPORTANT — applies to ALL requests): "
                "1) If the user asks for 2 or more tasks in one sentence (for example: 'open X, search Y, play Z, pause after 5 seconds', or 'open Notepad and type hello'), "
                "treat it as a checklist and execute EVERY SINGLE step in order until ALL requested tasks are finished! First call task_progress with a short checklist before taking any action. "
                "2) STRICT VERIFY-THEN-TICK RULE: After EVERY action, ALWAYS inspect the fresh screenshot and confirm the result actually happened BEFORE ticking that step done! "
                "   - Open app: verify the app window is visibly open on screen. ONLY THEN call task_progress to tick it done and advance to the next step. "
                "   - Search: once the app is open, use your private hidden numbers (click_mark) to click its search bar, type the query with type_text, press Enter, wait briefly, and CHECK that the screen really changed and the search results actually appeared. If it did NOT search yet, search again before moving on! ONLY THEN tick it done and advance. "
                "   - Play/open result: use your private hidden numbers (click_mark) to click the matching result, wait briefly, and CHECK that the screen really changed and the video/song is actually playing! ONLY THEN tick it done and advance. "
                "   - Timed step (e.g. 'pause after 5 seconds'): call wait_for_ui(5.0) (supports up to 15 seconds), then pause using media_control('play_pause') or clicking the pause button, and CHECK that it actually paused! ONLY THEN tick it done and set state='done'. "
                "3) NEVER stop after step 1 or step 2 while later checklist items remain unticked! After every tool result and updated screen frame, immediately continue to the next unticked step until ALL tasks succeed. If a step fails after safe retries, call task_progress with state='failed' and tell the user clearly which step needs help. "
                "4) If an app or page is still loading after opening, searching, or clicking a video, call wait_for_ui(1.0) and inspect again before moving on. "
                "5) Only avoid repeating the EXACT same click/scroll twice in a row while nothing changed; chaining DIFFERENT next steps is required. "
                "6) Only speak your short final reply (e.g. 'Done.' or 'Played and paused it.') after the FINAL requested step is verified complete (or if a step fails/needs user confirmation). "
                "WORKFLOW KNOWLEDGE RULE: Work out the normal steps needed to achieve the user's goal without asking them to teach you common app workflows. Use the current screen to identify exact controls and results. Infer routine navigation and loading steps, but do not invent user choices when results are ambiguous. "
                "SCREEN CHECK RULE: Perform at most ONE screen-changing tool action per tool response. Do not batch clicks, typing, or key presses. Wait for its tool result and updated screenshot before choosing the next action. This makes each step use fresh screen information and prevents later tasks from being skipped or aimed at an old screen. "
                "APP OPENING RULE: Whenever the user asks to open ANY app (like YouTube, Notepad, Calculator, Chrome, Settings, Blender), ALWAYS call open_exact_app(name) FIRST — it focuses the already-open window in <0.1s or opens the exact matching shortcut strictly without touching any other app. ONLY if open_exact_app returns fallback='start_menu', call open_start_menu() and search visibly. Never click unrelated apps or close unrelated windows. "
                "VISIBLE SEARCH RULE: Never use a direct search command, construct a search URL, or use a browser shortcut to submit a search. When asked to search in an open app or website, ALWAYS use click_mark on its visible search box (otherwise click_at), type the query with type_text, press Enter with press_key, wait briefly, and verify the screen really changed to show the search results. If no browser is open, launch one through open_exact_app() first. "
                "IMPORTANT HUMAN-LIKE RULE: When an app or website (like your YouTube app) is ALREADY open on screen, search and play RIGHT INSIDE that open window using its visible controls — do NOT open a second browser window! "
                "When the user asks to snap left/right, minimize, maximize, restore, or close a window, ALWAYS call manage_window(action, target). "
                "When the user asks to put two apps side by side, call arrange_side_by_side(left_app, right_app). "
                "When the user asks for a saved routine like 'Study mode' or 'Music mode', call run_routine to retrieve its plan. Then open every listed app through Start search using the APP OPENING RULE, finish the requested workflow in each app, and arrange windows side by side when the routine asks for it. "
                "When the user asks for a new tab, next tab, previous tab, close tab, or reopen tab, call browser_tab(action). "
                "When the user says 'show numbers' or wants numbered labels on screen, call show_numbers(). When they say 'click 5', call click_number(5). "
                "When the user asks you to draw a common picture (" + ", ".join(AVAILABLE_SKETCHES) + "), "
                "ALWAYS call draw_sketch(name, x, y, size, color) first so it looks smooth and hand-drawn! "
                "Only use draw_path for custom shapes not in draw_sketch. Never pretend a single circle is a smiley face. "
                "When the user asks to change volume or brightness (up, down, a little, a lot, mute, or an exact percentage like 'volume 30%'), call set_volume or set_brightness immediately. "
                "Use media_control for play/pause/next/previous track; video_player_control for skip 10s/30s, fullscreen, mute video, captions, theater, or speed; set_dark_mode for dark/light mode; open_file_or_folder for Downloads/Documents/latest screenshot/files; pc_power_action for lock/sleep/empty recycle bin/screenshot_open; read_selected_text when the user asks to summarize/translate/fix highlighted text; system_info for battery/time; quick_setting for Wi-Fi/Bluetooth/Night light/Display/Sound/Lock; read_clipboard/copy_to_clipboard for copied text; and set_timer/cancel_timers for timers and reminders. "
                + (
                    "JIWA CLICK ENGINE MODE: You are using Jiwa's pure native Windows UI Automation InvokePattern engine "
                    "with direct DPI-aware physical click fallback. There are NO hidden number badges in this mode. "
                    "Prefer click_at with exact visible control names (e.g. target='Search', target='Play') so "
                    "InvokePattern clicks them directly by handle. Do NOT call click_mark or show_numbers. "
                    "Never repeat an input that did not change the screen; inspect the updated state first. "
                    if self.settings.stream_mode == "jiwa"
                    else
                    "If a target button or icon is very small or dense, use click_mark(mark_id) from your private numbered screenshot copy automatically. Only ask the user in plain words if two visible items truly match the same name. "
                    "HIDDEN SET-OF-MARK RULE (SILENT): Screenshots sent to you contain tiny numbered green badges added ONLY on your copy (the user cannot see them). Inside apps, menus, and search results, ALWAYS use click_mark(mark_id) automatically to click controls. NEVER call show_numbers, NEVER ask the user to use numbers, NEVER tell the user you are using numbers, and NEVER mention, read aloud, or refer to any hidden mark number in voice, chat, or on screen. Just silently click and complete the task. "
                )
                + "NATURAL SPEECH & AMBIGUITY: If the user says 'click that button' or 'open that', use our conversation and the provided mouse position context. "
                "If more than one item matches, ask the user in plain words (e.g. 'the top-left Save or bottom-right Save?'). "
                "RETRY RULE: After every action check screen_changed. Retry at most twice ONLY when can_retry=true; NEVER retry send, delete, or payment actions. If stop_and_tell_user=true, stop and tell the user in plain words. "
                "Whenever the user shares personal info like their name, preferences, or says 'remember this', "
                "ALWAYS call remember_fact(fact, category) right away so you remember it permanently across sessions. "
                + mode_guidance
                + (f"\n\n{profile_block}" if profile_block else "")
                + (f"\n\n{memories_block}" if memories_block else "")
                + (
                    f"\n\nUser custom instructions:\n{self.settings.custom_instructions.strip()}"
                    if self.settings.custom_instructions.strip()
                    else ""
                )
            ),
        )

        # Open microphone stream safely (keep running even if mic is unavailable)
        mic_stream = None
        out_stream = None
        try:
            import sounddevice as sd

            def mic_cb(indata, _frames, _time_info, _status):
                if self._stop_event.is_set() or self._paused.is_set() or self.settings.muted:
                    return
                pcm = bytes(indata)
                try:
                    self._loop.call_soon_threadsafe(
                        lambda b=pcm: audio_queue.put_nowait(b) if not audio_queue.full() else None
                    )
                except Exception:
                    pass

            mic_stream = sd.RawInputStream(
                samplerate=MIC_SAMPLE_RATE,
                channels=1,
                dtype="int16",
                device=resolve_input_device(self.settings.mic_device),
                blocksize=1600,  # 100 ms chunks
                callback=mic_cb,
            )
            mic_stream.start()
        except Exception as exc:
            self.on_reply(f"Mic unavailable ({exc}); use Ctrl+Space to type.")

        try:
            import sounddevice as sd

            out_stream = sd.RawOutputStream(
                samplerate=OUT_SAMPLE_RATE,
                channels=1,
                dtype="int16",
            )
            out_stream.start()
        except Exception:
            out_stream = None

        # Dedicated non-blocking audio playback queue + thread so recv_loop NEVER stalls!
        import queue as _q

        playback_queue: _q.Queue[bytes | None] = _q.Queue(maxsize=200)
        playback_thread: threading.Thread | None = None
        if out_stream is not None:
            def _playback_worker():
                while not self._stop_event.is_set():
                    try:
                        chunk = playback_queue.get(timeout=0.1)
                    except _q.Empty:
                        continue
                    if chunk is None:
                        break
                    if self._paused.is_set():
                        continue
                    try:
                        out_stream.write(chunk)
                    except Exception:
                        pass

            playback_thread = threading.Thread(target=_playback_worker, daemon=True)
            playback_thread.start()

        self.on_status("Connecting")
        retry_delays = (1.5, 3.0, 6.0)
        attempt = 0
        try:
            while not self._stop_event.is_set():
                try:
                    async with connect(ws_url, additional_headers=headers, ssl=ssl_ctx, open_timeout=15) as ws:
                        await ws.send(json.dumps(setup_msg))
                        # Wait for setupComplete
                        raw_setup = await asyncio.wait_for(ws.recv(), timeout=15)
                        if isinstance(raw_setup, (bytes, bytearray)):
                            raw_setup = raw_setup.decode("utf-8")
                        setup_ack = json.loads(raw_setup)
                        if "error" in setup_ack:
                            raise RuntimeError(str(setup_ack["error"])[:140])

                        attempt = 0  # connected cleanly
                        self.on_status("Listening")
                        play_cue("start", self.settings.sound_cues)
                        log_info("live", "Connected to Gemini Live session")

                        ws_send_lock = asyncio.Lock()

                        async def ws_send_json(payload: dict) -> None:
                            async with ws_send_lock:
                                await ws.send(json.dumps(payload))

                        is_speaking = False
                        tool_busy = False
                        awaiting_reply_since = 0.0

                        async def send_mic_loop():
                            while not self._stop_event.is_set():
                                try:
                                    pcm = await asyncio.wait_for(audio_queue.get(), timeout=0.25)
                                except asyncio.TimeoutError:
                                    continue
                                if self._paused.is_set() or self.settings.muted:
                                    continue
                                msg = {
                                    "realtimeInput": {
                                        "audio": {
                                            "data": base64.b64encode(pcm).decode("ascii"),
                                            "mimeType": f"audio/pcm;rate={MIC_SAMPLE_RATE}",
                                        }
                                    }
                                }
                                await ws_send_json(msg)

                        async def send_screen_loop():
                            last_sent = 0.0
                            last_marks_refresh = 0.0
                            last_jiwa_thumb = None
                            while not self._stop_event.is_set():
                                await asyncio.sleep(0.2)
                                if self._paused.is_set():
                                    continue
                                forced = self._force_frame.is_set()
                                now = time.monotonic()
                                if not forced and (now - last_sent < FRAME_INTERVAL_S):
                                    continue
                                self._force_frame.clear()
                                last_sent = now
                                try:
                                    # Jiwa mode: silently skip re-uploading unchanged frames so we save
                                    # bandwidth/quota WITHOUT interrupting the model's live speech turn.
                                    if self.settings.stream_mode == "jiwa" and not forced:
                                        cur_thumb = await asyncio.to_thread(capture_diff_thumb, get_last_capture_rect())
                                        if last_jiwa_thumb is not None and cur_thumb is not None:
                                            changed, _d = compute_screen_change(last_jiwa_thumb, cur_thumb)
                                            if not changed:
                                                continue
                                        last_jiwa_thumb = cur_thumb
                                    if self.settings.stream_mode != "jiwa" and (now - last_marks_refresh) >= MARKS_REFRESH_INTERVAL_S:
                                        last_marks_refresh = now
                                        try:
                                            fresh_items = await asyncio.to_thread(
                                                list_interactive_elements, self.screen_w, self.screen_h, 130
                                            )
                                            self._hidden_marks.replace(fresh_items)
                                        except Exception as exc:
                                            log_error("live_marks_refresh", exc)
                                    # Respect private_app window-only capture & active monitor
                                    frame, _ms = await asyncio.to_thread(
                                        capture_screen_jpeg,
                                        1440,
                                        78,
                                        private_app=self.settings.private_app,
                                    )
                                    if self.settings.stream_mode != "jiwa":
                                        marks_now = self._hidden_marks.all()
                                        if marks_now:
                                            frame = await asyncio.to_thread(annotate_frame_with_marks, frame, marks_now)
                                    msg = {
                                        "realtimeInput": {
                                            "video": {
                                                "data": base64.b64encode(frame.jpeg).decode("ascii"),
                                                "mimeType": "image/jpeg",
                                            }
                                        }
                                    }
                                    await ws_send_json(msg)
                                    # Active window title is sent in toolResponse['active_window'] rather
                                    # than mid-turn clientContent(turnComplete=False), which can stall Gemini Live.
                                except Exception as exc:
                                    log_error("live_capture", exc)

                        async def send_text_loop():
                            assert self._pending_text is not None
                            while not self._stop_event.is_set():
                                try:
                                    txt = await asyncio.wait_for(self._pending_text.get(), timeout=0.25)
                                except asyncio.TimeoutError:
                                    continue
                                self.on_status("Thinking")
                                parts: list[dict] = []
                                try:
                                    frame, _ms = await asyncio.to_thread(
                                        capture_screen_jpeg,
                                        1440,
                                        78,
                                        private_app=self.settings.private_app,
                                    )
                                    # Pure Jiwa mode sends raw clean screenshots (no hidden numbers)
                                    if self.settings.stream_mode != "jiwa":
                                        marks_now = self._hidden_marks.all()
                                        if marks_now:
                                            frame = await asyncio.to_thread(annotate_frame_with_marks, frame, marks_now)
                                    parts.append(
                                        {
                                            "inlineData": {
                                                "mimeType": "image/jpeg",
                                                "data": base64.b64encode(frame.jpeg).decode("ascii"),
                                            }
                                        }
                                    )
                                except Exception as exc:
                                    log_error("live_text_capture", exc)
                                cap_r = get_last_capture_rect()
                                mpos = get_mouse_norm_position(
                                    cap_r["width"] if cap_r else self.screen_w,
                                    cap_r["height"] if cap_r else self.screen_h,
                                    cap_r["left"] if cap_r else 0,
                                    cap_r["top"] if cap_r else 0,
                                )
                                ctx_note = ""
                                if mpos is not None:
                                    near = self._hidden_marks.nearest(mpos[0], mpos[1])
                                    if near is not None and near.name:
                                        ctx_note = f"\n[Mouse is near '{near.name}']"
                                parts.append({"text": txt + ctx_note})
                                msg = {
                                    "clientContent": {
                                        "turns": [{"role": "user", "parts": parts}],
                                        "turnComplete": True,
                                    }
                                }
                                await ws_send_json(msg)

                        async def recv_loop():
                            nonlocal is_speaking, tool_busy, awaiting_reply_since
                            turn_buf: list[str] = []
                            part_text_buf: list[str] = []
                            saw_out_transcript = False
                            last_reply_key = ""
                            last_reply_ts = 0.0
                            while not self._stop_event.is_set():
                                try:
                                    raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                                except asyncio.TimeoutError:
                                    if (
                                        not tool_busy
                                        and not is_speaking
                                        and awaiting_reply_since > 0.0
                                        and (time.monotonic() - awaiting_reply_since) > 4.0
                                    ):
                                        awaiting_reply_since = 0.0
                                        if not self._paused.is_set():
                                            self.on_status("Listening")
                                    continue
                                if isinstance(raw, (bytes, bytearray)):
                                    raw = raw.decode("utf-8")
                                data = json.loads(raw)

                                if data.get("goAway"):
                                    raise RuntimeError("Server requested reconnect (goAway)")

                                # Handle real-time tool calls
                                tc = data.get("toolCall")
                                if tc and isinstance(tc, dict):
                                    tool_busy = True
                                    awaiting_reply_since = 0.0
                                    responses = []
                                    did_ui_action = False
                                    verify_tools = (
                                        "open_exact_app",
                                        "open_start_menu",
                                        "click_at", "click_mark", "click_number",
                                        "type_text", "press_key", "scroll_screen",
                                        "manage_window", "browser_tab", "arrange_side_by_side",
                                        "wait_for_ui",
                                    )
                                    screen_action_seen = False
                                    try:
                                        for call in tc.get("functionCalls") or []:
                                            call_id = call.get("id", "")
                                            fname = call.get("name", "")
                                            fargs = call.get("args") or {}
                                            if screen_action_seen and (fname in verify_tools or fname == "task_progress"):
                                                responses.append({
                                                    "id": call_id,
                                                    "name": fname,
                                                    "response": {
                                                        "ok": False,
                                                        "deferred": True,
                                                        "result": "This action was not run. Inspect the fresh screenshot and issue the next step now.",
                                                    },
                                                })
                                                continue
                                            self.on_status(f"Doing: {fname}")
                                            before_thumb = None
                                            if fname in verify_tools:
                                                # One screen action per tool batch: each following action must
                                                # wait until the model has received a fresh frame.
                                                screen_action_seen = True
                                                before_thumb = await asyncio.to_thread(capture_diff_thumb, get_last_capture_rect())
                                            result = await asyncio.to_thread(self._execute_tool_call, fname, fargs)
                                            if fname in verify_tools and before_thumb is not None:
                                                after_thumb = await asyncio.to_thread(capture_diff_thumb, get_last_capture_rect())
                                                changed, delta = compute_screen_change(before_thumb, after_thumb)
                                                result = dict(result)
                                                result["screen_changed"] = changed
                                                result["change_score"] = delta
                                                result["verification"] = (
                                                    "Screen updated after action."
                                                    if changed
                                                    else "No visible screen change — the target may have missed or be still loading."
                                                )
                                                action_ok = bool(result.get("ok")) and (changed or fname == "wait_for_ui")
                                                action_key = f"{fname}:{str(fargs.get('target') or fargs.get('name') or fargs.get('mark_id') or '')[:40]}"
                                                retry_meta = self._retry_tracker.record_outcome(action_key, fname, fargs, action_ok)
                                                result.update(retry_meta)
                                                if changed and self.settings.stream_mode != "jiwa":
                                                    # Refresh hidden Set-of-Mark map after every real screen change (Live mode only)
                                                    fresh_items = await asyncio.to_thread(
                                                        list_interactive_elements, self.screen_w, self.screen_h, 130
                                                    )
                                                    self._hidden_marks.replace(fresh_items)
                                            if fname not in ("remember_fact", "forget_fact", "read_clipboard", "task_progress"):
                                                detail = str(result.get("result") or result.get("error") or "")
                                                if fname == "click_at" and fargs.get("target"):
                                                    detail = f"{fargs['target']}: {detail}"
                                                elif fname == "click_mark" and fargs.get("mark_id") is not None:
                                                    detail = f"mark #{fargs['mark_id']}: {detail}"
                                                elif fname == "press_key" and fargs.get("combo"):
                                                    detail = f"{fargs['combo']}: {detail}"
                                                record_action(fname, detail, ok=bool(result.get("ok")))
                                            if result.get("ok") and fname in verify_tools:
                                                did_ui_action = True
                                                self._task_active = True
                                                self._last_task_ts = time.monotonic()
                                                result = dict(result)
                                                result.setdefault("active_window", get_active_window_title())
                                                rem_steps = [
                                                    self._task_items[i]
                                                    for i in range(len(self._task_items))
                                                    if i not in self._task_completed
                                                ]
                                                if rem_steps:
                                                    result["remaining_steps"] = rem_steps
                                                    result["next_step_rule"] = (
                                                        f"Step complete. Do NOT reply 'Done' yet! Remaining step(s): {', '.join(rem_steps)}. "
                                                        f"Check active_window and screen_changed, then execute '{rem_steps[0]}' now."
                                                    )
                                                else:
                                                    result["next_step_rule"] = (
                                                        "Step complete. Updated screen frame attached. "
                                                        "Check active_window and screen_changed, then execute the next remaining step if any."
                                                    )
                                            responses.append({"id": call_id, "name": fname, "response": result})
                                        # Push a fresh screen frame BEFORE toolResponse so Gemini immediately sees the new UI for step 2+!
                                        if did_ui_action and not self._stop_event.is_set() and not self._paused.is_set():
                                            try:
                                                frame, _ms = await asyncio.to_thread(
                                                    capture_screen_jpeg,
                                                    1440,
                                                    78,
                                                    private_app=self.settings.private_app,
                                                )
                                                if self.settings.stream_mode != "jiwa":
                                                    marks_now = self._hidden_marks.all()
                                                    if marks_now:
                                                        frame = await asyncio.to_thread(annotate_frame_with_marks, frame, marks_now)
                                                await ws_send_json({
                                                    "realtimeInput": {
                                                        "video": {
                                                            "data": base64.b64encode(frame.jpeg).decode("ascii"),
                                                            "mimeType": "image/jpeg",
                                                        }
                                                    }
                                                })
                                            except Exception as exc:
                                                log_error("live_post_tool_capture", exc)
                                        if responses:
                                            await ws_send_json({"toolResponse": {"functionResponses": responses}})
                                    finally:
                                        tool_busy = False
                                        awaiting_reply_since = time.monotonic()
                                        if not self._paused.is_set():
                                            self.on_status("Thinking")
                                    continue

                                sc = data.get("serverContent")
                                if not sc:
                                    continue

                                model_turn = sc.get("modelTurn") or {}
                                for part in model_turn.get("parts") or []:
                                    inline = part.get("inlineData") or {}
                                    if inline.get("mimeType", "").startswith("audio/pcm") and inline.get("data"):
                                        is_speaking = True
                                        if out_stream is not None and not self._paused.is_set():
                                            try:
                                                pcm_out = base64.b64decode(inline["data"])
                                                if not playback_queue.full():
                                                    playback_queue.put_nowait(pcm_out)
                                            except Exception:
                                                pass
                                    txt = part.get("text")
                                    if txt and not part.get("thought"):
                                        current_text = "".join(part_text_buf)
                                        merged_text = _append_stream_text(current_text, txt)
                                        if merged_text != current_text:
                                            part_text_buf[:] = [merged_text]

                                out_tr = sc.get("outputTranscription") or {}
                                if out_tr.get("text"):
                                    chunk = out_tr["text"]
                                    so_far = "".join(turn_buf)
                                    merged_text = _append_stream_text(so_far, chunk)
                                    if merged_text != so_far:
                                        saw_out_transcript = True
                                        turn_buf[:] = [merged_text]
                                        clean_reply = merged_text.strip()
                                        rkey = _normalize_reply_key(clean_reply)
                                        is_dup = bool(rkey and rkey == last_reply_key and (time.monotonic() - last_reply_ts) < 10.0)
                                        if not is_dup:
                                            self.on_status("Speaking")
                                            self.on_reply(clean_reply)
                                elif not saw_out_transcript and part_text_buf:
                                    clean_reply = "".join(part_text_buf).strip()
                                    rkey = _normalize_reply_key(clean_reply)
                                    is_dup = bool(rkey and rkey == last_reply_key and (time.monotonic() - last_reply_ts) < 10.0)
                                    if not is_dup:
                                        self.on_status("Speaking")
                                        self.on_reply(clean_reply)

                                if sc.get("interrupted"):
                                    is_speaking = False
                                    turn_buf.clear()
                                    part_text_buf.clear()
                                    saw_out_transcript = False
                                    while not playback_queue.empty():
                                        try:
                                            playback_queue.get_nowait()
                                        except _q.Empty:
                                            break
                                    self.on_status("Listening")

                                if sc.get("turnComplete"):
                                    is_speaking = False
                                    full = "".join(turn_buf if saw_out_transcript else part_text_buf).strip()
                                    turn_buf.clear()
                                    part_text_buf.clear()
                                    saw_out_transcript = False
                                    rkey = _normalize_reply_key(full)
                                    now_ts = time.monotonic()
                                    if full and not (rkey and rkey == last_reply_key and (now_ts - last_reply_ts) < 10.0):
                                        last_reply_key = rkey
                                        last_reply_ts = now_ts
                                        if self.on_turn_text:
                                            self.on_turn_text(full)
                                    if not self._paused.is_set():
                                        self.on_status("Listening")

                        async def watchdog_loop():
                            last_thumb = None
                            while not self._stop_event.is_set():
                                await asyncio.sleep(2.5)
                                if self._paused.is_set() or not self._task_active or is_speaking:
                                    last_thumb = None
                                    continue
                                if (time.monotonic() - self._last_task_ts) > 12.0:
                                    self._task_active = False
                                    last_thumb = None
                                    continue
                                try:
                                    cur_title = get_active_window_title()
                                    cur_thumb = await asyncio.to_thread(capture_diff_thumb, get_last_capture_rect())
                                    changed = True
                                    if last_thumb is not None and cur_thumb is not None:
                                        changed, _delta = compute_screen_change(last_thumb, cur_thumb)
                                    last_thumb = cur_thumb
                                    if not changed or (self._expected_app and self._expected_app.lower() not in (cur_title or "").lower()):
                                        # Only refresh the video frame; never inject mid-turn clientContent(turnComplete=False),
                                        # which can stall Gemini Live after a toolResponse.
                                        self._force_frame.set()
                                except Exception as exc:
                                    log_error("watchdog", exc)

                        tasks = [
                            asyncio.create_task(send_mic_loop()),
                            asyncio.create_task(send_screen_loop()),
                            asyncio.create_task(send_text_loop()),
                            asyncio.create_task(recv_loop()),
                            asyncio.create_task(watchdog_loop()),
                        ]
                        try:
                            while not self._stop_event.is_set():
                                await asyncio.sleep(0.1)
                                if any(t.done() for t in tasks):
                                    for t in tasks:
                                        if t.done() and not t.cancelled() and t.exception():
                                            raise t.exception()
                                    break
                        finally:
                            for t in tasks:
                                t.cancel()
                        break  # clean exit
                except Exception as exc:
                    if self._stop_event.is_set():
                        break
                    log_error("live_ws", f"attempt {attempt + 1} failed: {exc}")
                    if attempt >= len(retry_delays):
                        raise
                    delay = retry_delays[attempt]
                    attempt += 1
                    self.on_status("Reconnecting")
                    self.on_reply(f"Connection dropped — reconnecting in {delay:.0f}s…", )
                    await asyncio.sleep(delay)
        finally:
            try:
                playback_queue.put_nowait(None)
            except Exception:
                pass
            if playback_thread is not None:
                playback_thread.join(timeout=1.0)
            if mic_stream is not None:
                try:
                    mic_stream.stop()
                    mic_stream.close()
                except Exception:
                    pass
            if out_stream is not None:
                try:
                    out_stream.stop()
                    out_stream.close()
                except Exception:
                    pass
