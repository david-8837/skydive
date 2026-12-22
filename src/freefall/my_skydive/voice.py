"""Microphone recording and Gemini transcription for My Skydive."""

from __future__ import annotations

import base64
import io
import threading
import wave
from typing import Callable

import httpx

SAMPLE_RATE = 16_000


class MicRecorder:
    """Simple start/stop 16 kHz mono PCM16 recorder using sounddevice."""

    def __init__(self, sample_rate: int = SAMPLE_RATE):
        self.sample_rate = sample_rate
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
    """Transcribe a short WAV recording directly with Gemini."""
    if not wav_bytes or not api_key:
        return ""
    b64 = base64.b64encode(wav_bytes).decode("ascii")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model.removeprefix('models/')}:generateContent"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"inline_data": {"mime_type": "audio/wav", "data": b64}},
                    {"text": "Transcribe the user's spoken request accurately. Output only the spoken words, nothing else."},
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
                return txt.strip()
    return ""
