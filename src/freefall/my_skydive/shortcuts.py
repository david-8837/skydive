"""Windows Desktop & Start Menu shortcut discovery for MySkydive.

Handles OneDrive-redirected Desktop folders via Win32 SHGetFolderPathW and
copy suffixes like 'YouTube (1).lnk' so saying 'open YouTube' launches the
exact shortcut on the user's home screen.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from pathlib import Path


def get_desktop_and_start_menu_dirs() -> tuple[list[Path], list[Path]]:
    """Return (desktop_dirs, start_menu_dirs), including OneDrive-redirected Desktop."""
    desktop_dirs: list[Path] = []
    start_dirs: list[Path] = []

    if sys.platform == "win32":
        buf = ctypes.create_unicode_buffer(260)
        for csidl in (0x0010, 0x0019):  # CSIDL_DESKTOPDIRECTORY, CSIDL_COMMON_DESKTOPDIRECTORY
            try:
                if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
                    desktop_dirs.append(Path(buf.value))
            except Exception:
                pass
        for csidl in (0x0002, 0x0017):  # CSIDL_PROGRAMS, CSIDL_COMMON_PROGRAMS
            try:
                if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
                    start_dirs.append(Path(buf.value))
            except Exception:
                pass

    onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer") or ""
    if onedrive:
        desktop_dirs.append(Path(onedrive) / "Desktop")
    desktop_dirs.extend([
        Path.home() / "OneDrive" / "Desktop",
        Path.home() / "Desktop",
        Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
    ])

    def _dedupe(paths: list[Path]) -> list[Path]:
        seen: set[str] = set()
        out: list[Path] = []
        for p in paths:
            key = str(p).lower()
            if key not in seen:
                seen.add(key)
                out.append(p)
        return out

    return _dedupe(desktop_dirs), _dedupe(start_dirs)


def score_shortcut_match(stem: str, query: str) -> int:
    """Score a shortcut filename stem against query, handling copy suffixes like 'YouTube (1)'."""
    q = (query or "").strip().lower()
    s = (stem or "").strip().lower()
    if not q or not s:
        return 0
    s_base = re.sub(r"\s*\(\d+\)$", "", s).strip()
    if s == q:
        return 100
    if s_base == q:
        return 98  # e.g. 'YouTube (1)' beats 'YouTube Music' (80)
    if s.startswith(q + " "):
        return 80
    if s.startswith(q):
        return 75
    if q in s:
        return 55
    return 0


def find_desktop_shortcut(
    name: str,
    *,
    desktop_dirs: list | None = None,
    start_menu_dirs: list | None = None,
) -> str | None:
    """Find a matching .lnk or .url shortcut, preferring the user's real Desktop (incl. OneDrive)."""
    q = (name or "").strip().lower()
    if not q or len(q) < 2:
        return None
    if desktop_dirs is None or start_menu_dirs is None:
        d_dirs, s_dirs = get_desktop_and_start_menu_dirs()
        desktop_dirs = d_dirs if desktop_dirs is None else desktop_dirs
        start_menu_dirs = s_dirs if start_menu_dirs is None else start_menu_dirs

    def _best_in_dirs(dirs: list, *, recursive: bool, bonus: int) -> tuple[int, str | None]:
        best_path: str | None = None
        best_score = 0
        for raw_d in dirs:
            d = Path(raw_d)
            if not d.exists():
                continue
            try:
                it = d.rglob("*") if recursive else d.iterdir()
                for item in it:
                    if not item.is_file() or item.suffix.lower() not in (".lnk", ".url"):
                        continue
                    sc = score_shortcut_match(item.stem, q)
                    if sc > 0:
                        total = sc + bonus
                        if total > best_score:
                            best_score = total
                            best_path = str(item)
            except OSError:
                continue
        return best_score, best_path

    d_score, d_path = _best_in_dirs(desktop_dirs, recursive=False, bonus=20)
    if d_path and d_score > 0:
        return d_path
    _s_score, s_path = _best_in_dirs(start_menu_dirs, recursive=True, bonus=0)
    return s_path


_EXACT_BUILTIN_APPS: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "settings": "ms-settings:",
    "task manager": "taskmgr.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "powershell": "powershell.exe",
    "snipping tool": "ms-screenclip:",
}


def find_exact_app_shortcut(
    name: str,
    *,
    desktop_dirs: list | None = None,
    start_menu_dirs: list | None = None,
) -> str | None:
    """Strict exact-only app lookup (never fuzzy-guesses a different app).

    Matches exact shortcut names including copy suffixes like 'YouTube (1).lnk'
    (score >= 98), or exact built-in Windows apps. Returns None if no exact match.
    """
    q = (name or "").strip().lower()
    if not q or len(q) < 2:
        return None
    if desktop_dirs is None or start_menu_dirs is None:
        d_dirs, s_dirs = get_desktop_and_start_menu_dirs()
        desktop_dirs = d_dirs if desktop_dirs is None else desktop_dirs
        start_menu_dirs = s_dirs if start_menu_dirs is None else start_menu_dirs

    def _exact_in_dirs(dirs: list, *, recursive: bool) -> str | None:
        best_path: str | None = None
        best_score = 0
        for raw_d in dirs:
            d = Path(raw_d)
            if not d.exists():
                continue
            try:
                it = d.rglob("*") if recursive else d.iterdir()
                for item in it:
                    if not item.is_file() or item.suffix.lower() not in (".lnk", ".url"):
                        continue
                    sc = score_shortcut_match(item.stem, q)
                    if sc >= 98 and sc > best_score:
                        best_score = sc
                        best_path = str(item)
            except OSError:
                continue
        return best_path

    hit = _exact_in_dirs(desktop_dirs, recursive=False)
    if hit:
        return hit
    hit = _exact_in_dirs(start_menu_dirs, recursive=True)
    if hit:
        return hit
    return _EXACT_BUILTIN_APPS.get(q)
