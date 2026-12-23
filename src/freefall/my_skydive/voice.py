"""Microphone recording and Gemini transcription for My Skydive."""

from __future__ import annotations

import base64
import io
import struct
import threading
import wave

import httpx

SAMPLE_RATE = 16_000
SILENCE_PEAK_THRESHOLD = 120  # out of 32767 for PCM16


def wav_peak_level(wav_bytes: bytes) -> int:
    """Return max absolute PCM16 sample amplitude (0..32767) from a WAV buffer."""
    if not wav_bytes or len(wav_bytes) <= 44:
        return 0
    pcm = wav_bytes[44:]
    n_samples = len(pcm) // 2
    if n_samples <= 0:
        return 0
    samples = struct.unpack("<" + "h" * n_samples, pcm[: n_samples * 2])
    return max(abs(s) for s in samples)


def clean_device_name(raw_name: str) -> str:
    """Clean noisy Windows Bluetooth/driver suffixes and newlines from a mic name."""
    import re

    name = (raw_name or "").replace("\r", " ").replace("\n", " ")
    name = re.sub(r"\(@System32\\[^)]*;([^)]+)\)", r"(\1)", name)
    name = name.replace("%0", "").replace(";", "").strip()
    name = re.sub(r"\s+", " ", name)
    return name


_SKIP_MIC_SUBSTRINGS = (
    "sound mapper",
    "primary sound capture",
    "pc speaker",
    "stereo mix",
    "what u hear",
)


def filter_and_dedupe_devices(raw_devices: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Filter out virtual loopback/speaker entries and collapse truncated MME duplicates."""
    cleaned: list[tuple[int, str]] = []
    for idx, raw in raw_devices:
        name = clean_device_name(raw)
        if not name:
            continue
        low = name.lower()
        if any(bad in low for bad in _SKIP_MIC_SUBSTRINGS):
            continue
        cleaned.append((idx, name))

    # Prefer longest version when a truncated 31-char MME name is a prefix of a full name
    cleaned_sorted = sorted(cleaned, key=lambda pair: (-len(pair[1]), pair[0]))
    kept: list[tuple[int, str]] = []
    for idx, name in cleaned_sorted:
        low = name.lower()
        if any(existing.lower().startswith(low) for _i, existing in kept):
            continue
        kept.append((idx, name))
    return sorted(kept, key=lambda pair: pair[0])


def list_input_devices() -> list[tuple[int, str]]:
    """Return clean, deduplicated microphone input devices as [(index, name), ...]."""
    try:
        import sounddevice as sd

        devs = sd.query_devices()
        raw: list[tuple[int, str]] = []
        for idx, d in enumerate(devs):
            if int(d.get("max_input_channels", 0)) > 0:
                raw.append((idx, str(d.get("name", ""))))
        return filter_and_dedupe_devices(raw)
    except Exception:
        return []


def resolve_input_device(device_name: str) -> int | None:
    """Resolve a saved mic device name to its sounddevice index (or None for system default)."""
    target = (device_name or "").strip().lower()
    if not target or target in ("default", "system default"):
        return None
    for idx, name in list_input_devices():
        if name.lower() == target or target in name.lower():
            return idx
    return None


class MicRecorder:
    """Simple start/stop 16 kHz mono PCM16 recorder using sounddevice."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, device_name: str = ""):
        self.sample_rate = sample_rate
        self.device_name = device_name
        self._frames: list[bytes] = []
        self._stream = None
        self._lock = threading.Lock()
        self.recording = False

    def start(self) -> None:
        import sounddevice as sd

        with self._lock:
            if self.recording:
                return
            self._frames = []

            def callback(indata, _frame_count, _time_info, _status):
                if self.recording:
                    self._frames.append(bytes(indata))

            self.recording = True
            self._stream = sd.RawInputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                device=resolve_input_device(self.device_name),
                callback=callback,
            )
            self._stream.start()

    def stop_wav(self) -> bytes:
        with self._lock:
            self.recording = False
            stream = self._stream
            self._stream = None
            frames = list(self._frames)
            self._frames = []
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        if not frames:
            return b""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(b"".join(frames))
        return buf.getvalue()


def transcribe_with_gemini(wav_bytes: bytes, api_key: str, model: str = "gemini-3.1-flash-lite") -> str:
    """Transcribe a short WAV recording directly with Gemini.

    Returns "" immediately if the audio is silent so Gemini never hallucinates.
    """
    if not wav_bytes or not api_key:
        return ""
    if wav_peak_level(wav_bytes) < SILENCE_PEAK_THRESHOLD:
        return ""
    b64 = base64.b64encode(wav_bytes).decode("ascii")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model.removeprefix('models/')}:generateContent"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"inline_data": {"mime_type": "audio/wav", "data": b64}},
                    {
                        "text": (
                            "Transcribe the user's spoken words accurately. "
                            "If there is only silence, breathing, or background noise, output NOTHING (an empty response)."
                        )
                    },
                ],
            }
        ],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 120},
    }
    resp = httpx.post(url, headers={"x-goog-api-key": api_key}, json=payload, timeout=20.0)
    resp.raise_for_status()
    data = resp.json()
    for cand in data.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            txt = part.get("text")
            if txt and not part.get("thought"):
                cleaned = txt.strip()
                if cleaned.lower() in ("none", "empty", "silence", "[silence]", "(silence)"):
                    return ""
                return cleaned
    return ""
