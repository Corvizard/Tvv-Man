"""
Tests for "repeat each on its own" ("each N"): an episode (or clip) comes
round again once N others of the same show (or group) have played since
it did, each on its own count — as opposed to "after N, all at once".

    python -m unittest tests.test_staggered        (from the TVV Man folder)
"""
import logging
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
logging.disable(logging.CRITICAL)

import yaml                                           # noqa: E402
import schedule_model as sm                           # noqa: E402
import schedule_config as sc                          # noqa: E402
from init_db import init_db                           # noqa: E402
from ingest import ingest_scan_results                # noqa: E402
from schedule import ScheduleEngine                   # noqa: E402

EPISODES = 15


def channel(config: dict, seed: int = 3):
    """A scratch channel with one 15-episode show and one 6-clip group. Returns (engine, folder)."""
    folder = Path(tempfile.mkdtemp(prefix="tvv-test-"))
    db = str(folder / "staging.db")
    init_db(db)
    ingest_scan_results({
        "shows": {"A": [{"episode_index": i, "episode_title": f"A {i + 1:02}", "path": f"/m/A/{i + 1:02}.mkv"}
                        for i in range(EPISODES)]},
        "intermissions": [{"title": f"clip {i}", "path": f"/m/i/short/bumps/{i}.mkv", "tags": {"type": "short", "group": "bumps"}}
                          for i in range(6)],
    }, db)
    (folder / "shows.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return ScheduleEngine(str(folder / "shows.yaml"), db, rng=random.Random(seed), quiet=True), folder


def air(engine, count):
    picked = []
    for _ in range(count):
        item = engine.next_item()
        engine.confirm_aired(item)
        engine.mark_played(item)
        picked.append(item["explain"]["detail"])
    return picked


def show_config(rule, mode="random"):
    return {"shows": {"A": {"playback_mode": mode, "reset_episodes_after": rule}}, "schedule": [{"show": "A"}]}


def gaps(picked):
    """For every repeat, how many picks came between it and the time before."""
    last, found = {}, []
    for n, name in enumerate(picked):
        if name in last:
            found.append(n - last[name] - 1)
        last[name] = n
    return found


class EachOnItsOwn(unittest.TestCase):
    def setUp(self):
        self.folders = []

    def tearDown(self):
        for folder in self.folders:
            shutil.rmtree(folder, ignore_errors=True)

    def make(self, config, **kw):
        engine, folder = channel(config, **kw)
        self.folders.append(folder)
        return engine

    def held_back(self, engine):
        conn = sqlite3.connect(engine.db_path)
        try:
            return conn.execute("SELECT COUNT(*) FROM episodes WHERE played = 1").fetchone()[0]
        finally:
            conn.close()

    def test_an_episode_waits_for_seven_others_of_its_own(self):
        for seed in range(1, 6):
            engine = self.make(show_config("each 7"), seed=seed)
            picked = air(engine, 90)
            self.assertTrue(gaps(picked), "something should have repeated in 90 picks of 15")
            self.assertGreaterEqual(min(gaps(picked)), 7, f"seed {seed}: {picked}")
            self.assertEqual(len(set(picked)), EPISODES)                       # nobody is starved
            self.assertLessEqual(self.held_back(engine), 7)                   # only the seven most recent are held

    def test_only_the_one_whose_wait_is_over_comes_back(self):
        engine = self.make(show_config("each 7"))
        picked = air(engine, 8)
        conn = sqlite3.connect(engine.db_path)
        try:
            played = {title for title, in conn.execute("SELECT episode_title FROM episodes WHERE played = 1")}
        finally:
            conn.close()
        # After 8 plays the first has had 7 others since: it alone is free again.
        self.assertEqual(played, set(picked[1:]))

    def test_all_at_once_is_unchanged(self):
        engine = self.make(show_config(7))
        air(engine, 7)
        self.assertEqual(self.held_back(engine), 0)                           # the 7th play frees everything together

    def test_a_count_as_large_as_the_show_keeps_playing_the_longest_waiting(self):
        engine = self.make(show_config("each 15"))
        picked = air(engine, 45)
        self.assertEqual(len(set(picked[:15])), 15)
        self.assertEqual(picked[15:30], picked[:15])                          # then round again, longest-waiting first
        self.assertEqual(picked[30:45], picked[:15])

    def test_in_order_still_goes_in_order(self):
        engine = self.make(show_config("each 7", mode="sequential"))
        picked = air(engine, 20)
        self.assertEqual(picked[:15], [f"A {i:02}" for i in range(1, 16)])
        self.assertEqual(picked[15:20], [f"A {i:02}" for i in range(1, 6)])

    def test_ticked_by_hand_waits_from_the_next_play(self):
        engine = self.make(show_config("each 7"))
        conn = sqlite3.connect(engine.db_path)
        try:
            conn.execute("UPDATE episodes SET played = 1 WHERE episode_title = 'A 03'")
            conn.commit()
        finally:
            conn.close()
        picked = air(engine, 7)
        self.assertNotIn("A 03", picked)
        conn = sqlite3.connect(engine.db_path)
        try:
            self.assertEqual(conn.execute("SELECT played FROM episodes WHERE episode_title = 'A 03'").fetchone()[0], 0)
        finally:
            conn.close()

    def test_unticking_forgets_the_old_place(self):
        engine = self.make(show_config("each 7"))
        first = air(engine, 1)[0]
        conn = sqlite3.connect(engine.db_path)
        try:
            conn.execute("UPDATE episodes SET played = 0 WHERE episode_title = ?", (first,))
            self.assertIsNone(conn.execute("SELECT played_seq FROM episodes WHERE episode_title = ?", (first,)).fetchone()[0])
            conn.commit()
        finally:
            conn.close()

    def test_clips_in_a_group_too(self):
        config = {"shows": {"A": {"playback_mode": "random"}},
                  "intermissions": {"short": {"groups": {"*": {"reset_episodes_after": "each 3"}}}},
                  "schedule": [{"intermission": "short/bumps"}]}
        engine = self.make(config)
        picked = air(engine, 60)
        self.assertGreaterEqual(min(gaps(picked)), 3)
        self.assertEqual(len(set(picked)), 6)

    def test_the_rule_as_written(self):
        self.assertEqual(sm.parse_repeat("each 7"), "each 7")
        self.assertEqual(sm.parse_repeat("Each   12"), "each 12")
        self.assertEqual(sm.staggered("each 7"), 7)
        self.assertIsNone(sm.staggered(7))
        self.assertIsNone(sm.staggered("all"))
        for bad in ("each 0", "each", "each seven", "every 7"):
            with self.assertRaises(sm.ScheduleError, msg=bad):
                sm.parse_repeat(bad)
        config = sc.load(sc.dump({"shows": {"A": {"reset_episodes_after": "each 7"}},
                                  "intermissions": {"short": {"reset_episodes_after": "each 2"}},
                                  "schedule": [{"show": "A"}]}))
        self.assertEqual(sc.validate(config)[0], [])
        form = sc.to_form(config)
        self.assertEqual(form["shows"]["A"]["reset_episodes_after"], "each 7")
        self.assertEqual(form["types"]["short"]["repeat"], "each 2")
        self.assertEqual(sc.from_form(form)["shows"]["A"]["reset_episodes_after"], "each 7")


if __name__ == "__main__":
    unittest.main(verbosity=1)
