"""Decodes Aseprite-style sprite sheets into display-sized frames.

The source sheets are very large (2048x2048 per frame), and PNG can only be
decoded at full size: some 100 MB and 60-100 ms per clip, which the allocator
may then hold on to. So the first time a sheet is needed a much smaller copy is
kept in the user's cache directory, and that is what gets decoded from then on.
Packaged builds ship with those copies already made (see scripts/build.py).
"""
from __future__ import annotations

import json
import os
import zlib
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPixmap, QTransform

from core.animation.animation_data import LoadedClip
from core.utils.constants import CACHE_DIR, REDUCED_SPRITES_DIR
from core.utils.logger import get_logger

log = get_logger("sprites")


# Frame height of the cached copies. Comfortably above the default size on a
# Retina display; anything larger on screen is cut from the original.
REDUCED_HEIGHT = 512


class SpriteLoadError(RuntimeError):
    pass


def _read_metadata(json_path: Path) -> tuple[list[dict], list[float]]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    frames = data.get("frames")
    if isinstance(frames, dict):  # hash form; order by declaration
        frames = list(frames.values())
    if not frames:
        raise SpriteLoadError(f"{json_path.name} contains no frames")
    rects = [f["frame"] for f in frames]
    durations = [max(float(f.get("duration", 83)), 1.0) / 1000.0 for f in frames]
    return rects, durations


def _is_uniform_row(rects: list[dict]) -> bool:
    """True when frames are equal-sized and laid out left-to-right in one row."""
    w, h = rects[0]["w"], rects[0]["h"]
    return all(
        r["w"] == w and r["h"] == h and r["y"] == 0 and r["x"] == i * w
        for i, r in enumerate(rects)
    )


def _reduced_sheet(sheet: Path, frame_w: int, frame_h: int, count: int) -> Path:
    """A small copy of a single-row sheet, made on first use.

    Falls back to the original whenever the cache cannot be used.
    """
    try:
        # Named by content, because a packaged build unpacks its assets with a
        # new timestamp on every launch.
        digest = f"{zlib.crc32(sheet.read_bytes()):08x}"
        folder = CACHE_DIR / "sprites"
        reduced = folder / f"{sheet.stem}-{digest}.png"
        for candidate in (REDUCED_SPRITES_DIR / reduced.name, reduced):
            if candidate.exists():
                return candidate

        reader = QImageReader(str(sheet))
        width = round(frame_w * REDUCED_HEIGHT / frame_h)
        reader.setScaledSize(QSize(width * count, REDUCED_HEIGHT))
        image = reader.read()
        if image.isNull():
            return sheet
        folder.mkdir(parents=True, exist_ok=True)
        for stale in folder.glob(f"{sheet.stem}-????????.png"):
            stale.unlink(missing_ok=True)
        # Renamed into place so a half-written file is never picked up.
        partial = folder / f"{reduced.stem}.{os.getpid()}.tmp"
        if not image.save(str(partial), "PNG"):
            return sheet
        os.replace(partial, reduced)
        return reduced
    except OSError as exc:
        log.debug("Sprite cache unavailable: %s", exc)
        return sheet


def load_clip(
    clip_dir: Path,
    name: str,
    target_height: int,
    mirrored: bool = False,
    pixel_ratio: float = 1.0,
) -> LoadedClip:
    """Load `name`'s sheet from `clip_dir`, scaled so each frame is target_height tall.

    `pixel_ratio` adds physical pixels for high-density displays without
    changing the logical size reported by the clip.
    """
    sheets = sorted(clip_dir.glob("*.png"))
    metas = sorted(clip_dir.glob("*.json"))
    if not sheets or not metas:
        raise SpriteLoadError(f"No sprite sheet/metadata pair in {clip_dir}")

    rects, durations = _read_metadata(metas[0])
    frame_w, frame_h = rects[0]["w"], rects[0]["h"]
    target_height = max(8, int(target_height))
    target_width = max(8, round(frame_w * target_height / frame_h))

    pixel_width = round(target_width * pixel_ratio)
    pixel_height = round(target_height * pixel_ratio)

    path = sheets[0]
    uniform = _is_uniform_row(rects)
    if uniform and pixel_height <= REDUCED_HEIGHT < frame_h:
        path = _reduced_sheet(path, frame_w, frame_h, len(rects))
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)

    if uniform:
        # Fast path: let the decoder downscale the whole strip on the way in.
        reader.setScaledSize(QSize(pixel_width * len(rects), pixel_height))
        sheet = reader.read()
        if sheet.isNull():
            raise SpriteLoadError(f"Could not decode {sheets[0].name}: {reader.errorString()}")
        images = [
            sheet.copy(QRect(i * pixel_width, 0, pixel_width, pixel_height))
            for i in range(len(rects))
        ]
    else:
        sheet = reader.read()
        if sheet.isNull():
            raise SpriteLoadError(f"Could not decode {sheets[0].name}: {reader.errorString()}")
        images = []
        for rect in rects:
            crop = sheet.copy(QRect(rect["x"], rect["y"], rect["w"], rect["h"]))
            images.append(
                crop.scaled(
                    pixel_width,
                    pixel_height,
                    Qt.IgnoreAspectRatio,
                    Qt.SmoothTransformation,
                )
            )

    frames = [QPixmap.fromImage(img) for img in images]
    flipped: list[QPixmap] = []
    if mirrored:
        transform = QTransform().scale(-1, 1)
        flipped = [p.transformed(transform, Qt.SmoothTransformation) for p in frames]
    for pixmap in (*frames, *flipped):
        pixmap.setDevicePixelRatio(pixel_ratio)

    log.debug("Loaded clip %s: %d frames at %dx%d", name, len(frames), target_width, target_height)
    return LoadedClip(
        name=name,
        frames=frames,
        durations=durations,
        width=target_width,
        height=target_height,
        flipped=flipped,
    )


def probe_clip(clip_dir: Path) -> dict:
    """Cheap metadata-only inspection, used by the asset validator."""
    sheets = sorted(clip_dir.glob("*.png"))
    metas = sorted(clip_dir.glob("*.json"))
    if not sheets or not metas:
        raise SpriteLoadError(f"No sprite sheet/metadata pair in {clip_dir}")
    rects, durations = _read_metadata(metas[0])
    reader = QImageReader(str(sheets[0]))
    size = reader.size()
    return {
        "sheet": sheets[0],
        "metadata": metas[0],
        "frames": len(rects),
        "frame_size": (rects[0]["w"], rects[0]["h"]),
        "sheet_size": (size.width(), size.height()),
        "durations": durations,
        "uniform_row": _is_uniform_row(rects),
        "rects": rects,
    }
