"""Real-time bidirectional Gemini Live voice + screen session for My Skydive.

Streams 16 kHz mono PCM16 microphone audio AND periodic screen frames over a
single persistent WebSocket (`BidiGenerateContent`) to `gemini-4-live`, receives
live spoken replies + text transcription simultaneously, and supports instant
Pause / Play and Stop / Esc-twice cancellation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import ssl
import threading
import time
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
from .runner import build_system_prompt, capture_screen_jpeg
from .settings import AppSettings, get_api_key

MIC_SAMPLE_RATE = 16_000
OUT_SAMPLE_RATE = 24_000
FRAME_INTERVAL_S = 2.5


class RealTimeLiveSession:
    """Runs a real-time Gemini Live audio + screen session in a background thread."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        on_status: Callable[[str], None],
        on_reply: Callable[[str], None],
        on_error: Callable[[str], None],
        on_turn_text: Callable[[str], None] | None = None,
        api_key: str | None = None,
        model: str = DEFAULT_MODEL,
    ):
        self.settings = settings
        self.on_status = on_status
        self.on_reply = on_reply
        self.on_error = on_error
        self.on_turn_text = on_turn_text
        self._api_key = api_key or get_api_key("gemini") or ""
        self.model = model
        self._stop_event = threading.Event()
        self._paused = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending_text: asyncio.Queue[str] | None = None
        self._running = False

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not self._api_key:
            self.on_error("No Gemini API key found. Add one in Settings.")
            return
        self._stop_event.clear()
        self._paused.clear()
        self._running = True
        self._thread = threading.Thread(target=self._thread_main, daemon=True)
        self._thread.start()

    def pause(self) -> None:
        self._paused.set()
        self.on_status("Paused")

    def resume(self) -> None:
        self._paused.clear()
        self.on_status("Listening")

    def toggle_pause(self) -> bool:
        if self._paused.is_set():
            self.resume()
            return False
        self.pause()
        return True

    def send_text(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean or not self._loop or not self._pending_text:
            return
        self._loop.call_soon_threadsafe(self._pending_text.put_nowait, clean)

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run())
        except Exception as exc:
            if not self._stop_event.is_set():
                self.on_error(str(exc)[:140])
        finally:
            self._running = False

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._pending_text = asyncio.Queue()
        audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=40)

        ws_url = build_ws_url(DEFAULT_BASE_URL)
        headers = {"x-goog-api-key": self._api_key}
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())

        cfg = LiveSessionConfig(
            response_modalities=("AUDIO",),
            output_audio_transcription=True,
            input_audio_transcription=True,
            audio_sample_rate=MIC_SAMPLE_RATE,
            max_fps=1.0,
            enable_context_compression=True,
            enable_session_resumption=True,
        )
        setup_msg = build_setup_message(
            self.model,
            cfg,
            system_instruction=(
                "You are My Skydive, a warm, fast, helpful real-time voice desktop assistant. "
                "The user sees your live screen and hears your voice in real time. "
                "Answer naturally in 1-2 short plain sentences. Never output code commands like 'done' unless asked."
                + (
                    f"\n\nUser custom instructions:\n{self.settings.custom_instructions.strip()}"
                    if self.settings.custom_instructions.strip()
                    else ""
                )
            ),
        )

        # Open microphone stream safely (keep running even if mic is unavailable)
        mic_stream = None
        out_stream = None
        try:
            import sounddevice as sd

            def mic_cb(indata, _frames, _time_info, _status):
                if self._stop_event.is_set() or self._paused.is_set() or self.settings.muted:
                    return
                pcm = bytes(indata)
                try:
                    self._loop.call_soon_threadsafe(
                        lambda b=pcm: audio_queue.put_nowait(b) if not audio_queue.full() else None
                    )
                except Exception:
                    pass

            mic_stream = sd.RawInputStream(
                samplerate=MIC_SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=1600,  # 100 ms chunks
                callback=mic_cb,
            )
            mic_stream.start()
        except Exception as exc:
            self.on_reply(f"Mic unavailable ({exc}); use Ctrl+Space to type.")

        try:
            import sounddevice as sd

            out_stream = sd.RawOutputStream(
                samplerate=OUT_SAMPLE_RATE,
                channels=1,
                dtype="int16",
            )
            out_stream.start()
        except Exception:
            out_stream = None

        self.on_status("Connecting")
        try:
            async with connect(ws_url, additional_headers=headers, ssl=ssl_ctx, open_timeout=15) as ws:
                await ws.send(json.dumps(setup_msg))
                # Wait for setupComplete
                raw_setup = await asyncio.wait_for(ws.recv(), timeout=15)
                if isinstance(raw_setup, (bytes, bytearray)):
                    raw_setup = raw_setup.decode("utf-8")
                setup_ack = json.loads(raw_setup)
                if "error" in setup_ack:
                    raise RuntimeError(str(setup_ack["error"])[:140])

                self.on_status("Listening")

                async def send_mic_loop():
                    while not self._stop_event.is_set():
                        try:
                            pcm = await asyncio.wait_for(audio_queue.get(), timeout=0.25)
                        except asyncio.TimeoutError:
                            continue
                        if self._paused.is_set() or self.settings.muted:
                            continue
                        msg = {
                            "realtimeInput": {
                                "audio": {
                                    "data": base64.b64encode(pcm).decode("ascii"),
                                    "mimeType": f"audio/pcm;rate={MIC_SAMPLE_RATE}",
                                }
                            }
                        }
                        await ws.send(json.dumps(msg))

                async def send_screen_loop():
                    last_sent = 0.0
                    while not self._stop_event.is_set():
                        await asyncio.sleep(0.4)
                        if self._paused.is_set():
                            continue
                        now = time.monotonic()
                        if now - last_sent < FRAME_INTERVAL_S:
                            continue
                        last_sent = now
                        try:
                            frame, _ms = capture_screen_jpeg(max_width=1024, quality=60)
                            msg = {
                                "realtimeInput": {
                                    "video": {
                                        "data": base64.b64encode(frame.jpeg).decode("ascii"),
                                        "mimeType": "image/jpeg",
                                    }
                                }
                            }
                            await ws.send(json.dumps(msg))
                        except Exception:
                            pass

                async def send_text_loop():
                    assert self._pending_text is not None
                    while not self._stop_event.is_set():
                        try:
                            txt = await asyncio.wait_for(self._pending_text.get(), timeout=0.25)
                        except asyncio.TimeoutError:
                            continue
                        self.on_status("Thinking")
                        msg = {
                            "clientContent": {
                                "turns": [{"role": "user", "parts": [{"text": txt}]}],
                                "turnComplete": True,
                            }
                        }
                        await ws.send(json.dumps(msg))

                async def recv_loop():
                    turn_buf: list[str] = []
                    while not self._stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                        except asyncio.TimeoutError:
                            continue
                        if isinstance(raw, (bytes, bytearray)):
                            raw = raw.decode("utf-8")
                        data = json.loads(raw)
                        sc = data.get("serverContent")
                        if not sc:
                            continue

                        # Handle spoken audio chunks
                        model_turn = sc.get("modelTurn") or {}
                        for part in model_turn.get("parts") or []:
                            inline = part.get("inlineData") or {}
                            if inline.get("mimeType", "").startswith("audio/pcm") and inline.get("data"):
                                if out_stream is not None and not self._paused.is_set():
                                    try:
                                        out_stream.write(base64.b64decode(inline["data"]))
                                    except Exception:
                                        pass
                            txt = part.get("text")
                            if txt and not part.get("thought"):
                                turn_buf.append(txt)
                                self.on_status("Speaking")
                                self.on_reply("".join(turn_buf).strip())

                        # Live audio transcription (what Gemini is saying out loud)
                        out_tr = sc.get("outputTranscription") or {}
                        if out_tr.get("text"):
                            turn_buf.append(out_tr["text"])
                            self.on_status("Speaking")
                            self.on_reply("".join(turn_buf).strip())

                        # Handle interruption / barge-in
                        if sc.get("interrupted"):
                            turn_buf.clear()
                            self.on_status("Listening")

                        if sc.get("turnComplete"):
                            full = "".join(turn_buf).strip()
                            turn_buf.clear()
                            if full and self.on_turn_text:
                                self.on_turn_text(full)
                            if not self._paused.is_set():
                                self.on_status("Listening")

                tasks = [
                    asyncio.create_task(send_mic_loop()),
                    asyncio.create_task(send_screen_loop()),
                    asyncio.create_task(send_text_loop()),
                    asyncio.create_task(recv_loop()),
                ]
                try:
                    while not self._stop_event.is_set():
                        await asyncio.sleep(0.1)
                        if any(t.done() for t in tasks):
                            break
                finally:
                    for t in tasks:
                        t.cancel()
        finally:
            if mic_stream is not None:
                try:
                    mic_stream.stop()
                    mic_stream.close()
                except Exception:
                    pass
            if out_stream is not None:
                try:
                    out_stream.stop()
                    out_stream.close()
                except Exception:
                    pass
