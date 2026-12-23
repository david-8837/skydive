"""Window management, smart web/YouTube search, and screenshot helpers for MySkydive.

Inspired by open-source patterns from Jiwa (MIT License, github.com/AryaBandhu/jiwa).
Uses built-in Windows user32/ctypes APIs — zero extra dependencies.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import quote_plus

SW_RESTORE = 9
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
WM_CLOSE = 0x0010

_APP_WINDOW_HINTS: dict[str, tuple[str, ...]] = {
    "chrome": ("google chrome", "chrome"),
    "edge": ("microsoft edge", "edge"),
    "brave": ("brave",),
    "firefox": ("firefox",),
    "notepad": ("notepad",),
    "calculator": ("calculator",),
    "calc": ("calculator",),
    "explorer": ("file explorer",),
    "files": ("file explorer",),
    "vscode": ("visual studio code", "vscode"),
    "vs code": ("visual studio code", "vscode"),
    "word": ("word",),
    "excel": ("excel",),
    "powerpoint": ("powerpoint",),
    "spotify": ("spotify",),
    "paint": ("paint",),
    "terminal": ("windows terminal", "powershell", "command prompt"),
    "vlc": ("vlc",),
    "whatsapp": ("whatsapp",),
    "teams": ("teams",),
    "outlook": ("outlook",),
}


def build_search_url(site: str, query: str, *, channel: bool = False) -> str | None:
    """Build a safe direct search URL for YouTube or Google."""
    q = (query or "").strip()
    if not q or len(q) > 300:
        return None
    s = (site or "google").strip().lower()
    encoded = quote_plus(q)
    if s in ("youtube", "yt"):
        if channel:
            return f"https://www.youtube.com/results?search_query={encoded}&sp=EgIQAg%253D%253D"
        return f"https://www.youtube.com/results?search_query={encoded}"
    if s in ("google", "web"):
        return f"https://www.google.com/search?q={encoded}"
    return None


def save_screenshot_png(output_dir: Path | None = None) -> tuple[bool, str]:
    """Save a full-screen PNG screenshot into Pictures\\MySkydive."""
    try:
        import mss
        from PIL import Image

        folder = output_dir or (Path.home() / "Pictures" / "MySkydive")
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        out_path = folder / f"MySkydive_{stamp}.png"
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            img.save(out_path, format="PNG")
        return True, str(out_path)
    except Exception as exc:
        return False, f"Could not save screenshot: {exc}"


def _find_target_hwnd(target: str) -> int:
    """Return a visible top-level HWND matching `target` ('active' or app name)."""
    if sys.platform != "win32":
        return 0
    user32 = ctypes.windll.user32
    clean = (target or "active").strip().lower()
    if clean in ("", "active", "current", "this", "this window", "foreground"):
        return int(user32.GetForegroundWindow() or 0)

    hints = _APP_WINDOW_HINTS.get(clean, (clean,))
    matched: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum_cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip().lower()
        if not title or "myskydive" in title or "my skydive" in title:
            return True
        if any(h in title for h in hints):
            matched.append(int(hwnd))
            return False
        return True

    user32.EnumWindows(_enum_cb, 0)
    return matched[0] if matched else 0


def _snap_window_via_win32(hwnd: int, side: str) -> bool:
    """Snap a window to the left or right half of its monitor work area."""
    if sys.platform != "win32" or not hwnd:
        return False
    user32 = ctypes.windll.user32

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    work = _RECT()
    # SPI_GETWORKAREA = 48
    if not ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(work), 0):
        return False
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    full_w = work.right - work.left
    half_w = full_w // 2
    height = work.bottom - work.top
    x = work.left if side == "left" else work.left + half_w
    # SWP_NOZORDER = 0x0004 | SWP_SHOWWINDOW = 0x0040
    user32.SetWindowPos(hwnd, 0, int(x), int(work.top), int(half_w), int(height), 0x0044)
    return True


def perform_window_action(action: str, target: str = "active") -> tuple[bool, str]:
    """Execute a safe Win32 window action."""
    if sys.platform != "win32":
        return False, "Window actions are supported on Windows only."
    act = (action or "").strip().lower()
    hwnd = _find_target_hwnd(target)
    if not hwnd:
        return False, f"Could not find a visible window for '{target}'."

    user32 = ctypes.windll.user32
    label = target if target and target != "active" else "the active window"
    if act == "minimize":
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        return True, f"Minimized {label}."
    if act == "maximize":
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
        return True, f"Maximized {label}."
    if act == "restore":
        user32.ShowWindow(hwnd, SW_RESTORE)
        return True, f"Restored {label}."
    if act == "snap_left":
        ok = _snap_window_via_win32(hwnd, "left")
        return ok, f"Snapped {label} to the left." if ok else f"Could not snap {label}."
    if act == "snap_right":
        ok = _snap_window_via_win32(hwnd, "right")
        return ok, f"Snapped {label} to the right." if ok else f"Could not snap {label}."
    if act == "close":
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return True, f"Closed {label}."
    return False, f"Unknown window action: {action}"


_BROWSER_TAB_COMBOS: dict[str, tuple[str, str]] = {
    "new_tab": ("ctrl+t", "Opened a new tab."),
    "next_tab": ("ctrl+tab", "Switched to the next tab."),
    "previous_tab": ("ctrl+shift+tab", "Switched to the previous tab."),
    "prev_tab": ("ctrl+shift+tab", "Switched to the previous tab."),
    "close_tab": ("ctrl+w", "Closed the current tab."),
    "reopen_tab": ("ctrl+shift+t", "Reopened the closed tab."),
}


def browser_tab_combo(action: str) -> tuple[str, str] | None:
    """Map a friendly browser tab action name to (hotkey_combo, reply_message)."""
    act = (action or "").strip().lower().replace(" ", "_")
    return _BROWSER_TAB_COMBOS.get(act)


def perform_browser_tab_action(action: str) -> tuple[bool, str]:
    """Send a browser tab shortcut to the active window."""
    mapped = browser_tab_combo(action)
    if mapped is None:
        return False, f"Unknown browser tab action: {action}"
    combo, reply = mapped
    from .executor import _win32_press_combo
    _win32_press_combo(combo)
    return True, reply


def arrange_side_by_side(left_app: str, right_app: str) -> tuple[bool, str]:
    """Snap two named apps side by side (left half and right half) in one step."""
    if sys.platform != "win32":
        return False, "Window arrangement is supported on Windows only."
    l_name = (left_app or "").strip()
    r_name = (right_app or "").strip()
    if not l_name or not r_name:
        return False, "Please provide both a left app and a right app."
    ok_l, msg_l = perform_window_action("snap_left", l_name)
    ok_r, msg_r = perform_window_action("snap_right", r_name)
    if ok_l and ok_r:
        return True, f"Put {l_name} on the left and {r_name} on the right."
    if ok_l:
        return True, f"Put {l_name} on the left. ({msg_r})"
    if ok_r:
        return True, f"Put {r_name} on the right. ({msg_l})"
    return False, f"{msg_l} {msg_r}"
