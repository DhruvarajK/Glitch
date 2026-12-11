"""Dictation: hearing when someone is talking, and what happens to the words.

Engines and the microphone are stood in for, so nothing here records anything
or needs permission to.
"""
from __future__ import annotations

import io
import math
import wave
from array import array
from types import SimpleNamespace

import pytest

from core.persistence.config import ConfigManager
from core.persistence.database import Database
from core.voice import engines, openai_engine
from core.voice.dictation import (
    FINISHING, IDLE, LISTENING, NOTHING_HEARD, PREPARING, Dictation,
)
from core.voice.engines import SpeechError
from core.voice.recorder import MicrophoneError
from core.voice.speech import SpeechGate, Transcript, level, to_mono, wav_bytes
from ui.widgets.chat_input import ChatInput


def tone(seconds: float, loudness: float = 0.2, rate: int = 16_000) -> array:
    return array("h", (
        int(32767 * loudness * math.sin(i * 0.3)) for i in range(int(seconds * rate))
    ))


# -------------------------------------------------------------------- audio
def test_stereo_floats_become_mono_samples():
    assert list(to_mono(array("f", [1.0, 0.0, -2.0, -2.0]), 2)) == [16383, -32767]


def test_a_recording_is_a_valid_wav():
    with wave.open(io.BytesIO(wav_bytes(tone(0.5), 16_000))) as recording:
        assert recording.getframerate() == 16_000 and recording.getnframes() == 8_000


def test_loudness():
    assert level(array("h")) == 0.0 and level(array("h", [0] * 100)) == 0.0
    assert 0.1 < level(tone(0.1)) < 0.2


def run(gate: SpeechGate, loudness: float, seconds: float) -> float | None:
    """Seconds until the gate says stop, or None if it never does."""
    for step in range(int(seconds * 20)):
        if gate.feed(loudness, 0.05):
            return (step + 1) * 0.05
    return None


def test_a_pause_ends_it_but_only_after_speech():
    gate = SpeechGate()
    assert run(gate, 0.002, 3) is None and not gate.heard
    assert run(gate, 0.08, 3) is None and gate.heard
    assert run(gate, 0.002, 1) is None          # a breath
    assert run(gate, 0.08, 1) is None
    assert run(gate, 0.002, 5) == pytest.approx(2.0, abs=0.1)


def test_silence_gives_up_and_a_key_press_is_not_speech():
    gate = SpeechGate()
    gate.feed(0.5, 0.05)
    assert run(gate, 0.001, 20) == pytest.approx(8.0, abs=0.1) and not gate.heard


def test_a_noisy_room_is_not_speech():
    gate = SpeechGate()
    gate.feed(0.009, 0.05)
    run(gate, 0.009, 4)
    assert run(gate, 0.015, 2) is None and not gate.heard


def test_words_before_a_pause_survive_it():
    heard = Transcript()
    heard.update("remind me to call")
    heard.update("Remind me to call Ravi", segment_done=True)
    assert heard.update("in twenty") == "Remind me to call Ravi in twenty"
    assert heard.update("in twenty minutes") == "Remind me to call Ravi in twenty minutes"


def test_a_repeated_full_result_is_not_doubled():
    heard = Transcript()
    heard.update("hello there", segment_done=True)
    assert heard.update("Hello there, Glitch.") == "Hello there, Glitch."


# ---------------------------------------------------------------- dictation
class FakeEngine:
    def __init__(self, *, waits: bool = False) -> None:
        self.waits, self.fed, self.heard, self.cancelled = waits, 0, None, False
        self.ready = None

    def prepare(self, ready) -> None:
        self.ready = ready
        if not self.waits:
            ready()

    def feed(self, samples, rate) -> None:
        self.fed += len(samples)

    def finish(self, heard) -> None:
        self.heard = heard

    def cancel(self) -> None:
        self.cancelled = True


class FakeRecorder:
    broken = False

    def __init__(self, on_samples) -> None:
        self.deliver, self.open = on_samples, False

    def start(self) -> None:
        if self.broken:
            raise MicrophoneError("No microphone.")
        self.open = True

    def stop(self) -> None:
        self.open = False


class Booth:
    def __init__(self, engine) -> None:
        self.engine = engine
        self.recorders: list[FakeRecorder] = []
        self.said: list[str] = []
        self.failures: list[str] = []

        def recorder(on_samples):
            self.recorders.append(FakeRecorder(on_samples))
            return self.recorders[-1]

        self.dictation = Dictation(
            lambda: self.engine, lambda: "device", create_recorder=recorder
        )
        self.dictation.finished.connect(self.said.append)
        self.dictation.failed.connect(self.failures.append)

    @property
    def microphone_open(self) -> bool:
        return any(recorder.open for recorder in self.recorders)


@pytest.fixture()
def booth(qt_gui_app):
    return Booth(FakeEngine())


def test_one_spoken_message(booth):
    voice = booth.dictation
    voice.start()
    assert voice.state == LISTENING and booth.microphone_open
    booth.recorders[0].deliver(tone(0.3), 16_000)
    booth.engine.on_partial("hello")
    voice.finish()
    assert voice.state == FINISHING and not booth.microphone_open and booth.engine.heard
    booth.engine.on_final("Hello Glitch.")
    assert booth.said == ["Hello Glitch."] and voice.state == IDLE


def test_pausing_stops_the_microphone_by_itself(booth, qt_gui_app):
    booth.dictation.start()
    for loudness, count in ((0.2, 10), (0.0, 50)):
        for _ in range(count):
            booth.recorders[0].deliver(tone(0.05, loudness), 16_000)
    qt_gui_app.processEvents()
    assert booth.dictation.state == FINISHING and not booth.microphone_open


def test_silence_says_so(booth):
    booth.dictation.start()
    booth.dictation.finish()
    booth.engine.on_final("")
    assert booth.failures == [NOTHING_HEARD] and booth.said == []


def test_a_slow_finish_settles_for_what_was_heard(booth):
    booth.dictation.start()
    booth.engine.on_partial("hello")
    booth.dictation.finish()
    booth.dictation._settle_for_partial()
    booth.engine.on_final("hello again")      # too late to count
    assert booth.said == ["hello"]


def test_cancelling_closes_everything_and_ignores_late_words(booth):
    booth.dictation.start()
    booth.dictation.cancel()
    booth.engine.on_final("hello")
    assert booth.engine.cancelled and not booth.microphone_open
    assert booth.said == [] and booth.failures == []


def test_cancelling_during_the_permission_prompt_never_opens_the_microphone(qt_gui_app):
    booth = Booth(FakeEngine(waits=True))
    booth.dictation.start()
    assert booth.dictation.state == PREPARING
    booth.dictation.cancel()
    booth.engine.ready()
    assert booth.recorders == [] and booth.dictation.state == IDLE


def test_failures_end_the_session(booth, monkeypatch):
    monkeypatch.setattr(FakeRecorder, "broken", True)
    booth.dictation.start()
    assert booth.failures == ["No microphone."] and booth.dictation.state == IDLE

    def refuse():
        raise SpeechError("Not here.")

    booth.dictation._create_engine = refuse
    booth.dictation.start()
    assert booth.failures[-1] == "Not here." and booth.dictation.state == IDLE


# ------------------------------------------------------------------ engines
@pytest.fixture()
def config(tmp_path):
    return ConfigManager(tmp_path / "config.json")


def test_audio_only_leaves_a_mac_when_asked_to(config, monkeypatch):
    monkeypatch.setattr(engines.sys, "platform", "darwin")
    assert engines.engine_name(config) == "device"
    config.set("voice_engine", "openai")
    assert engines.engine_name(config) == "openai"
    config.set("voice_engine", "auto")
    monkeypatch.setattr(engines.sys, "platform", "win32")
    assert engines.engine_name(config) == "openai"


@pytest.fixture()
def database(tmp_path):
    db = Database(tmp_path / "glitch.db")
    yield db
    db.close()


def test_openai_needs_ai_a_key_and_some_budget(config, database, monkeypatch):
    monkeypatch.setattr(openai_engine, "get_api_key", lambda: None)
    with pytest.raises(SpeechError, match="API key"):
        openai_engine.OpenAIEngine(config, database)
    monkeypatch.setattr(openai_engine, "get_api_key", lambda: "sk-test")
    config.set("daily_request_limit", 1)
    openai_engine.OpenAIEngine(config, database)
    database.record_usage("m", 1, 1, 1, True)
    with pytest.raises(SpeechError, match="budget"):
        openai_engine.OpenAIEngine(config, database)
    config.set("ai_enabled", False)
    with pytest.raises(SpeechError, match="turned off"):
        openai_engine.OpenAIEngine(config, database)


def test_openai_transcription_is_counted_and_silence_is_not_sent(
    config, database, monkeypatch
):
    monkeypatch.setattr(openai_engine, "get_api_key", lambda: "sk-test")
    engine = openai_engine.OpenAIEngine(config, database)
    results: list[str] = []
    engine.on_final = results.append
    engine.feed(tone(0.2), 16_000)
    engine.finish(False)
    assert results == [""] and database.usage_today()["requests"] == 0

    monkeypatch.setattr(engine, "_transcribe", lambda recording: ("hi", (12, 3)))
    engine._run()
    assert results == ["", "hi"] and database.usage_today()["input_tokens"] == 12

    def fail(recording):
        raise TimeoutError("timed out")

    problems: list[str] = []
    engine.on_error = problems.append
    monkeypatch.setattr(engine, "_transcribe", fail)
    engine._run()
    assert problems == [openai_engine.FAILURES["timeout"]]


def test_apple_refuses_rather_than_crash_outside_the_app(qt_gui_app):
    apple = pytest.importorskip("core.voice.apple")
    if apple.Speech is None:
        pytest.skip("macOS only")
    with pytest.raises(SpeechError, match="Glitch app"):
        apple.AppleEngine()


def test_apple_results_and_endings():
    apple = pytest.importorskip("core.voice.apple")
    engine = apple.AppleEngine.__new__(apple.AppleEngine)
    engine._over, engine._transcript = False, Transcript()
    partials, finals = [], []
    engine.on_partial, engine.on_final = partials.append, finals.append

    def result(text, final=False):
        return SimpleNamespace(
            bestTranscription=lambda: SimpleNamespace(formattedString=lambda: text),
            speechRecognitionMetadata=lambda: None, isFinal=lambda: final,
        )

    engine._on_result(result("hello"), None)
    error = SimpleNamespace(domain=lambda: "d", code=lambda: 1)
    engine._on_result(None, error)
    engine._on_result(result("late", final=True), None)
    assert partials == ["hello"] and finals == ["hello"]


# ----------------------------------------------------------------- the pill
@pytest.fixture()
def pill(booth):
    sent: list[str] = []
    widget = ChatInput(sent.append, booth.dictation)
    widget.sent = sent
    widget.booth = booth
    yield widget
    widget.close()


def test_spoken_words_join_what_was_typed_and_wait_to_be_sent(pill):
    pill.field.setPlainText("Note:")
    pill.toggle_dictation()
    pill.booth.engine.on_partial("buy")
    assert pill.field.toPlainText() == "Note: buy"
    pill.booth.engine.on_partial("buy milk")
    pill.toggle_dictation()
    pill.booth.engine.on_final("Buy milk.")
    assert pill.field.toPlainText() == "Note: Buy milk." and pill.sent == []


def test_enter_while_talking_sends_the_finished_text(pill):
    pill.toggle_dictation()
    pill.booth.engine.on_partial("clock")
    pill._submit()
    assert pill.sent == [] and pill.booth.dictation.state == FINISHING
    pill.booth.engine.on_final("Clock in.")
    assert pill.sent == ["Clock in."] and pill.field.toPlainText() == ""


def test_sending_by_itself_is_a_choice(booth):
    sent: list[str] = []
    widget = ChatInput(sent.append, booth.dictation, auto_send=lambda: True)
    widget.toggle_dictation()
    widget.toggle_dictation()
    booth.engine.on_final("hello")
    assert sent == ["hello"]
    widget.close()


def test_typing_takes_over_from_dictation(pill):
    pill.toggle_dictation()
    pill.booth.engine.on_partial("helo")
    pill.field.insertPlainText("!")
    pill.booth.engine.on_partial("hello world")
    assert pill.field.toPlainText() == "helo!" and not pill.booth.dictation.active


def test_closing_the_pill_closes_the_microphone(pill):
    pill.open_near(600, 500, 0, 1920)
    pill.toggle_dictation()
    assert pill.booth.microphone_open
    pill._dismiss()
    assert not pill.booth.microphone_open
