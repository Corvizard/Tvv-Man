"""
Tests for what the console does with schedules (schedule_config.py): the
checks, and the trip from a file to the editor form and back.

    python tests/test_schedule_form.py
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import schedule_config as sc

sm = sc.sm

OLD_STYLE = {      # how files were written before rules moved onto the steps
    "shows": {"A": {"playback_mode": "random", "reset_episodes_after": 20, "reset_show_after": 3},
              "B": {"reset_show_after": "immediate"}, "C": {"reset_show_after": "all"}, "D": {"reset_show_after": 3}},
    "intermissions": {"short": {"groups": {"*": {"reset_episodes_after": "all", "reset_group_after": "immediate"},
                                           "bumps": {"reset_episodes_after": 5, "reset_group_after": "all"}}},
                      "mv": {"groups": {"*": {"reset_group_after": "all"}}}},
    "schedule": [{"show": "random"}, {"intermission": "random"}, {"show": ["A", "B"]}, {"intermission": "short"}, {"show": "A"}],
}


def rules(config, groups=("short/bumps", "short/promos", "mv/x", "mv/y")):
    """Every candidate's rule in every choosing step — what must not change."""
    model = sm.normalize(config)
    out = []
    for step in model["steps"]:
        if not sm.chooses(step):
            continue
        if step["kind"] == "show":
            members = list(model["shows"]) if step["from"] == "all" else step["from"]
        else:
            sources = list(model["types"]) if step["from"] == "all" else [s.lower() for s in step["from"]]
            members = [g for g in groups if g in sources or g.split("/")[0] in sources]
        out.append((step["number"], sorted((m.lower(), str(sm.member_rule(step, model, m))) for m in members)))
    return out


def sm_text():
    return dict(sc.sm.DEFAULT_TEXT)


class Form(unittest.TestCase):

    def test_an_older_file_keeps_every_rule_through_the_form(self):
        saved = sc.from_form(sc.to_form(OLD_STYLE), OLD_STYLE)
        self.assertEqual(rules(saved), rules(OLD_STYLE))
        self.assertEqual(sc.validate(saved)[0], [])
        # ...and comes out in the newer shape: rules on the steps, not on the shows.
        self.assertNotIn("reset_show_after", str(saved["shows"]))
        self.assertNotIn("reset_group_after", str(saved["intermissions"]))
        self.assertEqual(saved["shows"]["A"]["reset_episodes_after"], 20)
        self.assertEqual(saved["intermissions"]["short"]["groups"]["bumps"]["reset_episodes_after"], 5)

    def test_saving_twice_changes_nothing_more(self):
        once = sc.from_form(sc.to_form(OLD_STYLE), OLD_STYLE)
        self.assertEqual(sc.from_form(sc.to_form(once), once), once)

    def test_the_example_file_is_valid_and_stable(self):
        example = sc.load((ROOT / "engine" / "shows_EXAMPLE.yaml").read_text(encoding="utf-8"))
        self.assertEqual(sc.validate(example)[0], [])
        saved = sc.from_form(sc.to_form(example), example)
        self.assertEqual(sc.describe(saved), sc.describe(example))
        self.assertEqual(sc.load(sc.dump(saved)), saved)

    def test_short_forms_are_written_where_they_say_the_same(self):
        form = {"shows": {"A": {}, "B": {}}, "types": {"short": {"repeat": "all"}}, "extra": {"note": "kept"}, "steps": [
            {"kind": "show", "from": ["A"], "rotation": "round", "overrides": {}},
            {"kind": "show", "from": ["A", "B"], "rotation": "round", "overrides": {}},
            {"kind": "show", "from": "all", "rotation": "round", "overrides": {}},
            {"kind": "show", "from": "all", "rotation": "free", "overrides": {}},
            {"kind": "intermission", "from": ["short/bumps"], "rotation": 3, "overrides": {}},
            {"kind": "intermission", "from": ["short"], "rotation": "round", "overrides": {}},
            {"kind": "intermission", "from": "all", "rotation": "round", "overrides": {"short": "free"}}]}
        config = sc.from_form(form)
        self.assertEqual(config["schedule"], [
            {"show": "A"}, {"show": ["A", "B"]}, {"show": "random"}, {"show": {"from": "all", "rotation": "free"}},
            {"intermission": "short/bumps"}, {"intermission": "short"},
            {"intermission": {"from": "all", "rotation": "round", "overrides": {"short": "free"}}}])
        self.assertEqual(config["note"], "kept")
        self.assertIn("show: [A, B]", sc.dump(config))

    def test_a_group_can_have_its_own_clip_rule(self):
        form = {"shows": {"A": {}}, "extra": {}, "steps": [{"kind": "show", "from": "all", "rotation": "round", "overrides": {}}],
                "types": {"mv": {"repeat": 3, "groups": {"group_a": "never", "group_b": 3}}}}
        config = sc.from_form(form)
        self.assertEqual(config["intermissions"]["mv"]["groups"],            # group_b says what the type says: not written
                         {"group_a": {"reset_episodes_after": "never"}, "*": {"reset_episodes_after": 3}})
        self.assertEqual(sc.validate(config)[0], [])
        self.assertEqual(sc.to_form(config)["types"]["mv"], {"repeat": 3, "groups": {"group_a": "never"}})
        # Set back to "same as the type" in the form: gone from the file too.
        form["types"]["mv"]["groups"] = {}
        self.assertNotIn("groups", sc.from_form(form, previous=config)["intermissions"]["mv"])
        # A form that doesn't mention groups at all leaves the file's as they were.
        del form["types"]["mv"]["groups"]
        self.assertIn("group_a", sc.from_form(form, previous=config)["intermissions"]["mv"]["groups"])

    def test_fillers_round_trip(self):
        config = {"shows": {"A": {}}, "schedule": [{"show": "A"}, {"filler": 45}],
                  "filler": [{"name": "Card", "message": "Back in {countdown}", "background": "card.png"}]}
        form = sc.to_form(config)
        self.assertEqual(form["steps"][1], {"kind": "filler", "seconds": 45})
        self.assertEqual(form["fillers"][0]["background"], "card.png")
        self.assertNotIn("filler", form["extra"])
        back = sc.from_form(form, previous=config)
        self.assertEqual(back["schedule"][1], {"filler": 45})
        self.assertEqual(back["filler"][0]["name"], "Card")
        self.assertEqual(sc.validate(back)[0], [])
        self.assertEqual(sc.to_form(sc.load(sc.dump(back)) if hasattr(sc, "load") else back)["fillers"], form["fillers"])
        self.assertEqual(back["filler"][0], {"name": "Card", "message": "Back in {countdown}", "background": "card.png",
                                             "audio": "none"})                  # one centred text stays a message
        form["fillers"][0]["texts"].append(dict(sm_text(), text="again", y=80, align="left"))
        again = sc.from_form(form, previous=config)["filler"][0]
        self.assertEqual(again["texts"], [{"text": "Back in {countdown}"}, {"text": "again", "y": 80, "align": "left"}])
        self.assertNotIn("message", again)
        self.assertEqual(sc.to_form(sc.load(sc.dump({**back, "filler": [again]})))["fillers"][0]["texts"][1]["y"], 80)
        # None written: the form shows none, and saving writes none.
        plain = sc.to_form({"shows": {"A": {}}, "schedule": [{"filler": 45}]})
        self.assertEqual(plain["fillers"], [])
        self.assertNotIn("filler", sc.from_form(plain))
        # A form from before fillers existed leaves the file's fillers alone.
        del form["fillers"]
        self.assertEqual(sc.from_form(form, previous=config)["filler"], config["filler"])

    def test_timed_schedules_round_trip(self):
        config = sc.load("""
shows: {A: {}, C: {}, M: {}}
schedule:
  - show: A
timed:
  - name: Night
    when: {start: 21:00, end: "09:00"}
    at_start: fit
    schedule:
      - show: [C, M]
      - filler: 30
  - name: Movie
    when: {days: [fri, Sunday], start: "10:00", every: 2, since: 2026-10-09}
    schedule:
      - show: M
  - name: Launch
    when: {date: 2026-10-31, start: "20:00", end: "23:00"}
    at_end: filler
    schedule:
      - show: random
""")
        self.assertEqual(sc.validate(config)[0], [])
        form = sc.to_form(config)
        night, movie, launch = form["timed"]
        self.assertEqual(night["when"], {"start": "21:00", "end": "09:00", "days": [], "date": "", "every": 1, "since": ""})
        self.assertEqual((night["at_start"], night["at_end"]), ("fit", "fluid"))
        self.assertEqual([s["kind"] for s in night["steps"]], ["show", "filler"])
        self.assertEqual(movie["when"], {"start": "10:00", "end": "", "days": ["fri", "sun"], "date": "", "every": 2, "since": "2026-10-05"})
        self.assertEqual(launch["when"]["date"], "2026-10-31")
        back = sc.load(sc.dump(sc.from_form(form, previous=config)))
        self.assertEqual(sc.to_form(back)["timed"], form["timed"])
        self.assertNotIn("at_end", back["timed"][0])                 # fluid is not written out
        self.assertNotIn("at_start", back["timed"][1])
        described = sc.describe_timed(back)
        self.assertEqual([d["name"] for d in described], ["Night", "Movie", "Launch"])
        self.assertIn("On Fridays and Sundays, every other week", described[1]["when"])
        self.assertEqual(len(described[0]["steps"]), 2)
        # A show named only in a timed schedule counts as in use; a wrong name is caught there too.
        self.assertEqual(sc.active_shows(back), {"a", "c", "m"})
        back["timed"][1]["schedule"] = [{"show": "Nobody"}]
        self.assertIn("'Movie', step 1: 'Nobody' is not one of this channel's shows.", sc.validate(back)[0])
        # A form from before timed schedules existed leaves the file's alone; an empty list removes them.
        del form["timed"]
        self.assertEqual(len(sc.from_form(form, previous=config)["timed"]), 3)
        form["timed"] = []
        self.assertNotIn("timed", sc.from_form(form, previous=config))

    def test_named_files_and_the_clip_limit_round_trip(self):
        config = {"shows": {"A": {}}, "intermissions": {"short": {}}, "fit": {"clips_in_a_row": 4},
                  "schedule": [{"show": {"from": "A", "file": "A 02.mkv"}}, {"intermission": {"from": "short/bumps", "file": "b1.mkv"}},
                               {"show": "A"}]}
        form = sc.to_form(config)
        self.assertEqual([s["file"] for s in form["steps"]], ["A 02.mkv", "b1.mkv", ""])
        self.assertEqual(form["fit_clips"], 4)
        back = sc.load(sc.dump(sc.from_form(form, previous=config)))
        self.assertEqual(back["schedule"], config["schedule"])
        self.assertEqual(back["fit"], {"clips_in_a_row": 4})
        form["fit_clips"] = None
        self.assertNotIn("fit", sc.from_form(form, previous=config))
        del form["fit_clips"]
        self.assertEqual(sc.from_form(form, previous=config)["fit"], {"clips_in_a_row": 4})
        clash = dict(config, timed=[{"name": n, "when": {"start": "20:00"}, "schedule": [{"show": "A"}]} for n in ("X", "Y")])
        self.assertIn("both start at 20:00", sc.validate(clash)[1][0])

    def test_the_starter_schedule(self):
        config = sc.starter(["A", "B"], ["short"])
        self.assertEqual(sc.validate(config)[0], [])
        self.assertEqual(len(sc.describe(config)), 2)


class Checks(unittest.TestCase):

    def problems(self, **changes):
        config = {"shows": {"A": {}, "B": {}}, "schedule": [{"show": "A"}]}
        config.update(changes)
        return " ".join(sc.validate(config)[0])

    def test_refusals(self):
        self.assertIn("at least one show", self.problems(shows={}))
        self.assertIn("at least one step", self.problems(schedule=[]))
        self.assertIn("'Nope' is not one of this channel's shows", self.problems(schedule=[{"show": ["A", "Nope"]}]))
        self.assertIn("exception for 'B'", self.problems(schedule=[{"show": {"from": ["A"], "overrides": {"B": "free"}}}]))
        self.assertIn("rotation rule", self.problems(schedule=[{"show": {"from": "all", "rotation": "often"}}]))
        self.assertIn("playback_mode", self.problems(shows={"A": {"playback_mode": "shuffle"}}))
        self.assertIn("repeat rule", self.problems(shows={"A": {"reset_episodes_after": "sometimes"}}))
        self.assertEqual(self.problems(), "")

    def test_warnings_against_the_library(self):
        library = {"shows": [{"name": "A", "episodes": 3}], "intermission_types": [{"name": "short", "groups": ["bumps"]}]}
        config = {"shows": {"A": {}, "B": {}}, "schedule": [{"show": "random"}, {"intermission": "long"}, {"intermission": "short/promos"}]}
        errors, warnings = sc.validate(config, library)
        self.assertEqual(errors, [])
        text = " ".join(warnings)
        for expected in ("Show 'B' has no folder", "type 'long' is not in the media library", "group 'short/promos' is not"):
            self.assertIn(expected, text)

    def test_what_the_running_order_can_reach(self):
        config = {"shows": {"A": {}, "B": {}, "C": {}}, "intermissions": {"short": {}},
                  "schedule": [{"show": ["A", "B"]}, {"intermission": "random"}, {"intermission": "long/specials"}]}
        self.assertEqual(sc.active_shows(config), {"a", "b"})
        self.assertTrue(sc.intermission_is_active(config, "short", "bumps"))
        self.assertTrue(sc.intermission_is_active(config, "long", "specials"))
        self.assertFalse(sc.intermission_is_active(config, "long", "other"))
        self.assertFalse(sc.intermission_is_active(config, "mv", "x"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
