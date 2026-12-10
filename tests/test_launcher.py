"""
The launcher (tvvman.py) must recognise a copy of TVV Man that is already
running, and must not mistake another program on the console's port for one.

    python -m unittest tests.test_launcher          (from the TVV Man folder)
"""
import atexit
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="tvv-launcher-")
atexit.register(shutil.rmtree, HOME, True)
os.environ["TVVMAN_HOME"] = HOME                     # before anything reads where the data folder is
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tvvman                                         # noqa: E402


def serve(status: int, body: bytes, kind: str) -> http.server.HTTPServer:
    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class AlreadyRunning(unittest.TestCase):
    def check(self, server) -> bool:
        saved = tvvman.URL
        tvvman.URL = f"http://127.0.0.1:{server.server_address[1]}/"
        try:
            return tvvman.already_running()
        finally:
            tvvman.URL = saved
            server.shutdown()
            server.server_close()

    def test_tvv_man_answering_is_running(self):
        self.assertTrue(self.check(serve(200, json.dumps({"viewer_port": 8080}).encode(), "application/json")))

    def test_tvv_man_refusing_is_still_running(self):
        self.assertTrue(self.check(serve(401, json.dumps({"ok": False, "error": "Sign in first."}).encode(),
                                         "application/json")))

    def test_another_program_on_the_port_is_not_tvv_man(self):
        self.assertFalse(self.check(serve(404, b"404 page not found\n", "text/plain")))



class WindowAddress(unittest.TestCase):
    def test_the_window_is_opened_without_the_token(self):
        import access
        token = access.new_app_token()
        address = tvvman.window_url()
        self.assertNotIn(token, address)                 # browser command lines can be read by anyone
        self.assertIn("?app=", address)


if __name__ == "__main__":
    unittest.main(verbosity=1)
