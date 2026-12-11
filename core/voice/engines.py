"""What a speech engine has to do, and choosing one.

Apple's recogniser runs on the Mac itself and shows words as they are said.
OpenAI's works anywhere but means sending the recording away, so on a Mac it
is only used when the user picks it in Settings, never as a silent fallback.
"""
from __future__ import annotations

import sys
from array import array
from typing import Callable, Protocol

from core.persistence.config import ConfigManager


class SpeechError(Exception):
    """Dictation could not go ahead. The message is for the user."""


class Engine(Protocol):
    """One utterance's worth of recognition. All callbacks may come from any
    thread, and at most one of `on_final` and `on_error` is called."""

    on_partial: Callable[[str], None]
    on_final: Callable[[str], None]
    on_error: Callable[[str], None]

    def prepare(self, ready: Callable[[], None]) -> None: ...
    def feed(self, samples: array, rate: int) -> None: ...
    def finish(self, heard: bool) -> None: ...
    def cancel(self) -> None: ...


def engine_name(config: ConfigManager) -> str:
    """"device" or "openai"."""
    chosen = config.get("voice_engine", "auto")
    if chosen == "auto":
        return "device" if sys.platform == "darwin" else "openai"
    return chosen


def create_engine(config: ConfigManager, database=None, hints: tuple[str, ...] = ()) -> Engine:
    if engine_name(config) == "openai":
        from core.voice.openai_engine import OpenAIEngine

        return OpenAIEngine(config, database)
    if sys.platform != "darwin":
        raise SpeechError(
            "On-device dictation needs a Mac. Choose OpenAI in Settings, under Voice."
        )
    from core.voice.apple import AppleEngine

    return AppleEngine(hints)
