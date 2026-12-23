"""User-defined quick routines / 1-phrase workflows for MySkydive.

Stored outside the repository at %USERPROFILE%\\.my-skydive\\routines.json.
Lets users say e.g. 'Study mode' to open Chrome + Notepad and snap them side by side.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .settings import default_settings_dir

MAX_ROUTINES = 30


@dataclass(frozen=True)
class QuickRoutine:
    name: str
    apps: list[str] = field(default_factory=list)
    side_by_side: bool = True


DEFAULT_ROUTINES: list[QuickRoutine] = [
    QuickRoutine(name="Study mode", apps=["chrome", "notepad"], side_by_side=True),
    QuickRoutine(name="Music mode", apps=["youtube music"], side_by_side=False),
]


def default_routines_path() -> Path:
    custom = os.environ.get("MY_SKYDIVE_ROUTINES_PATH")
    if custom:
        return Path(custom)
    return default_settings_dir() / "routines.json"


def load_routines(path: Path | None = None) -> list[QuickRoutine]:
    target = path or default_routines_path()
    if not target.exists():
        return list(DEFAULT_ROUTINES)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return list(DEFAULT_ROUTINES)
        out: list[QuickRoutine] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            apps = [str(a).strip() for a in (item.get("apps") or []) if str(a).strip()]
            if name and apps:
                out.append(QuickRoutine(name=name, apps=apps[:4], side_by_side=bool(item.get("side_by_side", True))))
        return out
    except (OSError, json.JSONDecodeError, TypeError):
        return list(DEFAULT_ROUTINES)


def save_routines(routines: list[QuickRoutine], path: Path | None = None) -> Path:
    target = path or default_routines_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = [asdict(r) for r in routines[:MAX_ROUTINES]]
    target.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return target


def add_routine(name: str, apps: list[str], side_by_side: bool = True, path: Path | None = None) -> tuple[bool, str]:
    clean_name = (name or "").strip()
    clean_apps = [a.strip() for a in apps if a and a.strip()][:4]
    if not clean_name or not clean_apps:
        return False, "Please enter a routine name and at least one app."
    items = load_routines(path)
    items = [r for r in items if r.name.lower() != clean_name.lower()]
    if len(items) >= MAX_ROUTINES:
        return False, f"Maximum of {MAX_ROUTINES} routines reached."
    items.append(QuickRoutine(name=clean_name, apps=clean_apps, side_by_side=side_by_side))
    save_routines(items, path)
    return True, f"Saved routine '{clean_name}'."


def remove_routine(name: str, path: Path | None = None) -> bool:
    clean = (name or "").strip().lower()
    items = load_routines(path)
    kept = [r for r in items if r.name.lower() != clean]
    if len(kept) == len(items):
        return False
    save_routines(kept, path)
    return True


def find_routine(name: str, path: Path | None = None) -> QuickRoutine | None:
    q = (name or "").strip().lower()
    if not q:
        return None
    items = load_routines(path)
    for r in items:
        if r.name.lower() == q:
            return r
    for r in items:
        if q in r.name.lower() or r.name.lower() in q:
            return r
    return None
