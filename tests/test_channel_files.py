"""
Files from a channel's folder are shown, never run: an uploaded SVG can
carry script, which must not run on the console's port or the viewer's.
Settings files that hold secrets (a .env) are readable by this user only.
No form can write a line of its own into a .env (a setting an account may
not change, or LD_PRELOAD for the broadcaster), and names are shown as text.

    python -m unittest tests.test_channel_files      (from the TVV Man folder)

The console is checked in a child process because it reads its settings
when it is imported, and the child gets its own data folder.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CHILD = """
import json, console
app, viewer = console.app.test_client(), console.viewer.test_client()
seen = {}
for label, client, url in (("console", app, "/api/channels/demo/asset/logo.svg"),
                           ("viewer", viewer, "/demo/logo.svg"),
                           ("viewer_png", viewer, "/demo/logo.png")):
    response = client.get(url)
    seen[label] = [response.status_code, response.headers.get("Content-Security-Policy", ""),
                   response.headers.get("X-Content-Type-Options", ""), response.headers.get("Cache-Control", "")]
print(json.dumps(seen))
"""


class ChannelFilesAreInert(unittest.TestCase):
    def test_pictures_come_with_a_no_script_policy(self):
        with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
            channel = Path(home) / "demo"
            channel.mkdir()
            (channel / ".env").write_text("CHANNEL_NAME=demo\n", encoding="utf-8")
            (channel / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
                                              encoding="utf-8")
            (channel / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            clean = {k: v for k, v in os.environ.items() if k not in ("CONSOLE_PORT", "VIEWER_PORT")}
            result = subprocess.run([sys.executable, "-c", CHILD], cwd=str(ROOT), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", env={**clean, "TVVMAN_HOME": home})
        self.assertEqual(result.returncode, 0, result.stderr)
        seen = json.loads(result.stdout.strip().splitlines()[-1])
        for label, (status, policy, nosniff, caching) in seen.items():
            self.assertEqual(status, 200, label)
            self.assertIn("sandbox", policy, label)
            self.assertEqual(nosniff, "nosniff", label)
            self.assertEqual(caching, "no-store", label)     # no cache on the way keeps it without these

    @unittest.skipUnless(os.name == "posix", "file modes are a POSIX idea")
    def test_settings_files_with_secrets_are_this_user_only(self):
        with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
            code = ("import console, os; p = console.TUNNEL_ENV_PATH; "
                    "console.update_env_file(p, {console.TUNNEL_TOKEN_KEY: 'x' * 50}); "
                    "print(oct(os.stat(p).st_mode & 0o777))")
            clean = {k: v for k, v in os.environ.items() if k not in ("CONSOLE_PORT", "VIEWER_PORT")}
            result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", env={**clean, "TVVMAN_HOME": home})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip().splitlines()[-1], "0o600")

    def test_a_value_cannot_add_lines_to_a_settings_file(self):
        code = """
import json, os, console
home = os.environ["TVVMAN_HOME"]
app, viewer = console.app.test_client(), console.viewer.test_client()
media = os.path.join(home, "media")
values = app.get("/api/channels/demo/settings").get_json()["values"]
seen = {"settings": app.put("/api/channels/demo/settings",
                            json=dict(values, media_path=media + "/x\\nLD_PRELOAD=/x.so")).status_code,
        "create": app.post("/api/channels", json={"name": "two", "media_path": media, "shows": ["Show_One"],
                                                  "video_encoder": "libx264\\nLD_PRELOAD=/x.so"}).status_code,
        "huge": app.put("/api/channels/demo/settings", json=dict(values, output_resolution="99999x99999")).status_code,
        "boxes": app.post("/api/channels/demo/filler/preview",
                          json={"filler": {"texts": [{"text": "x"}] * 51}}).status_code,
        "env": open(os.path.join(home, "demo", ".env"), encoding="utf-8").read(),
        "index": viewer.get("/").get_data(as_text=True)}
try:
    console.update_env_text("", {"A": "1\\nB=2"})
    seen["raised"] = False
except ValueError:
    seen["raised"] = True
print(json.dumps(seen))
"""
        with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
            show = Path(home) / "media" / "Show_One"
            show.mkdir(parents=True)
            (show / "S01E01.mkv").write_bytes(b"")
            (Path(home) / "demo").mkdir()
            (Path(home) / "demo" / ".env").write_text(f"CHANNEL_NAME=demo\nMEDIA_PATH={show.parent}\n", encoding="utf-8")
            (Path(home) / "odd").mkdir()
            (Path(home) / "odd" / ".env").write_text("CHANNEL_NAME=<b>odd</b>\n", encoding="utf-8")
            clean = {k: v for k, v in os.environ.items() if k not in ("CONSOLE_PORT", "VIEWER_PORT")}
            result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", env={**clean, "TVVMAN_HOME": home})
        self.assertEqual(result.returncode, 0, result.stderr)
        seen = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(seen["settings"], 400)
        self.assertEqual(seen["create"], 400)
        self.assertNotIn("LD_PRELOAD", seen["env"])
        self.assertTrue(seen["raised"])
        self.assertEqual(seen["huge"], 400)                  # a picture size that would ask for gigabytes
        self.assertEqual(seen["boxes"], 400)
        self.assertIn("&lt;b&gt;odd&lt;/b&gt;", seen["index"])
        self.assertNotIn("<b>odd</b>", seen["index"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
