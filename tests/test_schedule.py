"""
Tests for the scheduling rules (engine/schedule_model.py, engine/schedule.py).

    python -m unittest tests.test_schedule        (from the TVV Man folder)
    python tests/test_schedule.py

They build a small pretend library straight into a scratch database — no
media files and no FFmpeg — then ask the engine what it would play.
"""
import collections
import hashlib
import logging
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
logging.disable(logging.CRITICAL)

import yaml
import schedule_model as sm
from init_db import init_db
from ingest import ingest_scan_results
from schedule import ScheduleEngine, NothingToPlay, dry_run


def library(shows=("A", "B", "C"), episodes=6, groups=(("short", "bumps", 3), ("short", "promos", 2), ("long", "specials", 2))):
    return {
        "shows": {name: [{"episode_index": i, "episode_title": f"{name} {i + 1:02}.mkv", "path": f"/m/{name}/{i + 1:02}.mkv"}
                         for i in range(episodes)] for name in shows},
        "intermissions": [{"title": f"{g}{i}.mkv", "path": f"/m/int/{t}/{g}/{i}.mkv", "tags": {"type": t, "group": g}}
                          for t, g, n in groups for i in range(n)],
    }


class Channel:
    """A scratch channel: a database with a pretend library, and a shows.yaml."""

    def __init__(self, config, seed=1, **lib):
        self.dir = Path(tempfile.mkdtemp(prefix="tvv-test-"))
        self.db = str(self.dir / "staging.db")
        self.yaml = self.dir / "shows.yaml"
        init_db(self.db)
        ingest_scan_results(library(**lib), self.db)
        self.write(config)
        self.seed = seed
        self.engine = self.start()

    def write(self, config):
        self.yaml.write_text(config if isinstance(config, str) else yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        os.utime(self.yaml, (os.path.getmtime(self.yaml) + 5,) * 2)      # so a reload notices

    def start(self):
        return ScheduleEngine(str(self.yaml), self.db, rng=random.Random(self.seed), quiet=True)

    def air(self, count=1, engine=None):
        """Pick, air and finish `count` items. Returns [(show or group, episode/clip title)]."""
        engine, out = engine or self.engine, []
        for _ in range(count):
            item = engine.next_item()
            engine.confirm_aired(item)
            engine.mark_played(item)
            out.append((item["explain"]["chosen"], item["explain"]["detail"]))
        return out

    def names(self, count):
        return [name for name, _ in self.air(count)]

    def digest(self):
        conn = sqlite3.connect(self.db)
        try:
            return hashlib.sha1("\n".join(conn.iterdump()).encode()).hexdigest()
        finally:
            conn.close()

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def shows(*names, **settings):
    return {name: dict({"playback_mode": "sequential"}, **settings) for name in names}


class Base(unittest.TestCase):
    def channel(self, config, **kw):
        ch = Channel(config, **kw)
        self.addCleanup(ch.close)
        return ch


# =============================================================================
class Reading(Base):
    """Every accepted way of writing a step means what it should."""

    def test_short_and_full_forms(self):
        model = sm.normalize({"shows": shows("A", "B", "C"), "schedule": [
            {"show": "A"}, {"show": ["A", "B"]}, {"show": "random"},
            {"show": {"from": ["A", "B", "C"], "rotation": 2, "overrides": {"C": "free"}}},
            {"intermission": "short"}, {"intermission": "short/bumps"}, {"intermission": "random"},
            {"intermission": {"from": ["short", "long/specials"], "rotation": "free"}}]})
        steps = model["steps"]
        self.assertEqual([s["from"] for s in steps[:4]], [["A"], ["A", "B"], "all", ["A", "B", "C"]])
        self.assertEqual((steps[3]["rotation"], steps[3]["overrides"]), (2, {"c": "free"}))
        self.assertEqual([sm.chooses(s) for s in steps], [False, True, True, True, True, False, True, True])

    def test_bad_steps_are_refused_with_the_step_number(self):
        for step, word in (({"movie": "A"}, "exactly"), ({"show": None}, "no value"), ({"show": []}, "list of names"),
                           ({"show": {"from": ["A"], "rotation": "sometimes"}}, "rotation rule"),
                           ({"show": {"from": ["A"], "speed": 2}}, "unknown setting"),
                           ({"show": ["A", "random"]}, "mixed"), ({"intermission": "a/b/c"}, "type/group")):
            with self.assertRaises(sm.ScheduleError) as caught:
                sm.normalize({"shows": shows("A"), "schedule": [{"show": "A"}, step]})
            self.assertIn("step 2", str(caught.exception))
            self.assertIn(word, str(caught.exception))

    def test_older_per_show_rules_become_overrides(self):
        model = sm.normalize({"shows": {"A": {"reset_show_after": "immediate"}, "B": {"reset_show_after": 3}, "C": {}},
                              "schedule": [{"show": ["A", "B", "C"]}, {"show": {"from": ["A", "B"], "rotation": "round"}}]})
        first, second = model["steps"]
        self.assertEqual([sm.member_rule(first, model, n) for n in "ABC"], ["free", 3, "round"])
        self.assertEqual([sm.member_rule(second, model, n) for n in "AB"], ["round", "round"])   # the step's own rule wins

    def test_no_schedule_uses_the_simple_pattern(self):
        model = sm.normalize({"shows": shows("A"), "fallback": {"shows_before_intermission": 3, "intermission_type": "short"}})
        self.assertEqual([(s["kind"], s["from"]) for s in model["steps"]],
                         [("show", "all")] * 3 + [("intermission", ["short"])])

    def test_sentences(self):
        model = sm.normalize({"shows": shows("A", "B", "C"), "schedule": [
            {"show": "A"}, {"show": ["A", "B", "C"]}, {"show": {"from": ["A", "B", "C"], "rotation": "free"}},
            {"show": {"from": ["A", "B"], "rotation": 1}}, {"show": ["A", "B", "C"]}]})
        text = sm.describe_all(model)
        self.assertEqual(text[0], "Plays the next episode of A.")
        self.assertIn("one of A, B or C", text[1])
        self.assertIn("Each show gets a turn before any repeats", text[1])
        self.assertIn("Shares its rotation with steps 3 and 5", text[1])
        self.assertIn("at any time", text[2])
        self.assertIn("Never the same show twice in a row", text[3])
        self.assertNotIn("Shares", text[3])


# =============================================================================
class Rotation(Base):
    """Steps that choose between shows."""

    def test_round_gives_each_a_turn_and_never_repeats_back_to_back(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": ["A", "B", "C"]}]}, episodes=200)
        picked = ch.names(150)
        for start in range(0, 150, 3):
            self.assertEqual(sorted(picked[start:start + 3]), ["A", "B", "C"], f"round starting at pick {start}")
        self.assertFalse(any(a == b for a, b in zip(picked, picked[1:])), "same show twice in a row")

    def test_free_can_repeat(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": {"from": ["A", "B", "C"], "rotation": "free"}}]}, episodes=200)
        picked = ch.names(150)
        self.assertTrue(any(a == b for a, b in zip(picked, picked[1:])))
        self.assertEqual(set(picked), {"A", "B", "C"})

    def test_number_means_that_many_others_first(self):
        ch = self.channel({"shows": shows("A", "B", "C", "D", "E"), "schedule": [{"show": {"from": "all", "rotation": 2}}]},
                          shows=("A", "B", "C", "D", "E"), episodes=200)
        picked = ch.names(200)
        for i, name in enumerate(picked):
            self.assertNotIn(name, picked[max(0, i - 2):i], f"{name} came back within 2 picks at {i}")
        self.assertEqual(set(picked), set("ABCDE"))

    def test_number_larger_than_the_list_falls_back_to_longest_waiting(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": {"from": ["A", "B", "C"], "rotation": 9}}]}, episodes=200)
        picked = ch.names(30)
        self.assertEqual(picked[3:], picked[:3] * 9, "should settle into strict turns")

    def test_override_for_one_show(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [
            {"show": {"from": ["A", "B", "C"], "rotation": "round", "overrides": {"A": "free"}}}]}, episodes=400)
        counts = collections.Counter(ch.names(300))
        self.assertLessEqual(abs(counts["B"] - counts["C"]), 1)     # the two in rotation stay level
        self.assertGreater(counts["A"], 0)

    def test_the_question_from_the_brief(self):
        """A list of three: the rule applies among those three, and what
        other steps play (a different set) has no effect on it."""
        ch = self.channel({"shows": shows("A", "B", "C", "D"), "schedule": [
            {"show": ["A", "B", "C"]}, {"show": "D"}, {"show": {"from": ["A", "D"], "rotation": "free"}}]},
            shows=("A", "B", "C", "D"), episodes=400)
        picked = ch.names(180)
        from_list = picked[0::3]
        for start in range(0, len(from_list), 3):
            self.assertEqual(sorted(from_list[start:start + 3]), ["A", "B", "C"])
        self.assertTrue(set(picked[1::3]) == {"D"})

    def test_steps_with_the_same_set_share_one_rotation(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": "random"}, {"show": "random"}, {"show": "random"}]}, episodes=400)
        picked = ch.names(90)
        for start in range(0, 90, 3):
            self.assertEqual(sorted(picked[start:start + 3]), ["A", "B", "C"])

    def test_a_single_show_step_always_plays_and_uses_no_turn(self):
        ch = self.channel({"shows": shows("A", "B"), "schedule": [{"show": "A"}, {"show": ["A", "B"]}]}, shows=("A", "B"), episodes=400)
        picked = ch.names(40)
        self.assertEqual(set(picked[0::2]), {"A"})
        self.assertEqual(collections.Counter(picked[1::2]), {"A": 10, "B": 10})


# =============================================================================
class Episodes(Base):

    def test_in_order(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"show": "A"}]}, shows=("A",), episodes=4)
        self.assertEqual([t for _, t in ch.air(6)], ["A 01.mkv", "A 02.mkv", "A 03.mkv", "A 04.mkv", "A 01.mkv", "A 02.mkv"])

    def test_shuffled_plays_each_once_before_any_repeats(self):
        ch = self.channel({"shows": shows("A", playback_mode="random"), "schedule": [{"show": "A"}]}, shows=("A",), episodes=5)
        titles = [t for _, t in ch.air(10)]
        self.assertEqual(len(set(titles[:5])), 5)
        self.assertEqual(len(set(titles[5:])), 5)
        self.assertNotEqual(titles[:5], sorted(titles[:5]))

    def test_never_repeat_takes_a_finished_show_out_without_stalling(self):
        ch = self.channel({"shows": dict(shows("A", reset_episodes_after="never"), **shows("B")),
                           "schedule": [{"show": "random"}]}, shows=("A", "B"), episodes=3)
        picked = ch.names(12)
        self.assertEqual(picked.count("A"), 3)
        self.assertEqual(set(picked[6:]), {"B"})
        self.assertIn("never to repeat", ch.engine._decide(ch.engine.model["steps"][0])["explain"]["candidates"][0]["status"])

    def test_repeat_after_a_number(self):
        ch = self.channel({"shows": shows("A", reset_episodes_after=2), "schedule": [{"show": "A"}]}, shows=("A",), episodes=5)
        self.assertEqual([t for _, t in ch.air(6)], ["A 01.mkv", "A 02.mkv"] * 3)

    def test_step_with_nothing_to_play_is_skipped_and_explained(self):
        ch = self.channel({"shows": dict(shows("A", reset_episodes_after="never"), **shows("B")),
                           "schedule": [{"show": "A"}, {"show": "B"}]}, shows=("A", "B"), episodes=2)
        self.assertEqual(ch.names(6), ["A", "B", "A", "B", "B", "B"])
        item = ch.engine.next_item()
        self.assertEqual(item["skipped_steps"][0]["step"], 1)
        self.assertIn("skipped", item["skipped_steps"][0]["notes"][-1])

    def test_nothing_anywhere(self):
        ch = self.channel({"shows": shows("A", reset_episodes_after="never"), "schedule": [{"show": "A"}]}, shows=("A",), episodes=1)
        ch.air(1)
        with self.assertRaises(NothingToPlay):
            ch.engine.next_item()


# =============================================================================
class Intermissions(Base):

    def test_type_rotates_its_groups(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"intermission": "short"}]})
        picked = ch.names(20)
        self.assertEqual(collections.Counter(picked), {"short/bumps": 10, "short/promos": 10})

    def test_single_group_and_list_and_all(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"intermission": "long/specials"}]})
        self.assertEqual(set(ch.names(5)), {"long/specials"})
        ch = self.channel({"shows": shows("A"), "schedule": [{"intermission": ["short/bumps", "long"]}]})
        self.assertEqual(collections.Counter(ch.names(20)), {"short/bumps": 10, "long/specials": 10})
        ch = self.channel({"shows": shows("A"), "intermissions": {"short": {}}, "schedule": [{"intermission": "random"}]})
        self.assertEqual(set(ch.names(20)), {"short/bumps", "short/promos"})      # only the type the channel uses
        ch = self.channel({"shows": shows("A"), "schedule": [{"intermission": "random"}]})
        self.assertEqual(len(set(ch.names(30))), 3)                               # none set up: all of them

    def test_a_clip_never_plays_twice_running(self):
        # When a group starts over, or its clips are let back in after N, the
        # one that just aired must not be the next one drawn.
        for repeat in ("all", 2):
            for seed in range(8):
                ch = self.channel({"shows": {"A": {}}, "intermissions": {"short": {"reset_episodes_after": repeat}},
                                   "schedule": [{"intermission": "short/bumps"}]}, seed=seed)
                clips = [clip for _, clip in ch.air(40)]
                self.assertFalse([i for i in range(1, 40) if clips[i] == clips[i - 1]], (repeat, seed, clips))
                self.assertEqual(len(set(clips)), 3)

    def test_clips_play_once_each_before_repeating(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"intermission": "short/bumps"}]})
        clips = [t for _, t in ch.air(6)]
        self.assertEqual(len(set(clips[:3])), 3)
        self.assertEqual(len(set(clips[3:])), 3)

    def test_older_file_with_named_groups_only(self):
        ch = self.channel({"shows": shows("A"), "intermissions": {"short": {"groups": {"bumps": {"reset_group_after": "immediate"}}}},
                           "schedule": [{"intermission": "short"}]})
        self.assertEqual(set(ch.names(10)), {"short/bumps"})

    def test_the_interrupted_file_can_leave_the_library(self):
        # The channel stopped part-way through A's first episode; then that
        # file, and a whole other show, went from the media folder.
        ch = self.channel({"shows": shows("A", "B"), "schedule": [{"show": "A"}]})
        item = ch.engine.next_item()
        ch.engine.mark_playback_started(item["episode"]["id"], 600.0)
        lib = library(shows=("A",))
        lib["shows"]["A"] = lib["shows"]["A"][1:]
        ingest_scan_results(lib, ch.db)
        conn = sqlite3.connect(ch.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0], 5)
        self.assertEqual(conn.execute("SELECT episode_id FROM playback_state").fetchone()[0], None)
        conn.close()

    def test_what_is_on_air_is_not_picked_again(self):
        # The broadcaster picks the next item while the current one is still
        # airing, before it is marked played.
        def overlapping(ch, count):
            out, current = [], ch.engine.next_item()
            ch.engine.confirm_aired(current)
            for _ in range(count):
                following = ch.engine.next_item()        # picked while `current` is on air
                out.append(current["explain"]["detail"])
                ch.engine.mark_played(current)
                ch.engine.confirm_aired(following)
                current = following
            return out
        ch = self.channel({"shows": shows("A"), "schedule": [{"show": "A"}]}, episodes=3)
        self.assertEqual(overlapping(ch, 7), ["A 01.mkv", "A 02.mkv", "A 03.mkv", "A 01.mkv", "A 02.mkv", "A 03.mkv", "A 01.mkv"])
        ch = self.channel({"shows": shows("A", playback_mode="random"), "schedule": [{"show": "A"}]}, episodes=3)
        played = overlapping(ch, 30)
        self.assertFalse([i for i in range(1, 30) if played[i] == played[i - 1]], played)
        ch = self.channel({"shows": shows("A"), "schedule": [{"intermission": "short/bumps"}]})
        played = overlapping(ch, 30)
        self.assertFalse([i for i in range(1, 30) if played[i] == played[i - 1]], played)
        for i in range(0, 30, 3):
            self.assertEqual(len(set(played[i:i + 3])), 3, played)

    def test_a_step_can_name_one_file(self):
        ch = self.channel({"shows": shows("A", "B"), "intermissions": {"short": {}},
                           "schedule": [{"show": "A"}, {"show": {"from": "B", "file": "B 04.mkv"}},
                                        {"intermission": {"from": "short/bumps", "file": "bumps1"}}]})
        played = ch.air(9)
        self.assertEqual([p for i, p in enumerate(played) if i % 3 == 1], [("B", "B 04.mkv")] * 3)       # every time
        self.assertEqual([p for i, p in enumerate(played) if i % 3 == 2], [("short/bumps", "bumps1.mkv")] * 3)
        self.assertEqual([p[1] for i, p in enumerate(played) if i % 3 == 0], ["A 01.mkv", "A 02.mkv", "A 03.mkv"])
        conn = sqlite3.connect(ch.db)                      # and B's own running is untouched
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM episodes WHERE played = 1 AND path LIKE '/m/B/%'").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM intermissions WHERE played = 1").fetchone()[0], 0)
        conn.close()
        self.assertIn("every time", sm.describe_all(ch.engine.model)[1])
        ch.write({"shows": shows("A"), "schedule": [{"show": {"from": "A", "file": "nothing.mkv"}}, {"show": "A"}]})
        item = ch.engine.next_item()
        self.assertEqual(item["explain"]["step"], 2)
        self.assertIn("was not found", item["skipped_steps"][0]["notes"][0])
        for step, words in (({"show": {"from": ["A", "B"], "file": "x"}}, "the one show"),
                            ({"show": {"from": "A", "file": "x", "rotation": "free"}}, "no rotation"),
                            ({"intermission": {"from": "short", "file": "x"}}, "type/group")):
            with self.assertRaises(sm.ScheduleError) as caught:
                sm.normalize({"shows": shows("A", "B"), "schedule": [step]})
            self.assertIn(words, str(caught.exception))

    def test_a_filler_can_say_what_is_next(self):
        ch = self.channel({"shows": shows("A", "B"), "schedule": [{"filler": 30}, {"show": "random"}],
                           "filler": [{"name": "Up next", "message": "{next} in {countdown}"}]})
        for _ in range(6):
            filler = ch.engine.next_item()
            ch.engine.confirm_aired(filler)
            ch.engine.mark_played(filler)
            following = ch.engine.next_item()
            ch.engine.confirm_aired(following)
            ch.engine.mark_played(following)
            self.assertEqual(filler["filler"]["next"], following["episode"]["show_title"])     # what it said is what came
        self.assertEqual(ch.engine.schedule_index % 2, 0)                                       # and no step was skipped or doubled

    def test_next_looks_past_intermissions(self):
        ch = self.channel({"shows": shows("A", "B"), "intermissions": {"short": {}},
                           "schedule": [{"filler": 30}, {"intermission": "short/bumps"}, {"intermission": "short/bumps"},
                                        {"show": "random"}],
                           "filler": [{"name": "Up next", "message": "{next} in {countdown}"}]})
        for _ in range(5):
            block = []
            for _ in range(4):
                item = ch.engine.next_item()
                ch.engine.confirm_aired(item)
                block.append(item)
            for item in block:
                ch.engine.mark_played(item)
            filler, first, second, show = block
            self.assertEqual([i["type"] for i in block], ["filler", "intermission", "intermission", "episode"])
            self.assertEqual(filler["filler"]["next"], show["episode"]["show_title"])       # the show, not the clips
            self.assertNotEqual(first["intermission"]["id"], second["intermission"]["id"])  # two different clips
        # Editing the schedule while picks are being held gives them up and loses no step.
        filler = ch.engine.next_item()
        ch.write({"shows": shows("A", "B"), "intermissions": {"short": {}},
                  "schedule": [{"filler": 30}, {"intermission": "short/bumps"}, {"show": "A"}],
                  "filler": [{"name": "Up next", "message": "{next}"}]})
        following = ch.engine.next_item()
        self.assertEqual((following["type"], following["explain"]["step"]), ("filler", 1))   # the new order, from its top

    def test_a_filler_step(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"show": "A"}, {"filler": 90}]})
        self.assertEqual(ch.air(4), [("A", "A 01.mkv"), ("Stand by", "1:30"), ("A", "A 02.mkv"), ("Stand by", "1:30")])
        self.assertIn("for 1:30", sm.describe_all(ch.engine.model)[1])

    def test_fillers_take_turns(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"filler": 30}],
                           "filler": [{"name": "One", "message": "Back in {countdown}"},
                                      {"name": "Two", "background": "card.png"}, {"name": "Three"}]})
        names = ch.names(9)
        for i in range(0, 9, 3):
            self.assertEqual(set(names[i:i + 3]), {"One", "Two", "Three"})
        item = ch.engine.next_item()
        self.assertEqual(item["type"], "filler")
        self.assertEqual(item["filler"]["seconds"], 30)
        self.assertEqual(set(item["filler"]), {"name", "message", "texts", "background", "audio", "seconds"})
        ch.engine.confirm_aired(item)
        ch.engine.mark_played(item)                  # nothing to mark, and no complaint

    def test_filler_text_boxes(self):
        model = sm.normalize({"shows": shows("A"), "schedule": [{"filler": 30}], "filler": [
            {"name": "Plain", "message": "Back in {countdown}"},
            {"name": "Boxes", "background": "bg.mp4", "texts": [
                {"text": "UP NEXT", "y": 30, "size": 6, "color": "#ffd24a"},
                {"text": "{next}\nin {countdown}", "x": 92, "align": "right", "outline": False, "font": "My.ttf"}]},
            {"name": "Blank"}]})
        plain, boxes, blank = model["fillers"]
        self.assertEqual(plain["texts"], [dict(sm.DEFAULT_TEXT, text="Back in {countdown}")])      # a message is one centred box
        self.assertEqual([(b["x"], b["y"], b["size"], b["align"], b["outline"]) for b in boxes["texts"]],
                         [(50, 30, 6, "center", True), (92, 50, 8.3, "right", False)])
        self.assertEqual(boxes["message"], "UP NEXT\n{next}\nin {countdown}")                      # all its words, for {next}
        self.assertEqual(blank["texts"], [])
        self.assertEqual(sm.normalize({"shows": shows("A"), "schedule": [{"filler": 30}]})["fillers"][0]["texts"][0]["text"],
                         "Back in {countdown}")
        for box, words in (({"text": "x", "x": 140}, "x must be"), ({"text": "x", "color": "red"}, "color should"),
                           ({"text": "x", "align": "middle"}, "align must"), ({"text": "x", "bold": True}, "unknown setting")):
            with self.assertRaises(sm.ScheduleError) as caught:
                sm.normalize({"shows": shows("A"), "schedule": [{"filler": 30}], "filler": [{"name": "F", "texts": [box]}]})
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(sm.ScheduleError):
            sm.normalize({"shows": shows("A"), "schedule": [{"filler": 30}],
                          "filler": [{"name": "F", "message": "a", "texts": [{"text": "b"}]}]})

        import filler
        work = Path(tempfile.mkdtemp(prefix="tvv-test-"))
        self.addCleanup(shutil.rmtree, work, True)
        drawn = filler.text_filters(boxes, work, (1280, 720), work, "card", "font", 65, following="Some Show")
        self.assertEqual(len(drawn), 3)                                    # one per line
        self.assertIn("fontsize=43:fontcolor=0xffd24a", drawn[0])          # 6% of 720
        self.assertIn("x=640.0-text_w/2", drawn[0])
        self.assertIn("x=1177.6-text_w", drawn[1])                         # right-aligned at 92%
        self.assertNotIn("borderw", drawn[1])
        self.assertEqual((work / "card_1_0.txt").read_text(encoding="utf-8"), "Some Show")
        self.assertIn("eif", (work / "card_1_1.txt").read_text(encoding="utf-8"))
        self.assertTrue(any("font 'My.ttf'" in p for p in filler.problems(boxes, work)))

    def test_filler_mistakes_are_explained(self):
        for config, words in (({"schedule": [{"filler": 2}]}, "length in seconds"),
                              ({"schedule": [{"filler": "soon"}]}, "length in seconds"),
                              ({"schedule": [{"filler": 30}], "filler": [{"name": "X"}, {"name": "x"}]}, "Two fillers"),
                              ({"schedule": [{"filler": 30}], "filler": [{"name": "X", "colour": "red"}]}, "unknown setting")):
            with self.assertRaises(sm.ScheduleError) as caught:
                sm.normalize(dict(config, shows=shows("A")))
            self.assertIn(words, str(caught.exception))

    def test_missing_source_is_skipped(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"intermission": "nosuch"}, {"show": "A"}]})
        self.assertEqual(ch.names(3), ["A", "A", "A"])


# =============================================================================
class Recording(Base):
    """Deciding writes nothing; airing records; restarts carry on."""

    def test_picking_alone_changes_nothing(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": "random"}, {"intermission": "random"}]})
        ch.air(4)
        before = ch.digest()
        for _ in range(5):
            ch.engine.next_item()
        self.assertEqual(ch.digest(), before)

    def test_a_pick_that_never_airs_is_picked_again_after_a_restart(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": "A"}, {"show": "B"}, {"show": "C"}]})
        ch.air(1)                                   # A airs
        ch.engine.next_item()                       # B is picked ahead... and the channel stops
        restarted = ch.start()
        self.assertEqual([n for n, _ in ch.air(2, restarted)], ["B", "C"])

    def test_position_and_rotation_survive_a_restart(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": ["A", "B", "C"]}, {"intermission": "short"}]}, episodes=50)
        first = ch.names(4)                          # show, clip, show, clip
        restarted = ch.start()
        rest = [n for n, _ in ch.air(2, restarted)]
        self.assertEqual(sorted([first[0], first[2], rest[0]]), ["A", "B", "C"])    # the round carried over
        self.assertTrue(rest[1].startswith("short/"))

    def test_editing_show_settings_keeps_the_place_and_editing_the_order_restarts(self):
        config = {"shows": shows("A", "B"), "schedule": [{"show": "A"}, {"show": "B"}]}
        ch = self.channel(config, shows=("A", "B"))
        ch.air(1)
        config["shows"]["A"]["audio_track"] = 1
        ch.write(config)
        self.assertEqual(ch.names(1), ["B"])
        config["schedule"] = [{"show": "B"}, {"show": "A"}, {"show": "A"}]
        ch.write(config)
        self.assertEqual(ch.names(2), ["B", "A"])

    def test_a_broken_edit_keeps_the_previous_schedule(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"show": "A"}]}, shows=("A",))
        ch.write("shows: [this is not\n")
        self.assertEqual(ch.names(2), ["A", "A"])


# =============================================================================
class DryRun(Base):

    def test_leaves_the_channel_untouched_and_explains_each_pick(self):
        config = {"shows": shows("A", "B", "C"), "schedule": [{"show": ["A", "B", "C"]}, {"intermission": "short"}]}
        ch = self.channel(config)
        ch.air(3)
        before = (ch.digest(), ch.yaml.read_bytes())
        result = dry_run(yaml.safe_dump(config), ch.db, picks=12, seed=7)
        self.assertEqual((ch.digest(), ch.yaml.read_bytes()), before)
        self.assertIsNone(result["error"])
        self.assertEqual(len(result["picks"]), 12)
        self.assertEqual(result["starts_at_step"], 2)
        first_show = next(p for p in result["picks"] if p["kind"] == "show")
        self.assertEqual({c["name"] for c in first_show["candidates"]}, {"A", "B", "C"})
        self.assertTrue(all(c["status"] for c in first_show["candidates"]))

    def test_same_seed_same_run_and_fresh_starts_from_nothing(self):
        config = yaml.safe_dump({"shows": shows("A", "B", "C", playback_mode="random"), "schedule": [{"show": "random"}]})
        ch = self.channel(config)
        ch.air(5)
        runs = [dry_run(config, ch.db, picks=20, seed=3, start=1_800_000_000)["picks"] for _ in range(2)]
        self.assertEqual([(p["chosen"], p["detail"]) for p in runs[0]], [(p["chosen"], p["detail"]) for p in runs[1]])
        fresh = dry_run(config, ch.db, picks=3, fresh=True, seed=3)
        self.assertEqual(fresh["starts_at_step"], 1)
        self.assertTrue(all(c["status"] == "hasn't had its turn this round" for c in fresh["picks"][0]["candidates"]))

    def test_reports_a_schedule_that_makes_no_sense(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"show": "A"}]})
        self.assertIn("step 1", dry_run("shows: {A: {}}\nschedule:\n  - film: A\n", ch.db)["error"])

    def test_tries_an_unsaved_schedule(self):
        ch = self.channel({"shows": shows("A", "B"), "schedule": [{"show": "A"}]})
        result = dry_run(yaml.safe_dump({"shows": shows("A", "B"), "schedule": [{"show": "B"}]}), ch.db, picks=3, fresh=True)
        self.assertEqual({p["chosen"] for p in result["picks"]}, {"B"})


class Rotations(Base):
    def test_report_and_release(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": ["A", "B", "C"]}, {"show": "A"}, {"show": ["A", "B", "C"]}]}, episodes=50)
        first = ch.names(1)[0]
        (report,) = ch.engine.rotation_report()
        self.assertEqual(report["steps"], [1, 3])
        standing = {m["name"]: m["eligible"] for m in report["members"]}
        self.assertEqual(standing, {n: n != first for n in "ABC"})
        ch.engine.release(report["pool"], first.lower())
        self.assertTrue(all(m["eligible"] for m in ch.engine.rotation_report()[0]["members"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
