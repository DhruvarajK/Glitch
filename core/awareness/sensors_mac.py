"""Reading a Mac.

The macOS counterpart of `WindowsSensor`. Everything here comes from calls that
need no privacy permission, with one exception: window titles, which are opt-in
and which macOS itself withholds until Screen Recording is granted.

Apps are identified by bundle identifier ("com.apple.safari") rather than by
process name, because the process name of a Mac app is often a generic
"Electron" and its display name changes with the system language.
"""
from __future__ import annotations

import os
import time
from datetime import datetime

from core.awareness.sensors import BatteryReader, Sensor
from core.awareness.signals import Snapshot
from core.utils.logger import get_logger

log = get_logger("awareness")

try:  # pragma: no cover - import availability is environment-specific
    import Quartz
    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyRegular,
        NSApplicationPresentationFullScreen,
        NSWorkspace,
    )
except ImportError:  # pragma: no cover
    Quartz = None  # type: ignore[assignment]

AVAILABLE = Quartz is not None

# The shell. Never worth reporting.
IGNORED_BUNDLES = frozenset(
    {"com.apple.finder", "com.apple.dock", "com.apple.loginwindow"}
)

# Listing the running apps is the expensive part, so it is done less often than
# the poll interval; launches are noticed within this many seconds.
RUNNING_TTL = 10.0


class MacSensor(Sensor):
    """Foreground app, running apps, input idle time and battery."""

    detailed = True

    def __init__(self, *, read_titles: bool = False) -> None:
        self.read_titles = read_titles
        self._own_pid = os.getpid()
        self._battery = BatteryReader()
        self._running_cache: frozenset[str] = frozenset()
        self._running_at: float | None = None

    def snapshot(self) -> Snapshot:
        now = datetime.now()
        foreground, pid = self._foreground()
        percent, charging = self._battery.read()
        return Snapshot(
            at=time.monotonic(),
            day=now.date().toordinal(),
            hour=now.hour,
            foreground=foreground,
            foreground_title=self._title(pid) if self.read_titles and pid else None,
            running=self._running(),
            idle_seconds=self._idle_seconds(),
            battery_percent=percent,
            battery_charging=charging,
            fullscreen=foreground is not None and self._is_fullscreen(pid),
        )

    # ----------------------------------------------------------- foreground
    def _foreground(self) -> tuple[str | None, int]:
        try:
            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            if app is None or app.processIdentifier() == self._own_pid:
                return None, 0
            name = (app.bundleIdentifier() or "").lower()
        except Exception as exc:  # an app can quit mid-call
            log.debug("Foreground app unreadable: %s", exc)
            return None, 0
        if not name or name in IGNORED_BUNDLES:
            return None, 0
        return name, int(app.processIdentifier())

    def _is_fullscreen(self, pid: int) -> bool:
        """True in a full-screen space, or behind a screen-sized window.

        Apps using the green button are reported by the system directly. Games
        often draw their own borderless window instead, so the frontmost
        window is measured as well.
        """
        try:
            options = NSApplication.sharedApplication().currentSystemPresentationOptions()
            if options & NSApplicationPresentationFullScreen:
                return True
            window = self._front_window(pid)
            if window is None:
                return False
            bounds = window["kCGWindowBounds"]
            _, displays, count = Quartz.CGGetActiveDisplayList(16, None, None)
            for display in displays[:count]:
                screen = Quartz.CGDisplayBounds(display)
                if (
                    bounds["X"] <= screen.origin.x
                    and bounds["Y"] <= screen.origin.y
                    and bounds["X"] + bounds["Width"] >= screen.origin.x + screen.size.width
                    and bounds["Y"] + bounds["Height"] >= screen.origin.y + screen.size.height
                ):
                    return True
        except Exception as exc:
            log.debug("Fullscreen check failed: %s", exc)
        return False

    def _front_window(self, pid: int) -> dict | None:
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID,
        )
        for window in windows or ():
            if window.get("kCGWindowOwnerPID") == pid:
                return window
        return None

    def _title(self, pid: int) -> str | None:
        """The front window's title, or None without Screen Recording access."""
        try:
            window = self._front_window(pid)
            return (window or {}).get("kCGWindowName") or None
        except Exception:
            return None

    # ------------------------------------------------------------ processes
    def _running(self) -> frozenset[str]:
        """Apps with a Dock icon; helpers and background agents are skipped."""
        now = time.monotonic()
        if self._running_at is not None and now - self._running_at < RUNNING_TTL:
            return self._running_cache
        try:
            names = {
                (app.bundleIdentifier() or "").lower()
                for app in NSWorkspace.sharedWorkspace().runningApplications()
                if app.activationPolicy() == NSApplicationActivationPolicyRegular
            }
        except Exception as exc:
            log.debug("App scan failed: %s", exc)
            return self._running_cache
        self._running_cache = frozenset(names - IGNORED_BUNDLES - {""})
        self._running_at = now
        return self._running_cache

    # ----------------------------------------------------------------- idle
    def _idle_seconds(self) -> float:
        """Seconds since the last keyboard or mouse input, system-wide."""
        try:
            return max(
                0.0,
                float(
                    Quartz.CGEventSourceSecondsSinceLastEventType(
                        Quartz.kCGEventSourceStateCombinedSessionState,
                        Quartz.kCGAnyInputEventType,
                    )
                ),
            )
        except Exception:
            return 0.0
