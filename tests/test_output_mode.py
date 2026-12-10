"""
The output mode a channel gets when its .env has no OUTPUT_MODE line.

The engine (engine/config.py) and the console (console.output_mode, which
decides which channels get a viewer page) must agree: RTMP when the channel
names an RTMP_URL, SRT for an SRT_URL, otherwise HLS. Both are checked in a
child process, because each reads its settings when it is imported.
The log names an RTMP server without its stream key.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CASES = [
    ({}, "hls"),
    ({"OUTPUT_MODE": "rtmp", "RTMP_URL": "rtmp://example/live/x"}, "rtmp"),
    ({"RTMP_URL": "rtmp://example/live/x"}, "rtmp"),
    ({"SRT_URL": "srt://example:9000"}, "srt"),
    ({"OUTPUT_MODE": "HLS", "RTMP_URL": "rtmp://example/live/x"}, "hls"),
]


def run(code: str, env: dict) -> str:
    with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("OUTPUT_MODE", "RTMP_URL", "SRT_URL")}
        result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True,
                                text=True, env={**clean, **env, "TVVMAN_HOME": home})
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip().splitlines()[-1]


class DefaultOutputMode(unittest.TestCase):
    def test_engine(self):
        for env, expected in CASES:
            with self.subTest(env=env):
                got = run("import sys; sys.path.insert(0, 'engine'); from config import Config; "
                          "print(Config.OUTPUT_MODE)", env)
                self.assertEqual(got, expected)

    def test_console_agrees(self):
        code = ("import json, sys, console; "
                f"print(json.dumps([console.output_mode(e) for e in {json.dumps([c[0] for c in CASES])}]))")
        self.assertEqual(json.loads(run(code, {})), [c[1] for c in CASES])



class StreamKeyStaysOutOfTheLog(unittest.TestCase):
    def test_the_log_shows_the_server_not_the_key(self):
        code = ("import json, main, ffmpeg_controller as f; u = 'rtmp://live.example/app/live_secret'; "
                "print(json.dumps([main.without_key(u) for u in "
                "('rtmp://live.example/app/live_secret', 'rtmp://live.example/app/k?pass=secret', 'rtmp://host')] + "
                "[f._hidden(u + ': Connection refused', [u]), f._hidden('opening live_secret failed', [u]), "
                "f._hidden('srt://h:9000?passphrase=verysecret: error', ['srt://h:9000?passphrase=verysecret'])]))")
        with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
            result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT / "engine"), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", env={**os.environ, "TVVMAN_HOME": home})
        self.assertEqual(result.returncode, 0, result.stderr)
        shown = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(shown, ["rtmp://live.example/app/…", "rtmp://live.example/app/…", "rtmp://host",
                                 "rtmp://live.example/app/…: Connection refused", "opening … failed",
                                 "srt://h:9000: error"])          # FFmpeg's own error lines too


if __name__ == "__main__":
    unittest.main()
