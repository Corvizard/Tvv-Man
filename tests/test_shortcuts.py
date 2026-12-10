"""
Tests for shortcuts in the media folder (engine/scanner.py): a Windows
".lnk" file pointing at a video is a library entry like any other.

    python -m unittest tests.test_shortcuts          (from the TVV Man folder)

The shortcut files are built here byte by byte, to Microsoft's published
format, so the tests run on any system and need no Windows.
"""
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))

import scanner                                        # noqa: E402


def shortcut(local: str = None, local_wide: str = None, relative: str = None, id_list: bool = True) -> bytes:
    """A .lnk file's bytes: its header, then whichever of the optional blocks are asked for."""
    flags = (0x01 if id_list else 0) | (0x02 if local is not None else 0) | (0x08 if relative is not None else 0) | 0x80
    data = struct.pack("<I16sI", 0x4C, b"\x01\x14\x02\x00" + b"\x00" * 12, flags) + b"\x00" * (0x4C - 24)
    if id_list:
        items = b"\x05\x00abc" + b"\x00\x00"           # one made-up item, then the terminator
        data += struct.pack("<H", len(items)) + items
    if local is not None:
        header = 0x24 if local_wide is not None else 0x1C
        narrow = local.encode("cp1252", errors="replace") + b"\x00"
        suffix = b"\x00"
        body = narrow + suffix
        base_at, suffix_at = header, header + len(narrow)
        wide_at = suffix_wide_at = 0
        if local_wide is not None:
            wide = local_wide.encode("utf-16-le") + b"\x00\x00"
            wide_at, suffix_wide_at = header + len(body), header + len(body) + len(wide)
            body += wide + b"\x00\x00"
        info = struct.pack("<7I", header + len(body), header, 0x01, 0, base_at, 0, suffix_at)
        if local_wide is not None:
            info += struct.pack("<2I", wide_at, suffix_wide_at)
        data += info + body
    if relative is not None:
        data += struct.pack("<H", len(relative)) + relative.encode("utf-16-le")
    return data


class Shortcuts(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="tvv-shortcuts-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "Show").mkdir()
        (self.root / "intermissions" / "mv" / "band").mkdir(parents=True)
        (self.root / "intermissions" / "picks").mkdir()
        self.video = self.root / "intermissions" / "mv" / "band" / "Song — ‘Ünïcode’.mp4"
        self.video.write_bytes(b"not really a video")
        self.episode = self.root / "Show" / "Episode 2.mkv"
        self.episode.write_bytes(b"x")

    def link(self, where: Path, name: str, **parts) -> Path:
        path = where / name
        path.write_bytes(shortcut(**parts))
        return path

    def test_the_full_path_inside_is_followed(self):
        link = self.link(self.root / "intermissions" / "picks", "a - Shortcut.lnk", local=str(self.episode))
        self.assertEqual(scanner.shortcut_target(link), self.episode.resolve())

    def test_names_the_old_encoding_cannot_hold(self):
        # The plain path has "?" where the letters should be; the Unicode copy, or the relative path, is right.
        picks = self.root / "intermissions" / "picks"
        broken = str(self.video).encode("ascii", errors="replace").decode()
        self.assertEqual(scanner.shortcut_target(self.link(picks, "wide.lnk", local=broken, local_wide=str(self.video))),
                         self.video.resolve())
        self.assertEqual(scanner.shortcut_target(self.link(picks, "relative.lnk", local=broken,
                                                           relative="..\\mv\\band\\" + self.video.name)),
                         self.video.resolve())

    def test_a_library_that_moved_is_found_by_the_relative_path(self):
        picks = self.root / "intermissions" / "picks"
        link = self.link(picks, "moved.lnk", local="Q:\\Old place\\mv\\band\\" + self.video.name,
                         relative="..\\mv\\band\\" + self.video.name, id_list=False)
        self.assertEqual(scanner.shortcut_target(link), self.video.resolve())

    def test_what_is_not_a_usable_shortcut(self):
        picks = self.root / "intermissions" / "picks"
        self.assertIsNone(scanner.shortcut_target(self.link(picks, "gone.lnk", local=str(self.root / "nowhere.mp4"))))
        (picks / "junk.lnk").write_bytes(b"this is not a shortcut")
        self.assertIsNone(scanner.shortcut_target(picks / "junk.lnk"))
        (picks / "cut off.lnk").write_bytes(shortcut(local=str(self.episode))[:90])
        self.assertIsNone(scanner.shortcut_target(picks / "cut off.lnk"))
        notes = self.root / "notes.txt"
        notes.write_text("hello", encoding="utf-8")
        self.assertIsNone(scanner.playable(self.link(picks, "to a text file.lnk", local=str(notes))))
        self.assertFalse(scanner.real_path(picks / "gone.lnk").exists())           # reported as missing, like any lost file

    def test_the_scan_lists_a_shortcut_under_the_name_of_its_file(self):
        picks = self.root / "intermissions" / "picks"
        link = self.link(picks, "Song - Shortcut.lnk", local=str(self.video), local_wide=str(self.video))
        self.link(picks, "dead - Shortcut.lnk", local=str(self.root / "nowhere.mp4"))
        early = self.link(self.root / "Show", "zzz - Shortcut.lnk", local=str(self.video), local_wide=str(self.video))
        (self.root / "Show" / "Episode 1.mkv").write_bytes(b"x")
        found = scanner.scan_media(self.root, "intermissions")

        clips = {(c["tags"]["type"], c["tags"]["group"], c["title"]): c["path"] for c in found["intermissions"]}
        self.assertEqual(clips, {("mv", "band", self.video.name): str(self.video),
                                 ("picks", "_ungrouped", self.video.name): str(link)})      # the same video, two entries
        episodes = [(e["episode_title"], e["path"]) for e in found["shows"]["Show"]]
        self.assertEqual(episodes, [("Episode 1.mkv", str(self.root / "Show" / "Episode 1.mkv")),
                                    ("Episode 2.mkv", str(self.episode)),
                                    (self.video.name, str(early))])                         # ordered by the file's name
        self.assertEqual(scanner.real_path(link), self.video.resolve())
        self.assertEqual(scanner.real_path(self.episode), self.episode)


if __name__ == "__main__":
    unittest.main(verbosity=1)
