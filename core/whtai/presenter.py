"""How Glitch performs the working day.

The service decides that something is worth saying. This decides whether it is
a good moment, and turns it into a face, a sound and a card.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from core.events.events import EventType
from core.pet.state import PetState
from core.utils.constants import APP_NAME
from core.utils.logger import get_logger
from core.whtai.commands import parse
from core.whtai.rules import Alert
from core.whtai.service import WorkService

if TYPE_CHECKING:
    from core.application import GlitchApplication

log = get_logger("whtai")

# Nobody is at the desk to be told, and getting angrier would be unfair.
AWAY_SECONDS = 180.0
# Reminders are performed for longer the more they have been ignored.
EMOTE_SECONDS = {"new_task": 5.0, "reminder": 6.0, "overdue": 6.0, "deadline": 5.0}
DEFAULT_EMOTE_SECONDS = 3.5
REPLY_EMOTE_SECONDS = 2.0


class WorkPresenter:
    def __init__(self, app: "GlitchApplication", service: WorkService) -> None:
        self.app = app
        self.service = service
        service.gate = self.gate
        service.alert_raised.connect(self.present)
        service.replied.connect(self.reply)
        service.key_checked.connect(self._on_key_checked)

    def gate(self) -> str:
        """Whether something unprompted would be welcome right now."""
        app = self.app
        if app.awareness.read_now().idle_seconds >= AWAY_SECONDS:
            return "away"
        if (
            app.pet.dragging
            or app.bubble.isVisible()
            or app.card.isVisible()
            or app.chat_input.isVisible()
            or app.conversing
        ):
            return "busy"
        return "quiet" if app.quiet else "open"

    def present(self, alert: Alert) -> None:
        app = self.app
        if alert.feeling:
            app.pet.emotion.adjust(alert.feeling)
        app.bus.emit(EventType.WORK_ALERT, kind=alert.kind, animation=alert.animation)
        log.info("Work alert: %s (%s)", alert.kind, alert.animation)

        # Hidden, muted, or behind a full-screen app, where the card would go
        # unseen or unwanted: a system notification instead.
        if app.quiet or not app.window.isVisible() or app.awareness.read_now().fullscreen:
            app.tray.notify(f"{APP_NAME}: {alert.headline}", alert.title)
            return
        if app.pet.state is PetState.SLEEPING:
            app.pet.wake()
        app.bubble.dismiss()
        app.card.present(alert)
        app.pet.emote(
            alert.animation, EMOTE_SECONDS.get(alert.kind, DEFAULT_EMOTE_SECONDS)
        )
        app.sounds.play("react")

    def reply(self, line: str, animation: str) -> None:
        """The answer to something the user asked for."""
        app = self.app
        app.card.dismiss()
        if not app.window.isVisible():
            app.tray.notify(APP_NAME, line)
            return
        if app.pet.state is PetState.SLEEPING:
            app.pet.wake()
        # Deliberately not added to the conversation: that is sent to the AI
        # model, and task and client names are nobody else's business.
        app.bubble.show_text(line)
        app.pet.emote(animation, REPLY_EMOTE_SECONDS)

    def _on_key_checked(self, accepted: bool, message: str) -> None:
        if accepted:
            self.reply("whtai connected! I'll tell you when a task lands.", "excited")

    def ask(self, text: str) -> bool:
        """Try a chat message as a work instruction. False when it is not one."""
        service = self.service
        if not service.connected:
            return False
        command = parse(
            text,
            on_break=service.state.clock.state == "break",
            nagging=bool(service.state.pending),
            estimating=service.estimating is not None,
        )
        return command is not None and service.handle(command)
