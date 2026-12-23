"""Recent action history / activity log for MySkydive.

Stored outside the repository at %USERPROFILE%\\.my-skydive\\history.json.
Automatically scrubs API keys and caps size at MAX_HISTORY entries.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .settings import default_settings_dir

MAX_HISTORY = 150
_LOCK = threading.Lock()


@dataclass(frozen=True)
class ActionRecord:
    timestamp: str
    tool: str
    summary: str
    ok: bool = True


def default_history_path() -> Path:
    custom = os.environ.get("MY_SKYDIVE_HISTORY_PATH")
    if custom:
        return Path(custom)
    return default_settings_dir() / "history.json"


def _scrub(text: str) -> str:
    out = re.sub(r"AQ\.[A-Za-z0-9_\-]{12,}", "[REDACTED_KEY]", text)
    out = re.sub(r"sk-[A-Za-z0-9_\-]{16,}", "[REDACTED_KEY]", out)
    return out.strip()[:160]


def load_history(path: Path | None = None) -> list[ActionRecord]:
    target = path or default_history_path()
    if not target.exists():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        out: list[ActionRecord] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            out.append(ActionRecord(
                timestamp=str(item.get("timestamp", "")),
                tool=str(item.get("tool", "")),
                summary=str(item.get("summary", "")),
                ok=bool(item.get("ok", True)),
            ))
        return out
    except (OSError, json.JSONDecodeError, TypeError):
        return []


def record_action(tool: str, summary: str, ok: bool = True, path: Path | None = None) -> None:
    target = path or default_history_path()
    entry = ActionRecord(
        timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
        tool=(tool or "").strip()[:40],
        summary=_scrub(summary or ""),
        ok=bool(ok),
    )
    with _LOCK:
        items = load_history(target)
        items.append(entry)
        items = items[-MAX_HISTORY:]
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps([asdict(i) for i in items], indent=2), encoding="utf-8")
        except OSError:
            pass


def clear_history(path: Path | None = None) -> None:
    target = path or default_history_path()
    with _LOCK:
        try:
            if target.exists():
                target.write_text("[]", encoding="utf-8")
        except OSError:
            pass
