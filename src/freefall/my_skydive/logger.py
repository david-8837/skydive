"""Lightweight rotating file logger for MySkydive.

Writes errors to %USERPROFILE%\\.my-skydive\\my_skydive.log (outside the repo).
Never logs API keys or user passwords.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from .settings import default_settings_dir

_MAX_BYTES = 512 * 1024  # 512 KB
_LOCK = threading.Lock()


def default_log_path() -> Path:
    custom = os.environ.get("MY_SKYDIVE_LOG_PATH")
    if custom:
        return Path(custom)
    return default_settings_dir() / "my_skydive.log"


def _scrub(text: str) -> str:
    """Avoid accidentally writing Gemini/OpenAI-style secret tokens to disk."""
    import re

    out = re.sub(r"AQ\.[A-Za-z0-9_\-]{12,}", "[REDACTED_KEY]", text)
    out = re.sub(r"sk-[A-Za-z0-9_\-]{16,}", "[REDACTED_KEY]", out)
    out = re.sub(r"AIza[A-Za-z0-9_\-]{20,}", "[REDACTED_KEY]", out)
    return out


def log_event(level: str, scope: str, message: str, path: Path | None = None) -> None:
    target = path or default_log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{stamp}] [{level.upper()}] [{scope}] {_scrub(str(message).strip())}\n"
        with _LOCK:
            if target.exists() and target.stat().st_size > _MAX_BYTES:
                backup = target.with_suffix(".log.old")
                try:
                    if backup.exists():
                        backup.unlink()
                    target.replace(backup)
                except OSError:
                    pass
            with target.open("a", encoding="utf-8") as fh:
                fh.write(line)
    except OSError:
        pass


def log_error(scope: str, exc_or_msg: object, path: Path | None = None) -> None:
    log_event("ERROR", scope, str(exc_or_msg), path=path)


def log_info(scope: str, msg: str, path: Path | None = None) -> None:
    log_event("INFO", scope, msg, path=path)
