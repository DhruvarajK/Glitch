"""Wires every subsystem together and owns the runtime loop."""
from __future__ import annotations

import json
import random
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from core.ai.brain import AIBrain
from core.ai.conversation import ConversationManager
from core.ai.memory import MemoryManager
from core.ai.models import AIResponse, animation_for
from core.ai.prompts import OFFLINE_REPLIES, PromptContext
from core.animation.registry import AnimationRegistry
from core.awareness.monitor import EnvironmentMonitor
from core.awareness.triggers import Reaction
from core.events.bus import EventBus
from core.events.events import EventType
from core.persistence.config import ConfigManager
from core.persistence.database import Database
from core.pet.controller import PetController
from core.pet.state import PetState
from core.screen.desktop_windows import create_platform_source
from core.screen.manager import ScreenManager
from core.tools import intents
from core.tools.activity import SPOKEN, ActivityTracker
from core.tools.launcher import AppLauncher
from core.tools.reminders import ReminderService
from core.tools.runner import ToolResult, ToolRunner
from core.utils import macos
from core.utils.constants import APP_NAME, BASE_PET_HEIGHT, DATA_DIR
from core.utils.logger import get_logger
from core.utils.sounds import SoundPlayer
from core.utils.timers import Clock
from core.voice.dictation import IDLE, Dictation
from core.voice.engines import create_engine, engine_name
from core.whtai.presenter import WorkPresenter
from core.whtai.service import WorkService
from ui.chat_bubble import ChatBubble
from ui.pet_window import PetWindow
from ui.settings_window import SettingsWindow
from ui.task_card import TaskCard
from ui.tray import TrayController
from ui.widgets.chat_input import ChatInput

log = get_logger("app")

# ~30 Hz, used only while Glitch is moving. Animations top out at 16 fps, so a
# faster tick would only burn wakeups without changing what the user sees.
TICK_INTERVAL_MS = 33
# Standing still, the next tick waits for the next animation frame. The cap
# keeps the behaviour engine responsive, and stays below Clock's max delta so
# no time is lost.
MAX_STILL_INTERVAL_MS = 240
# Covered by another window, on another space, or with the display off.
UNSEEN_INTERVAL_MS = 1000
PERSIST_INTERVAL_MS = 60_000

# Stands in for the user's turn when Glitch speaks first. The situation goes
# in too: without it the transcript is a column of identical lines, and the
# model starts talking about how chatty it is instead of what it noticed.
UNPROMPTED_MESSAGE = "(you spoke first, unprompted)"


def unprompted_message(situation: str | None) -> str:
    return f"(you spoke first, unprompted: {situation})" if situation else UNPROMPTED_MESSAGE


class GlitchApplication:
    """Owns the object graph and the tick that drives it."""

    def __init__(self, qt_app: QApplication, config: ConfigManager | None = None) -> None:
        self.qt_app = qt_app
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        self.config = config or ConfigManager()
        self.bus = EventBus()
        self.screens = ScreenManager()
        self.database = Database()

        scale = float(self.config.get("pet_scale"))
        self.registry = AnimationRegistry(
            target_height=int(BASE_PET_HEIGHT * scale),
            # Retina displays have twice the pixels; without this the sprites
            # are stretched to fill them and look soft.
            pixel_ratio=qt_app.devicePixelRatio() if macos.IS_MACOS else 1.0,
        )
        self.registry.preload(["idle", "walk"])

        self.platforms = create_platform_source(self.screens)
        self.pet = PetController(
            self.config, self.registry, self.screens, self.bus, platforms=self.platforms
        )

        self.memory = MemoryManager(self.database)
        self.sounds = SoundPlayer(self.config)
        self.conversation = ConversationManager(self.config, self.database)
        self.brain = AIBrain(self.config, self.conversation, self.database)
        self._active_request: str | None = None
        # The clip already started from the streamed emotion, so the finished
        # response does not restart it a second time.
        self._previewed_animation: str | None = None
        self._connect_brain()

        self.activity = ActivityTracker(self.database)
        self.reminders = ReminderService(self.database, on_due=self._on_reminder_due)
        self.tools = ToolRunner(
            self.reminders,
            AppLauncher(self.config),
            self.activity,
            on_quiet=self.set_quiet_for,
        )
        self._quiet_until = 0.0
        self.work = WorkService(self.config, self.database)
        self.dictation = Dictation(
            lambda: create_engine(self.config, self.database, self._voice_hints()),
            lambda: engine_name(self.config),
        )
        self.dictation.state_changed.connect(self._on_voice_state)
        self.dictation.failed.connect(self._on_voice_failed)

        self.window = PetWindow(always_on_top=bool(self.config.get("always_on_top")))
        self.window.set_click_through(bool(self.config.get("click_through")))
        self.bubble = ChatBubble()
        self.bubble.on_layout = self._place_bubble
        self.card = TaskCard(self.work.perform)
        self.card.on_layout = self._place_bubble
        self.chat_input = ChatInput(
            self.send_message,
            self.dictation,
            auto_send=lambda: bool(self.config.get("voice_auto_send")),
        )
        self.settings_window: SettingsWindow | None = None
        self._connect_window()

        self.awareness = EnvironmentMonitor(
            self.config,
            self.bus,
            on_reaction=self.perform_reaction,
            suppressed=self._awareness_suppressed,
        )

        self.work_presenter = WorkPresenter(self, self.work)

        self.tray = TrayController(self.config, self.work)
        self.tray.on_exit = self.shutdown
        self.tray.on_toggle_visibility = self.set_pet_visible
        self.tray.on_pause_movement = self.pet.pause_movement
        self.tray.on_wake = self.pet.wake
        self.tray.on_react_now = self.react_now
        self.tray.on_chat = self.open_chat
        self.tray.on_speak = self.open_voice_chat
        self.tray.on_settings = self.open_settings

        self.bus.subscribe(
            EventType.PET_WENT_TO_SLEEP,
            lambda e: (self.tray.set_pet_asleep(True), self.sounds.play("sleep")),
        )
        self.bus.subscribe(
            EventType.PET_WOKE_UP,
            lambda e: (self.tray.set_pet_asleep(False), self.sounds.play("wake")),
        )
        self.bus.subscribe(EventType.ENV_APP_FOCUSED, self._on_app_focused)
        self.bus.subscribe(EventType.USER_CLICKED, lambda e: self.sounds.play("click"))
        self.bus.subscribe(EventType.USER_DRAG_STARTED, lambda e: self.sounds.play("drag"))
        self.bus.subscribe(EventType.USER_DRAG_ENDED, lambda e: self.sounds.play("drop"))
        self.config.on_change(self._on_config_changed)

        self._clock = Clock()
        # Single-shot: each tick decides how long the next one can wait.
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._tick)
        self._shut_down = False
        # Logging out, or quitting from outside the tray, must save state too.
        qt_app.aboutToQuit.connect(self.shutdown)
        for event in (
            EventType.PET_STATE_CHANGED,
            EventType.USER_DRAG_STARTED,
            EventType.CONFIG_CHANGED,
        ):
            self.bus.subscribe(event, lambda e: self._tick_soon())
        self._persist_timer = QTimer()
        self._persist_timer.timeout.connect(self._persist_state)

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._restore_emotion()
        self.pet.enter_state(PetState.WAKING, force=True)
        self.window.render_frame(
            self.pet.animation.current_pixmap(), self.pet.x, self.pet.y
        )
        self.window.show()
        self.tray.show()
        self._clock.reset()
        self._schedule_tick(TICK_INTERVAL_MS)
        self._persist_timer.start(PERSIST_INTERVAL_MS)
        self.awareness.start()
        self.reminders.start()
        self.work.start()
        # Anything that came due while Glitch was closed is delivered now.
        QTimer.singleShot(3000, self.reminders.check)
        QTimer.singleShot(1500, self._first_launch)
        log.info("%s started", APP_NAME)

    def _first_launch(self) -> None:
        """Introduce Glitch once, then never again."""
        if self.config.get("onboarded"):
            return
        self.config.set("onboarded", True)
        self.pet.react("happy")
        self.bubble.show_text(
            "Hi, I'm Glitch. Double-click me to talk. "
            "Add an API key in Settings if you want me to answer."
        )
        self.tray.notify(
            APP_NAME, "Glitch is running. Right-click the tray icon for settings."
        )

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        log.info("Shutting down")
        self._timer.stop()
        self._persist_timer.stop()
        self.bus.emit(EventType.APP_SHUTDOWN)
        self.dictation.cancel()
        self.awareness.stop()
        self.reminders.stop()
        self.work.stop()
        self.activity.flush()
        self.brain.shutdown()
        self._persist_state()
        self.pet.remember_position()
        self.config.save()
        self.database.close()
        self.tray.hide()
        self.bubble.close()
        self.card.close()
        self.chat_input.close()
        if self.settings_window is not None:
            self.settings_window.close()
        self.window.close()
        self.qt_app.quit()

    def set_pet_visible(self, visible: bool) -> None:
        if visible:
            self.window.show()
            self._clock.reset()
            if not self._timer.isActive():
                self._schedule_tick(TICK_INTERVAL_MS)
        else:
            self.window.hide()
            self.bubble.dismiss()
            self.card.dismiss()
            self._timer.stop()  # nothing to animate while hidden
        self.tray.set_pet_visible(visible)

    # ----------------------------------------------------------------- tick
    def _next_interval(self) -> int:
        """Milliseconds until something on screen could change."""
        if not self.window.exposed:
            return UNSEEN_INTERVAL_MS
        if self.pet.in_motion:
            return TICK_INTERVAL_MS
        remaining = self.pet.animation.seconds_to_next_frame()
        if remaining is None:
            return MAX_STILL_INTERVAL_MS
        # Coarse timers may fire 5% early, and a tick just before the frame is
        # due is wasted, so aim slightly late. The animation makes up the time.
        return max(
            TICK_INTERVAL_MS, min(int(remaining * 1060) + 1, MAX_STILL_INTERVAL_MS)
        )

    def _schedule_tick(self, interval: int) -> None:
        # A coarse timer lets the system batch wakeups; motion needs a precise one.
        self._timer.setTimerType(
            Qt.PreciseTimer if interval <= TICK_INTERVAL_MS else Qt.CoarseTimer
        )
        self._timer.start(interval)

    def _tick_soon(self) -> None:
        """Cut a long wait short because something has just happened."""
        if self._timer.isActive() and self._timer.remainingTime() > TICK_INTERVAL_MS:
            self._schedule_tick(TICK_INTERVAL_MS)

    def _tick(self) -> None:
        try:
            self._advance()
        finally:
            # One bad frame must not stop the ones after it.
            if not self._shut_down and self.window.isVisible():
                self._schedule_tick(self._next_interval())

    def _advance(self) -> None:
        dt = self._clock.tick()
        self.pet.hold_still = self.card.isVisible()
        self.pet.update(dt)
        self.window.render_frame(
            self.pet.animation.current_pixmap(), self.pet.x, self.pet.y
        )
        if self.bubble.isVisible() or self.card.isVisible():
            self._place_bubble()

    def _place_bubble(self) -> None:
        """Keep whatever Glitch is saying next to Glitch."""
        for bubble in (self.bubble, self.card):
            if bubble.text:
                self._place(bubble)

    def _place(self, bubble: ChatBubble) -> None:
        screen = self.screens.screen_at(
            self.pet.x + self.pet.width / 2, self.pet.y + self.pet.height / 2
        )
        bubble.follow(
            self.pet.x,
            self.pet.y,
            self.pet.width,
            self.pet.height,
            screen.left,
            screen.right,
            screen.top,
            screen.bottom,
        )

    # ----------------------------------------------------------- persistence
    def _persist_state(self) -> None:
        self.activity.flush()
        if self.database.available:
            self.database.save_emotion(json.dumps(self.pet.emotion.state.as_dict()))

    def _restore_emotion(self) -> None:
        if not self.database.available:
            return
        raw = self.database.load_emotion()
        if not raw:
            return
        try:
            for name, value in json.loads(raw).items():
                self.pet.emotion.set_trait(name, float(value))
            log.info("Restored emotional state")
        except (ValueError, TypeError, AttributeError):
            log.warning("Stored emotional state was unreadable; starting fresh")

    # ------------------------------------------------------------------ chat
    def open_chat(self) -> None:
        if self.pet.state is PetState.SLEEPING:
            self.pet.wake()
        screen = self.screens.screen_at(self.pet.x + self.pet.width / 2, self.pet.y)
        self.chat_input.open_near(
            int(self.pet.x + self.pet.width / 2),
            int(min(self.pet.y + self.pet.height + 4, screen.bottom - 52)),
            int(screen.left),
            int(screen.right),
        )

    def open_voice_chat(self) -> None:
        """Open the prompt already listening."""
        self.open_chat()
        if not self.dictation.active:
            self.chat_input.toggle_dictation()

    def _voice_hints(self) -> tuple[str, ...]:
        """Names the recogniser would otherwise mishear. They are only ever
        given to the one running on this computer."""
        return (APP_NAME, "whtai", *(job.title for job in self.work.jobs[:40]))

    def _on_voice_state(self, state: str) -> None:
        if state != IDLE:
            self.bubble.dismiss()
            self.card.dismiss()
            self.pet.enter_state(PetState.LISTENING, force=True)
        elif self.pet.state is PetState.LISTENING:
            self.pet.enter_state(PetState.IDLE, force=True)

    def _on_voice_failed(self, message: str) -> None:
        self.bubble.show_text(message)
        self.pet.react("confused")

    def send_message(self, text: str) -> None:
        self.bus.emit(EventType.USER_MESSAGE, message=text)
        self.pet.emotion.apply("talked_to")
        self.card.dismiss()

        # Work comes first: "start the next task" must not be read as a
        # request to open an app called "the next task".
        if self.work_presenter.ask(text):
            return

        # "Remember that ..." is handled locally: explicit, instant, no API call.
        acknowledgement = self.memory.capture(text)
        if acknowledgement is not None:
            self._say_locally(text, acknowledgement, "happy")
            return

        # So is every instruction: reminders, opening an approved app, quiet
        # mode and the day's activity all resolve without a request.
        call = intents.parse(text)
        if call is not None:
            result = self.tools.run(call)
            if result is not None:
                if result.emotion:
                    self.pet.emotion.adjust(result.emotion)
                self._say_locally(text, result.message, result.animation)
                self.bus.emit(
                    EventType.TOOL_PERFORMED, tool=call.name, message=result.message
                )
                return

        if not self.brain.available:
            self.bubble.show_text(random.choice(OFFLINE_REPLIES))
            self.pet.react("confused")
            return

        context = PromptContext(
            state=self.pet.state.value,
            emotion=self.pet.emotion.state,
            mood=self.pet.emotion.mood(),
            last_interaction="sent you a message",
            memories=self.memory.recall(),
            activity=self.activity.summary(),
            focus=self._focus_phrase(),
        )
        self._active_request = self.brain.ask(text, context)

    def _say_locally(self, asked: str, reply: str, animation: str) -> None:
        """Answer without the brain, keeping the transcript honest about it."""
        self.conversation.add_user_message(asked)
        self.conversation.add_assistant_message(reply)
        self.bubble.show_text(reply)
        self.pet.react(animation)

    # ----------------------------------------------------------------- tools
    def _on_reminder_due(self, reminder) -> None:
        if self.pet.state is PetState.SLEEPING:
            self.pet.wake()
        if not self.window.isVisible():
            # Hidden, so the bubble would go unseen; use the tray instead.
            self.tray.notify(APP_NAME, reminder.text)
            return
        self.card.dismiss()
        self.bubble.show_text(f"Reminder: {reminder.text}")
        self.pet.react("amazed")
        self.sounds.play("react")
        self.bus.emit(EventType.REMINDER_FIRED, text=reminder.text)

    def set_quiet_for(self, minutes: float) -> None:
        """Mute unprompted remarks for a while. Chat still works."""
        self._quiet_until = time.monotonic() + max(0.0, minutes) * 60.0
        log.info("Quiet for %.0f minutes", minutes)

    @property
    def quiet(self) -> bool:
        return time.monotonic() < self._quiet_until

    def _on_app_focused(self, event) -> None:
        self.activity.observe(event.get("category"), time.monotonic())

    def _connect_brain(self) -> None:
        self.brain.request_started.connect(self._on_ai_started)
        self.brain.emotion_previewed.connect(self._on_ai_emotion)
        self.brain.token_received.connect(self._on_ai_token)
        self.brain.response_received.connect(self._on_ai_response)
        self.brain.request_failed.connect(self._on_ai_failed)
        self.brain.request_cancelled.connect(
            lambda request_id: self.bus.emit(
                EventType.AI_REQUEST_CANCELLED, id=request_id
            )
        )

    def _is_current(self, request_id: str) -> bool:
        """Ignore anything arriving from a request that has been superseded."""
        return self._active_request is None or request_id == self._active_request

    def _on_ai_started(self, request_id: str) -> None:
        self._active_request = request_id
        self._previewed_animation = None
        self.bus.emit(EventType.AI_REQUEST_STARTED, id=request_id)
        self.pet.enter_state(PetState.THINKING, force=True)

    def _on_ai_emotion(
        self, request_id: str, emotion: str, intensity: float, action: str
    ) -> None:
        """React the moment the feeling is known, well before the line ends."""
        if not self._is_current(request_id) or action == "sleep":
            return
        self._previewed_animation = animation_for(emotion, action)
        self.pet.react(self._previewed_animation)

    def _on_ai_token(self, request_id: str, text: str) -> None:
        if not self._is_current(request_id):
            return
        # Let a reaction already playing finish; falling back to the talking
        # loop once it has is nicer than cutting it off mid-clip.
        if self.pet.state not in (PetState.TALKING, PetState.REACTING):
            self.pet.enter_state(PetState.TALKING, force=True)
        self.bubble.hold(text)
        self.bus.emit(EventType.AI_TOKEN_RECEIVED, id=request_id)

    def _on_ai_response(self, request_id: str, response: AIResponse) -> None:
        if not self._is_current(request_id):
            return
        self._active_request = None
        self.bubble.show_text(response.message)
        self.sounds.play("talk")
        self.pet.emotion.adjust(response.emotion_deltas())
        animation = response.animation()
        previewed, self._previewed_animation = self._previewed_animation, None
        if response.action == "sleep":
            self.pet.sleep()
        elif animation != previewed:
            # Only if the stream did not already get there first.
            self.pet.react(animation)
        self.bus.emit(
            EventType.AI_RESPONSE_RECEIVED, id=request_id, emotion=response.emotion
        )

    def _on_ai_failed(self, request_id: str, kind: str, message: str) -> None:
        if not self._is_current(request_id):
            return
        self._active_request = None
        self._previewed_animation = None
        self.bubble.show_text(message)
        self.pet.react("confused")
        self.bus.emit(EventType.AI_REQUEST_FAILED, id=request_id, kind=kind)

    @property
    def conversing(self) -> bool:
        """True while the user is being listened to or answered."""
        return (
            self._active_request is not None
            or self.brain.busy
            or self.dictation.active
        )

    # ------------------------------------------------------------- awareness
    def _awareness_suppressed(self) -> bool:
        """True when an unprompted reaction would be unwelcome right now."""
        return (
            self.quiet
            or not self.window.isVisible()
            or self.pet.state is PetState.SLEEPING
            or self.pet.dragging
            or self.bubble.isVisible()          # still saying something else
            or self.card.isVisible()
            or self.chat_input.isVisible()      # the user is mid-sentence
            or self.conversing
        )

    def _focus_phrase(self) -> str | None:
        """What the user is in front of, as it reads in a sentence."""
        return self.activity.current() or SPOKEN.get(
            self.awareness.current_category or ""
        )

    def react_now(self) -> None:
        """Tray-requested reaction: react to the desktop as it is right now."""
        if self.pet.state is PetState.SLEEPING:
            self.pet.wake()
        self.bubble.dismiss()
        if self.awareness.react_now() is None:
            self.bubble.show_text("Nothing worth commenting on right now.")
            self.pet.react("confused")

    def perform_reaction(self, reaction: Reaction) -> None:
        """Act on something Glitch noticed, without the user asking."""
        if reaction.emotion:
            self.pet.emotion.adjust(reaction.emotion)

        if reaction.situation and self.brain.available:
            self._ask_unprompted(reaction)
            return

        if reaction.animation:
            self.pet.react(reaction.animation)
        if reaction.line:
            self.bubble.show_text(reaction.line)
            self.bus.emit(
                EventType.PET_SPOKE_UNPROMPTED,
                trigger=reaction.trigger,
                source="local",
            )

    def _ask_unprompted(self, reaction: Reaction) -> None:
        """Let the brain write the line. The situation carries no window title."""
        context = PromptContext(
            state=self.pet.state.value,
            emotion=self.pet.emotion.state,
            mood=self.pet.emotion.mood(),
            memories=self.memory.recall(),
            activity=self.activity.summary(),
            focus=self._focus_phrase(),
            situation=reaction.situation,
        )
        request_id = self.brain.ask(unprompted_message(reaction.situation), context)
        if request_id is None:
            # The brain declined, so fall back to whatever was local.
            if reaction.animation:
                self.pet.react(reaction.animation)
            if reaction.line:
                self.bubble.show_text(reaction.line)
            return
        self.bus.emit(
            EventType.PET_SPOKE_UNPROMPTED, trigger=reaction.trigger, source="ai"
        )

    # -------------------------------------------------------------- settings
    def open_settings(self) -> None:
        if self.settings_window is None:
            self.settings_window = SettingsWindow(
                self.config,
                self.database,
                on_clear_memory=self._clear_memory,
                reminders=self.reminders,
                work=self.work,
            )
        macos.take_focus()
        self.settings_window.show()
        self.settings_window.raise_()
        self.settings_window.activateWindow()

    def _clear_memory(self) -> None:
        self.conversation.clear()
        self.memory.clear()

    # ----------------------------------------------------------- connections
    def _connect_window(self) -> None:
        self.window.on_press = lambda pos: self.pet.begin_drag(pos.x(), pos.y())
        self.window.on_move = lambda pos: self.pet.drag_to(pos.x(), pos.y())
        self.window.on_release = self._on_release
        self.window.on_exposed = self._tick_soon
        self.window.on_double_click = self._on_double_click
        self.window.on_context_menu = lambda pos: self.tray.menu.popup(pos)

    def _on_release(self, pos) -> None:
        # A press that never moved is a click; the interaction layer decides
        # how Glitch feels about it.
        if not self.pet.end_drag():
            self.bus.emit(EventType.USER_CLICKED)

    def _on_double_click(self, pos) -> None:
        self.bus.emit(EventType.USER_DOUBLE_CLICKED)
        self.open_chat()

    def _on_config_changed(self, key: str, value: object) -> None:
        if key == "always_on_top":
            self.window.set_always_on_top(bool(value))
        elif key == "click_through":
            self.window.set_click_through(bool(value))
        elif key == "ai_enabled" and not value:
            self.brain.cancel()
        elif key == "sounds_enabled":
            self.sounds.set_enabled(bool(value))
        elif key == "sound_volume":
            self.sounds.set_volume(float(value))
        self.bus.emit(EventType.CONFIG_CHANGED, key=key, value=value)
