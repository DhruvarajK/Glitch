"""Starting Glitch when the user logs in.

Windows uses the per-user Run key and macOS a per-user launch agent. Only the
current user's settings are touched, and only when asked for from settings.
"""
from __future__ import annotations

import plistlib
import sys
from pathlib import Path

from core.utils.constants import APP_NAME, BUNDLE_ID
from core.utils.logger import get_logger

log = get_logger("autostart")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"


def _launch_command() -> str:
    """The command Windows should run at logon."""
    executable = Path(sys.executable)
    if executable.stem.lower() not in ("python", "pythonw"):
        return f'"{executable}"'  # frozen build: the exe launches itself
    script = Path(sys.argv[0]).resolve()
    # pythonw keeps the console window from appearing at logon.
    windowless = executable.with_name("pythonw.exe")
    runner = windowless if windowless.exists() else executable
    return f'"{runner}" "{script}"'


def _mac_launch_arguments() -> list[str]:
    """The argument vector launchd should run at login."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(sys.argv[0]).resolve())]


def _set_mac_autostart(enabled: bool) -> bool:
    """Write or remove the launch agent, which takes effect at the next login."""
    try:
        if enabled:
            LAUNCH_AGENT.parent.mkdir(parents=True, exist_ok=True)
            with LAUNCH_AGENT.open("wb") as file:
                plistlib.dump(
                    {
                        "Label": BUNDLE_ID,
                        "ProgramArguments": _mac_launch_arguments(),
                        "RunAtLoad": True,
                        "ProcessType": "Interactive",
                    },
                    file,
                )
            log.info("Autostart enabled")
        else:
            LAUNCH_AGENT.unlink(missing_ok=True)
            log.info("Autostart disabled")
        return True
    except OSError:
        log.exception("Could not update the launch agent")
        return False


def set_autostart(enabled: bool) -> bool:
    """Add or remove the login entry. Returns False if the system refused."""
    if sys.platform == "darwin":
        return _set_mac_autostart(enabled)
    if sys.platform != "win32":
        log.info("Autostart is not supported on this system")
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _launch_command())
                log.info("Autostart enabled")
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                    log.info("Autostart disabled")
                except FileNotFoundError:
                    pass  # already absent
        return True
    except OSError:
        log.exception("Could not update the autostart entry")
        return False


def is_autostart_enabled() -> bool:
    if sys.platform == "darwin":
        return LAUNCH_AGENT.exists()
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except (OSError, FileNotFoundError):
        return False
