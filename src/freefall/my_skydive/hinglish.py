"""Lightweight Hindi / Hinglish instant command translator for MySkydive.

Inspired by Jiwa (MIT License, github.com/AryaBandhu/jiwa).
Converts common spoken or typed Hinglish phrases into clear English actions
so users can speak naturally in English or Hinglish with zero latency.
"""

from __future__ import annotations

import re

_EXACT_PHRASES: dict[str, str] = {
    "neeche scroll karo": "scroll down",
    "niche scroll karo": "scroll down",
    "thoda neeche": "scroll down a little",
    "thoda niche": "scroll down a little",
    "thoda neeche scroll karo": "scroll down a little",
    "upar scroll karo": "scroll up",
    "thoda upar": "scroll up a little",
    "thoda upar scroll karo": "scroll up a little",
    "naya tab kholo": "open a new tab",
    "new tab kholo": "open a new tab",
    "tab band karo": "close current tab",
    "tab band kar do": "close current tab",
    "tab band kar de": "close current tab",
    "pichla tab": "switch to previous tab",
    "agla tab": "switch to next tab",
    "band tab wapas kholo": "reopen closed tab",
    "numbers dikhao": "show numbers",
    "number dikhao": "show numbers",
    "numbers hatao": "hide numbers",
    "number hatao": "hide numbers",
    "screenshot lo": "take a screenshot",
    "screen ka photo lo": "take a screenshot",
    "ruko": "stop",
    "band karo": "close active window",
    "chhota karo": "minimize active window",
    "bada karo": "maximize active window",
}

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(.+?)\s+(?:ko\s+)?(?:kholo|khol\s*do|khol\s*de|open\s*karo)$", re.I), r"open \1"),
    (re.compile(r"^(.+?)\s+(?:ko\s+)?(?:band\s*karo|band\s*kar\s*do|band\s*kar\s*de|close\s*karo)$", re.I), r"close \1"),
    (re.compile(r"^(.+?)\s+(?:ko\s+)?(?:minimize\s*karo|chhota\s*karo)$", re.I), r"minimize \1"),
    (re.compile(r"^(.+?)\s+(?:ko\s+)?(?:maximize\s*karo|bada\s*karo)$", re.I), r"maximize \1"),
    (re.compile(r"^youtube\s+(?:pe|par)\s+(.+?)\s+(?:search|dhundho|khojo)(?:\s+karo)?$", re.I), r"search youtube for \1"),
    (re.compile(r"^google\s+(?:pe|par)\s+(.+?)\s+(?:search|dhundho|khojo)(?:\s+karo)?$", re.I), r"search google for \1"),
    (re.compile(r"^(\d+)\s*(?:number\s*)?(?:pe|par)\s*click(?:\s+karo)?$", re.I), r"click \1"),
    (re.compile(r"^click\s*(\d+)\s*(?:karo|par)?$", re.I), r"click \1"),
    (
        re.compile(r"^(.+?)\s+(?:left|baaye)\s+(?:aur|and)\s+(.+?)\s+(?:right|daaye)(?:\s+laga\s*do|\s+rakho|\s+karo)?$", re.I),
        r"put \1 and \2 side by side",
    ),
]


def normalize_hinglish_command(text: str) -> str:
    """Translate common Hinglish desktop commands to clean English.

    Leaves normal English sentences completely unchanged.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    cleaned = re.sub(r"[।.!?]+$", "", raw).strip()
    low = re.sub(r"\s+", " ", cleaned.lower())

    if low in _EXACT_PHRASES:
        return _EXACT_PHRASES[low]

    for pat, repl in _PATTERNS:
        m = pat.match(low)
        if m:
            return pat.sub(repl, low).strip()

    return raw
