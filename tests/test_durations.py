"""
What the background length pass measures, and when.

Reading every file's length on every channel was the reason a multi-channel
machine stuttered for half an hour after start. A channel now reads ahead
only when its schedule can ask for a length before a file plays — a timed
schedule — and then only for its ticked shows and intermission types
(engine/durations.py).

These tests use a scratch database and tiny stand-in files: no FFmpeg.
"""
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.append(str(Path(__file__).resolve().parent.parent / "engine"))   # last: engine/test_schedule.py must not shadow tests/test_schedule.py

import durations                                       # noqa: E402
from init_db import init_db                            # noqa: E402
from ingest import ingest_scan_results                 # noqa: E402


def library(folder: Path) -> dict:
    """Two shows and two intermission types, with a real (empty) file for each path."""
    files = {}
    for name in ("A/01.mkv", "A/02.mkv", "B/01.mkv", "B/02.mkv",
                 "int/short/bumps/c1.mkv", "int/short/bumps/c2.mkv", "int/long/specials/d1.mkv"):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files[name] = str(path)
    return {
        "shows": {"A": [{"episode_index": 0, "episode_title": "01.mkv", "path": files["A/01.mkv"]},
                        {"episode_index": 1, "episode_title": "02.mkv", "path": files["A/02.mkv"]}],
                  "B": [{"episode_index": 0, "episode_title": "01.mkv", "path": files["B/01.mkv"]},
                        {"episode_index": 1, "episode_title": "02.mkv", "path": files["B/02.mkv"]}]},
        "intermissions": [
            {"title": "c1.mkv", "path": files["int/short/bumps/c1.mkv"], "tags": {"type": "short", "group": "bumps"}},
            {"title": "c2.mkv", "path": files["int/short/bumps/c2.mkv"], "tags": {"type": "short", "group": "bumps"}},
            {"title": "d1.mkv", "path": files["int/long/specials/d1.mkv"], "tags": {"type": "long", "group": "specials"}},
        ],
    }


def wait_until(condition, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


class Selection(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tvv-test-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.db = str(self.folder / "staging.db")
        init_db(self.db)
        # The broadcaster adds these on first start (ScheduleEngine._ensure_tables).
        conn = sqlite3.connect(self.db)
        for table in ("episodes", "intermissions"):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN duration REAL")
        conn.commit()
        conn.close()
        ingest_scan_results(library(self.folder), self.db)

    def paths(self, found):
        return {path for _, _, path in found}

    def test_the_whole_library_is_unknown_to_start(self):
        self.assertEqual(len(durations.unknown(self.db)), 7)

    def test_only_the_named_shows_and_types(self):
        found = durations.unknown(self.db, shows=["A"], types=["short"])
        self.assertEqual(len(found), 4)
        self.assertEqual({kind for kind, _, _ in found}, {"episode", "intermission"})
        # Path parts, not "/A/": Windows separates with backslashes.
        parts = [Path(path).parts for path in self.paths(found)]
        self.assertTrue(all("A" in p or "short" in p for p in parts))

    def test_an_empty_selection_means_nothing(self):
        self.assertEqual(durations.unknown(self.db, shows=[], types=[]), [])

    def test_case_does_not_matter(self):
        self.assertEqual(len(durations.unknown(self.db, shows=["a"], types=["SHORT"])), 4)

    def test_counts_match_the_selection(self):
        self.assertEqual(durations.counts(self.db), (0, 7))
        self.assertEqual(durations.counts(self.db, ["A"], ["short"]), (0, 4))
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE episodes SET duration = 10 WHERE show_id = (SELECT id FROM shows WHERE title = 'A')")
        conn.commit()
        conn.close()
        self.assertEqual(durations.counts(self.db, ["A"], ["short"]), (2, 4))
        self.assertEqual(durations.counts(self.db), (2, 7))

    def test_fill_in_stores_only_the_selection(self):
        with mock.patch.object(durations, "probe_seconds", return_value=12.5):
            self.assertEqual(durations.fill_in(self.db, shows=["A"], types=["short"]), 4)
        self.assertEqual(len(durations.unknown(self.db)), 3)          # B's two episodes and "long"
        self.assertEqual(durations.counts(self.db, ["A"], ["short"]), (4, 4))

    def test_no_timed_schedule_means_no_pass(self):
        calls = []
        with mock.patch.object(durations, "probe_seconds", side_effect=lambda *a, **kw: calls.append(a)):
            durations.fill_in_background(self.db, {"timed": [], "shows": {"A": {}}, "types": {"short": {}}})
            time.sleep(0.1)
        self.assertEqual(calls, [])

    def test_a_timed_schedule_reads_its_selection(self):
        with mock.patch.object(durations, "BACKGROUND_PAUSE", 0), \
             mock.patch.object(durations, "probe_seconds", return_value=20.0) as probe:
            durations.fill_in_background(self.db, {"timed": [{"name": "Night"}],
                                                   "shows": {"A": {}}, "types": {"short": {}}})
            self.assertTrue(wait_until(lambda: durations.counts(self.db, ["A"], ["short"]) == (4, 4)),
                            "the pass did not finish in time")
            self.assertEqual(probe.call_count, 4)
            self.assertTrue(wait_until(lambda: not durations._filling.locked()))
        self.assertEqual(len(durations.unknown(self.db)), 3)          # untouched: B and "long"

    def test_read_all_lengths_measures_the_whole_library(self):
        with mock.patch.object(durations, "BACKGROUND_PAUSE", 0), \
             mock.patch.object(durations, "probe_seconds", return_value=20.0) as probe:
            durations.fill_in_background(self.db, None, everything=True)
            self.assertTrue(wait_until(lambda: durations.counts(self.db) == (7, 7)),
                            "the pass did not finish in time")
            self.assertEqual(probe.call_count, 7)
            self.assertTrue(wait_until(lambda: not durations._filling.locked()))
        self.assertEqual(durations.unknown(self.db), [])

    def test_needs_lengths(self):
        self.assertFalse(durations.needs_lengths(None))
        self.assertFalse(durations.needs_lengths({}))
        self.assertFalse(durations.needs_lengths({"timed": []}))
        self.assertTrue(durations.needs_lengths({"timed": [{"name": "Night"}]}))


if __name__ == "__main__":
    unittest.main()
