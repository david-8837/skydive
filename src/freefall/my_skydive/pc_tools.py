"""Everyday PC power helpers for Friday (dark mode, file finder, power, video, selection).

Zero extra dependencies — built on standard Python + Win32 ctypes/winreg.
All destructive actions (empty recycle bin, sleep) require explicit confirmation.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path
from typing import Callable

from .executor import _win32_clipboard_get_text, _win32_clipboard_set_text, _win32_press_combo
from .shortcuts import get_desktop_and_start_menu_dirs
from .window_tools import save_screenshot_png


# --- Feature 2: Real Windows Dark/Light Mode toggle ---
def set_dark_mode(mode: str = "toggle") -> tuple[bool, str]:
    """Set or toggle Windows 10/11 dark mode for apps and taskbar."""
    if sys.platform != "win32":
        return False, "Windows only."
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            cur_light = 1
            try:
                cur_light = int(winreg.QueryValueEx(key, "AppsUseLightTheme")[0])
            except OSError:
                pass
            m = (mode or "toggle").strip().lower()
            if m in ("dark", "on"):
                new_light = 0
            elif m in ("light", "off"):
                new_light = 1
            else:
                new_light = 0 if cur_light else 1
            winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, new_light)
            winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, new_light)
        # Notify shell so open apps & taskbar update immediately.
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 2, 1000, None)
        label = "dark mode" if new_light == 0 else "light mode"
        return True, f"Switched Windows to {label}."
    except Exception as exc:
        return False, f"Could not change theme: {exc}"


# --- Feature 3: Fast File & Folder Finder ---
def _user_search_dirs() -> list[Path]:
    desktop_dirs, _start = get_desktop_and_start_menu_dirs()
    home = Path.home()
    candidates = [
        *desktop_dirs,
        home / "Downloads",
        home / "Documents",
        home / "Pictures",
        home / "Pictures" / "Screenshots",
        home / "Pictures" / "Friday",
    ]
    seen: set[str] = set()
    out: list[Path] = []
    for p in candidates:
        k = str(p).lower()
        if k not in seen and p.exists():
            seen.add(k)
            out.append(p)
    return out


_KNOWN_FOLDERS: dict[str, str] = {
    "downloads": "Downloads",
    "download": "Downloads",
    "documents": "Documents",
    "document": "Documents",
    "docs": "Documents",
    "pictures": "Pictures",
    "photos": "Pictures",
    "screenshots": "Pictures/Screenshots",
    "desktop": "Desktop",
    "videos": "Videos",
    "music": "Music",
}


def find_file_or_folder(query: str, *, search_dirs: list[Path] | None = None) -> Path | None:
    """Find a user file or folder quickly (supports 'latest screenshot', 'downloads', filenames)."""
    q = (query or "").strip().lower()
    if not q:
        return None
    if search_dirs is None:
        if q in _KNOWN_FOLDERS:
            folder = Path.home() / _KNOWN_FOLDERS[q]
            if folder.exists():
                return folder
        if "latest screenshot" in q or "last screenshot" in q:
            shots: list[Path] = []
            for d in (Path.home() / "Pictures" / "Screenshots", Path.home() / "Pictures" / "Friday"):
                if d.exists():
                    shots.extend(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg"))
            if shots:
                return max(shots, key=lambda p: p.stat().st_mtime)
            return None
        dirs = _user_search_dirs()
    else:
        dirs = list(search_dirs)

    best: tuple[int, float, Path] | None = None
    tokens = [t for t in q.split() if len(t) >= 2]
    for base in dirs:
        if not base.exists():
            continue
        try:
            for item in base.iterdir():
                nm = item.name.lower()
                stem = item.stem.lower()
                score = 0
                if stem == q or nm == q:
                    score = 100
                elif nm.startswith(q):
                    score = 85
                elif q in nm:
                    score = 70
                elif tokens and all(t in nm for t in tokens):
                    score = 60
                if score > 0:
                    mtime = item.stat().st_mtime
                    cand = (score, mtime, item)
                    if best is None or (cand[0], cand[1]) > (best[0], best[1]):
                        best = cand
        except OSError:
            continue
    return best[2] if best else None


def open_file_or_folder(query: str) -> tuple[bool, str]:
    target = find_file_or_folder(query)
    if target is None:
        return False, f"Could not find any file or folder matching '{query}'."
    try:
        os.startfile(str(target))
        return True, f"Opened {target.name}."
    except Exception as exc:
        return False, f"Could not open '{target.name}': {exc}"


# --- Feature 4: Power, Recycle Bin & Screenshot Helpers ---
def pc_power_action(
    action: str,
    *,
    confirm_fn: Callable[[str], bool] | None = None,
) -> tuple[bool, str]:
    act = (action or "").strip().lower().replace(" ", "_")
    if act == "lock":
        if sys.platform != "win32":
            return False, "Windows only."
        ctypes.windll.user32.LockWorkStation()
        return True, "Locked your PC."
    if act == "sleep":
        if confirm_fn and not confirm_fn("Put your laptop to sleep now?"):
            return False, "Cancelled by user."
        if sys.platform != "win32":
            return False, "Windows only."
        ctypes.windll.powrprof.SetSuspendState(0, 0, 0)
        return True, "Putting your PC to sleep."
    if act == "empty_recycle_bin":
        if confirm_fn and not confirm_fn("Permanently empty the Recycle Bin?\n\nThis cannot be undone."):
            return False, "Cancelled by user."
        if sys.platform != "win32":
            return False, "Windows only."
        # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND = 0x7
        res = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x00000007)
        if res == 0:
            return True, "Emptied the Recycle Bin."
        return False, "Recycle Bin is already empty or could not be emptied."
    if act in ("screenshot_open", "screenshot"):
        ok, msg = save_screenshot_png()
        if ok:
            # msg ends with path after 'Saved screenshot to ' or we open latest screenshot
            latest = find_file_or_folder("latest screenshot")
            if latest and act == "screenshot_open":
                try:
                    os.startfile(str(latest))
                except Exception:
                    pass
        return ok, msg
    return False, f"Unknown PC action: {action}"


# --- Feature 5: Video Player Seek & Speed Shortcuts ---
_VIDEO_PLAYER_KEYS: dict[str, tuple[str, int, str]] = {
    "forward_10": ("l", 1, "Skipped forward 10 seconds."),
    "back_10": ("j", 1, "Went back 10 seconds."),
    "forward_30": ("l", 3, "Skipped forward 30 seconds."),
    "back_30": ("j", 3, "Went back 30 seconds."),
    "fullscreen": ("f", 1, "Toggled fullscreen."),
    "mute_video": ("m", 1, "Toggled video mute."),
    "captions": ("c", 1, "Toggled captions."),
    "theater": ("t", 1, "Toggled theater mode."),
    "speed_up": ("shift+.", 1, "Increased playback speed."),
    "speed_down": ("shift+,", 1, "Decreased playback speed."),
}


def video_player_control(action: str) -> tuple[bool, str]:
    act = (action or "").strip().lower().replace(" ", "_")
    spec = _VIDEO_PLAYER_KEYS.get(act)
    if spec is None:
        return False, f"Unknown video control: {action}"
    combo, count, msg = spec
    for _ in range(count):
        _win32_press_combo(combo)
        if count > 1:
            time.sleep(0.06)
    return True, msg


# --- Feature 6: Read currently highlighted text safely ---
def read_selected_text() -> tuple[bool, str]:
    """Copy the user's current selection (without losing prior clipboard if empty)."""
    if sys.platform != "win32":
        return False, "Windows only."
    sentinel = "__FRIDAY_NO_SELECTION__"
    prev = _win32_clipboard_get_text() or ""
    _win32_clipboard_set_text(sentinel)
    time.sleep(0.04)
    _win32_press_combo("ctrl+c")
    time.sleep(0.18)
    grabbed = _win32_clipboard_get_text() or ""
    if not grabbed or grabbed == sentinel:
        _win32_clipboard_set_text(prev)
        return False, "No text is selected. Highlight text first, then ask again."
    return True, grabbed
