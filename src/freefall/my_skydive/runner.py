"""Agent runner connecting MySkydive GUI to model providers & safety."""

from __future__ import annotations

import asyncio
import io
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Sequence

from ..config import Config
from ..providers import get_provider
from ..providers.base import Frame, Message, ProviderError
from ..providers.gemini import GeminiProvider
from ..providers.gemini_live import GeminiLiveProvider
from .executor import ActionOp, parse_action_commands
from .memory import build_memories_block
from .overlay import DrawOp, parse_teach_commands
from .settings import AppSettings, get_api_key

# Never weaken or remove these confirmation rules.
SENSITIVE_PATTERNS = (
    re.compile(r"\b(send|email|reply|post|tweet|publish|submit)\b", re.I),
    re.compile(r"\b(delete|remove|trash|erase|drop|format|uninstall|rm\s+-rf|del\s+)\b", re.I),
    re.compile(r"\b(buy|purchase|pay|checkout|order|transfer|subscribe|card|billing)\b", re.I),
    re.compile(r"\b(password|passcode|secret|token|credential|api[_\s-]?key|login|sign\s*in)\b", re.I),
)


def requires_confirmation(text: str) -> str | None:
    """Return a short reason if a request or command touches sensitive actions."""
    for pat in SENSITIVE_PATTERNS:
        m = pat.search(text or "")
        if m:
            return f"This involves a sensitive action ('{m.group(0)}'). Please confirm first."
    return None


@dataclass
class RunTiming:
    capture_ms: float = 0.0
    model_ms: float = 0.0
    total_ms: float = 0.0


@dataclass
class RunResult:
    ok: bool
    reply: str
    draw_ops: list[DrawOp] = field(default_factory=list)
    action_ops: list[ActionOp] = field(default_factory=list)
    timing: RunTiming = field(default_factory=RunTiming)
    error: str = ""
    blocked_by_stop: bool = False
    mode_used: str = "screenshot"


_LAST_CAPTURE_RECT: dict[str, int] | None = None


def get_last_capture_rect() -> dict[str, int] | None:
    """Return the exact screen rect {'left','top','width','height'} of the latest capture."""
    return dict(_LAST_CAPTURE_RECT) if _LAST_CAPTURE_RECT else None


def capture_screen_jpeg(
    max_width: int = 1280,
    quality: int = 75,
    *,
    private_app: str = "",
) -> tuple[Frame, float]:
    """Capture the active monitor (or ONLY the matching `private_app` window) and JPEG-encode it.

    Privacy guarantee: when `private_app` is set and no matching window is found,
    raises RuntimeError instead of falling back to the full screen.
    """
    global _LAST_CAPTURE_RECT
    import mss
    from PIL import Image
    from .window_tools import get_active_monitor_rect, get_window_rect

    t0 = time.perf_counter()
    target_app = (private_app or "").strip()
    region: dict[str, int] | None = None
    if target_app:
        region = get_window_rect(target_app)
        if region is None:
            raise RuntimeError(f"Private app '{target_app}' is not open or visible — refusing full-screen capture.")

    with mss.mss() as sct:
        mon = region or get_active_monitor_rect() or (sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0])
        _LAST_CAPTURE_RECT = {
            "left": int(mon["left"]),
            "top": int(mon["top"]),
            "width": int(mon["width"]),
            "height": int(mon["height"]),
        }
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        orig_w, orig_h = img.size
        if orig_w > max_width:
            scale = max_width / float(orig_w)
            img = img.resize((max_width, max(1, int(orig_h * scale))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        data = buf.getvalue()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    frame = Frame(jpeg=data, width=img.size[0], height=img.size[1], t=time.monotonic())
    return frame, elapsed_ms


def build_profile_block(settings: AppSettings) -> str:
    """Format the user's saved profile for injection into AI system prompts."""
    lines = []
    if settings.user_name:
        lines.append(f"Name: {settings.user_name}")
    if settings.user_role:
        lines.append(f"Role / what they do: {settings.user_role}")
    if settings.user_bio:
        lines.append(f"About & preferences: {settings.user_bio}")
    if not lines:
        return ""
    return "USER PROFILE (remember and use naturally):\n" + "\n".join(lines)


def build_system_prompt(settings: AppSettings) -> str:
    base = (
        "You are MySkydive, a helpful Windows desktop assistant. "
        "Keep answers concise, clear, and safe."
    )
    if settings.mode == "show_me":
        base += (
            "\n\nMODE: SHOW ME HOW (Teach mode). "
            "Use a 0-1000 normalized coordinate grid (x=0 left, x=1000 right, y=0 top, y=1000 bottom). "
            "You MUST ONLY guide the user visually by outputting overlay draw lines and a brief explanation. "
            "NEVER ask to click, type, send, or delete anything directly. "
            "Allowed draw commands (one per line):\n"
            "  arrow X1 Y1 X2 Y2\n"
            "  circle X Y R\n"
            "  box X Y W H\n"
            '  point X Y "label"\n'
            '  note X Y "short note"\n'
            "  clear"
        )
    else:
        base += (
            "\n\nMODE: DO IT FOR ME. "
            "Ignore the small dark 'My Skydive' floating bar near the top center of the screen. "
            "You control the Windows desktop using a 0-1000 normalized coordinate grid "
            "(x=0 left, x=1000 right, y=0 top, y=1000 bottom). "
            "Output ONLY the next safe command line(s), one per line:\n"
            "  click X Y\n"
            "  double X Y\n"
            "  click X Y right\n"
            '  type "text to type"\n'
            "  press ctrl+l   (or enter, tab, win, ctrl+c, etc.)\n"
            "  scroll X Y -300\n"
            "  wait 400\n"
            '  say "short status update"\n'
            '  done "short summary when the task is finished"\n'
            "Do 1-3 actions per turn, then wait to see the updated screen. "
            "If the task is already finished, output only: done \"...\""
        )
    profile = build_profile_block(settings)
    if profile:
        base += f"\n\n{profile}"
    memories = build_memories_block()
    if memories:
        base += f"\n\n{memories}"
    if settings.custom_instructions.strip():
        base += f"\n\nUSER CUSTOM INSTRUCTIONS (always follow):\n{settings.custom_instructions.strip()}"
    return base


def build_provider(settings: AppSettings):
    """Build a Freefall provider from AppSettings using external keys only."""
    p = settings.provider
    model = settings.model
    key = get_api_key(p)
    if p == "gemini":
        if settings.stream_mode == "live":
            return GeminiLiveProvider(
                model="gemini-4-live",
                api_key=key,
                base_url="https://generativelanguage.googleapis.com/v1beta",
            )
        # Map Model Speed setting to Gemini thinking config
        thinking = "auto"
        if settings.model_speed == "Fastest":
            thinking = {"thinkingBudget": 0} if "2." in model else {"thinkingLevel": "minimal"}
        return GeminiProvider(
            model=model,
            api_key=key,
            base_url="https://generativelanguage.googleapis.com/v1beta",
            thinking=thinking,
        )
    return get_provider(settings.provider_spec(), Config())


async def _run_async(
    request_text: str,
    settings: AppSettings,
    *,
    is_stopped: Callable[[], bool],
    capture_frame: bool = True,
    provider_override=None,
) -> RunResult:
    t_total = time.perf_counter()
    timing = RunTiming()
    images: Sequence[Frame] = ()

    if is_stopped():
        return RunResult(ok=False, reply="", blocked_by_stop=True)

    if capture_frame and settings.provider != "fake":
        try:
            frame, timing.capture_ms = capture_screen_jpeg()
            images = (frame,)
        except Exception:
            images = ()

    if is_stopped():
        return RunResult(ok=False, reply="", timing=timing, blocked_by_stop=True)

    provider = provider_override or build_provider(settings)
    messages = [
        Message(role="system", content=build_system_prompt(settings)),
        Message(role="user", content=request_text),
    ]

    t_model = time.perf_counter()
    chunks: list[str] = []
    mode_used = settings.stream_mode
    try:
        async for chunk in provider.stream(messages, images=images, max_tokens=256):
            if is_stopped():
                timing.model_ms = (time.perf_counter() - t_model) * 1000.0
                timing.total_ms = (time.perf_counter() - t_total) * 1000.0
                return RunResult(ok=False, reply="".join(chunks), timing=timing, blocked_by_stop=True, mode_used=mode_used)
            chunks.append(chunk)
    except Exception as exc:
        # Safe fallback: if Gemini Live fails before yielding, retry once in screenshot mode.
        if settings.stream_mode == "live" and settings.provider == "gemini" and not chunks and provider_override is None:
            mode_used = "screenshot-fallback"
            fallback_settings = AppSettings(**{**settings.to_dict(), "stream_mode": "screenshot"})
            fallback_provider = build_provider(fallback_settings)
            try:
                async for chunk in fallback_provider.stream(messages, images=images, max_tokens=256):
                    if is_stopped():
                        timing.model_ms = (time.perf_counter() - t_model) * 1000.0
                        timing.total_ms = (time.perf_counter() - t_total) * 1000.0
                        return RunResult(ok=False, reply="".join(chunks), timing=timing, blocked_by_stop=True, mode_used=mode_used)
                    chunks.append(chunk)
            except Exception as fb_exc:
                timing.model_ms = (time.perf_counter() - t_model) * 1000.0
                timing.total_ms = (time.perf_counter() - t_total) * 1000.0
                return RunResult(ok=False, reply="", timing=timing, error=f"Live & fallback failed: {fb_exc}", mode_used=mode_used)
        elif not chunks and provider_override is None and not is_stopped():
            # Transient network/429/503 retry once after a short pause
            await asyncio.sleep(0.5)
            try:
                retry_provider = build_provider(settings)
                async for chunk in retry_provider.stream(messages, images=images, max_tokens=256):
                    if is_stopped():
                        timing.model_ms = (time.perf_counter() - t_model) * 1000.0
                        timing.total_ms = (time.perf_counter() - t_total) * 1000.0
                        return RunResult(ok=False, reply="".join(chunks), timing=timing, blocked_by_stop=True, mode_used=mode_used)
                    chunks.append(chunk)
            except Exception as retry_exc:
                timing.model_ms = (time.perf_counter() - t_model) * 1000.0
                timing.total_ms = (time.perf_counter() - t_total) * 1000.0
                return RunResult(ok=False, reply="", timing=timing, error=str(retry_exc), mode_used=mode_used)
        else:
            timing.model_ms = (time.perf_counter() - t_model) * 1000.0
            timing.total_ms = (time.perf_counter() - t_total) * 1000.0
            return RunResult(ok=False, reply="", timing=timing, error=str(exc), mode_used=mode_used)

    timing.model_ms = (time.perf_counter() - t_model) * 1000.0
    reply = "".join(chunks).strip()
    draw_ops = parse_teach_commands(reply) if settings.mode == "show_me" else []
    action_ops = parse_action_commands(reply) if settings.mode == "do_it" else []

    # Respect action speed pacing setting between steps
    delay = settings.action_delay_s()
    if delay > 0 and not is_stopped():
        await asyncio.sleep(min(delay, 0.25))

    timing.total_ms = (time.perf_counter() - t_total) * 1000.0
    return RunResult(
        ok=True,
        reply=reply,
        draw_ops=draw_ops,
        action_ops=action_ops,
        timing=timing,
        mode_used=mode_used,
    )


def run_request(
    request_text: str,
    settings: AppSettings,
    *,
    is_stopped: Callable[[], bool] | None = None,
    capture_frame: bool = True,
    provider_override=None,
) -> RunResult:
    """Synchronous wrapper for running a request from the GUI or tests."""
    stop_fn = is_stopped or (lambda: False)
    return asyncio.run(
        _run_async(
            request_text,
            settings,
            is_stopped=stop_fn,
            capture_frame=capture_frame,
            provider_override=provider_override,
        )
    )
