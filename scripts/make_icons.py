"""Make every icon file from assets/icons/glitch.svg.

    python scripts/make_icons.py

Run it after changing the artwork, and commit what it writes.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

ICONS = Path(__file__).resolve().parents[1] / "assets" / "icons"
SIZE = 1024
# The artwork is cream, so it needs something dark behind it to show up on a
# light desktop.
TILE = QColor(28, 28, 30)
# macOS expects an empty margin around the tile; Windows does not.
MAC_TILE = 824 / SIZE
CORNER = 0.225
# The menu bar is 22 points high.
MENU_BAR = 22


def artwork() -> QSvgRenderer:
    svg = (ICONS / "glitch.svg").read_text(encoding="utf-8")
    # Qt paints a clip path as if it were a black shape. This one only repeats
    # the edge of the canvas.
    svg = re.sub(r"<clipPath.*?</clipPath>", "", svg, flags=re.DOTALL)
    return QSvgRenderer(QByteArray(svg.encode()))


def canvas(size: int) -> QImage:
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    return image


def to_pillow(image: QImage) -> Image.Image:
    image = image.convertToFormat(QImage.Format_RGBA8888)
    return Image.frombytes(
        "RGBA", (image.width(), image.height()), bytes(image.constBits())
    )


def tile(mark: QSvgRenderer, share: float) -> Image.Image:
    """The drawing on a dark rounded square, `share` of the canvas wide."""
    image = canvas(SIZE)
    side = SIZE * share
    area = QRectF((SIZE - side) / 2, (SIZE - side) / 2, side, side)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(TILE)
    painter.drawRoundedRect(area, side * CORNER, side * CORNER)
    mark.render(painter, area)  # it has a margin of its own
    painter.end()
    return to_pillow(image)


def menu_bar(mark: QSvgRenderer, scale: int) -> Image.Image:
    """The bare shape in black, which macOS recolours to suit the menu bar."""
    image = canvas(SIZE)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    mark.render(painter, QRectF(0, 0, SIZE, SIZE))
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), Qt.black)
    painter.end()
    shape = to_pillow(image)
    shape = shape.crop(shape.getbbox())
    side, margin = MENU_BAR * scale, 2 * scale
    shape.thumbnail((side - 2 * margin,) * 2, Image.LANCZOS)
    result = Image.new("RGBA", (side, side))
    result.paste(shape, ((side - shape.width) // 2, (side - shape.height) // 2))
    return result


def main() -> int:
    app = QGuiApplication([])
    mark = artwork()
    if not mark.isValid():
        print("assets/icons/glitch.svg could not be read")
        return 1
    plain = tile(mark, 1.0)
    plain.resize((512, 512), Image.LANCZOS).save(ICONS / "glitch.png", optimize=True)
    plain.save(
        ICONS / "glitch.ico",
        sizes=[(side, side) for side in (16, 24, 32, 48, 64, 128, 256)],
    )
    tile(mark, MAC_TILE).save(ICONS / "glitch.icns")
    menu_bar(mark, 1).save(ICONS / "menubar.png")
    menu_bar(mark, 2).save(ICONS / "menubar@2x.png")
    del app
    print(f"Icons written to {ICONS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
