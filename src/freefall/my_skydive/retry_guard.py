"""Safe post-action retry guard for MySkydive.

Rules enforced in code:
- Retry at most 2 times when an action produces no visible screen change.
- NEVER retry send, delete, remove, payment, buy, checkout, submit, post,
  publish, transfer, password, or Shift+Delete actions.
"""

from __future__ import annotations

import re

MAX_RETRIES = 2

_NEVER_RETRY_RE = re.compile(
    r"\b(send|email|reply|post|tweet|publish|submit|delete|remove|trash|erase|"
    r"drop|format|uninstall|buy|purchase|pay|payment|checkout|order|transfer|"
    r"subscribe|card|billing|password|passcode|secret|token|api[_\s-]?key)\b",
    re.I,
)

_NEVER_RETRY_COMBOS = {"shift+delete", "shift+del", "ctrl+enter"}


def is_never_retry_action(tool_name: str, args: dict | None = None) -> bool:
    """Return True if repeating this action could cause a duplicate send, delete, or payment."""
    a = args or {}
    if tool_name == "press_key":
        combo = str(a.get("combo", "")).strip().lower()
        if combo in _NEVER_RETRY_COMBOS:
            return True
    blob = " ".join(str(a.get(k, "")) for k in ("target", "text", "name", "query", "label"))
    if _NEVER_RETRY_RE.search(blob):
        return True
    return False


class RetryTracker:
    """Counts consecutive failed/no-change attempts per action signature."""

    def __init__(self, max_retries: int = MAX_RETRIES) -> None:
        self.max_retries = max(0, int(max_retries))
        self._counts: dict[str, int] = {}

    def record_outcome(self, action_key: str, tool_name: str, args: dict | None, succeeded: bool) -> dict:
        """Return retry guidance metadata to attach to toolResponse."""
        if succeeded:
            self._counts.pop(action_key, None)
            return {"can_retry": False, "retries_used": 0, "stop_and_tell_user": False}
        if is_never_retry_action(tool_name, args):
            self._counts.pop(action_key, None)
            return {
                "can_retry": False,
                "retries_used": 0,
                "stop_and_tell_user": True,
                "retry_rule": "Never auto-retry send, delete, or payment actions. Stop and tell the user.",
            }
        count = self._counts.get(action_key, 0) + 1
        self._counts[action_key] = count
        if count > self.max_retries:
            self._counts.pop(action_key, None)
            return {
                "can_retry": False,
                "retries_used": count - 1,
                "stop_and_tell_user": True,
                "retry_rule": f"Still did not work after {self.max_retries} retries. Stop now and tell the user in plain words.",
            }
        return {
            "can_retry": True,
            "retries_used": count,
            "stop_and_tell_user": False,
            "retry_rule": f"Action had no visible effect (attempt {count}/{self.max_retries + 1}). You may retry cleanly once more.",
        }

    def reset(self) -> None:
        self._counts.clear()
