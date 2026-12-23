"""One-tap instant voice preview for Friday's Gemini Live voices."""

from __future__ import annotations

import asyncio
import base64
import json
import ssl
import threading
from typing import Callable

import certifi
from websockets.asyncio.client import connect

from ..providers.gemini_live import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    LiveSessionConfig,
    build_setup_message,
    build_ws_url,
)
from .settings import get_api_key

OUT_SAMPLE_RATE = 24_000


def preview_voice_async(
    voice_name: str,
    *,
    api_key: str | None = None,
    on_done: Callable[[bool, str], None] | None = None,
) -> None:
    """Play a brief 'Hi, I'm Friday!' sample in `voice_name` without blocking the UI."""
    key = (api_key or get_api_key("gemini") or "").strip()
    if not key:
        if on_done:
            on_done(False, "Add your Gemini API key first to preview voices.")
        return

    def _worker() -> None:
        try:
            asyncio.run(_play_sample(voice_name, key))
            if on_done:
                on_done(True, voice_name)
        except Exception as exc:
            if on_done:
                on_done(False, str(exc)[:120])

    threading.Thread(target=_worker, daemon=True).start()


async def _play_sample(voice_name: str, api_key: str) -> None:
    import sounddevice as sd

    ws_url = build_ws_url(DEFAULT_BASE_URL)
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    cfg = LiveSessionConfig(
        response_modalities=("AUDIO",),
        output_audio_transcription=False,
        input_audio_transcription=False,
        enable_context_compression=False,
        enable_session_resumption=False,
        voice_name=voice_name,
    )
    setup_msg = build_setup_message(
        DEFAULT_MODEL,
        cfg,
        system_instruction="Say only one short friendly sentence when asked.",
    )
    pcm_chunks: list[bytes] = []
    async with connect(ws_url, additional_headers={"x-goog-api-key": api_key}, ssl=ssl_ctx, open_timeout=12) as ws:
        await ws.send(json.dumps(setup_msg))
        raw_ack = await asyncio.wait_for(ws.recv(), timeout=12)
        ack = json.loads(raw_ack.decode("utf-8") if isinstance(raw_ack, (bytes, bytearray)) else raw_ack)
        if "error" in ack:
            raise RuntimeError(str(ack["error"])[:100])
        await ws.send(json.dumps({
            "clientContent": {
                "turns": [{"role": "user", "parts": [{"text": "Say: Hi, I am Friday, ready to help."}]}],
                "turnComplete": True,
            }
        }))
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=12)
            data = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
            sc = data.get("serverContent") or {}
            for part in (sc.get("modelTurn") or {}).get("parts") or []:
                inline = part.get("inlineData") or {}
                if inline.get("mimeType", "").startswith("audio/pcm") and inline.get("data"):
                    pcm_chunks.append(base64.b64decode(inline["data"]))
            if sc.get("turnComplete"):
                break
    if pcm_chunks:
        audio = b"".join(pcm_chunks)
        with sd.RawOutputStream(samplerate=OUT_SAMPLE_RATE, channels=1, dtype="int16") as stream:
            stream.write(audio)
