"""Optional subtle non-blocking sound cues for My Skydive (Windows only).

Plays tiny gentle tones in a daemon thread so voice/UI never pauses.
Completely silent when disabled in Settings or on non-Windows systems.
"""

from __future__ import annotations

import sys
import threading


def play_cue(kind: str, enabled: bool = True) -> None:
    if not enabled or sys.platform != "win32":
        return

    def _beep() -> None:
        try:
            import winsound

            if kind == "start":
                winsound.Beep(620, 45)
                winsound.Beep(820, 55)
            elif kind == "done":
                winsound.Beep(780, 55)
            elif kind == "error":
                winsound.Beep(360, 80)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()
