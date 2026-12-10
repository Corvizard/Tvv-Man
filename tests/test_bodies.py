"""
A request body that isn't a form (a list, a number, a string, nothing), or
a form whose fields have the wrong types, gets an answer, never a server
error, on every console route that takes one.

    python -m unittest tests.test_bodies            (from the TVV Man folder)

The console runs in a child process (it reads its settings when imported).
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
import json, re, console
client = console.app.test_client()
source = open("console.py", encoding="utf-8").read() + open("access.py", encoding="utf-8").read()
fields = sorted(set(re.findall(r'(?:data|body|payload|form|settings|filler)\\.get\\("(\\w+)"', source)))
errors, asked = [], 0
for rule in console.app.url_map.iter_rules():
    if rule.rule.startswith("/api/") and not rule.rule.endswith(("/quit", "/start", "/restart")):
        url = re.sub(r"<(?:\\w+:)?(\\w+)>", lambda m: {"name": "demo", "filename": "x.png", "action": "status",
                                                      "signal_name": "skip"}.get(m[1], "1"), rule.rule)
        for method in sorted(rule.methods & {"POST", "PUT"}):
            wrong = [{key: value for key in fields} for value in (5, ["x"], [{"a": 1}], {"a": 1}, True)]
            for body in [["x"], "hello", 123] + wrong + [{"form": w} for w in wrong] + [{"filler": w} for w in wrong]:
                asked += 1
                status = client.open(url, method=method, json=body).status_code
                if status >= 500:
                    errors.append(f"{method} {url} {str(body)[:40]} -> {status}")
print(json.dumps({"errors": errors, "asked": asked}))
"""


class BodiesThatArentForms(unittest.TestCase):
    def test_no_route_fails_on_a_body_that_isnt_a_form(self):
        with tempfile.TemporaryDirectory(prefix="tvv-test-") as home:
            (Path(home) / "demo").mkdir()
            (Path(home) / "demo" / ".env").write_text(f"CHANNEL_NAME=demo\\nMEDIA_PATH={home}\\n", encoding="utf-8")
            clean = {k: v for k, v in os.environ.items() if k not in ("CONSOLE_PORT", "VIEWER_PORT")}
            result = subprocess.run([sys.executable, "-c", CHILD], cwd=str(ROOT), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", env={**clean, "TVVMAN_HOME": home})
        self.assertEqual(result.returncode, 0, result.stderr)
        seen = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertGreater(seen["asked"], 400)
        self.assertEqual(seen["errors"], [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
