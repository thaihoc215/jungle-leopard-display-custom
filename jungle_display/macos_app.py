"""Creates `Jungle Display.app`, so the app opens from Spotlight, Finder or the Dock.

    .venv/bin/python -m jungle_display.macos_app

The app only points at this folder; run the command again after moving the folder.
"""

from __future__ import annotations

import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
APP = Path.home() / "Applications" / "Jungle Display.app"
IDENTIFIER = "local.jungle-display"


def launcher_script() -> str:
    # Not resolved: the link inside .venv is what makes Python find the installed packages
    return (f"#!/bin/sh\ncd {shlex.quote(str(PROJECT))} || exit 1\n"
            f"exec {shlex.quote(str(Path(sys.prefix) / 'bin' / 'python'))} -m jungle_display gui \"$@\"\n")


def _write_icon(target: Path) -> None:
    from .gui import icon_image
    with tempfile.TemporaryDirectory() as folder:
        iconset = Path(folder) / "icon.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            icon_image(size).save(iconset / f"icon_{size}x{size}.png")
            icon_image(size * 2).save(iconset / f"icon_{size}x{size}@2x.png")
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", "-o", str(target), str(iconset)], check=True)


def install(app: Path = APP) -> Path:
    if app.exists():
        shutil.rmtree(app)
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Resources").mkdir()
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Jungle Display", "CFBundleDisplayName": "Jungle Display",
        "CFBundleIdentifier": IDENTIFIER, "CFBundleExecutable": "launch", "CFBundleIconFile": "icon",
        "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0", "NSHighResolutionCapable": True,
    }))
    script = app / "Contents" / "MacOS" / "launch"
    script.write_text(launcher_script(), encoding="utf-8")
    script.chmod(0o755)
    _write_icon(app / "Contents" / "Resources" / "icon.icns")
    # A local signature lets macOS remember the folder permission the user grants
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True, capture_output=True)
    return app


if __name__ == "__main__":
    print(f"Created {install()}")
