"""Numbered overlay target registry for MySkydive.

Inspired by Jiwa's open-source numbered labels workflow (MIT License,
github.com/AryaBandhu/jiwa). Lets users say 'show numbers' and then
'click 5' for 100% exact targeting on dense or small UI controls.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class NumberTarget:
    number: int
    name: str
    x: float  # 0-1000 normalized screen X
    y: float  # 0-1000 normalized screen Y
    control_type: str = ""


class NumberLabelStore:
    """Thread-safe store of currently visible numbered targets."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[int, NumberTarget] = {}

    def set_targets(self, raw_items: list[dict]) -> list[NumberTarget]:
        targets: list[NumberTarget] = []
        with self._lock:
            self._items.clear()
            for idx, item in enumerate(raw_items, start=1):
                try:
                    t = NumberTarget(
                        number=idx,
                        name=str(item.get("name", "")).strip()[:80],
                        x=max(0.0, min(1000.0, float(item.get("x", 0.0)))),
                        y=max(0.0, min(1000.0, float(item.get("y", 0.0)))),
                        control_type=str(item.get("type", "")),
                    )
                except (TypeError, ValueError):
                    continue
                self._items[idx] = t
                targets.append(t)
        return targets

    def get(self, number: int) -> NumberTarget | None:
        with self._lock:
            return self._items.get(int(number))

    def all(self) -> list[NumberTarget]:
        with self._lock:
            return [self._items[k] for k in sorted(self._items)]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
