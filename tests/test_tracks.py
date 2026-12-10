"""
Tests for choosing a show's sound and subtitle track by name
(engine/ffmpeg_controller.py, choose_track): episodes of one show don't
always keep their tracks in the same order.

    python -m unittest tests.test_tracks          (from the TVV Man folder)
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

from ffmpeg_controller import choose_track            # noqa: E402
import schedule_config as sc                          # noqa: E402

track = lambda language, title="": {"language": language, "title": title}

# Two episodes of the same show, as found in a real library.
EARLY_AUDIO = [track("eng", "2.0 AAC"), track("jpn", "2.0 AAC")]
LATER_AUDIO = [track("jpn", "2.0 AAC"), track("eng", "2.0 AAC")]
EARLY_SUBS = [track("eng", "Signs & Songs"), track("eng", "Full Subtitles")]
LATER_SUBS = [track("eng", "Full Subtitles"), track("eng", "Signs & Songs")]


class Tracks(unittest.TestCase):

    def test_found_by_language_and_title_wherever_it_is(self):
        english = {"language": "eng", "title": "2.0 AAC"}
        self.assertEqual(choose_track(EARLY_AUDIO, english, 0), 0)
        self.assertEqual(choose_track(LATER_AUDIO, english, 0), 1)
        signs = {"language": "ENG", "title": "signs & songs"}                      # capitals don't matter
        self.assertEqual(choose_track(EARLY_SUBS, signs, 0), 0)
        self.assertEqual(choose_track(LATER_SUBS, signs, 0), 1)

    def test_a_title_that_is_missing_falls_back_to_the_language(self):
        wanted = {"language": "jpn", "title": "Original 5.1"}
        self.assertEqual(choose_track(LATER_AUDIO, wanted, 1), 0)                  # the only Japanese one
        # Several in that language and none with the title: the numbered one if it is one of them...
        self.assertEqual(choose_track(LATER_SUBS, {"language": "eng", "title": "Karaoke"}, 1), 1)
        # ...otherwise the first that is.
        self.assertEqual(choose_track([track("jpn"), track("eng", "A"), track("eng", "B")], {"language": "eng", "title": "C"}, 0), 1)

    def test_a_title_alone_is_enough(self):
        self.assertEqual(choose_track([track("", "Commentary"), track("", "Main")], {"language": "", "title": "Main"}, 0), 1)

    def test_the_number_stands_when_there_is_nothing_to_go_on(self):
        self.assertEqual(choose_track(LATER_AUDIO, None, 0), 0)                    # a number typed in, no name kept
        self.assertEqual(choose_track(LATER_AUDIO, {"language": "fre", "title": "VF"}, 1), 1)      # nothing like it here
        self.assertEqual(choose_track(LATER_SUBS, {"language": "eng", "title": "Signs & Songs"}, -1), -1)   # off stays off
        self.assertEqual(choose_track([], {"language": "eng", "title": ""}, 0), 0)
        self.assertEqual(choose_track(LATER_AUDIO, {"language": "", "title": ""}, 1), 1)

    def test_the_name_travels_through_the_schedule_form(self):
        form = {"extra": {}, "types": {}, "steps": [{"kind": "show", "from": "all", "rotation": "round", "overrides": {}}],
                "shows": {"A": {"playback_mode": "sequential", "audio_track": 0, "subtitle_track": 0, "reset_episodes_after": "all",
                                "audio_pick": {"language": "eng", "title": "2.0 AAC"},
                                "subtitle_pick": {"language": "eng", "title": "Signs & Songs"}}}}
        config = sc.from_form(form)
        self.assertEqual(sc.validate(config)[0], [])
        saved = sc.load(sc.dump(config))                                           # as written to shows.yaml and read back
        self.assertEqual(saved["shows"]["A"]["subtitle_pick"], {"language": "eng", "title": "Signs & Songs"})
        self.assertEqual(sc.to_form(saved)["shows"]["A"]["audio_pick"], {"language": "eng", "title": "2.0 AAC"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
