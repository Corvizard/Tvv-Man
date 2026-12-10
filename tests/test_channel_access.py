"""
Every channel route, asked by an account that doesn't manage the channel,
is refused: a new route that forgets the check fails here.

    python -m unittest tests.test_channel_access     (from the TVV Man folder)

The console runs in a child process (it reads its settings when imported)
with its own data folder.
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
import json, re, access, app_settings, console
app_settings.save(dict(app_settings.load_file(), web_console=True))
access.save_user("guest", "a long enough one", channels=["mine"])
client = console.app.test_client()
assert client.post("/api/login", json={"name": "guest", "password": "a long enough one"}).status_code == 200
let_through, asked = [], 0
for rule in console.app.url_map.iter_rules():
    if "<name>" not in rule.rule:
        continue
    url = re.sub(r"<(?:\\w+:)?(\\w+)>", lambda m: {"name": "theirs", "filename": "x.png"}.get(m[1], "1"), rule.rule)
    for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
        asked += 1
        status = client.open(url, method=method, json={}).status_code
        if status < 400:
            let_through.append(f"{method} {url} -> {status}")
own = client.get("/api/channels/mine/settings").status_code     # the same account does reach its own
print(json.dumps({"let_through": let_through, "asked": asked, "own": own}))
"""


class AnotherAccountsChannel(unittest.TestCase):
    def test_every_channel_route_refuses_a_channel_the_account_doesnt_manage(self):
        with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
            for name in ("mine", "theirs"):
                (Path(home) / name).mkdir()
                (Path(home) / name / ".env").write_text(f"CHANNEL_NAME={name}\nMEDIA_PATH={home}\n", encoding="utf-8")
            clean = {k: v for k, v in os.environ.items() if k not in ("CONSOLE_PORT", "VIEWER_PORT")}
            result = subprocess.run([sys.executable, "-c", CHILD], cwd=str(ROOT), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", env={**clean, "TVVMAN_HOME": home})
        self.assertEqual(result.returncode, 0, result.stderr)
        seen = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(seen["let_through"], [])
        self.assertEqual(seen["own"], 200)
        self.assertGreater(seen["asked"], 30)


if __name__ == "__main__":
    unittest.main(verbosity=1)
