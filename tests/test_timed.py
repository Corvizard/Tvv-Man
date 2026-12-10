"""
Tests for timed schedules: which schedule is in force, what happens at a
change that must land on the minute, and events.

    python -m unittest tests.test_timed          (from the TVV Man folder)

Like test_schedule.py, these use a pretend library in a scratch database.
Every file is given a length, and each test walks a pretend clock forward
by the length of whatever was picked — the same thing the dry run does.
"""
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_schedule import Channel, shows          # noqa: E402  (also puts engine/ on the path)

import schedule_model as sm                        # noqa: E402

FRIDAY = datetime(2026, 10, 9)                     # a Friday


def at(clock: str, day: datetime = FRIDAY) -> datetime:
    hours, minutes = clock.split(":")
    return day + timedelta(hours=int(hours), minutes=int(minutes))


def new_channel(config, lengths=None, clip=30, **lib):
    """A scratch channel whose every episode and clip has a length (seconds)."""
    lengths = lengths or {}
    lib.setdefault("shows", tuple(config["shows"]))
    ch = Channel(config, **lib)
    conn = sqlite3.connect(ch.db)
    conn.execute("UPDATE intermissions SET duration = ?", (clip,))
    for title, in conn.execute("SELECT title FROM shows").fetchall():
        conn.execute("UPDATE episodes SET duration = ? WHERE show_id = (SELECT id FROM shows WHERE title = ?)",
                     (lengths.get(title, 600), title))
    conn.commit()
    conn.close()
    return ch


def run(ch, start: datetime, until: datetime) -> list:
    """Air items from `start` until the clock passes `until`: [(HH:MM:SS, schedule, played, seconds)]."""
    out, clock = [], start
    while clock < until:
        item = ch.engine.next_item(at=clock.timestamp())
        ch.engine.confirm_aired(item)
        ch.engine.mark_played(item)
        explain = item["explain"]
        started = datetime.strptime(explain["at"], "%Y-%m-%d %H:%M:%S")
        out.append((started.strftime("%H:%M:%S"), explain["schedule"], explain["chosen"], round(explain["seconds"])))
        clock = datetime.fromtimestamp(item["until"]) if item.get("until") else started + timedelta(seconds=explain["seconds"])
    return out


def night(**settings):
    return dict({"name": "Night", "when": {"start": "21:00", "end": "09:00"}, "schedule": [{"show": "C"}]}, **settings)


# =============================================================================
class TheModel(unittest.TestCase):
    def model(self, *timed):
        return sm.normalize({"shows": shows("A", "C"), "schedule": [{"show": "A"}], "timed": list(timed)})

    def test_a_window_that_crosses_midnight(self):
        model = self.model(night())
        self.assertIsNone(sm.window_in_force(model, at("20:59")))
        self.assertEqual(sm.window_in_force(model, at("21:00"))[0]["name"], "Night")
        self.assertEqual(sm.window_in_force(model, at("03:00"))[0]["name"], "Night")     # started the evening before
        self.assertIsNone(sm.window_in_force(model, at("09:00")))

    def test_days_and_dates(self):
        model = self.model({"name": "Weekend", "when": {"days": ["sat", "Sunday"], "start": "10:00", "end": "12:00"},
                            "schedule": [{"show": "C"}]},
                           {"name": "Special", "when": {"date": "2026-10-10", "start": "11:00", "end": "11:30"},
                            "schedule": [{"show": "C"}]})
        saturday = FRIDAY + timedelta(days=1)
        self.assertIsNone(sm.window_in_force(model, at("10:30")))                         # Friday
        self.assertEqual(sm.window_in_force(model, at("10:30", saturday))[0]["name"], "Weekend")
        self.assertEqual(sm.window_in_force(model, at("11:10", saturday))[0]["name"], "Special")   # dated beats weekly
        self.assertEqual(sm.window_in_force(model, at("11:30", saturday))[0]["name"], "Weekend")

    def test_of_two_the_later_start_wins(self):
        model = self.model(night(), {"name": "Small hours", "when": {"start": "02:00", "end": "04:00"},
                                     "schedule": [{"show": "C"}]})
        self.assertEqual(sm.window_in_force(model, at("03:00"))[0]["name"], "Small hours")
        self.assertEqual(sm.window_in_force(model, at("04:00"))[0]["name"], "Night")

    def test_changes_on_the_minute(self):
        fluid = self.model(night())
        self.assertIsNone(sm.next_hard_change(fluid, at("20:00")))
        hard = self.model(night(at_start="fit", at_end="filler"))
        when, rule, name = sm.next_hard_change(hard, at("20:00"))
        self.assertEqual((when, rule, name), (at("21:00"), "fit", "Night"))
        inside = sm.window_in_force(hard, at("23:00"))
        when, rule, name = sm.next_hard_change(hard, at("23:00"), inside)
        self.assertEqual((when, rule, name), (at("09:00", FRIDAY + timedelta(days=1)), "filler", None))

    def test_an_event(self):
        model = self.model({"name": "Movie", "when": {"days": ["fri"], "start": "10:00"}, "schedule": [{"show": "C"}]})
        self.assertIsNone(sm.window_in_force(model, at("10:00")))
        self.assertEqual(sm.event_starting(model, at("09:50"), at("10:05"))[0]["name"], "Movie")
        self.assertIsNone(sm.event_starting(model, at("10:00"), at("10:05")))
        saturday = FRIDAY + timedelta(days=1)
        self.assertIsNone(sm.event_starting(model, at("09:50", saturday), at("10:05", saturday)))

    def test_every_other_week(self):
        model = self.model({"name": "Fortnight", "when": {"days": ["fri"], "start": "20:00", "end": "22:00", "every": 2,
                                                          "since": "2026-10-07"}, "schedule": [{"show": "C"}]})
        on = [bool(sm.window_in_force(model, at("21:00", FRIDAY + timedelta(days=7 * week)))) for week in range(-2, 5)]
        self.assertEqual(on, [True, False, True, False, True, False, True])       # the week of 7 October is an "on" week
        self.assertIn("every other week", sm.describe_when(model["timed"][0]))
        # Without a date to count from it still alternates, just from a fixed week.
        loose = self.model({"name": "F", "when": {"days": ["fri"], "start": "20:00", "end": "22:00", "every": 2}, "schedule": [{"show": "C"}]})
        on = [bool(sm.window_in_force(loose, at("21:00", FRIDAY + timedelta(days=7 * week)))) for week in range(4)]
        self.assertIn(on, ([True, False, True, False], [False, True, False, True]))
        with self.assertRaises(sm.ScheduleError):
            self.model({"name": "F", "when": {"date": "2026-10-09", "start": "20:00", "every": 2}, "schedule": [{"show": "C"}]})

    def test_times_written_without_quotes(self):
        # YAML reads an unquoted 21:00 as the number 1260.
        model = self.model({"name": "N", "when": {"start": 1260, "end": "9:00"}, "schedule": [{"show": "C"}]})
        self.assertEqual((model["timed"][0]["start"], model["timed"][0]["end"]), (21 * 60, 9 * 60))

    def test_mistakes_are_explained(self):
        for entry, words in (({"when": {"start": "21:00"}, "schedule": [{"show": "C"}]}, "needs a name"),
                             ({"name": "N", "schedule": [{"show": "C"}]}, "start time"),
                             ({"name": "N", "when": {"start": "25:00"}, "schedule": [{"show": "C"}]}, "clock time"),
                             ({"name": "N", "when": {"start": "21:00", "days": ["someday"]}, "schedule": [{"show": "C"}]}, "day of the week"),
                             ({"name": "N", "when": {"start": "21:00", "days": ["fri"], "date": "2026-10-31"}, "schedule": [{"show": "C"}]}, "not both"),
                             ({"name": "N", "when": {"start": "21:00"}, "at_start": "hard", "schedule": [{"show": "C"}]}, "fluid, fit or filler"),
                             ({"name": "N", "when": {"start": "21:00"}, "schedule": []}, "at least one step"),
                             ({"name": "N", "when": {"start": "21:00"}, "schedule": [{"movie": "C"}]}, "step 1")):
            with self.assertRaises(sm.ScheduleError) as caught:
                self.model(entry)
            self.assertIn(words, str(caught.exception))

    def test_when_in_words(self):
        model = self.model(night(at_start="fit"), {"name": "Movie", "when": {"days": ["fri"], "start": "10:00"},
                                                   "schedule": [{"show": "C"}]})
        self.assertIn("Every day from 21:00 to 09:00 the next day", sm.describe_when(model["timed"][0]))
        self.assertIn("on the minute", sm.describe_when(model["timed"][0]))
        self.assertIn("On Fridays at 10:00", sm.describe_when(model["timed"][1]))


# =============================================================================
class OnAir(unittest.TestCase):
    def channel(self, *args, **kw):
        """A scratch channel, removed when the test ends (its folder too)."""
        ch = new_channel(*args, **kw)
        self.addCleanup(ch.close)
        return ch

    def test_without_timed_schedules_nothing_changes(self):
        ch = self.channel({"shows": shows("A"), "schedule": [{"show": "A"}]})
        self.assertEqual([p[1:3] for p in run(ch, at("20:00"), at("20:30"))], [("", "A")] * 3)

    def test_a_fluid_start_waits_for_what_is_on_air(self):
        ch = self.channel({"shows": shows("A", "C"), "schedule": [{"show": "A"}], "timed": [night()]})
        played = run(ch, at("20:45"), at("21:20"))
        self.assertEqual(played, [("20:45:00", "", "A", 600), ("20:55:00", "", "A", 600),
                                  ("21:05:00", "Night", "C", 600), ("21:15:00", "Night", "C", 600)])

    def test_fit_plays_only_what_fits_then_a_filler(self):
        ch = self.channel({"shows": shows("A", "C"), "intermissions": {"short": {}},
                      "schedule": [{"show": "A"}, {"intermission": "short/bumps"}], "timed": [night(at_start="fit")]},
                     clip=50)
        played = run(ch, at("20:44"), at("21:05"))
        self.assertEqual(played[:2], [("20:44:00", "", "A", 600), ("20:54:00", "", "short/bumps", 50)])
        before = [p for p in played if p[0] < "21:00:00"][2:]
        # 20:54:50 on: A (10 minutes) never fits again; clips do, until 10 seconds are left.
        self.assertEqual([p[2] for p in before[:-1]], ["short/bumps"] * 6)
        self.assertEqual(before[-1], ("20:59:50", "", "Stand by", 10))
        self.assertEqual(played[len(before) + 2], ("21:00:00", "Night", "C", 600))

    def test_passed_over_steps_keep_their_turn(self):
        ch = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": ["A", "B"]}],
                      "timed": [night(at_start="fit", at_end="fit")]}, lengths={"A": 600, "B": 600})
        played = run(ch, at("20:40"), at("21:00"))
        self.assertEqual([p[2] for p in played], ["A", "B"] if played[0][2] == "A" else ["B", "A"])
        tomorrow = FRIDAY + timedelta(days=1)
        ch2 = self.channel({"shows": shows("A", "B", "C"), "schedule": [{"show": ["A", "B"]}],
                       "timed": [night(at_start="fit")]}, lengths={"A": 600, "B": 600})
        played = run(ch2, at("20:45"), at("21:00"))
        self.assertEqual(played[1][2:], ("Stand by", 300))          # the other show did not fit: a filler, no turn used
        after = run(ch2, at("09:00", tomorrow), at("09:10", tomorrow))
        self.assertNotEqual(after[0][2], played[0][2])              # so it is the one that goes next

    def test_filler_rule_leaves_the_next_pick_for_later(self):
        ch = self.channel({"shows": shows("A", "C"), "intermissions": {"short": {}},
                      "schedule": [{"show": "A"}, {"intermission": "short/bumps"}], "timed": [night(at_start="filler")]})
        played = run(ch, at("20:44"), at("21:10"))
        self.assertEqual(played, [("20:44:00", "", "A", 600), ("20:54:00", "", "short/bumps", 30),
                                  ("20:54:30", "", "Stand by", 330), ("21:00:00", "Night", "C", 600)])
        self.assertEqual(ch.engine.schedule_index % 2, 0)           # the generic schedule still stands at "show A"

    def test_a_wait_too_short_to_fill_starts_early(self):
        ch = self.channel({"shows": shows("A", "C"), "schedule": [{"show": "A"}], "timed": [night(at_start="fit")]},
                     lengths={"A": 598})
        played = run(ch, at("20:50"), at("21:05"))
        self.assertEqual(played[0], ("20:50:00", "", "A", 598))
        self.assertEqual(played[1][1:3], ("Night", "C"))            # 2 seconds early, no filler

    def test_a_hard_end(self):
        config = {"shows": shows("A", "C"), "schedule": [{"show": "A"}],
                  "timed": [{"name": "Half hour", "when": {"start": "21:00", "end": "21:30"}, "at_start": "filler",
                             "at_end": "fit", "schedule": [{"show": "C"}]}]}
        played = run(self.channel(config, lengths={"C": 700}), at("21:00"), at("21:35"))
        self.assertEqual(played, [("21:00:00", "Half hour", "C", 700), ("21:11:40", "Half hour", "C", 700),
                                  ("21:23:20", "Half hour", "Stand by", 400), ("21:30:00", "", "A", 600)])
        fluid = dict(config, timed=[dict(config["timed"][0], at_end="fluid")])
        played = run(self.channel(fluid, lengths={"C": 700}), at("21:00"), at("21:36"))
        self.assertEqual(played[2:], [("21:23:20", "Half hour", "C", 700), ("21:35:00", "", "A", 600)])

    def test_a_window_keeps_its_own_place(self):
        ch = self.channel({"shows": shows("A", "C", "D"), "schedule": [{"show": "A"}],
                      "timed": [{"name": "Hour", "when": {"start": "21:00", "end": "21:10"}, "at_end": "fit",
                                 "schedule": [{"show": "C"}, {"show": "D"}]}]})
        self.assertEqual(run(ch, at("21:00"), at("21:10"))[0][1:3], ("Hour", "C"))
        tomorrow = FRIDAY + timedelta(days=1)
        again = ch.start()                                           # and it survives a restart
        item = again.next_item(at=at("21:00", tomorrow).timestamp())
        self.assertEqual((item["explain"]["schedule"], item["explain"]["chosen"]), ("Hour", "D"))

    def test_an_event_plays_once_then_hands_back(self):
        ch = self.channel({"shows": shows("A", "M", "N"), "schedule": [{"show": "A"}],
                      "timed": [{"name": "Movie", "when": {"days": ["fri"], "start": "10:00"},
                                 "schedule": [{"show": "M"}, {"show": "N"}]}]})
        played = run(ch, at("09:55"), at("10:40"))
        self.assertEqual([p[:3] for p in played], [("09:55:00", "", "A"), ("10:05:00", "Movie", "M"),
                                                   ("10:15:00", "Movie", "N"), ("10:25:00", "", "A"), ("10:35:00", "", "A")])

    def test_an_event_on_the_minute_inside_a_window(self):
        ch = self.channel({"shows": shows("A", "C", "M"), "schedule": [{"show": "A"}],
                      "timed": [{"name": "Morning", "when": {"start": "09:00", "end": "12:00"}, "schedule": [{"show": "C"}]},
                                {"name": "Movie", "when": {"days": ["fri"], "start": "10:00"}, "at_start": "filler",
                                 "schedule": [{"show": "M"}]}]})
        played = run(ch, at("09:45"), at("10:20"))
        self.assertEqual(played, [("09:45:00", "Morning", "C", 600), ("09:55:00", "Morning", "Stand by", 300),
                                  ("10:00:00", "Movie", "M", 600), ("10:10:00", "Morning", "C", 600)])

    def test_an_event_missed_while_off_air_is_skipped(self):
        ch = self.channel({"shows": shows("A", "M"), "schedule": [{"show": "A"}],
                      "timed": [{"name": "Movie", "when": {"days": ["fri"], "start": "10:00"}, "schedule": [{"show": "M"}]}]})
        self.assertEqual({p[2] for p in run(ch, at("10:30"), at("11:00"))}, {"A"})

    def test_a_timed_schedule_with_nothing_to_play_falls_back(self):
        ch = self.channel({"shows": shows("A", "C"), "schedule": [{"show": "A"}],
                      "timed": [{"name": "Empty", "when": {"start": "21:00", "end": "22:00"},
                                 "schedule": [{"intermission": "nosuch"}]}]})
        self.assertEqual(run(ch, at("21:00"), at("21:10"))[0][1:3], ("", "A"))

    def test_an_event_with_nothing_left_does_not_become_a_filler(self):
        # A weekly film from a set that never repeats: once they have all
        # played there is no film — and no filler either, just the usual schedule.
        config = {"shows": dict(shows("A"), **shows("Films", reset_episodes_after="never")), "schedule": [{"show": "A"}],
                  "timed": [{"name": "Film", "when": {"days": ["fri"], "start": "20:00"}, "at_start": "filler",
                             "schedule": [{"show": "Films"}]}]}
        ch = self.channel(config, episodes=2)
        for week, expected in enumerate([("Film", "Films"), ("Film", "Films"), ("", "A")]):
            day = FRIDAY + timedelta(days=7 * week)
            played = run(ch, at("19:55", day), at("20:05", day))
            self.assertEqual(played[0][1:], ("", "Stand by", 300))
            self.assertEqual(played[1][1:3], expected)

    def test_a_window_does_not_cut_into_an_event(self):
        ch = self.channel({"shows": shows("A", "C", "M"), "schedule": [{"show": "A"}],
                      "timed": [{"name": "Ev", "when": {"days": ["fri"], "start": "20:45"}, "schedule": [{"show": "M"}] * 3},
                                night(at_start="fit")]})
        played = run(ch, at("20:35"), at("21:20"))
        self.assertEqual([p[:3] for p in played], [("20:35:00", "", "A"), ("20:45:00", "Ev", "M"), ("20:55:00", "Ev", "M"),
                                                   ("21:05:00", "Ev", "M"), ("21:15:00", "Night", "C")])

    def test_a_later_event_replaces_one_still_playing(self):
        ch = self.channel({"shows": shows("A", "M", "N"), "schedule": [{"show": "A"}],
                      "timed": [{"name": "First", "when": {"days": ["fri"], "start": "20:00"}, "at_start": "filler", "schedule": [{"show": "M"}] * 4},
                                {"name": "Second", "when": {"days": ["fri"], "start": "20:25"}, "at_start": "filler", "schedule": [{"show": "N"}]}]})
        played = run(ch, at("19:50"), at("20:50"))[1:]
        self.assertEqual(played, [("20:00:00", "First", "M", 600), ("20:10:00", "First", "M", 600), ("20:20:00", "First", "Stand by", 300),
                                  ("20:25:00", "Second", "N", 600), ("20:35:00", "", "A", 600), ("20:45:00", "", "A", 600)])

    def test_a_limit_on_clips_in_a_row(self):
        config = {"shows": shows("A", "C"), "intermissions": {"short": {}},
                  "schedule": [{"show": "A"}, {"intermission": "short/bumps"}], "timed": [night(at_start="fit")]}
        # A (10 min) from 20:40, then only 1-minute clips fit until 21:00.
        free = run(self.channel(config, clip=60), at("20:40"), at("21:00"))
        self.assertEqual([p[2] for p in free[1:]], ["short/bumps"] * 10)
        capped = run(self.channel(dict(config, fit={"clips_in_a_row": 3}), clip=60), at("20:40"), at("21:05"))
        self.assertEqual([p[2:] for p in capped[1:]], [("short/bumps", 60)] * 3 + [("Stand by", 420), ("C", 600)])
        with self.assertRaises(sm.ScheduleError):
            sm.normalize(dict(config, fit={"clips_in_a_row": 0.5}))

    def test_the_filler_before_a_change_names_what_starts(self):
        ch = self.channel({"shows": shows("A", "C"), "schedule": [{"show": "A"}], "timed": [night(at_start="filler")],
                      "filler": [{"name": "Up next", "message": "{next} at {time}"}]})
        item = ch.engine.next_item(at=at("20:55").timestamp())
        self.assertEqual((item["type"], item["filler"]["next"], item["until"]), ("filler", "C", at("21:00").timestamp()))
        following = ch.engine.next_item(at=at("21:00").timestamp())
        self.assertEqual((following["explain"]["schedule"], following["explain"]["chosen"]), ("Night", "C"))

    def test_clashing_times_are_pointed_out(self):
        def clashes(*timed):
            return sm.timed_clashes(sm.normalize({"shows": shows("A", "C"), "schedule": [{"show": "A"}], "timed": list(timed)}), FRIDAY)
        event = {"name": "One", "when": {"days": ["fri"], "start": "20:00"}, "schedule": [{"show": "C"}]}
        self.assertEqual(clashes(event, dict(event, name="Two", when={"start": "20:30"})), [])
        found = clashes(event, dict(event, name="Two", when={"start": "20:00"}))
        self.assertEqual(len(found), 1)
        self.assertIn("'One' and 'Two' both start at 20:00", found[0])
        dated = clashes(event, dict(event, name="Dated", when={"date": "2026-10-09", "start": "20:00"}))
        self.assertIn("only 'Dated' will play", dated[0])
        self.assertIn("cover exactly the same hours", clashes(night(), dict(night(), name="Night two"))[0])
        self.assertEqual(clashes(night(), event), [])                       # a window and an event is no clash

    def test_an_unknown_length_does_not_fit(self):
        ch = self.channel({"shows": shows("A", "C"), "schedule": [{"show": "A"}], "timed": [night(at_start="fit")]})
        conn = sqlite3.connect(ch.db)
        conn.execute("UPDATE episodes SET duration = NULL")
        conn.commit()
        conn.close()
        item = ch.engine.next_item(at=at("20:30").timestamp())
        self.assertEqual((item["type"], round(item["filler"]["seconds"])), ("filler", 1800))
        self.assertEqual(item["until"], at("21:00").timestamp())


if __name__ == "__main__":
    unittest.main(verbosity=2)
