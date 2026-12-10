#!/bin/bash
# =============================================================================
# build_appimage.sh — package TVV Man as a single Linux file (AppImage)
# =============================================================================
#
# An AppImage is one file that a user downloads, marks executable and runs:
# no Python, no pip, no installation. This script makes one in two steps.
#
#   1. PyInstaller gathers Python itself, the packages TVV Man uses and TVV
#      Man's own files into one folder (dist/tvvman/).
#   2. appimagetool wraps that folder into dist/TVV_Man-x86_64.AppImage.
#
# RUN IT ON LINUX, from the TVV Man folder, inside its virtual environment:
#
#     .venv/bin/pip install pyinstaller
#     packaging/build_appimage.sh
#
# WHAT IS NOT INSIDE THE APPIMAGE (the user's machine must have them):
#   - FFmpeg 6.1+ . Kept out on purpose: hardware encoding depends on the
#     machine's own FFmpeg and drivers, and bundling it roughly doubles the
#     size. TVV Man says so plainly if it is missing.
#   - A Chrome-family browser, for the app window (optional).
#
# Build on the OLDEST Linux you want to support: an AppImage built on a new
# system may not start on an older one.

set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON=${PYTHON:-.venv/bin/python}
BUILD=build/appimage
APPDIR=$BUILD/TVV_Man.AppDir
TOOL=$BUILD/appimagetool
OUT=dist/TVV_Man-x86_64.AppImage

rm -rf build/tvvman dist/tvvman "$APPDIR" "$OUT"
mkdir -p "$BUILD"

# --- 1. PyInstaller ----------------------------------------------------------
# --add-data SRC:DEST   files TVV Man reads at run time. The engine is added
#                       as plain files, not compiled in, because a channel
#                       runs it as a script (tvvman --engine).
# --hidden-import       modules PyInstaller can't see are needed: the engine's
#                       imports (it isn't analysed, being data), the tray
#                       backend chosen at run time, and waitress's internals.
"$PYTHON" -m PyInstaller --noconfirm --clean --onedir --name tvvman \
    --distpath dist --workpath build/tvvman --specpath build \
    --add-data "$PWD/console.html:." \
    --add-data "$PWD/viewer.html:." \
    --add-data "$PWD/engine/*.py:engine" \
    --add-data "$PWD/engine/hls.min.js:engine" \
    --add-data "$PWD/engine/DejaVuSans-Bold.ttf:engine" \
    --hidden-import sqlite3 --hidden-import random --hidden-import tempfile \
    --hidden-import math --hidden-import runpy --hidden-import yaml \
    --hidden-import pystray._appindicator --hidden-import pystray._gtk --hidden-import pystray._xorg \
    --collect-submodules waitress \
    --exclude-module numpy --exclude-module cryptography --exclude-module tkinter \
    tvvman.py

# The tray icon's toolkit brings along every desktop icon theme and every
# translation of its own dialogs (most of the package's size). TVV Man shows
# none of them: its tray menu is drawn by the desktop, its window by the
# browser. Left in: schemas and anything else the toolkit needs to start.
rm -rf dist/tvvman/_internal/share/icons dist/tvvman/_internal/share/locale \
       dist/tvvman/_internal/share/themes

# Every licence the build must carry (TVV Man's, hls.js, the font, Python and
# each bundled package): see packaging/collect_licenses.py.
"$PYTHON" packaging/collect_licenses.py dist/tvvman

# --- 2. The AppDir: the folder layout an AppImage is made from ----------------
mkdir -p "$APPDIR/usr/bin"
cp -a dist/tvvman/. "$APPDIR/usr/bin/"

# AppRun is what runs when the AppImage is started.
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/tvvman" "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/tvvman.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=TVV Man
Comment=Run your own TV channels
Exec=tvvman
Icon=tvvman
Categories=AudioVideo;Video;
StartupWMClass=tvvman
EOF

# The icon is drawn by the same code that draws the tray icon.
"$PYTHON" -c "import tvvman; tvvman.tray_image().resize((256, 256)).save('$APPDIR/tvvman.png')"

# --- 3. appimagetool ----------------------------------------------------------
# Exact releases, checked by SHA-256: what goes into a download people run
# must not change because a "continuous" build moved. The runtime (the part
# that starts first on the user's machine) is given to the tool rather than
# fetched by it, for the same reason. To update: new tag, new hash (GitHub
# shows each release file's sha256), then a test build on a newer distro.
fetch() {   # url, file, sha256
    if [ ! -f "$2" ] || ! echo "$3  $2" | sha256sum -c --status; then
        echo "Downloading $(basename "$2")..."
        curl -fsSL -o "$2" "$1"
        echo "$3  $2" | sha256sum -c --status || { echo "Checksum mismatch: $2" >&2; rm -f "$2"; exit 1; }
    fi
}
fetch https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage \
      "$TOOL" ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
fetch https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 \
      "$BUILD/runtime-x86_64" 2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d
chmod +x "$TOOL"

# --appimage-extract-and-run: lets the tool itself run on systems without FUSE.
ARCH=x86_64 "$TOOL" --appimage-extract-and-run --runtime-file "$BUILD/runtime-x86_64" "$APPDIR" "$OUT"

echo
echo "Built: $OUT ($(du -h "$OUT" | cut -f1))"
