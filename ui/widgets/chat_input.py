"""The pill-shaped prompt used to talk to Glitch.

Enter sends. Shift+Enter starts a new line and the pill grows to fit, up to a
few lines, after which it scrolls. Escape or clicking away closes it.

The microphone button, or Ctrl+D (Cmd+D on a Mac), dictates instead: the words
appear in the field as they are said, to be checked and sent.
"""
from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QPlainTextEdit,
    QWidget,
)

from core.utils import macos
from core.voice.dictation import FINISHING, IDLE, LISTENING, PREPARING, Dictation
from ui import theme

WIDTH = 340
SHADOW = 6
PADDING_X = 8
PADDING_Y = 7
BUTTON_SIZE = 30
BUTTON_GAP = 4
MAX_LINES = 6

PLACEHOLDER = "Say something to Glitch..."
VOICE_PLACEHOLDERS = {
    PREPARING: "Getting ready...",
    LISTENING: "I'm listening...",
    FINISHING: "Got it, one second...",
}


class SendButton(QAbstractButton):
    """A circular send button carrying a Phosphor-style arrow-up glyph."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip("Send")

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt naming)
        return QSize(BUTTON_SIZE, BUTTON_SIZE)

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        enabled = self.isEnabled()
        fill = palette.accent if enabled else palette.border
        if enabled and self.isDown():
            fill = fill.darker(115)
        elif enabled and self.underMouse():
            fill = fill.lighter(112)

        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(self.rect().adjusted(0, 0, -1, -1))

        # Phosphor "arrow-up": a stem with a chevron head, rounded ends.
        centre_x = self.width() / 2
        centre_y = self.height() / 2
        reach = 6.0
        glyph = QPainterPath()
        glyph.moveTo(centre_x, centre_y + reach)
        glyph.lineTo(centre_x, centre_y - reach)
        glyph.moveTo(centre_x - 5.0, centre_y - reach + 5.0)
        glyph.lineTo(centre_x, centre_y - reach)
        glyph.lineTo(centre_x + 5.0, centre_y - reach + 5.0)

        colour = palette.on_accent if enabled else palette.muted
        pen = QPen(colour, 2.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(glyph)


class MicButton(QAbstractButton):
    """A microphone that fills in, and swells with the voice, while listening."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._state = IDLE
        self._level = 0.0
        self.set_state(IDLE)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt naming)
        return QSize(BUTTON_SIZE, BUTTON_SIZE)

    def set_state(self, state: str) -> None:
        self._state = state
        label = "Speak" if state == IDLE else "Stop listening"
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setEnabled(state != FINISHING)
        self.update()

    def set_level(self, loudness: float) -> None:
        # Ordinary speech is around 0.05; jump up at once, then settle.
        target = min(1.0, loudness * 12.0)
        self._level = max(target, self._level * 0.75)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        centre = QPointF(self.width() / 2, self.height() / 2)
        listening = self._state == LISTENING

        painter.setPen(Qt.NoPen)
        if listening:
            halo = theme.with_alpha(palette.accent, 70)
            painter.setBrush(halo)
            reach = 11.0 + 4.0 * self._level
            painter.drawEllipse(centre, reach, reach)
            painter.setBrush(palette.accent)
            painter.drawEllipse(centre, 11.0, 11.0)
        elif self.underMouse() and self.isEnabled():
            painter.setBrush(palette.surface_raised)
            painter.drawEllipse(centre, 14.0, 14.0)

        if listening:
            colour = palette.on_accent
        elif self._state == IDLE:
            colour = palette.text if self.underMouse() else palette.muted
        else:
            colour = palette.accent
        scale = 0.8 if listening else 1.0
        pen = QPen(colour, 1.7)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.translate(centre)
        painter.scale(scale, scale)
        # The capsule, filled so it stays readable at this size.
        painter.setBrush(colour)
        painter.drawRoundedRect(QRectF(-2.4, -7.6, 4.8, 9.0), 2.4, 2.4)
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(QRectF(-5.2, -6.2, 10.4, 10.4), 180 * 16, 180 * 16)
        painter.drawLine(QPointF(0, 4.4), QPointF(0, 7.4))
        painter.drawLine(QPointF(-2.8, 7.4), QPointF(2.8, 7.4))


class GrowingTextEdit(QPlainTextEdit):
    """A text area that reports the height its content needs."""

    submitted = Signal()
    dismissed = Signal()
    height_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameStyle(QPlainTextEdit.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.setPlaceholderText(PLACEHOLDER)

        font = QFont()
        font.setPointSizeF(theme.BODY_POINT_SIZE)
        self.setFont(font)

        self.textChanged.connect(self.height_changed)

    def line_height(self) -> float:
        return self.fontMetrics().lineSpacing()

    def preferred_height(self) -> int:
        """Height for the current content, between one and MAX_LINES lines."""
        width = self.viewport().width()
        if width < 20:
            # Called before the first layout; estimate from the pill width.
            width = WIDTH - (SHADOW + PADDING_X) * 2 - BUTTON_SIZE * 2 - BUTTON_GAP - 14
        document = self.document()
        document.setTextWidth(width)
        lines = min(max(1.0, document.size().height()), float(MAX_LINES))
        return int(math.ceil(lines * self.line_height()) + 2)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        key = event.key()
        if key == Qt.Key_Escape:
            self.dismissed.emit()
            event.accept()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                super().keyPressEvent(event)  # Shift+Enter: new line, grow
                return
            self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class ChatInput(QWidget):
    """Frameless pill containing the text area and its two buttons."""

    def __init__(
        self,
        on_submit: Callable[[str], None],
        dictation: Dictation | None = None,
        *,
        auto_send: Callable[[], bool] = lambda: False,
    ) -> None:
        super().__init__(None)
        self._on_submit = on_submit
        self.dictation = dictation
        self._auto_send = auto_send
        self._typed_before = ""      # what dictated words are added to
        self._writing = False        # the field is being changed by us
        self._send_when_heard = False
        self._screen_bounds = (0, 1920)
        self._anchor_bottom = 0

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow, True)
        self.setFixedWidth(WIDTH)

        self.field = GrowingTextEdit(self)
        self.field.setStyleSheet("QPlainTextEdit { background: transparent; border: none; }")
        self.field.submitted.connect(self._submit)
        self.field.dismissed.connect(self._dismiss)
        self.field.height_changed.connect(self._reflow)

        self.send_button = SendButton(self)
        self.send_button.clicked.connect(self._submit)
        self.send_button.setEnabled(False)

        self.mic_button = MicButton(self)
        self.mic_button.clicked.connect(self.toggle_dictation)
        self.mic_button.setVisible(dictation is not None)
        if dictation is not None:
            dictation.state_changed.connect(self._on_voice_state)
            dictation.level_changed.connect(self.mic_button.set_level)
            dictation.partial.connect(self._show_spoken)
            dictation.finished.connect(self._on_spoken)
            dictation.failed.connect(self._on_voice_failed)
            QShortcut(QKeySequence("Ctrl+D"), self, self.toggle_dictation)
        self.field.textChanged.connect(self._on_edited)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            SHADOW + PADDING_X + 6,
            SHADOW + PADDING_Y,
            SHADOW + PADDING_X,
            SHADOW + PADDING_Y,
        )
        layout.setSpacing(8)
        # One line sits centred against the button; longer text grows upward
        # from the button, which stays pinned to the bottom of the pill.
        layout.addWidget(self.field, 1, Qt.AlignVCenter)
        buttons = QHBoxLayout()
        buttons.setSpacing(BUTTON_GAP)
        buttons.addWidget(self.mic_button)
        buttons.addWidget(self.send_button)
        layout.addLayout(buttons)
        layout.setAlignment(buttons, Qt.AlignBottom)

        self._apply_colours()
        self._reflow()

    # ---------------------------------------------------------------- theme
    def _apply_colours(self) -> None:
        palette = theme.current()
        self.field.setStyleSheet(
            "QPlainTextEdit {"
            "  background: transparent;"
            "  border: none;"
            f" color: {palette.text.name()};"
            f" selection-background-color: rgba({palette.accent.red()},"
            f" {palette.accent.green()}, {palette.accent.blue()}, 110);"
            "}"
            "QScrollBar:vertical { width: 4px; background: transparent; }"
            "QScrollBar::handle:vertical {"
            f" background: {palette.border.name()}; border-radius: 2px;"
            "}"
            "QScrollBar::add-line, QScrollBar::sub-line { height: 0; }"
        )

    # ------------------------------------------------------------- geometry
    def _reflow(self) -> None:
        """Resize to the content, then keep the pill on screen."""
        has_text = bool(self.field.toPlainText().strip())
        self.send_button.setEnabled(has_text)

        text_height = self.field.preferred_height()
        self.field.setFixedHeight(text_height)
        total = max(text_height, BUTTON_SIZE) + (SHADOW + PADDING_Y) * 2
        if total != self.height():
            self.setFixedHeight(total)
            if self._anchor_bottom:
                # Grow upward so the pill stays clear of the screen edge.
                self.move(self.x(), self._anchor_bottom - total)
        self.update()

    def open_near(self, x: int, y: int, screen_left: int, screen_right: int) -> None:
        """Show the prompt near a point, kept on screen, with focus."""
        self._screen_bounds = (int(screen_left), int(screen_right))
        left = max(screen_left, min(int(x) - WIDTH // 2, screen_right - WIDTH))
        self._anchor_bottom = int(y) + self.height()
        self.move(left, int(y))
        self._apply_colours()
        macos.take_focus(remember=True)
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus(Qt.OtherFocusReason)

    # ------------------------------------------------------------ dictation
    @property
    def _voice_state(self) -> str:
        return self.dictation.state if self.dictation is not None else IDLE

    def toggle_dictation(self) -> None:
        if self.dictation is None:
            return
        if self.dictation.active:
            self.dictation.finish()
            return
        self._typed_before = self.field.toPlainText().rstrip()
        self._send_when_heard = False
        self.dictation.start()

    def _on_voice_state(self, state: str) -> None:
        self.mic_button.set_state(state)
        self.field.setPlaceholderText(VOICE_PLACEHOLDERS.get(state, PLACEHOLDER))
        if state == LISTENING and self.isVisible() and not self.isActiveWindow():
            # A permission prompt took the keyboard; take it back.
            macos.take_focus()
            self.raise_()
            self.activateWindow()
            self.field.setFocus(Qt.OtherFocusReason)

    def _show_spoken(self, text: str) -> None:
        joined = f"{self._typed_before} {text}".strip()
        self._writing = True
        self.field.setPlainText(joined)
        cursor = self.field.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.field.setTextCursor(cursor)
        self._writing = False

    def _on_spoken(self, text: str) -> None:
        self._show_spoken(text)
        if self._send_when_heard or self._auto_send():
            self._submit()

    def _on_voice_failed(self, message: str) -> None:
        # Enter was pressed, so what is already there is still meant to go.
        if self._send_when_heard and self.field.toPlainText().strip():
            self._submit()
        self._send_when_heard = False
        if not self.isActiveWindow():
            self.hide()  # left behind by a permission prompt

    def _on_edited(self) -> None:
        """Typing over dictation wins: later words must not undo the edit."""
        if not self._writing and self._voice_state != IDLE:
            self.dictation.cancel()

    # --------------------------------------------------------------- events
    def _submit(self) -> None:
        if self._voice_state in (LISTENING, FINISHING):
            # Enter while talking: send it, once the last words are in.
            self._send_when_heard = True
            self.dictation.finish()
            return
        self._send_when_heard = False
        text = self.field.toPlainText().strip()
        self.field.clear()
        if text:
            self._on_submit(text)
        self._dismiss()

    def _dismiss(self) -> None:
        """Close at the user's request, and give the keyboard back."""
        self.hide()
        macos.return_focus()

    def setVisible(self, visible: bool) -> None:  # noqa: N802
        super().setVisible(visible)
        if visible:
            macos.float_on_desktop(self)
        elif self.dictation is not None:
            # Never leave the microphone open behind a closed prompt.
            self.dictation.cancel()

    def event(self, event) -> bool:
        # Clicking away dismisses the prompt rather than leaving it floating.
        # Asking for the microphone also takes the focus, and is not that.
        if event.type() == QEvent.WindowDeactivate and self._voice_state != PREPARING:
            self.hide()
        return super().event(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self.update()

    # --------------------------------------------------------------- render
    def paintEvent(self, event) -> None:  # noqa: N802
        palette = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        body = QRectF(
            SHADOW + 0.5,
            SHADOW + 0.5,
            self.width() - SHADOW * 2 - 1,
            self.height() - SHADOW * 2 - 1,
        )
        # A pill while it is one line tall; softly rounded once it grows.
        radius = min(body.height() / 2, 20.0)

        painter.setBrush(Qt.NoBrush)
        for step in range(SHADOW, 0, -1):
            colour = palette.shadow
            colour.setAlpha(max(5, palette.shadow.alpha() // (step * 2)))
            painter.setPen(QPen(colour, step * 1.6))
            painter.drawRoundedRect(body, radius, radius)

        painter.setPen(QPen(palette.border, 1.1))
        painter.setBrush(palette.surface)
        painter.drawRoundedRect(body, radius, radius)
