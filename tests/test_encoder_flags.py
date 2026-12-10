"""
Tests for the hardware encoder flags (engine/ffmpeg_controller.py).

    python -m unittest tests.test_encoder_flags          (from the TVV Man folder)
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "engine"))     # last: engine/ has a test_schedule.py of its own

from ffmpeg_controller import FFmpegController            # noqa: E402


def hw_flags(encoder, mode="hls"):
    controller = SimpleNamespace(video_encoder=encoder, config={}, _bitrate_flags=lambda: [])
    return FFmpegController._build_hw_encoder_flags(controller, mode)


class EncoderFlags(unittest.TestCase):

    def test_quick_sync_makes_forced_keyframes_cuttable(self):
        # Without it HLS segments came out 1.6, 2 or 30+ seconds long instead of 1.
        flags = hw_flags("h264_qsv")
        self.assertEqual(flags[flags.index("-forced_idr") + 1], "1")

    def test_only_quick_sync_gets_it(self):
        self.assertNotIn("-forced_idr", hw_flags("h264_vaapi"))

    def test_quick_sync_encodes_one_frame_at_a_time(self):
        # With more frames in flight QSV failed mid-file ("device failed (-17)"). ADR 0018.
        for mode in ("hls", "rtmp"):
            flags = hw_flags("h264_qsv", mode)
            self.assertEqual(flags[flags.index("-async_depth") + 1], "1")
        self.assertNotIn("-async_depth", hw_flags("h264_vaapi"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
