"""Windows auto-start toggle for MySkydive (HKCU Run key, no admin required)."""

from __future__ import annotations

import sys
from pathlib import Path

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_VALUE_NAME = "MySkydive"


def default_launch_command() -> str:
    """Return the safest command string to launch MySkydive at Windows sign-in."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    # Prefer built exe if present next to repo, else pythonw -m freefall.my_skydive
    repo_root = Path(__file__).resolve().parents[3]
    built_exe = repo_root / "dist" / "My Skydive" / "My Skydive.exe"
    if built_exe.exists():
        return f'"{built_exe}"'
    return f'"{sys.executable}" -m freefall.my_skydive'


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _VALUE_NAME)
            return bool(str(val).strip())
    except OSError:
        return False


def set_autostart(enabled: bool, command: str | None = None) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Auto-start is supported on Windows only."
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                cmd = command or default_launch_command()
                winreg.SetValueEx(key, _VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return True, "Auto-start enabled."
            try:
                winreg.DeleteValue(key, _VALUE_NAME)
            except FileNotFoundError:
                pass
            return True, "Auto-start disabled."
    except OSError as exc:
        return False, f"Could not update auto-start: {exc}"
