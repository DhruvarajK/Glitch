"""The microphone, through Qt, so it is the same code on every system."""
from __future__ import annotations

from array import array
from typing import Callable

from PySide6.QtCore import QObject

from core.utils.logger import get_logger
from core.voice.speech import to_mono

log = get_logger("voice")

# What speech recognition wants; more only means more to process.
SAMPLE_RATE = 16_000


class MicrophoneError(Exception):
    """The microphone could not be opened. The message is for the user."""


class Recorder(QObject):
    """Delivers 16-bit mono samples while running."""

    def __init__(self, on_samples: Callable[[array, int], None]) -> None:
        super().__init__()
        self._on_samples = on_samples
        self._source = None
        self._stream = None
        self._channels = 1
        self._typecode = "h"
        self.rate = SAMPLE_RATE

    def start(self) -> None:
        # Imported here: loading the audio stack costs memory that a Glitch
        # nobody talks to should not pay for.
        from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSource, QMediaDevices

        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise MicrophoneError("I can't find a microphone.")
        wanted = QAudioFormat()
        wanted.setSampleRate(SAMPLE_RATE)
        wanted.setChannelCount(1)
        wanted.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(wanted):
            wanted = device.preferredFormat()
            if wanted.sampleFormat() not in (
                QAudioFormat.SampleFormat.Int16, QAudioFormat.SampleFormat.Float
            ):
                wanted.setSampleFormat(QAudioFormat.SampleFormat.Int16)

        self.rate = wanted.sampleRate()
        self._channels = wanted.channelCount()
        is_float = wanted.sampleFormat() == QAudioFormat.SampleFormat.Float
        self._typecode = "f" if is_float else "h"
        self._source = QAudioSource(device, wanted)
        self._stream = self._source.start()
        if self._stream is None or self._source.error() != QAudio.Error.NoError:
            log.warning("Microphone failed to start: %s", self._source.error())
            self.stop()
            raise MicrophoneError("The microphone wouldn't start.")
        self._stream.readyRead.connect(self._read)

    def stop(self) -> None:
        """Close the microphone. Anything already heard is delivered first."""
        source, self._source = self._source, None
        if source is None:
            return
        self._read()
        self._stream = None
        source.stop()
        source.deleteLater()

    def _read(self) -> None:
        if self._stream is None:
            return
        raw = bytes(self._stream.readAll().data())
        samples = array(self._typecode)
        # A partial frame at the end would shift every sample after it.
        frame = samples.itemsize * self._channels
        samples.frombytes(raw[: len(raw) - len(raw) % frame])
        if samples:
            self._on_samples(to_mono(samples, self._channels), self.rate)
