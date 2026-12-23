"""Local offline 'Hey Skydive' wake word listener for Windows.

Inspired by Jiwa (MIT License, github.com/AryaBandhu/jiwa).
Uses Windows' built-in System.Speech.Recognition engine via a tiny hidden
PowerShell process — 100% local, zero cloud audio sent, zero extra installs.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from typing import Callable

from .logger import log_error

_WAKE_SCRIPT = r"""
$ErrorActionPreference = "SilentlyContinue"
Add-Type -AssemblyName System.Speech
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$choices = New-Object System.Speech.Recognition.Choices
$choices.Add([string[]]@("hey skydive", "ok skydive", "wake up skydive"))
$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices)
$grammar = New-Object System.Speech.Recognition.Grammar($gb)
$engine.LoadGrammar($grammar)
$engine.SetInputToDefaultAudioDevice()
[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()
while ($true) {
    $res = $engine.Recognize([TimeSpan]::FromSeconds(2))
    if ($null -ne $res -and $res.Confidence -ge 0.72) {
        [Console]::Out.WriteLine("WAKE:" + $res.Text)
        [Console]::Out.Flush()
    }
}
"""


class LocalWakeWordListener:
    """Runs an offline Windows wake-word detector when enabled in Settings."""

    def __init__(self, on_wake: Callable[[], None], cooldown_s: float = 3.0) -> None:
        self.on_wake = on_wake
        self.cooldown_s = cooldown_s
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._last_wake = 0.0
        self.available = sys.platform == "win32"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not self.available or self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _run(self) -> None:
        try:
            self._proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WAKE_SCRIPT],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                if self._stop.is_set():
                    break
                if line.strip().startswith("WAKE:"):
                    now = time.monotonic()
                    if now - self._last_wake >= self.cooldown_s:
                        self._last_wake = now
                        try:
                            self.on_wake()
                        except Exception as exc:
                            log_error("wake", f"on_wake callback failed: {exc}")
        except Exception as exc:
            log_error("wake", f"wake listener failed: {exc}")
        finally:
            proc = self._proc
            self._proc = None
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
