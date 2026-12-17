"""Launcher static tests: Start.bat must visibly start, open the browser,
keep its window, and pause on exit (user bug: double-click appeared to
do nothing). Also serve() must flush its startup line and report a busy
port clearly instead of dying with a raw traceback."""
import io
import socket
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestStartBat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bat = (ROOT / "Start.bat").read_text(encoding="utf-8", errors="replace")

    def test_opens_browser(self):
        self.assertIn("start http://127.0.0.1:8765", self.bat)

    def test_pauses_on_exit(self):
        self.assertIn("pause", self.bat.lower())

    def test_keeps_window_and_explains(self):
        self.assertIn("Keep this window open", self.bat)
        self.assertIn("cd /d", self.bat)  # run from extracted-zip folder

    def test_python_fallback_and_missing_message(self):
        self.assertIn("py -3 -m ptos serve", self.bat)
        self.assertIn("python -m ptos serve", self.bat)
        self.assertIn("was not found", self.bat)


class TestServeStartup(unittest.TestCase):
    def test_busy_port_friendly_message(self):
        from ptos.server import serve

        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = blocker.getsockname()[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = io.StringIO()
                with redirect_stdout(out):
                    with self.assertRaises(SystemExit) as cm:
                        serve(tmp, port=port)
                self.assertNotEqual(cm.exception.code, 0)
                text = out.getvalue()
                self.assertIn(str(port), text)
                self.assertIn("already in use", text)
        finally:
            blocker.close()

    def test_web_dir_resolves_from_package(self):
        from ptos.server import WEB_DIR

        self.assertTrue((WEB_DIR / "index.html").is_file())
        self.assertEqual(WEB_DIR.name, "web")


if __name__ == "__main__":
    unittest.main()
