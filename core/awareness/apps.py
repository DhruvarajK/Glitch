"""Process names to the handful of categories Glitch actually reacts to.

Only the executable name (on macOS, the app's bundle identifier) is ever
consulted. An unknown process maps to None and is ignored, which keeps the pet quiet about everything it does not
recognise rather than guessing.
"""
from __future__ import annotations

APP_CATEGORIES: dict[str, str] = {
    # Editors and IDEs
    "code.exe": "coding",
    "code - insiders.exe": "coding",
    "cursor.exe": "coding",
    "devenv.exe": "coding",
    "pycharm64.exe": "coding",
    "idea64.exe": "coding",
    "webstorm64.exe": "coding",
    "rider64.exe": "coding",
    "clion64.exe": "coding",
    "goland64.exe": "coding",
    "sublime_text.exe": "coding",
    "atom.exe": "coding",
    "zed.exe": "coding",
    # Terminals
    "windowsterminal.exe": "terminal",
    "wt.exe": "terminal",
    "powershell.exe": "terminal",
    "pwsh.exe": "terminal",
    "cmd.exe": "terminal",
    "alacritty.exe": "terminal",
    "mintty.exe": "terminal",
    "git-bash.exe": "terminal",
    "conemu64.exe": "terminal",
    "wezterm-gui.exe": "terminal",
    # Browsers
    "chrome.exe": "browser",
    "msedge.exe": "browser",
    "firefox.exe": "browser",
    "brave.exe": "browser",
    "opera.exe": "browser",
    "arc.exe": "browser",
    "vivaldi.exe": "browser",
    # Music
    "spotify.exe": "music",
    "itunes.exe": "music",
    "musicbee.exe": "music",
    "foobar2000.exe": "music",
    "aimp.exe": "music",
    "deezer.exe": "music",
    # Games and launchers
    "steam.exe": "gaming",
    "epicgameslauncher.exe": "gaming",
    "battle.net.exe": "gaming",
    "riotclientservices.exe": "gaming",
    "goggalaxy.exe": "gaming",
    "eadesktop.exe": "gaming",
    "ubisoftconnect.exe": "gaming",
    # Calls
    "zoom.exe": "meeting",
    "teams.exe": "meeting",
    "ms-teams.exe": "meeting",
    "webex.exe": "meeting",
    "gotomeeting.exe": "meeting",
    # Chat
    "discord.exe": "chat",
    "slack.exe": "chat",
    "telegram.exe": "chat",
    "whatsapp.exe": "chat",
    "signal.exe": "chat",
    # Design and media production
    "photoshop.exe": "design",
    "illustrator.exe": "design",
    "figma.exe": "design",
    "blender.exe": "design",
    "afterfx.exe": "design",
    "adobe premiere pro.exe": "design",
    "resolve.exe": "design",
    "gimp-2.10.exe": "design",
    "krita.exe": "design",
    # Writing and notes
    "winword.exe": "writing",
    "notion.exe": "writing",
    "obsidian.exe": "writing",
    "notepad.exe": "writing",
    "notepad++.exe": "writing",
    "typora.exe": "writing",
    # Documents and spreadsheets
    "excel.exe": "office",
    "powerpnt.exe": "office",
    "onenote.exe": "office",
    "acrobat.exe": "office",
    "acrord32.exe": "office",
    # Video
    "vlc.exe": "video",
    "mpc-hc64.exe": "video",
    "potplayermini64.exe": "video",
    "netflix.exe": "video",
    "obs64.exe": "video",
}

# The same thing for macOS, keyed by bundle identifier. See sensors_mac.py.
MAC_APP_CATEGORIES: dict[str, str] = {
    # Editors and IDEs
    "com.apple.dt.xcode": "coding",
    "com.microsoft.vscode": "coding",
    "com.microsoft.vscodeinsiders": "coding",
    "com.vscodium": "coding",
    "com.todesktop.230313mzl4w4u92": "coding",  # Cursor
    "com.exafunction.windsurf": "coding",
    "com.google.android.studio": "coding",
    "com.jetbrains.pycharm": "coding",
    "com.jetbrains.pycharm.ce": "coding",
    "com.jetbrains.intellij": "coding",
    "com.jetbrains.intellij.ce": "coding",
    "com.jetbrains.webstorm": "coding",
    "com.jetbrains.rider": "coding",
    "com.jetbrains.clion": "coding",
    "com.jetbrains.goland": "coding",
    "com.jetbrains.phpstorm": "coding",
    "com.sublimetext.4": "coding",
    "com.sublimetext.3": "coding",
    "com.barebones.bbedit": "coding",
    "com.panic.nova": "coding",
    "dev.zed.zed": "coding",
    # Terminals
    "com.apple.terminal": "terminal",
    "com.googlecode.iterm2": "terminal",
    "com.mitchellh.ghostty": "terminal",
    "com.github.wez.wezterm": "terminal",
    "dev.warp.warp-stable": "terminal",
    "net.kovidgoyal.kitty": "terminal",
    "org.alacritty": "terminal",
    "co.zeit.hyper": "terminal",
    # Browsers
    "com.apple.safari": "browser",
    "com.google.chrome": "browser",
    "com.microsoft.edgemac": "browser",
    "org.mozilla.firefox": "browser",
    "com.brave.browser": "browser",
    "com.operasoftware.opera": "browser",
    "com.vivaldi.vivaldi": "browser",
    "company.thebrowser.browser": "browser",  # Arc
    # Music
    "com.apple.music": "music",
    "com.spotify.client": "music",
    "com.deezer.deezer-desktop": "music",
    "com.tidal.desktop": "music",
    # Games and launchers
    "com.valvesoftware.steam": "gaming",
    "com.epicgames.epicgameslauncher": "gaming",
    "com.gog.galaxy": "gaming",
    "net.battle.app": "gaming",
    "com.apple.games": "gaming",
    "com.apple.chess": "gaming",
    # Calls
    "us.zoom.xos": "meeting",
    "com.microsoft.teams": "meeting",
    "com.microsoft.teams2": "meeting",
    "com.webex.meetingmanager": "meeting",
    "com.apple.facetime": "meeting",
    # Chat
    "com.apple.mobilesms": "chat",
    "com.hnc.discord": "chat",
    "com.tinyspeck.slackmacgap": "chat",
    "ru.keepcoder.telegram": "chat",
    "org.telegram.desktop": "chat",
    "net.whatsapp.whatsapp": "chat",
    "org.whispersystems.signal-desktop": "chat",
    # Design and media production
    "com.adobe.photoshop": "design",
    "com.adobe.illustrator": "design",
    "com.adobe.aftereffects": "design",
    "com.figma.desktop": "design",
    "com.bohemiancoding.sketch3": "design",
    "com.apple.finalcut": "design",
    "com.apple.imovieapp": "design",
    "com.blackmagic-design.davinciresolve": "design",
    "org.blenderfoundation.blender": "design",
    "org.gimp.gimp-2.10": "design",
    "org.kde.krita": "design",
    # Writing and notes
    "com.apple.notes": "writing",
    "com.apple.textedit": "writing",
    "com.apple.iwork.pages": "writing",
    "com.apple.pages": "writing",
    "com.microsoft.word": "writing",
    "notion.id": "writing",
    "md.obsidian": "writing",
    "abnerworks.typora": "writing",
    "net.shinyfrog.bear": "writing",
    # Documents and spreadsheets
    "com.apple.preview": "office",
    "com.apple.iwork.numbers": "office",
    "com.apple.numbers": "office",
    "com.apple.iwork.keynote": "office",
    "com.apple.keynote": "office",
    "com.microsoft.excel": "office",
    "com.microsoft.powerpoint": "office",
    "com.microsoft.onenote.mac": "office",
    "com.adobe.acrobat.pro": "office",
    "com.adobe.reader": "office",
    # Video
    "org.videolan.vlc": "video",
    "com.colliderli.iina": "video",
    "com.apple.quicktimeplayerx": "video",
    "com.apple.tv": "video",
    "com.obsproject.obs-studio": "video",
}

# How a category is described to the model and in canned lines.
CATEGORY_LABELS: dict[str, str] = {
    "coding": "a code editor",
    "terminal": "a terminal",
    "browser": "a web browser",
    "music": "a music player",
    "gaming": "a game launcher",
    "meeting": "a video call app",
    "chat": "a chat app",
    "design": "a design or video editing app",
    "writing": "a writing app",
    "office": "a document or spreadsheet app",
    "video": "a video player",
}

# Categories where an unprompted interruption would be genuinely unwelcome.
QUIET_CATEGORIES = frozenset({"meeting", "gaming", "video"})


def categorise(process: str | None) -> str | None:
    """The category for an executable name or bundle id, or None if unrecognised."""
    if not process:
        return None
    name = process.strip().lower()
    return APP_CATEGORIES.get(name) or MAC_APP_CATEGORIES.get(name)


def label_for(category: str | None) -> str:
    return CATEGORY_LABELS.get(category or "", "an app")


def is_quiet(category: str | None) -> bool:
    """True when the foreground app means Glitch should keep to itself."""
    return category in QUIET_CATEGORIES
