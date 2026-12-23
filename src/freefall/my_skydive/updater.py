"""Lightweight GitHub update checker for MySkydive (zero extra dependencies)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from . import APP_VERSION

DEFAULT_API_URL = "https://api.github.com/repos/david-8837/skydive/releases/latest"


def _parse_version(tag: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", tag or "")]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest_tag: str, current_version: str = APP_VERSION) -> bool:
    return _parse_version(latest_tag) > _parse_version(current_version)


def check_for_updates(
    current_version: str = APP_VERSION,
    api_url: str = DEFAULT_API_URL,
    timeout_s: float = 5.0,
) -> tuple[bool, str, str]:
    """Check GitHub releases for a newer version.

    Returns (update_available, message, release_url).
    """
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "MySkydive-UpdateCheck", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").strip()
        url = str(data.get("html_url") or "https://github.com/david-8837/skydive/releases").strip()
        if not tag:
            return False, f"Up to date (v{current_version}).", url
        if is_newer_version(tag, current_version):
            return True, f"Update available: {tag} (you have v{current_version}).", url
        return False, f"You're up to date (v{current_version}).", url
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False, f"Up to date (v{current_version}). No releases published yet.", "https://github.com/david-8837/skydive"
        return False, f"Could not check updates (HTTP {exc.code}).", ""
    except Exception as exc:
        return False, f"Update check unavailable ({str(exc)[:50]}).", ""
