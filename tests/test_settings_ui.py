"""The settings window: every section opens, and controls do what they show."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from core.persistence import credentials
from core.persistence.config import ConfigManager
from core.persistence.database import Database
from ui.glass import Slider, Spin, Switch
from ui.settings_window import SettingsWindow


@pytest.fixture()
def window(qt_gui_app, tmp_path, monkeypatch):
    monkeypatch.setattr(credentials, "get_api_key", lambda: None)
    window = SettingsWindow(
        ConfigManager(tmp_path / "c.json"), Database(tmp_path / "g.db")
    )
    window.show()
    yield window
    window.close()


def control(window, kind, name):
    return next(w for w in window.findChildren(kind) if w.accessibleName() == name)


def test_choosing_a_section_opens_its_page(window):
    assert window.sections.count() == window.pages.count() == 8
    for row in range(window.sections.count()):
        window.sections.setCurrentRow(row)
        assert window.pages.currentIndex() == row
        assert not window.pages.currentWidget().grab().isNull()


def test_a_switch_is_stored_at_once(window):
    switch = control(window, Switch, "Walk on windows")
    before = window.config.get("window_walking")
    window.sections.setCurrentRow(3)
    QTest.mouseClick(switch, Qt.LeftButton)
    assert window.config.get("window_walking") is not before


def test_a_slider_is_stored_as_a_fraction(window):
    control(window, Slider, "Sound volume").setValue(65)
    assert window.config.get("sound_volume") == pytest.approx(0.65)


def test_scrolling_past_a_number_leaves_it_alone(window, qt_gui_app):
    spin = control(window, Spin, "Movement speed")
    before = spin.value()
    window.sections.setFocus()
    middle = QPointF(spin.rect().center())
    qt_gui_app.sendEvent(spin, QWheelEvent(
        middle, spin.mapToGlobal(middle), QPoint(), QPoint(0, 120),
        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
    ))
    assert spin.value() == before


def test_declining_to_share_window_titles_turns_the_switch_back(window, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    window.titles_switch.setChecked(True)
    assert not window.titles_switch.isChecked()
    assert window.config.get("awareness_read_window_titles") is False
