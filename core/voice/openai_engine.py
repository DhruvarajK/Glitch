"""OpenAI transcription, for systems with no recogniser of their own.

The recording is held in memory, sent once the user stops talking, and never
written to disk. It counts towards the same daily limits as every other
request.
"""
from __future__ import annotations

import threading
import time
from array import array
from typing import Any, Callable

from core.ai.brain import classify_error
from core.ai.usage import over_budget
from core.persistence.config import ConfigManager
from core.persistence.credentials import get_api_key
from core.persistence.database import Database
from core.utils.http import httpx_module
from core.utils.logger import get_logger
from core.voice.engines import SpeechError
from core.voice.speech import wav_bytes

log = get_logger("voice")

MODEL = "gpt-4o-mini-transcribe"
TIMEOUT = 30.0

FAILURES = {
    "timeout": "That took too long to hear. Try again?",
    "rate_limit": "OpenAI asked me to slow down. Give me a moment.",
    "auth": "OpenAI didn't accept my API key. Check it in Settings, under AI.",
    "network": "I can't reach OpenAI to hear you. Check your connection.",
}


class OpenAIEngine:
    def __init__(self, config: ConfigManager, database: Database | None = None) -> None:
        if not config.get("ai_enabled", True):
            raise SpeechError("Voice uses OpenAI here, and AI is turned off in Settings.")
        self._key = get_api_key()
        if not self._key:
            raise SpeechError("Add an OpenAI API key in Settings, under AI, to use voice.")
        if over_budget(config, database):
            raise SpeechError("I've used up today's AI budget, so I can't listen right now.")
        self.on_partial: Callable[[str], None] = lambda text: None
        self.on_final: Callable[[str], None] = lambda text: None
        self.on_error: Callable[[str], None] = lambda message: None
        self._db = database
        self._samples = array("h")
        self._rate = 0
        self._cancelled = False

    def prepare(self, ready: Callable[[], None]) -> None:
        ready()

    def feed(self, samples: array, rate: int) -> None:
        self._rate = rate
        self._samples.extend(samples)

    def finish(self, heard: bool) -> None:
        # Given silence, the model makes something up rather than say so.
        if not heard or not self._samples:
            self.on_final("")
            return
        threading.Thread(target=self._run, name="glitch-voice", daemon=True).start()

    def cancel(self) -> None:
        self._cancelled = True
        self._samples = array("h")

    def _run(self) -> None:
        started = time.monotonic()
        try:
            text, spent = self._transcribe(wav_bytes(self._samples, self._rate))
        except Exception as exc:
            kind = classify_error(exc)
            log.warning("Transcription failed (%s): %s", kind, type(exc).__name__)
            self._record(started, (0, 0), kind)
            if not self._cancelled:
                self.on_error(FAILURES.get(kind, "I couldn't make that out. Try again?"))
            return
        self._record(started, spent, None)
        if not self._cancelled:
            self.on_final(text)

    def _transcribe(self, recording: bytes) -> tuple[str, tuple[int, int]]:
        from openai import OpenAI

        with httpx_module().Client(timeout=TIMEOUT) as http:
            client = OpenAI(
                api_key=self._key, timeout=TIMEOUT, max_retries=1, http_client=http
            )
            result: Any = client.audio.transcriptions.create(
                model=MODEL, file=("speech.wav", recording, "audio/wav")
            )
        usage = getattr(result, "usage", None)
        spent = (
            int(getattr(usage, "input_tokens", 0) or 0),
            int(getattr(usage, "output_tokens", 0) or 0),
        )
        return str(result.text).strip(), spent

    def _record(self, started: float, spent: tuple[int, int], error: str | None) -> None:
        if self._db is None or not self._db.available:
            return
        self._db.record_usage(
            model=MODEL, input_tokens=spent[0], output_tokens=spent[1],
            duration_ms=int((time.monotonic() - started) * 1000),
            success=error is None, error=error,
        )
