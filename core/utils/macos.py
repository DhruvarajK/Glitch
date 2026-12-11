"""The few AppKit calls Qt has no equivalent for.

Every function is a no-op on other systems, or when PyObjC is missing, so
callers never need a platform check.
"""
from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from core.utils.logger import get_logger

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

log = get_logger("macos")

IS_MACOS = sys.platform == "darwin"

AppKit = objc = None
if IS_MACOS:
    try:
        import AppKit
        import objc
    except ImportError:  # pragma: no cover
        log.warning("PyObjC is missing; macOS integration is limited")

# The app the user was in before Glitch asked for the keyboard.
_previous_app = None
# Marks the blur view, so a window never gets two.
_GLASS = "glitch.glass"


def _native_window(widget: QWidget):
    from PySide6.QtGui import QGuiApplication

    if AppKit is None or QGuiApplication.platformName() != "cocoa":
        return None  # offscreen in the tests, where there is no NSView
    view = objc.objc_object(c_void_p=int(widget.winId()))
    return view.window()


def hide_dock_icon() -> None:
    """Run as a menu bar app: no Dock icon, no entry in Cmd-Tab.

    The packaged app declares this in its Info.plist; this covers running from
    source.
    """
    if AppKit is None:
        return
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(
        AppKit.NSApplicationActivationPolicyAccessory
    )


def float_on_desktop(widget: QWidget, *, on_top: bool = True) -> None:
    """Keep a frameless window around whichever app or desktop is in front.

    Qt sets its own values while showing a window, so this has to be applied
    after every show rather than once, or from a show event. Full-screen spaces are left out on purpose:
    Glitch has no business on top of a film or a presentation.
    """
    try:
        window = _native_window(widget)
        if window is None:
            return
        window.setHidesOnDeactivate_(False)
        # These windows paint their own soft edge.
        window.setHasShadow_(False)
        # The sprites are sRGB. By default every frame is tagged with the
        # display's own profile instead, and macOS parses that again each time,
        # which can cost more than drawing the frame.
        window.setColorSpace_(AppKit.NSColorSpace.sRGBColorSpace())
        window.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorStationary
            | AppKit.NSWindowCollectionBehaviorIgnoresCycle
        )
        # Qt floats every tool window, even one not asked to stay on top.
        if not on_top:
            window.setLevel_(AppKit.NSNormalWindowLevel)
    except Exception:
        log.exception("Could not adjust the native window")


def has_glass() -> bool:
    """True when windows here can blur what is behind them."""
    from PySide6.QtGui import QGuiApplication

    return AppKit is not None and QGuiApplication.platformName() == "cocoa"


def put_glass_behind(widget: QWidget) -> bool:
    """Blur whatever is behind a translucent window. False if it can't be done.

    Call it once the window is shown; calling it again does nothing. macOS turns
    the blur into a solid colour when Reduce Transparency is on.
    """
    try:
        window = _native_window(widget)
        if window is None:
            return False
        content = window.contentView()
        frame = content.superview()
        if any(view.identifier() == _GLASS for view in frame.subviews()):
            return True
        glass = AppKit.NSVisualEffectView.alloc().initWithFrame_(frame.bounds())
        glass.setIdentifier_(_GLASS)
        glass.setMaterial_(AppKit.NSVisualEffectMaterialHUDWindow)
        glass.setBlendingMode_(AppKit.NSVisualEffectBlendingModeBehindWindow)
        glass.setState_(AppKit.NSVisualEffectStateActive)
        glass.setAutoresizingMask_(
            AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable
        )
        # The page names itself, so leave just the buttons on the glass.
        window.setTitleVisibility_(AppKit.NSWindowTitleHidden)
        frame.addSubview_positioned_relativeTo_(
            glass, AppKit.NSWindowBelow, content
        )
        return True
    except Exception:
        log.exception("Could not put glass behind the window")
        return False


def take_focus(*, remember: bool = False) -> None:
    """Bring Glitch forward so the window about to be shown can be typed into.

    With `remember`, `return_focus` later goes back to the current app.
    """
    global _previous_app
    if AppKit is None:
        return
    app = AppKit.NSApplication.sharedApplication()
    _previous_app = (
        AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if remember and not app.isActive()
        else None
    )
    app.activateIgnoringOtherApps_(True)


def return_focus() -> None:
    """Hand the keyboard back to the app the user was in before."""
    global _previous_app
    previous, _previous_app = _previous_app, None
    if AppKit is None or previous is None:
        return
    # If the user has already clicked elsewhere, that choice stands.
    if AppKit.NSApplication.sharedApplication().isActive():
        previous.activateWithOptions_(0)
