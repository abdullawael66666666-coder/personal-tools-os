"""Tests for Local AI auto-start, discovery, and streaming chat.

A fake llama-server (a Python script named ``llama-server.py`` — the
module spawns ``.py`` executables via ``sys.executable``) serves /health
and streaming /v1/chat/completions on loopback. No network beyond
loopback, no downloads, Linux-safe (the Windows D:\\ discovery root and
taskkill path are guarded by os.name in the module).
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ptos.core import ApiError, Context, Request, StreamResult  # noqa: E402
from ptos.modules import local_ai  # noqa: E402

FAKE_SERVER = r'''
import argparse, json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument("-m", dest="model", required=True)
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, required=True)
parser.add_argument("-c", dest="ctx", type=int, default=4096)
parser.add_argument("-t", dest="threads", type=int, default=2)
args = parser.parse_args()

if "fail" in args.model:
    print("fake boom: cannot load model", file=sys.stderr, flush=True)
    sys.exit(3)

TOKENS = ["Hello", " ", "local", "!"]

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ok"})
        elif self.path == "/v1/models":
            self._json(200, {"data": [{"id": "fake"}]})
        else:
            self._json(404, {"error": "nope"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        last = payload["messages"][-1]["content"]
        if last == "boom500":
            self._json(500, {"error": "fake exploded"})
            return
        if payload.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for token in TOKENS:
                frame = {"choices": [{"delta": {"content": token}}]}
                self.wfile.write(
                    ("data: " + json.dumps(frame) + "\n\n").encode())
                self.wfile.flush()
                time.sleep(0.02)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        else:
            self._json(200, {"choices": [{"message": {
                "role": "assistant", "content": "".join(TOKENS)}}]})

ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
'''


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.ctx = Context(self.base / "data")
        local_ai.init(self.ctx)
        self.port = free_port()
        # Fake install tree: <base>/llama/llama-server.py + models/qwen.gguf
        self.exe_dir = self.base / "llama"
        self.exe_dir.mkdir()
        self.exe = self.exe_dir / "llama-server.py"
        self.exe.write_text(FAKE_SERVER, encoding="utf-8")
        self.model_dir = self.base / "models"
        self.model_dir.mkdir()
        self.model = self.model_dir / "qwen-test.gguf"
        self.model.write_bytes(b"GGUF" + b"\0" * 1024)
        self._orig_free = local_ai.free_ram_gb
        local_ai.free_ram_gb = lambda: 8.0
        self._orig_poll = local_ai._POLL_INTERVAL
        local_ai._POLL_INTERVAL = 0.05

    def tearDown(self):
        try:
            local_ai.stop_server()
        finally:
            local_ai.free_ram_gb = self._orig_free
            local_ai._POLL_INTERVAL = self._orig_poll
            self.ctx.close()
            self.tmp.cleanup()

    def call(self, method, path, body=None):
        for m, pattern, handler in local_ai.routes():
            if m == method and pattern == path:
                req = Request(self.ctx, {}, {}, body or {}, b"", {})
                result = handler(req)
                if isinstance(result, StreamResult):
                    return result
                if isinstance(result, tuple):
                    return result
                return 200, result
        raise AssertionError(f"No route {method} {path}")

    def configure(self, **overrides):
        body = {
            "llama_server_path": str(self.exe),
            "llama_model_path": str(self.model),
            "llama_context_size": 4096,
            "llama_threads": 2,
            "llama_port": self.port,
        }
        body.update(overrides)
        return self.call("POST", "/api/local-ai/config", body)

    def wait_state(self, wanted, timeout=10.0):
        deadline = time.monotonic() + timeout
        status = None
        while time.monotonic() < deadline:
            _, body = self.call("GET", "/api/local-ai/server/status")
            status = body["server_process"]
            if status["state"] == wanted:
                return status
            time.sleep(0.05)
        self.fail(f"state never became {wanted!r}; last={status}")


class ConfigTests(Base):
    def test_defaults_and_persistence(self):
        _, status = self.call("GET", "/api/local-ai/status")
        cfg = status["config"]
        self.assertEqual(cfg["llama_server_path"], "")
        self.assertEqual(cfg["llama_model_path"], "")
        self.assertEqual(cfg["llama_context_size"], 4096)
        self.assertEqual(cfg["llama_threads"], 2)
        self.assertEqual(cfg["llama_port"], 8080)
        self.assertEqual(status["server_process"]["state"], "stopped")

        _, saved = self.configure()
        self.assertEqual(saved["config"]["llama_port"], self.port)
        # Port save keeps the chat URL pointing at the spawned server.
        self.assertEqual(saved["config"]["llamacpp_url"],
                         f"http://127.0.0.1:{self.port}")
        ctx2 = Context(self.base / "data")
        try:
            self.assertEqual(ctx2.get_setting("llama_model_path"),
                             str(self.model))
            self.assertEqual(ctx2.get_setting("llama_threads"), 2)
        finally:
            ctx2.close()

    def test_invalid_paths_and_bounds_rejected(self):
        cases = [
            {"llama_server_path": str(self.base / "nope" / "llama-server.exe")},
            {"llama_server_path": str(self.model)},          # wrong name
            {"llama_model_path": str(self.base / "missing.gguf")},
            {"llama_model_path": str(self.exe)},             # not .gguf
            {"llama_context_size": 511},
            {"llama_context_size": 32769},
            {"llama_context_size": "big"},
            {"llama_threads": 0},
            {"llama_threads": 17},
            {"llama_port": 0},
            {"llama_port": 65536},
        ]
        for body in cases:
            with self.assertRaises(ApiError, msg=str(body)) as cm:
                self.call("POST", "/api/local-ai/config", body)
            self.assertEqual(cm.exception.status, 400, body)

    def test_start_without_paths_is_honest_400(self):
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/local-ai/server/start", {})
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("Discover", cm.exception.message)
        self.assertIn("Nothing is downloaded", cm.exception.message)


class DiscoveryTests(Base):
    def test_discovery_finds_exe_and_model_bounded(self):
        tree = self.base / "tree"
        (tree / "a" / "b").mkdir(parents=True)
        (tree / "a" / "b" / "llama-server.exe").write_bytes(b"MZ" * 10)
        (tree / "models").mkdir()
        (tree / "models" / "qwen.gguf").write_bytes(b"GGUF" * 100)
        # Too deep (depth > 4) and inside a skipped dir: must not appear.
        deep = tree / "1" / "2" / "3" / "4" / "5"
        deep.mkdir(parents=True)
        (deep / "deep.gguf").write_bytes(b"GGUF")
        skipped = tree / "node_modules" / "pkg"
        skipped.mkdir(parents=True)
        (skipped / "hidden.gguf").write_bytes(b"GGUF")

        result = local_ai.discover_in_roots([tree])
        exe_paths = [e["path"] for e in result["executables"]]
        model_paths = [m["path"] for m in result["models"]]
        self.assertTrue(any(p.endswith("llama-server.exe") for p in exe_paths))
        self.assertTrue(any(p.endswith("qwen.gguf") for p in model_paths))
        self.assertFalse(any("deep.gguf" in p for p in model_paths))
        self.assertFalse(any("hidden.gguf" in p for p in model_paths))
        self.assertFalse(result["truncated"])
        for item in result["executables"] + result["models"]:
            self.assertIsInstance(item["size_bytes"], int)

        # Entry cap truncates honestly.
        capped = local_ai.discover_in_roots([tree], max_entries=2)
        self.assertTrue(capped["truncated"])

    def test_discovery_endpoint_uses_roots(self):
        orig = local_ai._discovery_roots
        local_ai._discovery_roots = lambda ctx: [self.base]
        try:
            _, result = self.call("POST", "/api/local-ai/discover", {})
        finally:
            local_ai._discovery_roots = orig
        self.assertTrue(any(p["path"].endswith("llama-server.py")
                            for p in result["executables"]))
        self.assertTrue(any(p["path"].endswith("qwen-test.gguf")
                            for p in result["models"]))


class StartStopTests(Base):
    def test_start_ready_double_start_refused_stop_gone(self):
        self.configure()
        _, started = self.call("POST", "/api/local-ai/server/start", {})
        self.assertTrue(started["started"])
        status = self.wait_state("ready")
        pid = status["pid"]
        self.assertIsInstance(pid, int)
        os.kill(pid, 0)  # alive (raises if not)

        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/local-ai/server/start", {})
        self.assertEqual(cm.exception.status, 409)
        self.assertIn(str(pid), cm.exception.message)

        _, stopped = self.call("POST", "/api/local-ai/server/stop", {})
        self.assertTrue(stopped["stopped"])
        self.assertEqual(stopped["server_process"]["state"], "stopped")
        self.assertIsNone(stopped["server_process"]["pid"])
        with self.assertRaises(OSError):
            os.kill(pid, 0)

        # Stopping again is honest, not an error and not a fake success.
        _, again = self.call("POST", "/api/local-ai/server/stop", {})
        self.assertFalse(again["stopped"])
        self.assertIn("nothing was stopped",
                      again["server_process"]["reason"])

    def test_memory_refusal_with_numbers(self):
        self.configure()
        local_ai.free_ram_gb = lambda: 1.0
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/local-ai/server/start", {})
        self.assertEqual(cm.exception.status, 409)
        self.assertIn("1.0", cm.exception.message)   # free
        self.assertIn("2.1", cm.exception.message)   # needed
        _, body = self.call("GET", "/api/local-ai/server/status")
        self.assertEqual(body["server_process"]["state"], "stopped")
        self.assertIsNone(body["server_process"]["pid"])

    def test_failed_start_reports_stderr_tail(self):
        bad_model = self.model_dir / "fail-model.gguf"
        bad_model.write_bytes(b"GGUF")
        self.configure(llama_model_path=str(bad_model))
        self.call("POST", "/api/local-ai/server/start", {})
        status = self.wait_state("failed")
        self.assertIn("exited", status["reason"])
        self.assertIn("fake boom", status["stderr_tail"] or "")

    def test_external_server_detected_and_never_stopped(self):
        external = subprocess.Popen(
            [sys.executable, str(self.exe), "-m", str(self.model),
             "--host", "127.0.0.1", "--port", str(self.port),
             "-c", "4096", "-t", "2"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            while not local_ai._health_ready(self.port):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
            self.configure()
            _, result = self.call("POST", "/api/local-ai/server/start", {})
            self.assertFalse(result["started"])
            self.assertTrue(result["external"])
            self.assertEqual(result["server_process"]["state"], "external")
            self.assertIsNone(result["server_process"]["pid"])

            _, stopped = self.call("POST", "/api/local-ai/server/stop", {})
            self.assertFalse(stopped["stopped"])
            self.assertIsNone(external.poll())  # still running, untouched
        finally:
            external.terminate()
            external.wait(timeout=5)


class StreamingTests(Base):
    def _start_ready(self):
        self.configure()
        self.call("POST", "/api/local-ai/server/start", {})
        self.wait_state("ready")

    def test_streaming_tokens_in_order_and_history_saved(self):
        self._start_ready()
        result = self.call("POST", "/api/local-ai/chat/stream",
                           {"messages": [{"role": "user",
                                          "content": "hello"}]})
        self.assertIsInstance(result, StreamResult)
        items = list(result.iterator)
        self.assertEqual(items[:-1], ["Hello", " ", "local", "!"])
        self.assertTrue(items[-1]["done"])
        self.assertEqual(items[-1]["reply"], "Hello local!")
        self.assertFalse(self.ctx.heavy_job.locked())
        _, history = self.call("GET", "/api/local-ai/history")
        self.assertEqual(history["count"], 1)
        self.assertEqual(history["history"][0]["reply"], "Hello local!")

    def test_streaming_upstream_error_frame(self):
        self._start_ready()
        result = self.call("POST", "/api/local-ai/chat/stream",
                           {"messages": [{"role": "user",
                                          "content": "boom500"}]})
        items = list(result.iterator)
        self.assertEqual(len(items), 1)
        self.assertIn("500", items[0]["error"])
        self.assertFalse(self.ctx.heavy_job.locked())

    def test_streaming_cancel_releases_lock(self):
        self._start_ready()
        result = self.call("POST", "/api/local-ai/chat/stream",
                           {"messages": [{"role": "user",
                                          "content": "hello"}]})
        first = next(result.iterator)
        self.assertEqual(first, "Hello")
        result.iterator.close()  # what the server does on disconnect
        self.assertFalse(self.ctx.heavy_job.locked())
        # Partial reply is not saved as if it were complete.
        _, history = self.call("GET", "/api/local-ai/history")
        self.assertEqual(history["count"], 0)

    def test_streaming_unavailable_is_json_error_not_stream(self):
        self.configure()  # configured but server not started
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/local-ai/chat/stream",
                      {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(cm.exception.status, 503)
        self.assertFalse(self.ctx.heavy_job.locked())


class ServerStreamTests(unittest.TestCase):
    """core.StreamResult + server SSE framing (CSRF still enforced)."""

    def test_sse_frames_over_http(self):
        from ptos.server import Router, make_handler

        tmp = tempfile.TemporaryDirectory()
        ctx = Context(Path(tmp.name) / "data")
        router = Router()
        router.add("POST", "/api/test/stream",
                   lambda req: StreamResult(
                       iter(["a", "b", {"done": True}])))
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(ctx, router, "tok"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/test/stream",
                method="POST", data=b"{}",
                headers={"Content-Type": "application/json",
                         "X-PTOS-CSRF": "tok"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertIn("text/event-stream",
                              resp.headers["Content-Type"])
                self.assertIsNone(resp.headers.get("Content-Length"))
                body = resp.read().decode()
            frames = [json.loads(line[len("data: "):])
                      for line in body.splitlines()
                      if line.startswith("data: ")]
            self.assertEqual(frames, [{"token": "a"}, {"token": "b"},
                                      {"done": True}])
            # Without CSRF the streaming POST is refused like any write.
            bad = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/test/stream",
                method="POST", data=b"{}",
                headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(bad, timeout=5)
            self.assertEqual(cm.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()
            ctx.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
