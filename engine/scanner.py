"""
scanner.py — Media File Discovery
===================================

Walks the media directory and finds all shows and intermissions.
Does NOT apply any filtering or configuration — just reports what's there.
Filtering based on shows.yaml happens later in the schedule engine.

DIRECTORY STRUCTURE EXPECTED:
  /media/
    ShowName/
      episode01.mkv
      episode02.mkv
    AnotherShow/
      ...
    Intermissions/          ← name configurable via INTERMISSION_DIR
      short/                ← TYPE (first level)
        anime/              ← GROUP (second level)
          clip1.mp4
          clip2.mp4
        comedy/
          clip3.mp4
      bumper/
        vintage/
          bump01.mp4

RETURNS:
  {
    "shows": {
      "ShowName": [
        {"episode_index": 0, "episode_title": "ep01.mkv", "path": "/media/ShowName/ep01.mkv"},
        ...
      ]
    },
    "intermissions": [
      {"title": "clip1.mp4", "path": "/media/Intermissions/short/anime/clip1.mp4",
       "tags": {"type": "short", "group": "anime"}},
      ...
    ]
  }
"""

import re
import struct
import sys
from pathlib import Path
from typing import Optional

# File extensions treated as video files.
# Add extensions here if you have formats not listed.
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".m4v", ".webm"}


# =============================================================================
# SHORTCUTS — one file in several places without copying it
# =============================================================================
# A show or intermission folder may hold a pointer to a video kept somewhere
# else, so the same file can be in several groups. Two kinds work:
#
#   symbolic links    Linux, and Windows drives that have them. Nothing to
#                     do: the system opens the real file when asked.
#   Windows shortcuts ("Name - Shortcut.lnk", made with right-click → Create
#                     shortcut). These are small files that only Explorer
#                     understands, so the target is read out of them here.
#                     It is the only kind an exFAT or FAT drive can hold.
#
# In the library a shortcut is an entry of its own: it is listed under the
# NAME OF THE FILE IT POINTS TO, remembered by its own path (so the same
# video in two folders is two entries, each with its own played mark), and
# opened through real_path() whenever it is actually read.

SHORTCUT_EXTENSION = ".lnk"
_ANSI = "mbcs" if sys.platform == "win32" else "cp1252"


def shortcut_target(shortcut) -> Optional[Path]:
    """
    The file a Windows shortcut points to, or None if it can't be read or
    the file isn't there. The format is Microsoft's "Shell Link" (MS-SHLLINK):
    a fixed header, then optional blocks that its flags announce.
    """
    shortcut = Path(shortcut)
    try:
        data = shortcut.read_bytes()
    except OSError:
        return None
    if len(data) < 0x4C or data[:4] != b"\x4c\x00\x00\x00":
        return None
    try:
        flags = struct.unpack_from("<I", data, 0x14)[0]
        at = 0x4C
        candidates = []

        def text(offset):               # a NUL-ended string in the system's own encoding
            end = data.index(b"\x00", offset)
            return data[offset:end].decode(_ANSI, errors="replace")

        def wide(offset):               # a NUL-ended UTF-16 string
            end = offset
            while data[end:end + 2] != b"\x00\x00":
                end += 2
            return data[offset:end].decode("utf-16-le", errors="replace")

        if flags & 0x01:                # a list of shell items: skipped
            at += 2 + struct.unpack_from("<H", data, at)[0]
        if flags & 0x02:                # where the target was when the shortcut was made
            size, header, info_flags, _, base, network, suffix = struct.unpack_from("<7I", data, at)
            if header >= 0x24:          # the same paths again, in Unicode: the ones to trust
                base_wide, suffix_wide = struct.unpack_from("<2I", data, at + 0x1C)
                if info_flags & 0x01 and base_wide:
                    candidates.append(wide(at + base_wide) + (wide(at + suffix_wide) if suffix_wide else ""))
            if info_flags & 0x01 and base:
                candidates.append(text(at + base) + (text(at + suffix) if suffix else ""))
            if info_flags & 0x02 and network:       # on a network share
                share = text(at + network + struct.unpack_from("<I", data, at + network + 8)[0])
                candidates.append(share.rstrip("\\") + "\\" + (text(at + suffix) if suffix else ""))
            at += size
        # Then up to five strings: description, relative path, working folder, arguments, icon.
        for bit in (0x04, 0x08, 0x10, 0x20, 0x40):
            if not flags & bit:
                continue
            count = struct.unpack_from("<H", data, at)[0]
            at += 2
            if flags & 0x80:
                value, at = data[at:at + count * 2].decode("utf-16-le", errors="replace"), at + count * 2
            else:
                value, at = data[at:at + count].decode(_ANSI, errors="replace"), at + count
            if bit == 0x08:
                # Relative to the shortcut's own folder. It is always in
                # Unicode, and still right after the whole library moves
                # to another drive letter, so it is tried first.
                candidates.insert(0, str(shortcut.parent / value.replace("\\", "/")))
    except (struct.error, ValueError, IndexError):
        return None
    for candidate in candidates:
        try:
            path = Path(candidate)
            if path.is_file():
                return path.resolve()
        except (OSError, ValueError):
            continue
    return None


def playable(entry: Path) -> Optional[Path]:
    """
    The video file a folder entry stands for: itself, or the file a
    shortcut points to. None for anything else (or a shortcut whose file
    has gone).
    """
    try:
        if not entry.is_file():
            return None
    except OSError:
        return None
    suffix = entry.suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        return entry
    if suffix == SHORTCUT_EXTENSION:
        target = shortcut_target(entry)
        if target is not None and target.suffix.lower() in VIDEO_EXTENSIONS:
            return target
    return None


def real_path(path) -> Path:
    """
    The file to actually open for a library entry. For a shortcut whose
    file has gone, a path that doesn't exist — so it is reported as missing
    and dropped at the next scan, like any other file that disappears.
    """
    path = Path(path)
    if path.suffix.lower() != SHORTCUT_EXTENSION:
        return path
    return shortcut_target(path) or path.with_name(path.name + " (target not found)")


def natural_key(name: str) -> list:
    """
    Sort key that reads numbers as numbers: "2x01" before "10x01",
    "Episode 9" before "Episode 10". Plain alphabetical order puts season 10
    ahead of season 2, so a show played "in order" started in the wrong place.
    """
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def scan_media(root_path: Path, intermission_dir_name: str = "intermissions"):
    """
    Scan the media root and discover all shows and intermissions.

    Args:
        root_path:            Path to media root (e.g. /media)
        intermission_dir_name: Name of the intermissions folder (case-sensitive)

    Returns:
        dict with "shows" and "intermissions" keys (see module docstring)
    """
    shows = {}
    intermissions = []

    if not root_path.exists():
        return {"shows": {}, "intermissions": []}

    for entry in root_path.iterdir():
        # Folders whose names start with a dot are hidden: system folders, or
        # things set aside on purpose. They are never shows or groups — here
        # or in the console's own listing, so the two always agree.
        if not entry.is_dir() or entry.name.startswith("."):
            continue

        # =====================================================================
        # INTERMISSIONS
        # =====================================================================
        if entry.name == intermission_dir_name:
            for f in entry.rglob("*"):
                if f.suffix.lower() not in VIDEO_EXTENSIONS and f.suffix.lower() != SHORTCUT_EXTENSION:
                    continue
                if any(part.startswith(".") for part in f.relative_to(entry).parts):
                    continue        # inside a hidden folder, or a hidden file
                video = playable(f)             # itself, or what a shortcut points to
                if video is None:
                    continue

                # Parse the directory structure for type and group.
                # rel.parts gives us the path components relative to the
                # Intermissions/ directory.
                rel = f.relative_to(entry).parts

                # Need at least one directory level (the type)
                if len(rel) < 2:
                    continue  # File directly in Intermissions/ — skip, no type

                tags = {
                    "type": rel[0].lower(),
                }

                if len(rel) == 2:
                    # File is directly inside the type directory with no group:
                    # Intermissions/short/clip.mp4
                    # Assign to a synthetic "_ungrouped" group.
                    tags["group"] = "_ungrouped"
                else:
                    # Normal two-level structure:
                    # Intermissions/short/anime/clip.mp4
                    tags["group"] = rel[1].lower()

                intermissions.append({
                    "title": video.name,
                    "path": str(f),
                    "tags": tags,
                })

            continue  # Don't treat the Intermissions directory as a show

        # =====================================================================
        # SHOWS
        # =====================================================================
        # Every non-Intermissions directory is treated as a potential show.
        # Filtering based on shows.yaml happens in the schedule engine —
        # the scanner just reports everything it finds.

        # Sort episodes by filename, numbers read as numbers.
        # This determines sequential playback order.
        # A shortcut is listed under the name of the file it points to, and
        # takes its place in the order by that name too.
        episodes = sorted(
            ((f, video) for f, video in ((f, playable(f)) for f in entry.iterdir()) if video is not None),
            key=lambda pair: natural_key(pair[1].name),
        )

        if not episodes:
            continue  # Empty directory, nothing to add

        shows[entry.name] = [
            {
                "episode_index": index,
                "episode_title": video.name,
                "path": str(f),
            }
            for index, (f, video) in enumerate(episodes)
        ]

    return {
        "shows": shows,
        "intermissions": intermissions,
    }


if __name__ == "__main__":
    # Quick test — run directly to see what would be discovered
    import sys
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/media")
    result = scan_media(path)
    print(f"Found {len(result['shows'])} shows:")
    for show, eps in result["shows"].items():
        print(f"  {show}: {len(eps)} episodes")
    print(f"Found {len(result['intermissions'])} intermissions")
