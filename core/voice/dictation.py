"""One spoken message, from opening the microphone to finished text."""
from __future__ import annotations

from array import array
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from core.utils.logger import get_logger
from core.voice.engines import Engine, SpeechError
from core.voice.recorder import MicrophoneError, Recorder
from core.voice.speech import SpeechGate, level

log = get_logger("voice")

IDLE, PREPARING, LISTENING, FINISHING = "idle", "preparing", "listening", "finishing"

# Apple's recogniser is limited to a minute, and a chat message is far shorter.
MAX_LISTENING_MS = 55_000
# The last words take a moment to settle. Past this, what we have is used.
FINISH_TIMEOUT_MS = {"device": 4_000, "openai": 35_000}

NOTHING_HEARD = "I didn't hear anything. Is the microphone on?"


class Dictation(QObject):
    """Microphone in, text out. Every listening session ends in exactly one of
    `finished`, `failed` or a `cancel()` from the caller."""

    state_changed = Signal(str)
    level_changed = Signal(float)
    partial = Signal(str)     # everything understood so far
    finished = Signal(str)    # the final text, never empty
    failed = Signal(str)      # a line for the user

    # Engines answer from whatever thread they like; these bring the answer
    # to the GUI thread, tagged with the session it belongs to.
    _ready = Signal(int)
    _heard_partial = Signal(int, str)
    _heard_final = Signal(int, str)
    _engine_failed = Signal(int, str)

    def __init__(
        self,
        create_engine: Callable[[], Engine],
        engine_name: Callable[[], str],
        *,
        create_recorder: Callable[[Any], Any] = Recorder,
    ) -> None:
        super().__init__()
        self._create_engine = create_engine
        self._engine_name = engine_name
        self._create_recorder = create_recorder
        self.state = IDLE
        self._session = 0
        self._engine: Engine | None = None
        self._recorder: Any = None
        self._gate = SpeechGate()
        self._text = ""

        self._limit = QTimer(self)
        self._limit.setSingleShot(True)
        self._limit.setInterval(MAX_LISTENING_MS)
        self._limit.timeout.connect(self.finish)
        self._patience = QTimer(self)
        self._patience.setSingleShot(True)
        self._patience.timeout.connect(self._settle_for_partial)

        self._ready.connect(self._on_ready)
        self._heard_partial.connect(self._on_partial)
        self._heard_final.connect(self._on_final)
        self._engine_failed.connect(self._on_engine_failed)

    @property
    def active(self) -> bool:
        return self.state != IDLE

    # -------------------------------------------------------------- control
    def start(self) -> None:
        if self.active:
            return
        self._session += 1
        session = self._session
        self._text = ""
        self._gate = SpeechGate()
        try:
            engine = self._create_engine()
        except SpeechError as exc:
            self.failed.emit(str(exc))
            return
        engine.on_partial = lambda text: self._heard_partial.emit(session, text)
        engine.on_final = lambda text: self._heard_final.emit(session, text)
        engine.on_error = lambda message: self._engine_failed.emit(session, message)
        self._engine = engine
        self._set_state(PREPARING)
        engine.prepare(lambda: self._ready.emit(session))

    def finish(self) -> None:
        """Stop listening and turn what was said into text."""
        if self.state == PREPARING:
            self.cancel()
        if self.state != LISTENING:
            return
        self._close_microphone()
        self._set_state(FINISHING)
        self._patience.start(FINISH_TIMEOUT_MS.get(self._engine_name(), 4_000))
        self._engine.finish(self._gate.heard)

    def cancel(self) -> None:
        """Stop and forget whatever was said."""
        if self.active:
            self._end()

    def _end(self) -> None:
        self._session += 1  # late answers no longer have anywhere to go
        self._close_microphone()
        self._patience.stop()
        engine, self._engine = self._engine, None
        if engine is not None:
            engine.cancel()
        self._set_state(IDLE)

    def _close_microphone(self) -> None:
        self._limit.stop()
        recorder, self._recorder = self._recorder, None
        if recorder is not None:
            recorder.stop()
            self.level_changed.emit(0.0)

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.state_changed.emit(state)

    # -------------------------------------------------------------- results
    def _on_ready(self, session: int) -> None:
        if session != self._session or self.state != PREPARING:
            return
        self._recorder = self._create_recorder(self._on_samples)
        try:
            self._recorder.start()
        except MicrophoneError as exc:
            self._fail(str(exc))
            return
        self._limit.start()
        self._set_state(LISTENING)

    def _on_samples(self, samples: array, rate: int) -> None:
        if self._engine is None:
            return
        self._engine.feed(samples, rate)
        if self.state != LISTENING or self._recorder is None:
            return  # the last of the audio, delivered while closing
        loudness = level(samples)
        self.level_changed.emit(loudness)
        if self._gate.feed(loudness, len(samples) / rate):
            # Not from inside the recorder's own callback, which it would be
            # closing under its own feet.
            QTimer.singleShot(0, self._finish_session(self._session))

    def _finish_session(self, session: int) -> Callable[[], None]:
        return lambda: self.finish() if session == self._session else None

    def _on_partial(self, session: int, text: str) -> None:
        if session == self._session and text:
            self._text = text
            self.partial.emit(text)

    def _on_final(self, session: int, text: str) -> None:
        if session != self._session:
            return
        text = text.strip() or self._text
        self._end()
        if text:
            self.finished.emit(text)
        else:
            self.failed.emit(NOTHING_HEARD)

    def _settle_for_partial(self) -> None:
        log.info("Recognition was slow to finish; using what there is")
        self._on_final(self._session, "")

    def _on_engine_failed(self, session: int, message: str) -> None:
        if session == self._session:
            self._fail(message)

    def _fail(self, message: str) -> None:
        self._end()
        self.failed.emit(message)
