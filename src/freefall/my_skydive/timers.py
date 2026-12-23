"""Lightweight non-blocking timers & reminders for MySkydive."""

from __future__ import annotations

import sys
import threading
from typing import Callable


class TimerManager:
    """Schedules short background timers with a gentle chime + callback."""

    def __init__(self, on_fire: Callable[[str], None] | None = None) -> None:
        self.on_fire = on_fire
        self._lock = threading.Lock()
        self._timers: list[threading.Timer] = []

    def schedule(self, seconds: float, label: str = "Timer") -> tuple[bool, str]:
        try:
            secs = float(seconds)
        except (TypeError, ValueError):
            return False, "Invalid timer duration."
        secs = max(1.0, min(86_400.0, secs))
        clean_label = (label or "Timer").strip()[:80]

        def _fire() -> None:
            if sys.platform == "win32":
                try:
                    import winsound

                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
            if self.on_fire:
                try:
                    self.on_fire(f"Timer done: {clean_label}")
                except Exception:
                    pass

        t = threading.Timer(secs, _fire)
        t.daemon = True
        with self._lock:
            self._timers = [x for x in self._timers if x.is_alive()]
            self._timers.append(t)
        t.start()
        return True, f"Set '{clean_label}' for {_format_duration(secs)}."

    def active_count(self) -> int:
        with self._lock:
            self._timers = [x for x in self._timers if x.is_alive()]
            return len(self._timers)

    def cancel_all(self) -> int:
        with self._lock:
            count = 0
            for t in self._timers:
                if t.is_alive():
                    t.cancel()
                    count += 1
            self._timers.clear()
            return count


def _format_duration(seconds: float) -> str:
    total = int(round(seconds))
    if total < 60:
        return f"{total}s"
    mins, rem = divmod(total, 60)
    if mins < 60:
        return f"{mins}m {rem}s" if rem else f"{mins}m"
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m" if mins else f"{hrs}h"
