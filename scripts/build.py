"""Build Glitch.exe on Windows, or Glitch.app on macOS.

    python scripts/build.py

Validates the assets first, because a broken manifest is much easier to fix
here than inside a packaged executable.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str]) -> int:
    print("$", " ".join(command))
    return subprocess.call(command, cwd=ROOT)


def reduce_sprites() -> None:
    """Make the small sprite copies the app would otherwise make on first use."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    from PySide6.QtGui import QGuiApplication

    from core.animation import sprite_loader
    from core.animation.registry import AnimationRegistry

    app = QGuiApplication([])
    target = ROOT / "build" / "reduced"
    shutil.rmtree(target, ignore_errors=True)
    sprite_loader.CACHE_DIR = target
    registry = AnimationRegistry()
    for name in registry.clip_names():
        registry.clip(name)
    del app
    print(f"Reduced {len(list(target.rglob('*.png')))} sprite sheet(s)")


def main() -> int:
    if run([sys.executable, "scripts/validate_assets.py"]) != 0:
        print("Asset validation failed; not building.")
        return 1

    if run([sys.executable, "-m", "pytest", "-q"]) != 0:
        print("Tests failed; not building.")
        return 1

    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller is not installed. Run: pip install pyinstaller")
        return 1

    reduce_sprites()
    code = run([sys.executable, "-m", "PyInstaller", "--noconfirm", "glitch.spec"])
    if code == 0:
        name = "Glitch.app" if sys.platform == "darwin" else "Glitch.exe"
        print(f"\nBuilt {ROOT / 'dist' / name}")
    return code


if __name__ == "__main__":
    sys.exit(main())
