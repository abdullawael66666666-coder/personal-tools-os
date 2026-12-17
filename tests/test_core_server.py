"""Core/server integration: routing, CSRF, static, dashboard, settings persistence."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ptos.core import Context
from ptos.server import build_router, make_handler


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ctx = Context(Path(cls.tmp.name) / "data")
        router = build_router(cls.ctx)
        cls.token = "test-token"
        cls.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(cls.ctx, router, cls.token)
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.ctx.close()
        cls.tmp.cleanup()

    def call(self, method, path, body=None, csrf=True):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Content-Type": "application/json",
                **({"X-PTOS-CSRF": self.token} if csrf else {}),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_health_and_modules(self):
        status, body = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        status, body = self.call("GET", "/api/modules")
        self.assertEqual(status, 200)
        for name in ("medical", "documents", "automation", "backup"):
            self.assertIn(name, body["modules"])

    def test_dashboard(self):
        status, body = self.call("GET", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(body["app"], "Personal Tools OS")

    def test_csrf_required_for_writes(self):
        status, _ = self.call("POST", "/api/settings", {"theme": "dark"}, csrf=False)
        self.assertIn(status, (403, 404, 405))  # never silently accepted
        self.assertEqual(status, 403)

    def test_unknown_route_404(self):
        status, body = self.call("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertIn("error", body)

    def test_static_index(self):
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}/", timeout=5
        ) as resp:
            html = resp.read().decode()
        self.assertIn("Personal Tools OS", html)

    def test_settings_roundtrip(self):
        ctx = self.ctx
        ctx.set_setting("theme", "dark")
        self.assertEqual(ctx.get_setting("theme"), "dark")
        self.assertEqual(ctx.get_setting("missing", "fallback"), "fallback")


if __name__ == "__main__":
    unittest.main()
