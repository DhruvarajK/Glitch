"""Frosted-glass building blocks for Glitch's full-size windows.

On macOS the blur is the system's own, so it follows Reduce Transparency. Where
there is no native blur the window paints an opaque gradient instead, and
everything on top of it stays the same.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import (
    Property,
    QByteArray,
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
    qGray,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyleOptionComboBox,
    QStyleOptionSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.utils import macos
from ui import theme
from ui.theme import with_alpha

SIDEBAR_WIDTH = 184
# Room for the close button, which sits on the glass itself on macOS.
TITLE_BAR = 44 if macos.IS_MACOS else 14
CONTROL_HEIGHT = 26
ARROWS_WIDTH = 22
SPIN_WIDTH = 110
ICON_SIZE = 16

# Line icons on a 24px grid, coloured when drawn.
ICONS = {
    "general": '<rect x="2" y="6" width="20" height="12" rx="6"/><circle cx="16" cy="12" r="2.6"/>',
    "ai": '<path d="M12 3.5v17M4.6 7.8l14.8 8.4M19.4 7.8L4.6 16.2"/>',
    "voice": '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/>',
    "work": '<rect x="2.5" y="7" width="19" height="13" rx="2.5"/>'
            '<path d="M8.5 7V5.5A2 2 0 0 1 10.5 3.5h3a2 2 0 0 1 2 2V7M2.5 12.5h19"/>',
    "behaviour": '<circle cx="12" cy="12" r="9.5"/><path d="M8 14.2a4.6 4.6 0 0 0 8 0M9 9v.6M15 9v.6"/>',
    "awareness": '<path d="M1.8 12S5.5 5 12 5s10.2 7 10.2 7-3.7 7-10.2 7S1.8 12 1.8 12z"/>'
                 '<circle cx="12" cy="12" r="3"/>',
    "actions": '<path d="M13 2L4 13.5h7L10 22l9-11.5h-7z"/>',
    "appearance": '<circle cx="12" cy="12" r="9.5"/><path d="M12 2.5v19M12 7h8M12 12h9.5M12 17h8"/>',
    "advanced": '<path d="M4 7h8M18 7h2M4 17h2M12 17h8"/><circle cx="15" cy="7" r="2.8"/>'
                '<circle cx="9" cy="17" r="2.8"/>',
}


def _rgba(colour: QColor, alpha: int | None = None) -> str:
    alpha = colour.alpha() if alpha is None else alpha
    return f"rgba({colour.red()}, {colour.green()}, {colour.blue()}, {alpha})"


def icon(name: str, colour: QColor) -> QIcon:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{colour.name()}" stroke-opacity="0.8" stroke-width="1.7" '
        f'stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>'
    )
    pixmap = QPixmap(QSize(ICON_SIZE, ICON_SIZE) * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    result = QIcon(pixmap)
    # Otherwise the style tints the chosen one by itself.
    result.addPixmap(pixmap, QIcon.Selected)
    return result


@dataclass(frozen=True)
class Tints:
    """Plain black and white over the blur, so the desktop supplies the colour."""

    dark: bool
    ink: QColor  # text, and lines and fills at a low strength
    accent: QColor  # whichever one the user picked for their system
    on_accent: QColor


def tints() -> Tints:
    dark = theme.is_dark()
    accent = QGuiApplication.palette().color(QPalette.Accent)
    bright = qGray(accent.rgb()) > 170
    return Tints(
        dark,
        ink=QColor(255, 255, 255) if dark else QColor(0, 0, 0),
        accent=accent,
        on_accent=QColor(0, 0, 0) if bright else QColor(255, 255, 255),
    )


def stylesheet(look: Tints) -> str:
    dark, ink = look.dark, look.ink
    white = QColor(255, 255, 255)
    text, muted = _rgba(ink, 228), _rgba(ink, 170)
    accent, on_accent = _rgba(look.accent), _rgba(look.on_accent)
    danger = "rgb(255, 105, 97)" if dark else "rgb(200, 30, 30)"
    line = _rgba(ink, 22)
    panel = _rgba(white, 14) if dark else _rgba(white, 130)
    control = _rgba(white, 26) if dark else _rgba(white, 220)
    control_edge = _rgba(ink, 20 if dark else 34)
    popup = "rgb(50, 50, 52)" if dark else "rgb(250, 250, 250)"
    return f"""
    QWidget {{ color: {text}; }}
    QLabel {{ background: transparent; }}
    QLabel[role="muted"] {{ color: {muted}; }}
    QLabel[role="title"] {{ font-size: 15px; font-weight: 600; }}
    QLabel[role="heading"] {{ font-weight: 600; }}
    QScrollArea, #page, #pages {{ background: transparent; border: none; }}

    #sidebar {{
        background: {_rgba(ink, 10)}; border: none; border-right: 1px solid {line};
    }}
    #sections {{ background: transparent; border: none; outline: none; }}
    #sections::item {{
        height: 30px; padding-left: 6px; border: 1px solid transparent;
        border-radius: 6px; color: {text};
    }}
    #sections::item:hover {{ background: {_rgba(ink, 12)}; }}
    #sections::item:selected {{ background: {_rgba(ink, 34)}; color: {text}; }}

    #card {{ background: {panel}; border: none; border-radius: 10px; }}
    #line {{ background: {line}; border: none; }}

    QLineEdit, QAbstractSpinBox, QComboBox, QPushButton {{
        background: {control}; border: 1px solid {control_edge}; border-radius: 6px;
        padding: 0 8px; min-height: {CONTROL_HEIGHT - 2}px;
        selection-background-color: {accent}; selection-color: {on_accent};
    }}
    QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QPushButton:focus {{
        border-color: {accent};
    }}
    QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled,
    QPushButton:disabled {{ color: {_rgba(ink, 90)}; }}
    QAbstractSpinBox, QComboBox {{ padding-right: {ARROWS_WIDTH + 2}px; }}
    QAbstractSpinBox QLineEdit, QComboBox QLineEdit {{
        background: transparent; border: none; padding: 0; min-height: 0;
    }}
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
        subcontrol-origin: border; width: {ARROWS_WIDTH}px;
        background: transparent; border: none;
    }}
    QAbstractSpinBox::up-button {{ subcontrol-position: top right; }}
    QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; }}
    QAbstractSpinBox::up-arrow, QAbstractSpinBox::down-arrow,
    QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
    QComboBox {{ combobox-popup: 0; }}
    QComboBox::drop-down {{
        subcontrol-origin: border; subcontrol-position: center right;
        width: {ARROWS_WIDTH}px; border: none; background: transparent;
    }}
    QComboBox QAbstractItemView {{
        background: {popup}; border: 1px solid {control_edge}; border-radius: 8px;
        padding: 4px; outline: none;
    }}
    QComboBox QAbstractItemView::item {{
        min-height: 24px; padding: 0 5px; border-radius: 4px;
    }}
    QComboBox QAbstractItemView::item:selected {{
        background: {accent}; color: {on_accent};
    }}

    QPushButton {{ padding: 0 12px; }}
    QPushButton:hover {{ background: {_rgba(white, 38) if dark else _rgba(white, 255)}; }}
    QPushButton:pressed {{ background: {_rgba(ink, 46)}; }}
    QPushButton[role="danger"] {{ color: {danger}; }}

    QSlider {{ min-height: 22px; background: transparent; }}
    QSlider::groove:horizontal {{
        height: 4px; border-radius: 2px; background: {_rgba(ink, 40)};
    }}
    QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
    QSlider::handle:horizontal {{
        width: 16px; height: 16px; margin: -7px 0; border-radius: 9px;
        background: white; border: 1px solid rgba(0, 0, 0, 45);
    }}
    QSlider::handle:horizontal:focus {{
        width: 14px; height: 14px; border: 2px solid {accent};
    }}

    #table, #list {{
        background: transparent; border: none; outline: none;
        gridline-color: {line};
        selection-background-color: {_rgba(ink, 34)}; selection-color: {text};
    }}
    #list::item {{ min-height: 24px; }}
    #table::item {{ padding: 0 5px; }}
    #table QLineEdit {{
        background: {popup}; border-radius: 0; padding: 0 4px; min-height: 0;
    }}
    QHeaderView, QHeaderView::section, QTableCornerButton::section {{
        background: transparent; border: none;
    }}
    QHeaderView::section {{
        color: {muted}; padding: 4px 8px; border-bottom: 1px solid {line};
    }}

    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle {{ background: {_rgba(ink, 60)}; border-radius: 3px; }}
    QScrollBar::handle:vertical {{ min-height: 30px; }}
    QScrollBar::handle:horizontal {{ min-width: 30px; }}
    QScrollBar::handle:hover {{ background: {_rgba(ink, 100)}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    """


# ------------------------------------------------------------------- controls
class Switch(QCheckBox):
    """A check box drawn as a sliding switch."""

    TRACK = QSize(38, 22)

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._position = 1.0 if checked else 0.0
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._slide = QPropertyAnimation(self, b"position", self)
        self._slide.setDuration(130)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._move)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt naming)
        return self.TRACK

    minimumSizeHint = sizeHint

    def hitButton(self, point) -> bool:  # noqa: N802
        return self.rect().contains(point)

    def _get_position(self) -> float:
        return self._position

    def _set_position(self, value: float) -> None:
        self._position = value
        self.update()

    position = Property(float, _get_position, _set_position)

    def _move(self, checked: bool) -> None:
        self._slide.stop()
        target = 1.0 if checked else 0.0
        if not self.isVisible():
            self._set_position(target)
            return
        self._slide.setStartValue(self._position)
        self._slide.setEndValue(target)
        self._slide.start()

    def paintEvent(self, event) -> None:  # noqa: N802
        look = tints()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.4)
        track = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        radius = track.height() / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(with_alpha(look.ink, 50))
        painter.drawRoundedRect(track, radius, radius)
        painter.setBrush(with_alpha(look.accent, int(255 * self._position)))
        painter.drawRoundedRect(track, radius, radius)
        if self.hasFocus():
            painter.setPen(QPen(look.ink, 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(track, radius, radius)
            painter.setPen(Qt.NoPen)
        size = track.height() - 3
        x = track.left() + 1.5 + (track.width() - size - 3) * self._position
        knob = QRectF(x, track.top() + 1.5, size, size)
        painter.setBrush(QColor(0, 0, 0, 45))
        painter.drawEllipse(knob.translated(0, 1))
        painter.setBrush(QColor(255, 255, 255))
        painter.drawEllipse(knob)


def _chevron(widget: QWidget, area: QRectF, *, up: bool) -> None:
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.Antialiasing, True)
    colour = with_alpha(tints().ink, 160 if widget.isEnabled() else 70)
    painter.setPen(QPen(colour, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    centre, rise = QPointF(area.center()), -1.7 if up else 1.7
    painter.drawPolyline(QPolygonF([
        centre + QPointF(-3.4, -rise), centre + QPointF(0, rise),
        centre + QPointF(3.4, -rise),
    ]))


class _KeepsScrolling:
    """Leaves the wheel to the page, unless the control has been clicked into.

    Otherwise scrolling a page would change whatever passes under the pointer.
    """

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class _Arrows(_KeepsScrolling):
    """Draws a spin box's arrows, which a style sheet can only take from files."""

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        for control, up in ((QStyle.SC_SpinBoxUp, True), (QStyle.SC_SpinBoxDown, False)):
            area = QRectF(self.style().subControlRect(
                QStyle.CC_SpinBox, option, control, self
            ))
            _chevron(self, area.translated(0, 1.5 if up else -1.5), up=up)


class Spin(_Arrows, QSpinBox):
    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(SPIN_WIDTH)


class DoubleSpin(_Arrows, QDoubleSpinBox):
    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(SPIN_WIDTH)


class Combo(_KeepsScrolling, QComboBox):
    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(180)
        # Lets the list keep its rounded corners.
        popup = self.view().window()
        popup.setWindowFlags(
            Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint
        )
        popup.setAttribute(Qt.WA_TranslucentBackground)

    def showPopup(self) -> None:  # noqa: N802
        """Line the list up with the field; macOS would lay it on top."""
        super().showPopup()
        popup = self.view().window()
        popup.setFixedWidth(self.width())
        below = self.mapToGlobal(QPoint(0, self.height() + 4))
        if below.y() + popup.height() > self.screen().availableGeometry().bottom():
            below = self.mapToGlobal(QPoint(0, -popup.height() - 4))
        popup.move(below)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        area = QRectF(self.style().subControlRect(
            QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxArrow, self
        ))
        _chevron(self, area, up=False)


class Slider(_KeepsScrolling, QSlider):
    def __init__(self, minimum: int, maximum: int, value: int) -> None:
        super().__init__(Qt.Horizontal)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setRange(minimum, maximum)
        self.setValue(value)


def button(text: str, on_click, role: str = "") -> QPushButton:
    result = QPushButton(text)
    result.setAutoDefault(False)
    result.setProperty("role", role)
    result.setCursor(Qt.PointingHandCursor)
    result.clicked.connect(lambda: on_click())
    return result


def label(text: str, role: str = "") -> QLabel:
    result = QLabel(text)
    result.setProperty("role", role)
    result.setWordWrap(role == "muted")
    return result


# --------------------------------------------------------------------- layout
class Card(QFrame):
    """A pane of glass holding rows, with a hairline between them."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("card")
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(12, 2, 12, 2)
        self._rows.setSpacing(0)

    def row(self, text: str, control: QWidget, hint: str = "") -> None:
        """What a setting is called on the left, and its control on the right."""
        name = label(text)
        name.setBuddy(control)
        # A slider comes wrapped together with its value.
        target = control.focusProxy() or control
        target.setAccessibleName(text)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(name)
        if hint:
            words.addWidget(label(hint, "muted"))
            target.setAccessibleDescription(hint)
        line = QHBoxLayout()
        line.setSpacing(16)
        line.addLayout(words, 1)
        line.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.add(line)

    def add(self, content: QWidget | QLayout) -> None:
        """Anything that needs the full width."""
        if self._rows.count():
            rule = QFrame()
            rule.setObjectName("line")
            rule.setFixedHeight(1)
            self._rows.addWidget(rule)
        holder = QWidget()
        holder.setMinimumHeight(40)
        if isinstance(content, QWidget):
            box = QVBoxLayout(holder)
            box.addWidget(content)
        else:
            box = QVBoxLayout(holder)
            box.addLayout(content)
        box.setContentsMargins(0, 6, 0, 6)
        self._rows.addWidget(holder)


class Page(QScrollArea):
    """One section of a window: a title, then cards and notes."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        body = QWidget()
        body.setObjectName("page")
        self.setWidget(body)
        self._column = QVBoxLayout(body)
        self._column.setContentsMargins(24, 14, 24, 24)
        self._column.setSpacing(10)
        self._column.addWidget(label(title, "title"))
        self._column.addSpacing(2)
        self._column.addStretch(1)

    def _append(self, widget: QWidget) -> None:
        self._column.insertWidget(self._column.count() - 1, widget)

    def card(self, heading: str = "") -> Card:
        if heading:
            name = label(heading, "heading")
            name.setContentsMargins(0, 10, 0, 0)
            self._append(name)
        card = Card()
        self._append(card)
        return card

    def note(self, text: str) -> QLabel:
        note = label(text, "muted")
        note.setContentsMargins(0, 0, 0, 0)
        self._append(note)
        return note


class GlassWindow(QDialog):
    """A window of frosted glass with its sections down the side."""

    def __init__(self) -> None:
        super().__init__(None)
        self._native_glass = macos.has_glass()
        if self._native_glass:
            self.setAttribute(Qt.WA_TranslucentBackground)
            # Qt 6.9 and later: the glass runs up behind the window buttons.
            for name in ("ExpandedClientAreaHint", "NoTitleBarBackgroundHint"):
                if hasattr(Qt, name):
                    self.setWindowFlag(getattr(Qt, name), True)
            self.setAttribute(Qt.WA_ContentsMarginsRespectsSafeArea, False)

        # Styled here rather than on the window, so the message boxes it opens
        # keep the look of the system.
        self._body = QWidget(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._body)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(SIDEBAR_WIDTH)
        self.sections = QListWidget()
        self.sections.setObjectName("sections")
        self.sections.setAccessibleName("Sections")
        self.sections.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.sections.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(10, TITLE_BAR, 10, 10)
        side.addWidget(self.sections)

        self.pages = QStackedWidget()
        self.pages.setObjectName("pages")
        self.sections.currentRowChanged.connect(self._open_section)

        columns = QHBoxLayout(self._body)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        columns.addWidget(sidebar)
        columns.addWidget(self.pages, 1)

        QShortcut(QKeySequence(QKeySequence.Close), self, activated=self.accept)
        self._apply_theme()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._apply_theme)

    def add_page(self, name: str, icon_name: str, page: Page) -> None:
        item = QListWidgetItem(name)
        item.setData(Qt.UserRole, icon_name)
        self.sections.addItem(item)
        self.pages.addWidget(page)
        self._tint_icons()
        if self.sections.currentRow() < 0:
            self.sections.setCurrentRow(0)

    def _open_section(self, row: int) -> None:
        self.pages.setCurrentIndex(row)
        # A style sheet can't change the weight of a single list item.
        for index in range(self.sections.count()):
            font = QFont(self.sections.font())
            font.setWeight(QFont.DemiBold if index == row else QFont.Normal)
            self.sections.item(index).setFont(font)

    def _tint_icons(self) -> None:
        ink = tints().ink
        for index in range(self.sections.count()):
            item = self.sections.item(index)
            item.setIcon(icon(item.data(Qt.UserRole), ink))

    def _apply_theme(self, *_) -> None:
        self._body.setStyleSheet(stylesheet(tints()))
        self._tint_icons()
        self.update()

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().changeEvent(event)
        # The user picked another accent colour.
        if event.type() == QEvent.PaletteChange and hasattr(self, "sections"):
            self._apply_theme()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._native_glass:
            # Without it there is nothing behind the paint, so go opaque.
            self._native_glass = macos.put_glass_behind(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        """Any bare glass moves the window."""
        if event.button() == Qt.LeftButton and self.windowHandle() is not None:
            self.windowHandle().startSystemMove()

    def paintEvent(self, event) -> None:  # noqa: N802
        """Enough of a tint to read by; the blur behind does the rest."""
        dark = theme.is_dark()
        if self._native_glass:
            tint = QColor(0, 0, 0, 105) if dark else QColor(255, 255, 255, 90)
        else:
            tint = QColor(38, 38, 40) if dark else QColor(238, 238, 240)
        QPainter(self).fillRect(self.rect(), tint)
