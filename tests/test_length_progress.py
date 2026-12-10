"""
The "Reading file lengths" line on a channel's card: what the console reports.

It must match what the broadcaster actually reads ahead — nothing at all for
a channel without a timed schedule, and otherwise the channel's ticked shows
and intermission types (engine/durations.py).

The console is checked in a child process because it reads its settings when
it is imported, and the child gets its own data folder.
"""
import json
import shutil
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "engine"))        # last: engine/test_schedule.py must not shadow tests/test_schedule.py

from init_db import init_db                            # noqa: E402

TIMED = """\
shows:
  A: {}
intermissions:
  short: {}
schedule:
  - show: A
timed:
  - name: Night
    when: {start: "21:00", end: "09:00"}
    schedule:
      - show: A
"""

WITHOUT_TIMED = """\
shows:
  A: {}
intermissions:
  short: {}
schedule:
  - show: A
"""


def make_channel(folder: Path, schedule: str, env: str = ""):
    (folder / "shows.yaml").write_text(schedule, encoding="utf-8")
    (folder / ".env").write_text("CHANNEL_NAME=test\n" + env, encoding="utf-8")
    db = folder / "staging.db"
    init_db(str(db))
    conn = sqlite3.connect(str(db))
    conn.execute("ALTER TABLE episodes ADD COLUMN duration REAL")
    conn.execute("ALTER TABLE intermissions ADD COLUMN duration REAL")
    conn.execute("INSERT INTO shows (title) VALUES ('A')")
    for index, seconds in ((0, 600), (1, None)):
        conn.execute("INSERT INTO episodes (show_id, episode_index, episode_title, path, duration) "
                     "VALUES (1, ?, ?, ?, ?)", (index, f"{index}.mkv", f"/m/A/{index}.mkv", seconds))
    conn.execute("INSERT INTO intermission_groups (type, name) VALUES ('short', 'bumps')")
    conn.execute("INSERT INTO intermissions (title, path, group_id, duration) VALUES ('c1', '/m/i/short/c1.mkv', 1, NULL)")
    conn.commit()
    conn.close()


def progress(channel: Path) -> dict:
    code = ("import json, sys; sys.path.insert(0, 'engine'); import console; "
            f"print(json.dumps(console.length_progress(__import__('pathlib').Path(r'{channel}'))))")
    with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
        result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True,
                                text=True, encoding="utf-8", errors="replace",
                                env={**os.environ, "TVVMAN_HOME": home})
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout.strip().splitlines()[-1])


class Progress(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tvv-test-"))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_a_timed_channel_counts_its_shows_and_types(self):
        make_channel(self.folder, TIMED)
        self.assertEqual(progress(self.folder), {"known": 1, "total": 3, "timed": True})

    def test_a_channel_without_a_timed_schedule_shows_nothing(self):
        make_channel(self.folder, WITHOUT_TIMED)
        self.assertIsNone(progress(self.folder))

    def test_read_all_lengths_counts_the_whole_library(self):
        make_channel(self.folder, WITHOUT_TIMED, env="READ_ALL_LENGTHS=yes\n")
        self.assertEqual(progress(self.folder), {"known": 1, "total": 3, "timed": False})

    def test_read_all_lengths_off_is_the_same_as_absent(self):
        make_channel(self.folder, WITHOUT_TIMED, env="READ_ALL_LENGTHS=no\n")
        self.assertIsNone(progress(self.folder))

    def test_a_channel_that_never_started_shows_nothing(self):
        (self.folder / "shows.yaml").write_text(TIMED, encoding="utf-8")
        self.assertIsNone(progress(self.folder))


if __name__ == "__main__":
    unittest.main()
