# PyInstaller build spec for Glitch.
#
#   pyinstaller glitch.spec
#
# Produces dist/Glitch.exe on Windows and dist/Glitch.app on macOS, each with
# the assets bundled. A build only runs on the system it was made on. User data (config.json,
# glitch.db, the API key) is never packaged: it is created in the user's
# application-data directory on first launch.
import sys
from pathlib import Path

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT))

from core.utils.constants import APP_VERSION, BUNDLE_ID

IS_MACOS = sys.platform == "darwin"

# Made by scripts/build.py. Without them the app makes its own on first use.
REDUCED = ROOT / "build" / "reduced" / "sprites"
reduced_sprites = (
    [(str(REDUCED), "assets/sprites-reduced")] if REDUCED.exists() else []
)

if IS_MACOS:
    platform_imports = [
        # keyring resolves its backend at runtime.
        "keyring.backends.macOS",
        # Imported only once the user first speaks to Glitch.
        "core.voice.apple",
        "AVFoundation",
        "Speech",
    ]
else:
    platform_imports = [
        "keyring.backends.Windows",
        # The awareness sensors import these lazily.
        "win32api",
        "win32con",
        "win32gui",
        "win32process",
    ]

block_cipher = None

a = Analysis(
    ["main.py"],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / "assets" / "animations"), "assets/animations"),
        (str(ROOT / "assets" / "icons"), "assets/icons"),
        (str(ROOT / "assets" / "sounds"), "assets/sounds"),
        *reduced_sprites,
    ],
    hiddenimports=[
        # QSoundEffect is imported lazily so the cues keep working headless.
        "PySide6.QtMultimedia",
        *platform_imports,
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.Qt3DCore",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtQuick",
        "PySide6.QtQml",
    ],
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if IS_MACOS:
    # An .app is a folder already, so the files stay unpacked inside it. A
    # one-file build would have to extract itself on every launch.
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="Glitch",
        console=False,
    )
    files = COLLECT(exe, a.binaries, a.datas, name="Glitch")
    app = BUNDLE(
        files,
        name="Glitch.app",
        icon=str(ROOT / "assets" / "icons" / "glitch.icns"),
        bundle_identifier=BUNDLE_ID,
        version=APP_VERSION,
        info_plist={
            "LSUIElement": True,  # menu bar only: no Dock icon
            "NSHighResolutionCapable": True,
            # Without these two, macOS ends the app the moment it asks.
            "NSMicrophoneUsageDescription": (
                "Glitch listens only while you dictate a message to it."
            ),
            "NSSpeechRecognitionUsageDescription": (
                "Glitch turns what you dictate into text, on this Mac."
            ),
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name="Glitch",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        runtime_tmpdir=None,
        console=False,  # no console window for a tray application
        icon=str(ROOT / "assets" / "icons" / "glitch.ico")
        if (ROOT / "assets" / "icons" / "glitch.ico").exists()
        else None,
    )
