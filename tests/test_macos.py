"""The macOS side: app names, window geometry, launching and login items.

Everything is fed fabricated system answers, so these run on any platform.
"""
from __future__ import annotations

import plistlib
import sys

import pytest

from core.awareness.apps import CATEGORY_LABELS, MAC_APP_CATEGORIES, categorise
from core.persistence.config import ConfigManager
from core.screen.geometry import Rect
from core.screen.mac_windows import MacPlatformSource
from core.tools import launcher
from ui import autostart


# --------------------------------------------------------------- categories
def test_bundle_identifiers_are_recognised():
    assert categorise("com.microsoft.VSCode") == "coding"
    assert categorise("com.apple.Terminal") == "terminal"
    assert categorise("com.example.unheard-of") is None


def test_every_mac_entry_can_actually_match():
    # Lookups are lowercased, so an uppercase key would never be found.
    assert all(key == key.lower() for key in MAC_APP_CATEGORIES)
    assert set(MAC_APP_CATEGORIES.values()) <= set(CATEGORY_LABELS)


# ------------------------------------------------------------------ windows
def window(**overrides) -> dict:
    info = {
        "kCGWindowLayer": 0,
        "kCGWindowOwnerPID": -1,
        "kCGWindowAlpha": 1.0,
        "kCGWindowNumber": 7,
        "kCGWindowBounds": {"X": 10.0, "Y": 50.0, "Width": 800.0, "Height": 600.0},
    }
    return info | overrides


def test_an_ordinary_window_is_a_platform():
    platform = MacPlatformSource()._platform_for(window())
    assert platform is not None
    assert (platform.handle, platform.rect) == (7, Rect(10, 50, 800, 600))


@pytest.mark.parametrize(
    "overrides",
    [
        {"kCGWindowLayer": 25},  # the menu bar
        {"kCGWindowAlpha": 0.0},
        {"kCGWindowBounds": {"X": 0, "Y": 33, "Width": 1470, "Height": 32}},
        {"kCGWindowBounds": None},
    ],
)
def test_things_that_are_not_really_windows_are_skipped(overrides):
    assert MacPlatformSource()._platform_for(window(**overrides)) is None


def test_glitch_does_not_stand_on_itself():
    source = MacPlatformSource()
    own = window(kCGWindowOwnerPID=source._own_pid)
    assert source._platform_for(own) is None


# ----------------------------------------------------------------- launcher
@pytest.fixture()
def mac_apps(tmp_path, monkeypatch):
    (tmp_path / "Spotify.app").mkdir()
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "MAC_APP_DIRS", (tmp_path,))
    return tmp_path


def test_apps_open_by_name_without_a_shell(mac_apps, tmp_path, monkeypatch):
    config = ConfigManager(tmp_path / "config.json")
    config.set("app_whitelist", {"spotify": "Spotify"})
    seen = {}
    monkeypatch.setattr(
        launcher.subprocess, "Popen", lambda args, **kw: seen.update(kw, args=args)
    )

    assert launcher.AppLauncher(config).launch("spotify").ok
    assert seen["args"] == ["/usr/bin/open", "-a", str(mac_apps / "Spotify.app")]
    assert seen["shell"] is False


def test_a_missing_mac_app_is_reported(mac_apps, tmp_path):
    config = ConfigManager(tmp_path / "config.json")
    config.set("app_whitelist", {"ghost": "No Such App"})
    result = launcher.AppLauncher(config).launch("ghost")
    assert not result.ok and "couldn't find" in result.message


def test_a_relative_path_is_not_searched_for(mac_apps):
    assert launcher._find_mac_app("../Spotify") is None


# -------------------------------------------------------------- login items
def test_the_login_item_is_written_and_removed(tmp_path, monkeypatch):
    agent = tmp_path / "LaunchAgents" / "glitch.plist"
    monkeypatch.setattr(autostart.sys, "platform", "darwin")
    monkeypatch.setattr(autostart, "LAUNCH_AGENT", agent)

    assert autostart.set_autostart(True)
    assert autostart.is_autostart_enabled()
    entry = plistlib.loads(agent.read_bytes())
    assert entry["RunAtLoad"] is True and entry["ProgramArguments"]

    assert autostart.set_autostart(False)
    assert not autostart.is_autostart_enabled()
    assert autostart.set_autostart(False)  # already gone is not an error


def test_the_menu_bar_icon_adapts_to_light_and_dark(qt_gui_app, tmp_path):
    from core.persistence.config import ConfigManager
    from ui.tray import TrayController

    icon = TrayController(ConfigManager(tmp_path / "c.json")).tray.icon()
    assert not icon.isNull()
    assert icon.isMask() == (sys.platform == "darwin")
