"""Persistent AI memory store for My Skydive.

Stores structured user facts OUTSIDE the project repository at:
    %USERPROFILE%\\.my-skydive\\memories.json

Safety: Refuses to store passwords, API keys, tokens, or credit card numbers.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .settings import default_settings_dir

_SECRET_PAT = re.compile(
    r"\b(password|passcode|api[_\s-]?key|secret[_\s-]?key|access[_\s-]?token|cvv|pin\s+code|card\s+number)\b",
    re.I,
)
MAX_MEMORIES = 100


@dataclass
class MemoryItem:
    id: str
    fact: str
    category: str = "general"  # "name" | "preference" | "workflow" | "general"
    created_at: float = 0.0


def default_memories_path() -> Path:
    return default_settings_dir() / "memories.json"


def load_memories(path: Path | None = None) -> list[MemoryItem]:
    target = path or default_memories_path()
    if not target.exists():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        items: list[MemoryItem] = []
        for entry in raw:
            if isinstance(entry, dict) and entry.get("fact"):
                items.append(
                    MemoryItem(
                        id=str(entry.get("id") or f"m_{len(items)+1}"),
                        fact=str(entry["fact"]).strip(),
                        category=str(entry.get("category") or "general").strip().lower(),
                        created_at=float(entry.get("created_at") or 0.0),
                    )
                )
        return items
    except (OSError, json.JSONDecodeError, ValueError):
        return []


def save_memories(items: list[MemoryItem], path: Path | None = None) -> Path:
    target = path or default_memories_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps([asdict(m) for m in items], indent=2), encoding="utf-8")
    return target


def add_memory(fact: str, category: str = "general", path: Path | None = None) -> tuple[bool, str, MemoryItem | None]:
    """Safely save a new memory fact. Deduplicates identical facts and blocks secrets."""
    clean = (fact or "").strip()
    if not clean:
        return False, "Nothing to remember.", None
    if len(clean) > 300:
        clean = clean[:300].strip()
    if _SECRET_PAT.search(clean):
        return False, "Refused for safety: passwords, API keys, and tokens are never stored in memory.", None

    cat = (category or "general").strip().lower()
    if cat not in ("name", "preference", "workflow", "general"):
        cat = "general"

    items = load_memories(path)
    low = clean.lower()
    for existing in items:
        if existing.fact.lower() == low:
            return True, f"Already remembered: {existing.fact}", existing

    item = MemoryItem(id=f"m_{int(time.time() * 1000)}", fact=clean, category=cat, created_at=time.time())
    items.append(item)
    if len(items) > MAX_MEMORIES:
        items = items[-MAX_MEMORIES:]
    save_memories(items, path)
    return True, f"Remembered: {item.fact}", item


def remove_memory(memory_id: str | None = None, *, query: str | None = None, path: Path | None = None) -> int:
    """Remove memory item(s) by exact id or substring query. Returns count removed."""
    items = load_memories(path)
    before = len(items)
    if memory_id:
        items = [m for m in items if m.id != memory_id]
    elif query and query.strip():
        q = query.strip().lower()
        items = [m for m in items if q not in m.fact.lower()]
    removed = before - len(items)
    if removed > 0:
        save_memories(items, path)
    return removed


def build_memories_block(path: Path | None = None) -> str:
    """Format all saved memories for injection into AI system prompts."""
    items = load_memories(path)
    if not items:
        return ""
    lines = [f"- [{m.category}] {m.fact}" for m in items[-30:]]
    return "SAVED MEMORIES ABOUT THE USER (always remember these across sessions):\n" + "\n".join(lines)
