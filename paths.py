"""
paths.py — Where TVV Man's own files are, and where your data goes
===================================================================

Two folders, which are the same folder when running from source and
different ones in a packaged build:

  APP_DIR    TVV Man's own files: the console page, the master viewer
             page, the engine. Read-only in a packaged build.

  DATA_DIR   Everything that is yours: channel folders, settings.json,
             the tunnel token (.env), logs. Always writable.

Running from source (python tvvman.py), both are the folder the code is in,
exactly as before — channels sit next to the code.

In a packaged build (AppImage / .exe) the program files are sealed inside
the package, so DATA_DIR is a folder named "TVV Man" in your home folder,
created on first start.

Set TVVMAN_HOME to put DATA_DIR anywhere else, in either case.

It also makes sure programs started from a packaged Linux build (FFmpeg,
the browser) use the machine's libraries: see restore_library_path().
"""

import os
import sys
from pathlib import Path

# PyInstaller sets sys.frozen and unpacks the program files to sys._MEIPASS.
FROZEN = bool(getattr(sys, "frozen", False))

APP_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)).resolve()

if os.getenv("TVVMAN_HOME"):
    DATA_DIR = Path(os.environ["TVVMAN_HOME"]).expanduser().resolve()
elif FROZEN:
    DATA_DIR = Path.home() / "TVV Man"
else:
    DATA_DIR = APP_DIR

DATA_DIR.mkdir(parents=True, exist_ok=True)

# Programs shipped alongside a packaged build (the Windows build includes
# FFmpeg; cloudflared can be dropped in too) live in the same folder as the
# program itself. Putting that folder first on PATH means they are used in
# preference to whatever the machine has, by this process and by every
# channel it starts. Only done when FFmpeg is actually there.
if FROZEN:
    _program_dir = Path(sys.executable).resolve().parent
    if any((_program_dir / name).is_file() for name in ("ffmpeg.exe", "ffmpeg")):
        os.environ["PATH"] = str(_program_dir) + os.pathsep + os.environ.get("PATH", "")


def restore_library_path(environ) -> None:
    """
    Give programs we start the machine's own libraries, not the package's.

    On Linux the packaged build's launcher points LD_LIBRARY_PATH at the
    libraries inside the package (built on an older system), and every
    program started from here would inherit it. FFmpeg and the browser then
    load those old libraries in place of the machine's and fail to start
    ("GLIBCXX_... not found"). The launcher keeps the original value in
    LD_LIBRARY_PATH_ORIG: put that back, or remove the variable if there was
    none. This program is unaffected: its libraries were found at start.
    """
    original = environ.get("LD_LIBRARY_PATH_ORIG")
    if original is not None:
        environ["LD_LIBRARY_PATH"] = original
    else:
        environ.pop("LD_LIBRARY_PATH", None)


if FROZEN and sys.platform.startswith("linux"):
    restore_library_path(os.environ)


def engine_command(engine_dir: Path = None) -> list:
    """
    The command that starts one channel's broadcaster.

    From source that is "python engine/main.py". A packaged build has no
    separate Python to run a script with — the program itself is the only
    executable — so it starts itself again with --engine, which tvvman.py
    recognises and hands over to the engine.
    """
    if FROZEN:
        return [sys.executable, "--engine"]
    return [sys.executable, str((engine_dir or APP_DIR / "engine") / "main.py")]
