"""
collect_licenses.py — put every licence a build must carry into one folder
==========================================================================

A packaged TVV Man contains other people's work: Python itself, the Python
packages it uses, hls.js, the DejaVu font and, in the Windows build, FFmpeg.
Their licences ask for their notices to travel with them. Both build scripts
run this after PyInstaller:

    python packaging/collect_licenses.py <build folder> [--ffmpeg <ffmpeg.exe>]

It writes into <build folder>/licenses/:

  LICENSE, THIRD-PARTY-NOTICES.md   TVV Man's own licence and the overview
  *.txt from licenses/              full texts for hls.js, DejaVu, (L)GPL
  python/                           Python's own licence
  python-packages/<name>/           every installed package's licence files,
                                    read from its metadata, so the list can
                                    never fall behind requirements.txt
  FFMPEG.txt                        with --ffmpeg: which FFmpeg was bundled
                                    (its -version output) and where to get
                                    the matching source, as GPLv3 requires

Packages used only to build (pip, setuptools, wheel, PyInstaller and its
helpers) are skipped: they are not inside the build.
"""
import shutil
import subprocess
import sys
import sysconfig
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_ONLY = {"pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib",
              "altgraph", "pefile", "pywin32-ctypes", "macholib", "packaging"}
LICENCE_WORDS = ("licen", "copying", "notice", "authors")


def package_licences(out: Path) -> list:
    names = []
    for dist in sorted(distributions(), key=lambda d: d.metadata["Name"].lower()):
        name = dist.metadata["Name"]
        if name.lower() in BUILD_ONLY:
            continue
        files = [f for f in (dist.files or [])
                 if any(w in f.name.lower() for w in LICENCE_WORDS) and ".dist-info" in str(f)]
        target = out / "python-packages" / name
        target.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copyfile(f.locate(), target / f.name)
        stated = dist.metadata.get("License-Expression") or (dist.metadata.get("License") or "").split("\n")[0]
        (target / "PACKAGE.txt").write_text(f"{name} {dist.version}\nLicence: {stated or 'see files'}\n",
                                            encoding="utf-8")
        names.append(f"{name} {dist.version}")
    return names


def python_licence(out: Path) -> None:
    for place in (Path(sys.base_prefix) / "LICENSE.txt",
                  Path(sysconfig.get_paths()["stdlib"]) / "LICENSE.txt"):
        if place.exists():
            (out / "python").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(place, out / "python" / "LICENSE.txt")
            return
    print("warning: Python's LICENSE.txt was not found; add it to the build by hand")


def ffmpeg_notice(out: Path, ffmpeg: str) -> None:
    version = subprocess.run([ffmpeg, "-hide_banner", "-version"], capture_output=True,
                             encoding="utf-8", errors="replace").stdout.strip()
    (out / "FFMPEG.txt").write_text(
        "This build includes ffmpeg.exe and ffprobe.exe from the FFmpeg project\n"
        "(https://ffmpeg.org). They are separate programs that TVV Man runs; they are\n"
        "licensed under the GNU General Public License version 3 (GPL-3.0.txt here),\n"
        "not under TVV Man's MIT licence.\n\n"
        "The source code for this exact version is available from\n"
        "https://ffmpeg.org/download.html (release archives and git tags), and the build\n"
        "configuration is listed below. If you cannot obtain it there, ask the TVV Man\n"
        "maintainers through the project's GitHub page and a copy will be provided.\n\n"
        "ffmpeg -version:\n\n" + version + "\n", encoding="utf-8")


def main(argv: list) -> int:
    if not argv:
        print(__doc__)
        return 2
    out = Path(argv[0]) / "licenses"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md"):
        shutil.copyfile(ROOT / name, out / name)
    for text in (ROOT / "licenses").glob("*.txt"):
        shutil.copyfile(text, out / text.name)
    python_licence(out)
    packages = package_licences(out)
    if "--ffmpeg" in argv:
        ffmpeg_notice(out, argv[argv.index("--ffmpeg") + 1])
    print(f"Licences collected in {out} ({len(packages)} Python packages)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
