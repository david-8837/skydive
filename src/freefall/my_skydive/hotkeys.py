"""Global shortcut and double-Esc emergency stop helpers for Windows."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

VK_ESCAPE = 0x1B
VK_SPACE = 0x20

_SPECIAL_VKS: dict[str, int] = {
    "space": VK_SPACE,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "backspace": 0x08,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
}


def parse_shortcut(spec: str) -> tuple[int, int]:
    """Parse a shortcut like 'Ctrl+Space' or 'Ctrl+Shift+D' into (modifiers, vk)."""
    mods = 0
    vk = 0
    for raw in (spec or "").replace("-", "+").split("+"):
        part = raw.strip().lower()
        if not part:
            continue
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "meta", "super"):
            mods |= MOD_WIN
        elif part in _SPECIAL_VKS:
            vk = _SPECIAL_VKS[part]
        elif len(part) == 1 and ("a" <= part <= "z" or "0" <= part <= "9"):
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            n = int(part[1:])
            if 1 <= n <= 12:
                vk = 0x70 + (n - 1)
    if vk == 0:
        return (MOD_CONTROL | MOD_NOREPEAT, VK_SPACE)
    return (mods | MOD_NOREPEAT, vk)


class DoubleEscDetector:
    """Pure logic for detecting two Escape presses within `window_s` seconds."""

    def __init__(self, window_s: float = 1.0):
        self.window_s = window_s
        self._last_press: float | None = None

    def press(self, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        if self._last_press is not None and (t - self._last_press) <= self.window_s:
            self._last_press = None
            return True
        self._last_press = t
        return False


class DoubleSpaceDetector:
    """Pure logic for detecting two quick Space taps without hijacking normal typing."""

    def __init__(self, gap_s: float = 0.38, quiet_s: float = 0.25):
        self.gap_s = gap_s
        self.quiet_s = quiet_s
        self._last_tap_up: float | None = None
        self._last_other_key: float = -999.0

    def note_other_key(self, now: float | None = None) -> None:
        self._last_other_key = time.monotonic() if now is None else now
        self._last_tap_up = None

    def press(self, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        if self._last_tap_up is not None and (t - self._last_tap_up) <= self.gap_s:
            self._last_tap_up = None
            return True
        if (t - self._last_other_key) < self.quiet_s:
            self._last_tap_up = None
            return False
        self._last_tap_up = t
        return False


class GlobalHotkeyListener:
    """Registers Windows global hotkeys and polls Esc-twice emergency stop (plus optional double-Space)."""

    def __init__(
        self,
        hotkeys: dict[int, tuple[str, Callable[[], None]]],
        on_double_esc: Callable[[], None],
        on_double_space: Callable[[], None] | None = None,
        double_space_enabled: bool = False,
    ):
        self.hotkeys = hotkeys
        self.on_double_esc = on_double_esc
        self.on_double_space = on_double_space
        self.double_space_enabled = bool(double_space_enabled)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self.registered: list[str] = []

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if sys.platform == "win32" and self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        self.registered.clear()

        for hid, (spec, _) in self.hotkeys.items():
            mods, vk = parse_shortcut(spec)
            if user32.RegisterHotKey(None, hid, mods, vk):
                self.registered.append(spec)

        esc_detector = DoubleEscDetector(window_s=1.0)
        space_detector = DoubleSpaceDetector(gap_s=0.38, quiet_s=0.25)
        esc_was_down = False
        space_was_down = False
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                # Non-blocking message pump for WM_HOTKEY
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    if msg.message == WM_HOTKEY:
                        entry = self.hotkeys.get(int(msg.wParam))
                        if entry:
                            try:
                                entry[1]()
                            except Exception:
                                pass
                    elif msg.message == WM_QUIT:
                        return
                # Poll physical Esc state for emergency double-Esc stop
                esc_down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
                if esc_down and not esc_was_down:
                    if esc_detector.press():
                        try:
                            self.on_double_esc()
                        except Exception:
                            pass
                esc_was_down = esc_down
                # Optional double-Space wake gesture (ignores normal letter/number typing bursts)
                if self.double_space_enabled and self.on_double_space is not None:
                    mod_down = any(
                        bool(user32.GetAsyncKeyState(vk) & 0x8000)
                        for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C)
                    )
                    typing_down = any(
                        bool(user32.GetAsyncKeyState(vk) & 0x8000)
                        for vk in (
                            list(range(0x41, 0x5B))  # A-Z
                            + list(range(0x30, 0x3A))  # 0-9
                            + [0x08, 0x09, 0x0D, 0xBA, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF, 0xDE]
                        )
                    )
                    space_down = bool(user32.GetAsyncKeyState(VK_SPACE) & 0x8000)
                    if mod_down or typing_down:
                        space_detector.note_other_key()
                    elif space_down and not space_was_down:
                        if space_detector.press():
                            try:
                                self.on_double_space()
                            except Exception:
                                pass
                    space_was_down = space_down
                time.sleep(0.025)
        finally:
            for hid in self.hotkeys:
                user32.UnregisterHotKey(None, hid)
