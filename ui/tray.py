"""System tray icon and menu.

The tray stays usable when Glitch is hidden, so it is the reliable way back to
the pet and to the exit command.
"""
from __future__ import annotations

import sys
from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from core.persistence.config import ConfigManager
from core.utils import macos
from core.utils.constants import APP_NAME, ICONS_DIR
from core.utils.logger import get_logger
from core.whtai import rules
from core.whtai.service import CONNECTED, WorkService

log = get_logger("tray")

MAX_TASKS = 6
MAX_TITLE = 48


class TrayController:
    """Builds the tray menu and reflects live configuration state."""

    def __init__(self, config: ConfigManager, work: WorkService | None = None) -> None:
        self.config = config
        self.work = work
        self.on_chat: Callable[[], None] | None = None
        self.on_speak: Callable[[], None] | None = None
        self.on_settings: Callable[[], None] | None = None
        self.on_toggle_visibility: Callable[[bool], None] | None = None
        self.on_pause_movement: Callable[[bool], None] | None = None
        self.on_wake: Callable[[], None] | None = None
        self.on_react_now: Callable[[], None] | None = None
        self.on_exit: Callable[[], None] | None = None

        self._app_icon = QIcon(str(ICONS_DIR / "glitch.png"))
        self.tray = QSystemTrayIcon(self._tray_icon())
        self.tray.setToolTip(APP_NAME)

        self.menu = QMenu()
        self._build_menu()
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._on_activated)

    def _tray_icon(self) -> QIcon:
        if not macos.IS_MACOS:
            return self._app_icon
        icon = QIcon(str(ICONS_DIR / "menubar.png"))
        icon.setIsMask(True)  # macOS picks black or white to suit the menu bar
        return icon

    # ----------------------------------------------------------------- menu
    def _build_menu(self) -> None:
        header = self.menu.addAction(APP_NAME)
        header.setEnabled(False)
        self.menu.addSeparator()

        action_chat = QAction("Chat", self.menu)
        action_chat.triggered.connect(lambda: self.on_chat and self.on_chat())
        self.menu.addAction(action_chat)

        action_speak = QAction("Talk to Glitch", self.menu)
        action_speak.triggered.connect(lambda: self.on_speak and self.on_speak())
        self.menu.addAction(action_speak)

        self.work_menu = self.menu.addMenu("Work")
        self.work_menu.menuAction().setVisible(False)
        if self.work is not None:
            # Rebuilding deletes the items, and the change may well come from
            # one being clicked, so it waits until that click is over.
            self._work_refresh = QTimer(self.menu)
            self._work_refresh.setSingleShot(True)
            self._work_refresh.setInterval(0)
            self._work_refresh.timeout.connect(self._build_work_menu)
            self.work.changed.connect(self._work_refresh.start)
            # Deadlines and hours move on even when nothing else has changed.
            self.work_menu.aboutToShow.connect(self._build_work_menu)

        action_react = QAction("React to What I'm Doing", self.menu)
        action_react.triggered.connect(
            lambda: self.on_react_now and self.on_react_now()
        )
        self.menu.addAction(action_react)

        self.action_pause = QAction("Pause Movement", self.menu, checkable=True)
        self.action_pause.toggled.connect(
            lambda checked: self.on_pause_movement and self.on_pause_movement(checked)
        )
        self.menu.addAction(self.action_pause)

        self.action_wake = QAction("Wake Up", self.menu)
        self.action_wake.triggered.connect(lambda: self.on_wake and self.on_wake())
        self.action_wake.setEnabled(False)
        self.menu.addAction(self.action_wake)

        self.menu.addSeparator()

        self.action_show = QAction("Hide Glitch", self.menu)
        self.action_show.triggered.connect(self._toggle_visibility)
        self.menu.addAction(self.action_show)

        self.menu.addSeparator()

        self.action_on_top = QAction("Always on Top", self.menu, checkable=True)
        self.action_on_top.setChecked(bool(self.config.get("always_on_top")))
        self.action_on_top.toggled.connect(
            lambda checked: self.config.set("always_on_top", checked)
        )
        self.menu.addAction(self.action_on_top)

        self.action_click_through = QAction("Click Through", self.menu, checkable=True)
        self.action_click_through.setChecked(bool(self.config.get("click_through")))
        self.action_click_through.toggled.connect(
            lambda checked: self.config.set("click_through", checked)
        )
        self.menu.addAction(self.action_click_through)

        self.menu.addSeparator()

        action_settings = QAction("Settings...", self.menu)
        action_settings.triggered.connect(lambda: self.on_settings and self.on_settings())
        self.menu.addAction(action_settings)

        self.menu.addSeparator()

        action_exit = QAction("Exit", self.menu)
        action_exit.triggered.connect(lambda: self.on_exit and self.on_exit())
        self.menu.addAction(action_exit)

    # ----------------------------------------------------------------- work
    def _build_work_menu(self) -> None:
        """Today's tasks and the clock. Shown only while whtai is connected."""
        work, menu = self.work, self.work_menu
        if work is None:
            return
        menu.menuAction().setVisible(work.connection == CONNECTED)
        if work.connection != CONNECTED:
            return
        menu.clear()
        state, now = work.state, work.now()
        clock = state.clock

        def add(label: str, command: str, job_id: int | None = None) -> None:
            action = menu.addAction(label)
            action.setEnabled(not work.busy)
            action.triggered.connect(lambda: work.perform(command, job_id))

        def note(label: str) -> None:
            menu.addAction(label).setEnabled(False)

        worked = rules.duration(clock.worked(now.timestamp()))
        note(
            {"working": f"Clocked in, {worked} today", "break": "On break"}.get(
                clock.state, "Not clocked in"
            )
        )
        if work.can_clock:
            if clock.state == "working":
                add("Take a Break", "start_break")
            elif clock.state == "break":
                add("End Break", "end_break")
            if clock.state == "off":
                add("Clock In", "clock_in")
            else:
                add("Clock Out", "clock_out")

        if state.timer is not None:
            menu.addSeparator()
            note(f"On it: {self._short(state.timer.title)}")
            add("Pause Task", "pause")
            if work.can_edit:
                add("Mark Done", "done")

        menu.addSeparator()
        ahead = work.up_next()
        note("Start a task" if ahead else "No tasks waiting")
        for job in ahead[:MAX_TASKS]:
            label = rules.deadline_label(job.deadline, now)
            add(self._short(job.title) + (f"  ({label})" if label else ""), "start", job.id)
        if state.pending:
            add("Got It, Stop Reminding Me", "ack")
        menu.addSeparator()
        add("Refresh", "refresh")

    @staticmethod
    def _short(title: str) -> str:
        title = title if len(title) <= MAX_TITLE else title[: MAX_TITLE - 1].rstrip() + "…"
        return title.replace("&", "&&")  # a single one would become a shortcut

    # ------------------------------------------------------------- controls
    def show(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("System tray unavailable; Glitch runs without a tray icon")
            return
        self.tray.show()

    def hide(self) -> None:
        self.tray.hide()

    def notify(self, title: str, message: str) -> None:
        if self.tray.isVisible():
            self.tray.showMessage(title, message, self._app_icon, 4000)

    def set_pet_asleep(self, asleep: bool) -> None:
        self.action_wake.setEnabled(asleep)
        self.tray.setToolTip(f"{APP_NAME} - asleep" if asleep else APP_NAME)

    def set_pet_visible(self, visible: bool) -> None:
        self.action_show.setText("Hide Glitch" if visible else "Show Glitch")

    def _toggle_visibility(self) -> None:
        if self.on_toggle_visibility:
            self.on_toggle_visibility(self.action_show.text().startswith("Show"))

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if sys.platform == "darwin":
            # There, any click opens the menu and is reported here as well.
            # Acting on it would un-hide Glitch just for opening the menu.
            return
        if reason == QSystemTrayIcon.DoubleClick and self.on_chat:
            self.on_chat()
        elif reason == QSystemTrayIcon.Trigger and self.on_toggle_visibility:
            self.on_toggle_visibility(True)
