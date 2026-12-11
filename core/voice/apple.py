"""Apple's speech recogniser, held to on-device recognition only."""
from __future__ import annotations

from array import array
from typing import Any, Callable

from core.utils.logger import get_logger
from core.voice.engines import SpeechError
from core.voice.speech import Transcript

log = get_logger("voice")

try:
    import AVFoundation
    import Speech
except ImportError:  # pragma: no cover
    AVFoundation = Speech = None

# macOS stops a program that asks for these without saying why.
USAGE_KEYS = ("NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription")
AUTHORIZED = 3
FALLBACK_LOCALE = "en-US"
MAX_HINTS = 60

PRIVACY = "System Settings > Privacy & Security"


def _has_usage_text() -> bool:
    bundle = AVFoundation.NSBundle.mainBundle()
    return all(bundle.objectForInfoDictionaryKey_(key) for key in USAGE_KEYS)


class AppleEngine:
    def __init__(self, hints: tuple[str, ...] = ()) -> None:
        if Speech is None:
            raise SpeechError("Speech recognition isn't installed in this copy of Glitch.")
        if not _has_usage_text():
            # Asking anyway would end the process, not just fail.
            raise SpeechError(
                "Voice only works in the Glitch app, not when it's run from source. "
                "You can also choose OpenAI in Settings, under Voice."
            )
        self.on_partial: Callable[[str], None] = lambda text: None
        self.on_final: Callable[[str], None] = lambda text: None
        self.on_error: Callable[[str], None] = lambda message: None
        self._hints = hints
        self._recognizer: Any = None
        self._request: Any = None
        self._task: Any = None
        self._format: Any = None
        self._transcript = Transcript()
        self._over = False

    # ---------------------------------------------------------- permissions
    def prepare(self, ready: Callable[[], None]) -> None:
        """Ask for the two permissions if needed, then open the recogniser."""

        def heard_back(granted: bool) -> None:
            if not granted:
                self._fail(f"Let me use the microphone in {PRIVACY} > Microphone.")
            elif not self._over:
                try:
                    self._open()
                except SpeechError as exc:
                    self._fail(str(exc))
                else:
                    ready()

        def authorised(status: int) -> None:
            if status != AUTHORIZED:
                self._fail(f"Let me use speech recognition in {PRIVACY} > Speech Recognition.")
                return
            AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                AVFoundation.AVMediaTypeAudio, heard_back
            )

        Speech.SFSpeechRecognizer.requestAuthorization_(authorised)

    def _open(self) -> None:
        recognizer = self._find_recognizer()
        request = Speech.SFSpeechAudioBufferRecognitionRequest.alloc().init()
        request.setRequiresOnDeviceRecognition_(True)
        request.setShouldReportPartialResults_(True)
        if hasattr(request, "setAddsPunctuation_"):
            request.setAddsPunctuation_(True)
        if self._hints:
            request.setContextualStrings_(list(self._hints[:MAX_HINTS]))
        self._recognizer, self._request = recognizer, request
        self._task = recognizer.recognitionTaskWithRequest_resultHandler_(
            request, self._on_result
        )

    @staticmethod
    def _find_recognizer() -> Any:
        """The user's own language if this Mac can run it, else English."""
        own = Speech.SFSpeechRecognizer.alloc().init()
        english = Speech.SFSpeechRecognizer.alloc().initWithLocale_(
            AVFoundation.NSLocale.localeWithLocaleIdentifier_(FALLBACK_LOCALE)
        )
        for recognizer in (own, english):
            if (
                recognizer is not None
                and recognizer.isAvailable()
                and recognizer.supportsOnDeviceRecognition()
            ):
                return recognizer
        raise SpeechError(
            "Turn on Dictation in System Settings > Keyboard, so your language "
            "can be recognised on this Mac."
        )

    # ---------------------------------------------------------------- audio
    def feed(self, samples: array, rate: int) -> None:
        if self._request is None or self._over:
            return
        if self._format is None:
            self._format = AVFoundation.AVAudioFormat.alloc()
            self._format = self._format.initWithCommonFormat_sampleRate_channels_interleaved_(
                AVFoundation.AVAudioPCMFormatInt16, float(rate), 1, False
            )
        buffer = AVFoundation.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(
            self._format, len(samples)
        )
        buffer.setFrameLength_(len(samples))
        buffer.int16ChannelData()[0][0 : len(samples)] = samples
        self._request.appendAudioPCMBuffer_(buffer)

    def finish(self, heard: bool) -> None:
        if self._request is not None:
            self._request.endAudio()

    def cancel(self) -> None:
        self._over = True
        if self._task is not None:
            self._task.cancel()
        self._task = self._request = None

    # -------------------------------------------------------------- results
    def _on_result(self, result: Any, error: Any) -> None:
        if self._over:
            return
        if result is not None:
            text = self._transcript.update(
                str(result.bestTranscription().formattedString()),
                segment_done=result.speechRecognitionMetadata() is not None,
            )
            if result.isFinal():
                self._over = True
                self.on_final(text)
                return
            self.on_partial(text)
        if error is not None:
            log.info("Recognition ended: %s %s", error.domain(), error.code())
            self._over = True
            # Silence is reported as an error too, and so is stopping after
            # the last word; whatever was understood still counts.
            self.on_final(self._transcript.text)

    def _fail(self, message: str) -> None:
        if not self._over:
            self._over = True
            self.on_error(message)
