"""
Tests for the limits on uploaded files (app_settings.py): which limit a
file comes under, and what the settings accept.

    python -m unittest tests.test_uploads          (from the TVV Man folder)
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="tvv-uploads-")
atexit.register(shutil.rmtree, HOME, True)           # the scratch folder goes when the run ends
os.environ.setdefault("TVVMAN_HOME", HOME)           # before anything reads where the data folder is
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app_settings                                   # noqa: E402


class Uploads(unittest.TestCase):

    def test_each_kind_has_its_own_limit(self):
        for name, kind in (("logo.PNG", "picture"), ("loop.mkv", "video"), ("tune.flac", "sound"), ("Face.ttf", "font")):
            self.assertEqual(app_settings.upload_kind(name), kind)
        self.assertIsNone(app_settings.upload_kind("script.ps1"))
        self.assertIsNone(app_settings.upload_kind("no-extension"))

    def test_a_watermark_is_a_picture_ffmpeg_can_overlay(self):
        self.assertEqual(app_settings.upload_kind("logo.webp", watermark=True), "watermark")
        self.assertIsNone(app_settings.upload_kind("logo.svg", watermark=True))
        self.assertIsNone(app_settings.upload_kind("loop.mp4", watermark=True))

    def test_defaults(self):
        settings = dict(app_settings.DEFAULTS)
        self.assertEqual(app_settings.upload_limit("watermark", settings), 50 * 1024 * 1024)
        self.assertEqual(settings["upload_max_files"], 100)

    def test_limits_can_be_changed_and_are_checked(self):
        clean, problems = app_settings.validate({"upload_watermark_mb": "20", "upload_max_files": 5})
        self.assertEqual(problems, [])
        self.assertEqual((clean["upload_watermark_mb"], clean["upload_max_files"]), (20, 5))
        self.assertEqual(app_settings.upload_limit("watermark", clean), 20 * 1024 * 1024)
        for bad in ({"upload_video_mb": 0}, {"upload_sound_mb": "lots"}, {"upload_max_files": -1}):
            self.assertEqual(len(app_settings.validate(bad)[1]), 1, bad)

    def test_a_form_that_says_nothing_about_uploads_keeps_them(self):
        clean, problems = app_settings.validate({"viewer_port": 8080})
        self.assertEqual(problems, [])
        self.assertEqual(clean["upload_picture_mb"], app_settings.load_file()["upload_picture_mb"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
