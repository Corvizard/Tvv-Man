"""
What the console shows for a media folder, and what the broadcaster finds
in it, must be the same library.

The one rule worth its own test: folders whose names start with a dot are
hidden at every level — a show, an intermission type, an intermission
group. They are where system folders and things set aside on purpose end
up, and the two scanners used to disagree about them (2026-10 handoff).

The console is checked in a child process because it reads its settings
when it is imported, and the child gets its own data folder.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build_library(root: Path):
    """A tiny library with a dot folder at each level a scanner walks."""
    for name in ("Show_One/e1.mkv",
                 ".hidden_show/e2.mkv",
                 "Intermissions/short/bumps/a.mkv",
                 "Intermissions/short/.NEED TO CUT/b.mkv",
                 "Intermissions/.hidden_type/c.mkv"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not really a video")


def view(code: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
        clean = {k: v for k, v in os.environ.items() if k not in ("CONSOLE_PORT", "VIEWER_PORT")}
        result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True,
                                text=True, encoding="utf-8", errors="replace",
                                env={**clean, "TVVMAN_HOME": home})
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout.strip().splitlines()[-1])


class BothScannersAgree(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="tvv-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        build_library(self.root)

    def test_a_dot_folder_is_hidden_everywhere(self):
        found = view(
            "import json, sys; "
            "sys.path.insert(0, 'engine'); "
            "import scanner; "
            f"r = scanner.scan_media(__import__('pathlib').Path(r'{self.root}'), 'Intermissions'); "
            "print(json.dumps({"
            "  'shows': sorted(r['shows']), "
            "  'intermissions': sorted([(i['tags']['type'], i['tags']['group']) for i in r['intermissions']])"
            "}))")
        self.assertEqual(found, {"shows": ["Show_One"],
                                 "intermissions": [["short", "bumps"]]})

    def test_the_console_sees_the_same_library(self):
        found = view(
            "import json, sys; "
            "sys.path.insert(0, 'engine'); "
            "import console; "
            f"v = console.inspect_media(__import__('pathlib').Path(r'{self.root}')); "
            "print(json.dumps({"
            "  'shows': sorted(s['name'] for s in v['shows']), "
            "  'intermissions': sorted((t['name'], sorted(t['groups'])) for t in v['intermission_types'])"
            "}))")
        self.assertEqual(found, {"shows": ["Show_One"],
                                 "intermissions": [["short", ["bumps"]]]})


if __name__ == "__main__":
    unittest.main()
