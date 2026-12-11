"""A speech bubble with buttons, for work that needs an answer.

It behaves like the ordinary bubble otherwise: same shape, same placement, and
it never takes the keyboard away from what the user is typing.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QPushButton

from core.whtai.rules import Alert
from ui import theme
from ui.chat_bubble import PADDING_X, PADDING_Y, ChatBubble

VISIBLE_MS = 20_000
# Once the pointer leaves, long enough to come back to it.
LINGER_MS = 5_000
BUTTON_HEIGHT = 26
BUTTON_GAP = 6


def _rgba(colour) -> str:
    return f"rgba({colour.red()}, {colour.green()}, {colour.blue()}, {colour.alpha()})"


class TaskCard(ChatBubble):
    """Shows one Alert at a time and reports which button was pressed."""

    INTERACTIVE = True
    MIN_WIDTH = 230
    FOOTER_HEIGHT = BUTTON_HEIGHT + 10

    def __init__(self, on_action: Callable[[str, int | None], None]) -> None:
        super().__init__()
        self._on_action = on_action
        self.alert: Alert | None = None
        self._buttons: list[QPushButton] = []
        self._life = QTimer(self)
        self._life.setSingleShot(True)
        self._life.timeout.connect(self.dismiss)

    def present(self, alert: Alert) -> None:
        self.alert = alert
        self._build_buttons(alert)
        text = " ".join(part for part in (alert.headline, alert.title, alert.detail) if part)
        self.setAccessibleName(text)
        self.show_text(text, sticky=True)
        self._life.start(VISIBLE_MS)

    def dismiss(self) -> None:
        self._life.stop()
        self.alert = None
        super().dismiss()

    # -------------------------------------------------------------- buttons
    def _build_buttons(self, alert: Alert) -> None:
        for button in self._buttons:
            button.hide()
            button.deleteLater()
        palette = theme.current()
        self._buttons = []
        for index, (label, command) in enumerate(alert.actions):
            primary = index == 0
            fill = palette.accent if primary else palette.surface_raised
            text = palette.on_accent if primary else palette.text
            button = QPushButton(label, self)
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setFixedHeight(BUTTON_HEIGHT)
            button.setStyleSheet(
                "QPushButton {"
                f" background: {_rgba(fill)}; color: {_rgba(text)};"
                f" border: 1px solid {_rgba(fill if primary else palette.border)};"
                f" border-radius: {BUTTON_HEIGHT // 2}px; padding: 0 12px;"
                f" font-weight: {600 if primary else 400};"
                "}"
                f"QPushButton:hover {{ background: {_rgba(fill.lighter(112))}; }}"
                f"QPushButton:pressed {{ background: {_rgba(fill.darker(115))}; }}"
            )
            button.clicked.connect(lambda _=False, name=command: self._choose(name))
            self._buttons.append(button)
            button.show()

    def _choose(self, command: str) -> None:
        alert = self.alert
        if alert is None:
            return  # a second click landing while the card closes
        self.dismiss()
        self._on_action(command, alert.job_id if command == "start" else None)

    # --------------------------------------------------------------- layout
    def _fill(self, document: QTextDocument) -> None:
        """The headline, then the task in bold, then the small print."""
        document.clear()
        if self.alert is None:
            return
        palette = theme.current()
        cursor = QTextCursor(document)
        small = QFont(self.font())
        small.setPointSizeF(self.font().pointSizeF() * 0.88)
        strong = QFont(self.font())
        strong.setWeight(QFont.DemiBold)
        rows = (
            (self.alert.headline, self.font(), palette.accent),
            (self.alert.title, strong, palette.text),
            (self.alert.detail, small, palette.muted),
        )
        for index, (text, font, colour) in enumerate(row for row in rows if row[0]):
            if index:
                cursor.insertBlock()
            style = QTextCharFormat()
            style.setFont(font)
            style.setForeground(colour)
            cursor.insertText(text, style)

    def _place_buttons(self) -> None:
        body = self._body_rect()
        x = int(body.left()) + PADDING_X
        y = int(body.bottom()) - PADDING_Y - BUTTON_HEIGHT
        for button in self._buttons:
            button.adjustSize()
            button.move(x, y)
            x += button.width() + BUTTON_GAP

    def follow(self, *args: float) -> None:
        super().follow(*args)
        self._place_buttons()

    # ---------------------------------------------------------------- hover
    def enterEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._life.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self.isVisible():
            self._life.start(LINGER_MS)
        super().leaveEvent(event)
