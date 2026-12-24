"""Persistent settings and external API key lookup for My Skydive.

Settings are stored OUTSIDE the project repository at:
    %USERPROFILE%\\.my-skydive\\settings.json

API keys are read from environment variables first, or from an optional
external file at %USERPROFILE%\\.my-skydive\\keys.json. Keys are never
written into the repository or logged.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

VALID_PROVIDERS = ("gemini", "openai", "anthropic", "openrouter", "ollama", "lmstudio", "fake")
VALID_MODEL_SPEEDS = ("Default", "Fastest")
VALID_ACTION_SPEEDS = ("Deliberate", "Balanced", "Fast")
VALID_CLICK_SPEEDS = ("Fast", "Normal", "Safe")
VALID_VOICES = ("Aoede", "Kore", "Leda", "Zephyr", "Puck", "Charon", "Fenrir", "Orus")
VOICE_LABELS: dict[str, str] = {
    "Aoede": "Aoede (Female)",
    "Kore": "Kore (Female)",
    "Leda": "Leda (Female)",
    "Zephyr": "Zephyr (Female)",
    "Charon": "Charon (Male)",
    "Fenrir": "Fenrir (Male)",
    "Orus": "Orus (Male)",
    "Puck": "Puck (Male)",
}
VOICE_FROM_LABEL: dict[str, str] = {v: k for k, v in VOICE_LABELS.items()}
VALID_MODES = ("do_it", "show_me")
VALID_STREAM_MODES = ("screenshot", "live", "jiwa")

PROVIDER_ENV_VARS: dict[str, tuple[str, ...]] = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "ollama": ("OLLAMA_API_KEY",),
    "lmstudio": ("LMSTUDIO_API_KEY",),
    "fake": (),
}

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-3.1-flash-lite",
    "openai": "gpt-6-luna",
    "anthropic": "claude-haiku-4-5",
    "openrouter": "anthropic/claude-haiku-5.5",
    "ollama": "llama3.2-vision",
    "lmstudio": "local-model",
    "fake": "demo",
}

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "gemini": "Google Gemini (Google AI Studio)",
    "openai": "OpenAI",
    "anthropic": "Anthropic Claude",
    "openrouter": "OpenRouter",
    "ollama": "Local Ollama (stays on this computer)",
    "lmstudio": "Local LM Studio (stays on this computer)",
    "fake": "Offline Demo (stays on this computer)",
}

# Pause between actions (clicks / typing steps) in seconds.
ACTION_SPEED_DELAYS: dict[str, float] = {
    "Deliberate": 0.65,
    "Balanced": 0.22,
    "Fast": 0.05,
}

# Cursor preview pause before clicking (seconds) so users can see/cancel clicks.
CLICK_SPEED_PREVIEWS: dict[str, float] = {
    "Fast": 0.15,
    "Normal": 0.4,
    "Safe": 0.7,
}


def default_settings_dir() -> Path:
    custom = os.environ.get("MY_SKYDIVE_HOME")
    if custom:
        return Path(custom)
    return Path.home() / ".my-skydive"


def default_settings_path() -> Path:
    custom = os.environ.get("MY_SKYDIVE_SETTINGS_PATH")
    if custom:
        return Path(custom)
    return default_settings_dir() / "settings.json"


def default_keys_path() -> Path:
    return default_settings_dir() / "keys.json"


@dataclass
class AppSettings:
    provider: str = "gemini"
    model: str = "gemini-3.1-flash-lite"
    model_speed: str = "Default"
    action_speed: str = "Balanced"
    click_speed: str = "Normal"
    voice_name: str = "Aoede"
    sound_cues: bool = True
    custom_instructions: str = ""
    global_shortcut: str = "Ctrl+Space"
    voice_text_shortcut: str = "Ctrl+D"
    note_text_color: str = "#FFD60A"
    mode: str = "do_it"
    stream_mode: str = "live"
    private_app: str = ""
    muted: bool = False
    consent_accepted_providers: list[str] = field(default_factory=list)
    user_name: str = ""
    user_role: str = ""
    user_bio: str = ""
    confirm_close_shortcuts: bool = True  # Ctrl+W / Alt+F4 prompt; send/delete/buy/pay/password stay ALWAYS ON
    mic_device: str = ""
    wake_word_enabled: bool = False
    double_space_wake: bool = False

    def normalized(self) -> "AppSettings":
        if self.provider not in VALID_PROVIDERS:
            self.provider = "gemini"
        if not self.model or not self.model.strip():
            self.model = DEFAULT_MODELS.get(self.provider, "gemini-3.1-flash-lite")
        self.model = self.model.strip()
        if self.model_speed not in VALID_MODEL_SPEEDS:
            self.model_speed = "Default"
        if self.action_speed not in VALID_ACTION_SPEEDS:
            self.action_speed = "Balanced"
        if self.click_speed not in VALID_CLICK_SPEEDS:
            self.click_speed = "Normal"
        if self.voice_name not in VALID_VOICES:
            self.voice_name = "Aoede"
        self.sound_cues = bool(self.sound_cues)
        if self.mode not in VALID_MODES:
            self.mode = "do_it"
        if self.stream_mode not in VALID_STREAM_MODES:
            self.stream_mode = "live"
        if not self.global_shortcut.strip():
            self.global_shortcut = "Ctrl+Space"
        if not self.voice_text_shortcut.strip():
            self.voice_text_shortcut = "Ctrl+D"
        if not (self.note_text_color.startswith("#") and len(self.note_text_color) == 7):
            self.note_text_color = "#FFD60A"
        self.private_app = (self.private_app or "").strip()
        self.custom_instructions = (self.custom_instructions or "").strip()
        self.user_name = (self.user_name or "").strip()
        self.user_role = (self.user_role or "").strip()
        self.user_bio = (self.user_bio or "").strip()
        self.mic_device = (self.mic_device or "").strip()
        self.wake_word_enabled = bool(self.wake_word_enabled)
        self.double_space_wake = bool(self.double_space_wake)
        self.consent_accepted_providers = list(dict.fromkeys(self.consent_accepted_providers))
        return self

    def action_delay_s(self) -> float:
        return ACTION_SPEED_DELAYS.get(self.action_speed, 0.22)

    def click_preview_s(self) -> float:
        return CLICK_SPEED_PREVIEWS.get(self.click_speed, 0.7)

    def provider_spec(self) -> str:
        return f"{self.provider}:{self.model}"

    def provider_label(self) -> str:
        return PROVIDER_DISPLAY_NAMES.get(self.provider, self.provider)

    def needs_consent(self) -> bool:
        if self.provider in ("fake", "ollama", "lmstudio"):
            return False
        return self.provider not in self.consent_accepted_providers

    def mark_consent_accepted(self) -> None:
        if self.provider not in self.consent_accepted_providers:
            self.consent_accepted_providers.append(self.provider)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())


def load_settings(path: Path | None = None) -> AppSettings:
    target = path or default_settings_path()
    if not target.exists():
        return AppSettings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return AppSettings()
        known = {f.name for f in AppSettings.__dataclass_fields__.values()}
        filtered = {k: v for k, v in raw.items() if k in known}
        return AppSettings(**filtered).normalized()
    except (OSError, json.JSONDecodeError, TypeError):
        return AppSettings()


def save_settings(settings: AppSettings, path: Path | None = None) -> Path:
    target = path or default_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(settings.normalized().to_dict(), indent=2), encoding="utf-8")
    return target


def get_api_key(provider: str, keys_path: Path | None = None) -> str | None:
    """Read API key from environment variables first, then external keys.json."""
    for env_name in PROVIDER_ENV_VARS.get(provider, ()):
        val = os.environ.get(env_name)
        if val and val.strip():
            return val.strip()
    target = keys_path or default_keys_path()
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                val = data.get(provider)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        except (OSError, json.JSONDecodeError):
            pass
    return None


def set_external_api_key(provider: str, api_key: str, keys_path: Path | None = None) -> Path:
    """Save an API key to %USERPROFILE%\\.my-skydive\\keys.json (outside repo)."""
    target = keys_path or default_keys_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, str] = {}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = {k: v for k, v in loaded.items() if isinstance(v, str)}
        except (OSError, json.JSONDecodeError):
            data = {}
    if api_key.strip():
        data[provider] = api_key.strip()
    else:
        data.pop(provider, None)
    target.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return target


def has_api_key(provider: str, keys_path: Path | None = None) -> bool:
    if provider in ("fake", "ollama", "lmstudio"):
        return True
    return get_api_key(provider, keys_path=keys_path) is not None
