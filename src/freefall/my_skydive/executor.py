"""Safe Windows desktop action executor for My Skydive 'Do it for me' mode.

Converts Gemini's 0-1000 normalized coordinates to real screen pixels,
parses action lines (`click`, `double`, `right`, `type`, `press`, `scroll`,
`wait`, `say`, `done`), and runs them with Windows SendInput while enforcing:
- NEVER runs in 'show_me' (Teach) mode
- Checks confirmation rules before sensitive actions
- Stops immediately on double-Esc or Stop button
- Respects Action speed pacing (Deliberate / Balanced / Fast)
"""

from __future__ import annotations

import ctypes
import re
import sys
import time
from dataclasses import dataclass
from typing import Callable

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

_KEY_MAP: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "esc": 0x1B,
    "escape": 0x1B,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "cmd": 0x5B,
    "super": 0x5B,
}


@dataclass(frozen=True)
class ActionOp:
    kind: str  # "click" | "double" | "right" | "move" | "type" | "press" | "scroll" | "wait" | "say" | "done"
    x: float = 0.0
    y: float = 0.0
    text: str = ""
    amount: int = 0


_NUM = r"(-?\d+(?:\.\d+)?)"
CLICK_PREVIEW_SECONDS = 0.7


def norm_to_screen(
    x: float,
    y: float,
    screen_w: int,
    screen_h: int,
    origin_x: int = 0,
    origin_y: int = 0,
) -> tuple[int, int]:
    """Convert 0-1000 normalized coordinates to clamped screen pixels within the captured region."""
    sx = int(origin_x) + int(round((max(0.0, min(1000.0, x)) / 1000.0) * max(1, screen_w - 1)))
    sy = int(origin_y) + int(round((max(0.0, min(1000.0, y)) / 1000.0) * max(1, screen_h - 1)))
    return sx, sy


def parse_action_commands(reply_text: str) -> list[ActionOp]:
    """Parse one-per-line agent commands from model output."""
    ops: list[ActionOp] = []
    for raw in (reply_text or "").splitlines():
        line = raw.strip()
        # Strip optional bullet/numbering/backticks that LLMs sometimes emit
        line = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line)
        line = line.strip("`").strip()
        if not line:
            continue
        m = re.match(rf"^click\s+{_NUM}[\s,]+{_NUM}(?:\s+(left|right|middle))?$", line, re.I)
        if m:
            btn = (m.group(3) or "left").lower()
            kind = "right" if btn == "right" else "click"
            ops.append(ActionOp(kind=kind, x=float(m.group(1)), y=float(m.group(2))))
            continue
        m = re.match(rf"^double\s+{_NUM}[\s,]+{_NUM}$", line, re.I)
        if m:
            ops.append(ActionOp(kind="double", x=float(m.group(1)), y=float(m.group(2))))
            continue
        m = re.match(rf"^move\s+{_NUM}[\s,]+{_NUM}$", line, re.I)
        if m:
            ops.append(ActionOp(kind="move", x=float(m.group(1)), y=float(m.group(2))))
            continue
        m = re.match(r'^type\s+(?:"([^"]*)"|\'([^\']*)\')$', line, re.I)
        if m:
            ops.append(ActionOp(kind="type", text=m.group(1) if m.group(1) is not None else m.group(2)))
            continue
        m = re.match(rf"^press\s+([a-zA-Z0-9_+]+)$", line, re.I)
        if m:
            ops.append(ActionOp(kind="press", text=m.group(1).lower()))
            continue
        m = re.match(rf"^scroll\s+{_NUM}\s+{_NUM}\s+(-?\d+)$", line, re.I)
        if m:
            ops.append(ActionOp(kind="scroll", x=float(m.group(1)), y=float(m.group(2)), amount=int(m.group(3))))
            continue
        m = re.match(r"^wait\s+(\d+)$", line, re.I)
        if m:
            ops.append(ActionOp(kind="wait", amount=min(5000, int(m.group(1)))))
            continue
        m = re.match(r'^say\s+"([^"]*)"$', line, re.I)
        if m:
            ops.append(ActionOp(kind="say", text=m.group(1)))
            continue
        m = re.match(r'^done(?:\s+"([^"]*)")?$', line, re.I)
        if m:
            ops.append(ActionOp(kind="done", text=m.group(1) or "Done."))
            continue
    return ops


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _get_cursor_pos() -> tuple[int, int] | None:
    if sys.platform != "win32":
        return None
    pt = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return (int(pt.x), int(pt.y))
    return None


def _win32_move(sx: int, sy: int) -> None:
    if sys.platform != "win32":
        return
    ctypes.windll.user32.SetCursorPos(int(sx), int(sy))


def _win32_click(sx: int, sy: int, *, right: bool = False, double: bool = False) -> None:
    """Click at (sx, sy) and immediately restore the user's real mouse cursor."""
    if sys.platform != "win32":
        return
    saved = _get_cursor_pos()
    _win32_move(sx, sy)
    time.sleep(0.025)
    down = MOUSEEVENTF_RIGHTDOWN if right else MOUSEEVENTF_LEFTDOWN
    up = MOUSEEVENTF_RIGHTUP if right else MOUSEEVENTF_LEFTUP
    user32 = ctypes.windll.user32
    count = 2 if double else 1
    for i in range(count):
        user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.015)
        user32.mouse_event(up, 0, 0, 0, 0)
        if i + 1 < count:
            time.sleep(0.05)
    # Restore user's own mouse cursor immediately so they never feel hijacked!
    if saved is not None:
        time.sleep(0.02)
        _win32_move(saved[0], saved[1])


def _win32_scroll(sx: int, sy: int, dy: int) -> None:
    """Smooth multi-notch Win32 mouse wheel scrolling at (sx, sy), then restore user cursor."""
    if sys.platform != "win32":
        return
    saved = _get_cursor_pos()
    _win32_move(sx, sy)
    time.sleep(0.02)
    user32 = ctypes.windll.user32
    sign = 1 if dy >= 0 else -1
    total = abs(int(dy))
    notches = max(1, round(total / 120))
    step_val = ctypes.c_ulong((sign * 120) & 0xFFFFFFFF)
    for _ in range(notches):
        user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, step_val, 0)
        time.sleep(0.025)
    if saved is not None:
        time.sleep(0.015)
        _win32_move(saved[0], saved[1])


def _vk_for_key(name: str) -> int | None:
    k = name.strip().lower()
    if k in _KEY_MAP:
        return _KEY_MAP[k]
    if len(k) == 1 and ("a" <= k <= "z" or "0" <= k <= "9"):
        return ord(k.upper())
    if k.startswith("f") and k[1:].isdigit():
        n = int(k[1:])
        if 1 <= n <= 12:
            return 0x70 + (n - 1)
    return None


def _win32_press_combo(combo: str) -> None:
    if sys.platform != "win32":
        return
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    vks = [vk for p in parts if (vk := _vk_for_key(p)) is not None]
    if not vks:
        return
    user32 = ctypes.windll.user32
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.015)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.015)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    # Must include _MOUSEINPUT so sizeof(INPUT) == 40 on 64-bit Windows;
    # otherwise SendInput silently rejects every keystroke with return code 0.
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


def should_smart_paste(text: str, threshold: int = 25) -> bool:
    """Use clipboard paste for longer text or non-ASCII characters (emojis/Hindi)."""
    if not text:
        return False
    if len(text) > threshold:
        return True
    return any(ord(ch) > 127 for ch in text)


def _win32_clipboard_get_text() -> str | None:
    """Read CF_UNICODETEXT from the Windows clipboard without extra packages."""
    if sys.platform != "win32":
        return None
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        return None
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _win32_clipboard_set_text(text: str | None) -> bool:
    """Write CF_UNICODETEXT (or clear when None) on the Windows clipboard."""
    if sys.platform != "win32":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        if text is None:
            return True
        data = text.encode("utf-16-le") + b"\x00\x00"
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h_mem:
            return False
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            kernel32.GlobalFree(h_mem)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        return True
    finally:
        user32.CloseClipboard()


def _win32_smart_paste(text: str) -> bool:
    """Paste long/Unicode text via clipboard and restore the previous clipboard text."""
    if sys.platform != "win32":
        return True
    old_text = _win32_clipboard_get_text()
    if not _win32_clipboard_set_text(text):
        return False
    try:
        time.sleep(0.03)
        _win32_press_combo("ctrl+v")
        time.sleep(0.09)
        return True
    finally:
        try:
            _win32_clipboard_set_text(old_text)
        except Exception:
            pass


def _win32_type_text(text: str, *, is_stopped: Callable[[], bool], char_delay_s: float = 0.015) -> bool:
    """Type Unicode text using smart clipboard paste for long/Unicode strings, or SendInput per char."""
    if sys.platform != "win32":
        return True
    if is_stopped():
        return False
    if should_smart_paste(text) and _win32_smart_paste(text):
        return True
    user32 = ctypes.windll.user32
    sz = ctypes.sizeof(_INPUT)
    for ch in text:
        if is_stopped():
            return False
        if ch == "\n":
            _win32_press_combo("enter")
            time.sleep(char_delay_s)
            continue
        if ch == "\t":
            _win32_press_combo("tab")
            time.sleep(char_delay_s)
            continue
        code = ord(ch)
        down = _INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=_KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0)))
        up = _INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=_KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)))
        sent_down = user32.SendInput(1, ctypes.byref(down), sz)
        sent_up = user32.SendInput(1, ctypes.byref(up), sz)
        if sent_down == 0 or sent_up == 0:
            # Safe fallback for any character rejected by SendInput
            if 32 <= code <= 126:
                vk = user32.VkKeyScanW(code)
                if vk != -1:
                    vk_code = vk & 0xFF
                    shift = bool(vk & 0x0100)
                    if shift:
                        user32.keybd_event(0x10, 0, 0, 0)
                    user32.keybd_event(vk_code, 0, 0, 0)
                    user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
                    if shift:
                        user32.keybd_event(0x10, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(char_delay_s)
    return True


def execute_actions(
    ops: list[ActionOp],
    *,
    screen_w: int,
    screen_h: int,
    origin_x: int = 0,
    origin_y: int = 0,
    action_delay_s: float,
    preview_delay_s: float | None = None,
    is_stopped: Callable[[], bool],
    on_cursor: Callable[[int, int, str], None] | None = None,
    on_cursor_return: Callable[[], None] | None = None,
    on_say: Callable[[str], None] | None = None,
    confirm_fn: Callable[[str], bool] | None = None,
    confirm_close_shortcuts: bool = True,
    dry_run: bool = False,
) -> tuple[int, str, bool]:
    """Execute a list of ActionOps safely.

    Returns (executed_count, last_message, saw_done).
    """
    executed = 0
    last_msg = ""
    saw_done = False

    # Irreversible delete combos ALWAYS ask confirmation.
    always_confirm_combos = {"shift+delete", "shift+del"}
    close_combos = {"alt+f4", "ctrl+w"}

    for op in ops:
        if is_stopped():
            return executed, "Stopped safely.", saw_done

        if op.kind == "say":
            last_msg = op.text
            if on_say:
                on_say(op.text)
            continue

        if op.kind == "done":
            last_msg = op.text or "Done."
            saw_done = True
            if on_say:
                on_say(last_msg)
            break

        if op.kind == "wait":
            secs = max(0.0, min(5.0, op.amount / 1000.0))
            end = time.monotonic() + secs
            while time.monotonic() < end:
                if is_stopped():
                    return executed, "Stopped safely.", saw_done
                time.sleep(0.05)
            continue

        if op.kind in ("click", "double", "right", "move", "scroll"):
            sx, sy = norm_to_screen(op.x, op.y, screen_w, screen_h, origin_x=origin_x, origin_y=origin_y)
            if on_cursor:
                on_cursor(sx, sy, op.kind)
                if not dry_run and op.kind in ("click", "double", "right"):
                    # Give the user time to see the AI cursor on the target and
                    # stop a misplaced click before it is sent.
                    wait_s = CLICK_PREVIEW_SECONDS if preview_delay_s is None else max(0.0, float(preview_delay_s))
                    preview_end = time.monotonic() + wait_s
                    while time.monotonic() < preview_end:
                        if is_stopped():
                            if on_cursor_return:
                                on_cursor_return()
                            return executed, "Stopped safely before click.", saw_done
                        time.sleep(min(0.04, max(0.0, preview_end - time.monotonic())))
            if not dry_run:
                if op.kind == "move":
                    _win32_move(sx, sy)
                elif op.kind == "click":
                    _win32_click(sx, sy)
                    time.sleep(0.25)  # let target window receive focus before typing
                elif op.kind == "double":
                    _win32_click(sx, sy, double=True)
                elif op.kind == "right":
                    _win32_click(sx, sy, right=True)
                elif op.kind == "scroll":
                    _win32_scroll(sx, sy, op.amount)
                if on_cursor_return and op.kind in ("click", "double", "right", "scroll"):
                    on_cursor_return()
            executed += 1
        elif op.kind == "type":
            if confirm_fn and re.search(r"(password|secret|rm\s+-rf|del\s+)", op.text, re.I):
                if not confirm_fn(f'Type sensitive text: "{op.text[:40]}"'):
                    return executed, "Cancelled by user.", saw_done
            if not dry_run:
                ok = _win32_type_text(op.text, is_stopped=is_stopped)
                if not ok:
                    return executed, "Stopped safely.", saw_done
            executed += 1
        elif op.kind == "press":
            combo_l = op.text.lower()
            needs_ask = (combo_l in always_confirm_combos) or (confirm_close_shortcuts and combo_l in close_combos)
            if needs_ask and confirm_fn:
                label = f"Press '{op.text}'?" + (" (closes tab/window)" if combo_l in close_combos else " (permanent delete)")
                if not confirm_fn(label):
                    return executed, "Cancelled by user.", saw_done
            if not dry_run:
                _win32_press_combo(op.text)
            executed += 1

        if action_delay_s > 0:
            time.sleep(action_delay_s)

    return executed, last_msg, saw_done
