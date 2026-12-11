"""The whole app reacting to work: the card, the face, the menu, the manners."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from core import application
from core.awareness.sensors import Sensor
from core.awareness.signals import Snapshot
from core.persistence import credentials
from core.persistence.config import ConfigManager
from core.persistence.database import Database
from core.pet.state import PetState
from core.whtai.models import Identity, Job, Member
from core.whtai.rules import Alert
from core.whtai.service import CONNECTED

ALERT = Alert(
    "reminder", "Hello?!", "Ship it", "Due today", "angry",
    actions=(("Start", "start"), ("Got it", "ack"), ("Later", "later")), job_id=5,
)


class Desk(Sensor):
    idle, fullscreen = 0.0, False

    def snapshot(self) -> Snapshot:
        return Snapshot(idle_seconds=self.idle, fullscreen=self.fullscreen)


@pytest.fixture()
def app(qt_gui_app, tmp_path, monkeypatch):
    for name in ("get_whtai_key", "get_api_key"):
        monkeypatch.setattr(credentials, name, lambda: None)
    monkeypatch.setattr("core.ai.brain.get_api_key", lambda: None)
    monkeypatch.setattr(application, "DATA_DIR", tmp_path)
    monkeypatch.setattr(application, "Database", lambda: Database(tmp_path / "g.db"))
    monkeypatch.setattr(qt_gui_app, "quit", lambda: None)
    glitch = application.GlitchApplication(qt_gui_app, ConfigManager(tmp_path / "c.json"))
    glitch.awareness.sensor = Desk()
    glitch.window.show()
    work = glitch.work
    work.identity = Identity("Asha", frozenset({"jobs:write", "time:write"}))
    work.member, work.connection = Member(7, "Asha"), CONNECTED
    work.jobs = [Job(5, "Ship it & smile"), Job(6, "Rest")]
    yield glitch
    glitch.shutdown()


def advance(app, seconds: float) -> None:
    for _ in range(int(seconds * 10)):
        app.pet.update(0.1)


def test_an_ignored_task_makes_glitch_visibly_angry_for_a_while(app):
    app.work_presenter.present(ALERT)
    assert app.card.isVisible() and app.pet.animation.current == "angry"
    advance(app, 4)
    assert app.pet.state is PetState.REACTING and app.pet.animation.current == "angry"
    advance(app, 4)
    assert app.pet.state is PetState.IDLE


def test_a_new_emote_replaces_the_one_playing(app):
    app.pet.emote("angry", 5)
    app.pet.emote("excited", 2)
    assert app.pet.animation.current == "excited"


def test_a_looping_emote_still_ends(app):
    app.pet.emote("think", 2)
    advance(app, 3)
    assert app.pet.state is PetState.IDLE


def test_the_card_holds_glitch_still_and_keeps_its_buttons_inside(app):
    app.work_presenter.present(ALERT)
    app._advance()
    assert app.pet.hold_still
    body = app.card._body_rect()
    assert len(app.card._buttons) == 3
    for button in app.card._buttons:
        assert body.contains(button.geometry())
    app.card.dismiss()
    app._advance()
    assert not app.pet.hold_still


def test_pressing_a_button_answers_once(app, monkeypatch):
    pressed = []
    app.card._on_action = lambda name, job: pressed.append((name, job))
    app.work_presenter.present(ALERT)
    start = app.card._buttons[0]
    QTest.mouseClick(start, Qt.LeftButton)
    start.click()
    assert pressed == [("start", 5)] and not app.card.isVisible()


def test_manners(app):
    gate = app.work_presenter.gate
    assert gate() == "open"
    app.awareness.sensor.idle = 600
    assert gate() == "away"
    app.awareness.sensor.idle = 0
    app.bubble.show_text("hm")
    assert gate() == "busy"
    app.bubble.dismiss()
    app.set_quiet_for(10)
    assert gate() == "quiet"


def test_behind_a_full_screen_app_it_is_a_notification(app, monkeypatch):
    shown = []
    monkeypatch.setattr(app.tray, "notify", lambda *args: shown.append(args))
    app.awareness.sensor.fullscreen = True
    app.work_presenter.present(ALERT)
    assert len(shown) == 1 and not app.card.isVisible()


def test_work_talk_stays_out_of_what_the_model_is_sent(app):
    app.send_message("what are my tasks?")
    assert "Ship it" in app.bubble.text
    assert app.conversation.context() == []


def test_a_message_that_is_not_about_work_goes_on_as_before(app):
    app.send_message("remind me in 20 minutes to stretch")
    assert len(app.reminders.pending()) == 1


def test_the_work_menu(app, qt_gui_app):
    menu = app.tray.work_menu
    app.work.changed.emit()
    qt_gui_app.processEvents()
    labels = [action.text() for action in menu.actions()]
    assert menu.menuAction().isVisible()
    assert {"Clock In", "Ship it && smile", "Rest", "Refresh"} <= set(labels)
    app.work.remove_key()
    qt_gui_app.processEvents()
    assert not menu.menuAction().isVisible()


def test_settings_show_the_connection(app):
    app.open_settings()
    window = app.settings_window
    assert "Connected as Asha" in window.whtai_status.text()
    app.work.team = [Member(7, "Asha"), Member(8, "Ravi", "Dev")]
    app.work.changed.emit()
    assert window.whtai_member.findText("Ravi (Dev)") == 2
    assert app.config.get("whtai_member_id") == 0


def test_glitch_listens_while_you_talk(app):
    app._on_voice_state("listening")
    advance(app, 12)
    assert app.pet.state is PetState.LISTENING
    app._on_voice_state("idle")
    assert app.pet.state is PetState.IDLE
