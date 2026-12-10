"""
Tests for paths.restore_library_path: in the Linux package, programs TVV Man
starts (FFmpeg, the browser) must get the machine's libraries, not the
package's.

    python -m unittest tests.test_library_path       (from the TVV Man folder)
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from paths import restore_library_path                # noqa: E402


class RestoreLibraryPath(unittest.TestCase):
    def test_puts_back_the_original_value(self):
        env = {"LD_LIBRARY_PATH": "/package/_internal", "LD_LIBRARY_PATH_ORIG": "/opt/lib"}
        restore_library_path(env)
        self.assertEqual(env["LD_LIBRARY_PATH"], "/opt/lib")

    def test_removes_it_when_there_was_none(self):
        env = {"LD_LIBRARY_PATH": "/package/_internal"}
        restore_library_path(env)
        self.assertNotIn("LD_LIBRARY_PATH", env)

    def test_nothing_to_do(self):
        env = {"PATH": "/usr/bin"}
        restore_library_path(env)
        self.assertEqual(env, {"PATH": "/usr/bin"})


if __name__ == "__main__":
    unittest.main()
