"""The parts of listening that are just arithmetic and text."""
from __future__ import annotations

import io
import math
import wave
from array import array

# Quieter than this is never speech, however silent the room is.
MIN_SPEECH_LEVEL = 0.010
# Speech stands at least this far above the room's own noise.
SPEECH_OVER_NOISE = 2.5
# A pause this long after speaking means the user has finished.
END_SILENCE = 2.0
# Nothing said at all for this long: they changed their mind, or the mic is off.
START_TIMEOUT = 8.0
# Noise shorter than this is a key press or a knock, not a word.
MIN_SPEECH = 0.15


def to_mono(samples: array, channels: int) -> array:
    """16-bit mono from interleaved 16-bit or float samples."""
    if samples.typecode == "f":
        samples = array(
            "h", (int(max(-1.0, min(1.0, value)) * 32767) for value in samples)
        )
    if channels <= 1:
        return samples
    return array(
        "h",
        (
            sum(samples[i : i + channels]) // channels
            for i in range(0, len(samples) - channels + 1, channels)
        ),
    )


def level(samples: array) -> float:
    """Loudness from 0 to 1. Every fourth sample is plenty to judge by."""
    picked = samples[::4]
    if not picked:
        return 0.0
    return math.sqrt(sum(value * value for value in picked) / len(picked)) / 32768.0


def wav_bytes(samples: array, rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(samples.tobytes())
    return buffer.getvalue()


class SpeechGate:
    """Works out from loudness alone when the user starts and stops talking."""

    def __init__(self) -> None:
        self.heard = False
        self._noise = MIN_SPEECH_LEVEL / SPEECH_OVER_NOISE
        self._spoken = 0.0
        self._silence = 0.0

    def feed(self, loudness: float, seconds: float) -> bool:
        """Take in a moment of audio. True once there is nothing left to wait for."""
        threshold = max(MIN_SPEECH_LEVEL, self._noise * SPEECH_OVER_NOISE)
        if loudness >= threshold:
            self._spoken += seconds
            self._silence = 0.0
            if self._spoken >= MIN_SPEECH:
                self.heard = True
            # A fan switched on mid-sentence should become noise eventually.
            self._noise += (loudness - self._noise) * min(1.0, seconds * 0.05)
        else:
            self._silence += seconds
            if not self.heard:
                self._spoken = 0.0
            self._noise += (loudness - self._noise) * min(1.0, seconds * 2.0)
        return self._silence >= (END_SILENCE if self.heard else START_TIMEOUT)


class Transcript:
    """Joins up live results into one line.

    On-device recognition closes a segment at each pause and may then report
    only the words after it, which would wipe out everything said before.
    """

    def __init__(self) -> None:
        self._settled: list[str] = []
        self._current = ""
        self._closed = False

    def update(self, text: str, *, segment_done: bool = False) -> str:
        text = " ".join(text.split())
        if text:
            opening = self._current[:12].lower()
            if self._closed and not text.lower().startswith(opening):
                self._settled.append(self._current)
            self._current = text
            self._closed = segment_done
        return self.text

    @property
    def text(self) -> str:
        return " ".join(part for part in (*self._settled, self._current) if part)
