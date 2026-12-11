"""Reading the Mac desktop's open windows so Glitch has something to stand on.

The macOS counterpart of `desktop_windows.py`, and a simpler one: the window
server already reports windows front to back, in the same top-left, scaled
coordinate space Qt uses, so no monitor pairing is needed. Only positions and
sizes are read, which macOS allows without any privacy permission.
"""
from __future__ import annotations

import os

from core.screen.geometry import Rect
from core.screen.platforms import (
    MAX_PLATFORMS,
    MIN_PLATFORM_HEIGHT,
    MIN_PLATFORM_WIDTH,
    CachedPlatformSource,
    Platform,
)
from core.utils.logger import get_logger

log = get_logger("platforms")

try:  # pragma: no cover - import availability is environment-specific
    import Quartz
except ImportError:  # pragma: no cover
    Quartz = None  # type: ignore[assignment]

# Ordinary app windows live on layer 0. The menu bar, the Dock, notifications,
# floating panels and the wallpaper all sit on other layers.
NORMAL_LAYER = 0


class MacPlatformSource(CachedPlatformSource):
    """Lists the window top edges Glitch can currently stand on."""

    def __init__(self) -> None:
        super().__init__()
        self._own_pid = os.getpid()

    @property
    def available(self) -> bool:
        return Quartz is not None

    def _scan(self) -> list[Platform]:
        try:
            windows = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly
                | Quartz.kCGWindowListExcludeDesktopElements,
                Quartz.kCGNullWindowID,
            )
        except Exception as exc:  # pragma: no cover
            log.debug("Window scan failed: %s", exc)
            return []

        found: list[Platform] = []
        for window in windows or ():
            platform = self._platform_for(window)
            if platform is not None:
                found.append(platform)
                if len(found) >= MAX_PLATFORMS:
                    break
        return found

    def _platform_for(self, window) -> Platform | None:
        if window.get("kCGWindowLayer") != NORMAL_LAYER:
            return None
        if window.get("kCGWindowOwnerPID") == self._own_pid:
            return None  # Glitch's own settings window
        if not window.get("kCGWindowAlpha", 1.0):
            return None  # present, but invisible
        bounds = window.get("kCGWindowBounds")
        if not bounds:
            return None
        rect = Rect(
            round(bounds["X"]),
            round(bounds["Y"]),
            round(bounds["Width"]),
            round(bounds["Height"]),
        )
        if rect.width < MIN_PLATFORM_WIDTH or rect.height < MIN_PLATFORM_HEIGHT:
            return None
        return Platform(handle=int(window["kCGWindowNumber"]), rect=rect)
