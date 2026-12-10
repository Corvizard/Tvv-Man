"""
Tests for carrying on after FFmpeg fails part-way through a file
(engine/playout.py, HlsPlayout.air and _carry_on). No FFmpeg is run: each
encode is a fake whose "FFmpeg" has already exited, leaving a listing.

    python -m unittest tests.test_carry_on          (from the TVV Man folder)
"""
import logging
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "engine"))     # last: engine/ has a test_schedule.py of its own

import playout                                             # noqa: E402
from playout import HlsPlayout, Prepared                   # noqa: E402

SEGMENT = 0.05                            # seconds per fake segment, so a test takes moments


class ExitedProc:
    """Stands in for an FFmpeg that has already exited with `code`."""

    def __init__(self, code):
        self.returncode = code
        self.stdin = None

    def poll(self):
        return self.returncode


class Recorder(HlsPlayout):
    """An HlsPlayout that remembers what it published and what it discarded."""

    def __init__(self, folder):
        super().__init__(folder, window=500)
        self.published, self.discarded = [], []

    def _publish(self, name, duration):
        self.published.append((name, self.new_file))
        super()._publish(name, duration)

    def discard(self, prepared, keep_aired=0):
        if prepared is not None:
            self.discarded.append(prepared)
        super().discard(prepared, keep_aired)


class CarryOn(unittest.TestCase):

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.folder = Path(self._folder.name)
        self.playout = Recorder(self.folder)
        self.calls = []                   # positions carry_on was asked to start from
        self.made = 0
        # Other test modules switch logging off when imported; these tests read the log.
        self._disabled = logging.root.manager.disable
        logging.disable(logging.NOTSET)

    def tearDown(self):
        logging.disable(self._disabled)
        self._folder.cleanup()

    def encode(self, segments, code, seek=0.0, ends_at=10.0, following=None):
        """
        A finished fake encode: `segments` made, FFmpeg's exit code `code`.
        following(position) makes the encode that carries on (None: a filler-like
        encode that can't be carried on).
        """
        self.made += 1
        prefix = f"seg_test_{self.made}_"
        listing = self.folder / f"file_test_{self.made}.list"
        lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:1"]
        for n in range(segments):
            lines += [f"#EXTINF:{SEGMENT:.6f},", f"{prefix}{n}.ts"]
            (self.folder / f"{prefix}{n}.ts").write_bytes(b"")
        if code == 0:
            lines.append("#EXT-X-ENDLIST")
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        prepared = Prepared(self.made, ExitedProc(code), listing, prefix, seek, 0.0, f"file{self.made}.mkv")
        prepared.ends_at = ends_at
        if following is not None:
            def carry_on(position):
                self.calls.append(position)
                return following(position)
            prepared.carry_on = carry_on
        return prepared

    def air(self, prepared, **kwargs):
        with self.assertLogs(playout.logger, level=logging.INFO) as logs:
            playout.logger.info("air")    # assertLogs needs at least one line
            result = self.playout.air(prepared, **kwargs)
        return result, [r.getMessage() for r in logs.records if r.levelno >= logging.WARNING], logs

    # -------------------------------------------------------------------------

    def test_a_failure_part_way_is_carried_on_from_where_it_got_to(self):
        rest = []
        first = self.encode(3, 1, following=lambda pos: rest.append(self.encode(5, 0, seek=pos)) or rest[0])
        result, warnings, _ = self.air(first)

        self.assertEqual(result, "finished")
        self.assertEqual(len(self.calls), 1)
        self.assertAlmostEqual(self.calls[0], 3 * SEGMENT)
        # All of the first encode, then all of the second, joined by a discontinuity.
        names = [name for name, _ in self.playout.published]
        self.assertEqual(names, [f"seg_test_1_{n}.ts" for n in range(3)] + [f"seg_test_2_{n}.ts" for n in range(5)])
        self.assertEqual([new for _, new in self.playout.published], [True, False, False, True, False, False, False, False])
        # Recorded as a failure, but the file isn't a failed file.
        self.assertEqual(self.playout.encoder_failures, 1)
        self.assertFalse(self.playout.last_failed)
        self.assertEqual(warnings, ["Encoder failed mid-file: file1.mkv at 0:00 (exit code 1) — carrying on from there (1/3)"])
        self.assertIs(first.followed_by, rest[0])

    def test_three_failed_carry_ons_give_up_and_count_as_one_failed_file(self):
        def failing(pos):
            return self.encode(1, 1, seek=pos, following=failing)
        result, warnings, _ = self.air(self.encode(2, 1, following=failing))

        self.assertEqual(result, "finished")
        self.assertEqual(len(self.calls), playout.MAX_CARRY_ONS)
        self.assertEqual(self.playout.encoder_failures, playout.MAX_CARRY_ONS + 1)
        self.assertTrue(self.playout.last_failed)
        self.assertEqual(len(self.playout.published), 2 + playout.MAX_CARRY_ONS)
        self.assertEqual([w.endswith(f"({n}/3)") for n, w in enumerate(warnings[:3], 1)], [True] * 3)
        self.assertIn("gave up after 3 attempts, 0:09 not aired", warnings[3])

    def test_a_carry_on_that_makes_nothing_still_counts_as_an_attempt(self):
        def nothing(pos):
            return self.encode(0, 1, seek=pos, following=nothing)
        result, warnings, _ = self.air(self.encode(2, 1, following=nothing))
        self.assertEqual(len(self.calls), playout.MAX_CARRY_ONS)
        self.assertTrue(self.playout.last_failed)
        self.assertNotIn("produced nothing", " ".join(warnings))

    def test_a_file_that_never_got_going_is_not_carried_on(self):
        result, warnings, _ = self.air(self.encode(0, 1, following=lambda pos: self.fail("carried on")))
        self.assertEqual(result, "finished")
        self.assertTrue(self.playout.last_failed)
        self.assertEqual(self.playout.encoder_failures, 0)
        self.assertIn("produced nothing", warnings[0])

    def test_a_failure_right_at_the_end_is_logged_but_not_carried_on(self):
        result, warnings, _ = self.air(self.encode(3, 1, ends_at=3 * SEGMENT + 1,
                                                   following=lambda pos: self.fail("carried on")))
        self.assertEqual(result, "finished")
        self.assertFalse(self.playout.last_failed)
        self.assertEqual(self.playout.encoder_failures, 1)
        self.assertIn("only 1.0s were left, not carrying on", warnings[0])

    def test_a_normal_end_is_not_a_failure(self):
        result, warnings, _ = self.air(self.encode(3, 0, following=lambda pos: self.fail("carried on")))
        self.assertEqual((result, warnings, self.playout.encoder_failures), ("finished", [], 0))

    def test_a_filler_is_not_carried_on(self):
        result, _, _ = self.air(self.encode(3, 1))           # no carry_on, as for a filler
        self.assertEqual(result, "finished")
        self.assertEqual(self.playout.encoder_failures, 0)

    def test_skip_before_the_switch_discards_the_encode_carrying_on(self):
        rest, skip = [], threading.Event()

        def following(pos):
            rest.append(self.encode(5, 0, seek=pos))
            skip.set()                    # pressed while the failed encode's segments still air
            return rest[0]
        result, _, _ = self.air(self.encode(40, 1, following=following), skip_requested=skip)
        self.assertEqual(result, "skip")
        self.assertIn(rest[0], self.playout.discarded)
        self.assertFalse(any(name.startswith("seg_test_2_") for name, _ in self.playout.published))

    def test_skip_after_the_switch_discards_the_encode_carrying_on(self):
        rest, skip = [], threading.Event()
        first = self.encode(3, 1, following=lambda pos: rest.append(self.encode(40, 0, seek=pos)) or rest[0])

        def position(pos):
            if pos >= 3 * SEGMENT + 2 * SEGMENT - 1e-6:
                skip.set()
        result, _, _ = self.air(first, skip_requested=skip, on_position=position, position_interval=SEGMENT)
        self.assertEqual(result, "skip")
        self.assertIn(rest[0], self.playout.discarded)
        aired = [name for name, _ in self.playout.published if name.startswith("seg_test_2_")]
        self.assertTrue(0 < len(aired) < 40)

    def test_positions_carry_on_through_the_switch(self):
        seen = []
        first = self.encode(4, 1, seek=100.0, ends_at=200.0, following=lambda pos: self.encode(4, 0, seek=pos))
        self.air(first, on_position=seen.append, position_interval=SEGMENT)
        self.assertEqual(seen, sorted(seen))
        # The last report comes before the final segment: once that has aired the file is over.
        self.assertAlmostEqual(seen[-1], 100.0 + 7 * SEGMENT, places=6)
        self.assertGreater(len([p for p in seen if p > 100.0 + 4 * SEGMENT]), 0)

    def test_until_holds_across_the_switch_and_on_encoded_comes_from_the_last_piece(self):
        events = []

        def following(pos):
            events.append("carry_on")
            return self.encode(200, 0, seek=pos)

        def on_encoded(ends):
            events.append(("on_encoded", ends))
        until = time.time() + 0.5
        result, _, _ = self.air(self.encode(3, 1, following=following), until=until, on_encoded=on_encoded)

        self.assertEqual(result, "finished")
        self.assertEqual(events[0], "carry_on")
        self.assertEqual(len(events), 2)                    # on_encoded once, after carrying on
        self.assertLessEqual(events[1][1], until)
        self.assertLess(len(self.playout.published), 3 + 200)
        self.assertLess(abs(self.playout.air_clock - until), SEGMENT)
        self.assertFalse(self.playout.last_failed)


if __name__ == "__main__":
    unittest.main(verbosity=1)
