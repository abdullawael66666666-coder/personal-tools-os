"""Tests for Prompt Studio + external-AI bridge + Local AI.

Modules are imported directly from their files (the registry in
ptos/modules/__init__.py may reference sibling modules that are not part of
this stream), per the stream instructions.
"""
import importlib.util
import socket
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ptos.core import ApiError, Context, Request  # noqa: E402


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "ptos" / "modules" / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prompt_studio = load_module("prompt_studio_under_test", "prompt_studio.py")
local_ai = load_module("local_ai_under_test", "local_ai.py")


class Harness:
    """Tiny dispatcher over a module's routes(), like the real server."""

    def __init__(self, tmp):
        self.ctx = Context(tmp)
        prompt_studio.init(self.ctx)
        local_ai.init(self.ctx)
        self.routes = prompt_studio.routes() + local_ai.routes()

    def call(self, method, path, body=None, query=None):
        for m, pattern, handler in self.routes:
            if m != method:
                continue
            p_parts = [p for p in pattern.split("/") if p]
            a_parts = [p for p in path.split("/") if p]
            if len(p_parts) != len(a_parts):
                continue
            params, ok = {}, True
            for pp, ap in zip(p_parts, a_parts):
                if pp.startswith("{"):
                    params[pp[1:-1]] = ap
                elif pp != ap:
                    ok = False
                    break
            if ok:
                req = Request(self.ctx, params, query or {}, body or {}, b"", {})
                result = handler(req)
                if isinstance(result, tuple):
                    return result
                return 200, result
        raise AssertionError(f"No route {method} {path}")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.h = Harness(self.tmp.name)

    def tearDown(self):
        self.h.ctx.close()
        self.tmp.cleanup()


class TemplateTests(Base):
    def test_crud_and_persistence(self):
        status, tpl = self.h.call("POST", "/api/prompts", {
            "title": "Explain",
            "body": "Explain {{topic}} for a {{level}} student.",
            "tags": ["Study", "study", " med "],
        })
        self.assertEqual(status, 201)
        self.assertEqual(tpl["tags"], ["study", "med"])
        self.assertEqual(tpl["variables"], ["topic", "level"])

        _, listing = self.h.call("GET", "/api/prompts", query={"tag": "med"})
        self.assertEqual(listing["count"], 1)

        _, updated = self.h.call(
            "POST", f"/api/prompts/{tpl['id']}/update",
            {"title": "Explain simply"})
        self.assertEqual(updated["title"], "Explain simply")

        # A fresh Context over the same directory sees the saved template.
        ctx2 = Context(self.tmp.name)
        try:
            row = ctx2.db("prompt-studio").execute(
                "SELECT title FROM templates WHERE id=?", (tpl["id"],)
            ).fetchone()
            self.assertEqual(row["title"], "Explain simply")
        finally:
            ctx2.close()

        _, deleted = self.h.call("DELETE", f"/api/prompts/{tpl['id']}")
        self.assertTrue(deleted["deleted"])
        with self.assertRaises(ApiError) as cm:
            self.h.call("GET", f"/api/prompts/{tpl['id']}")
        self.assertEqual(cm.exception.status, 404)

    def test_missing_variable_reported_never_blanked(self):
        _, tpl = self.h.call("POST", "/api/prompts", {
            "title": "T", "body": "Dear {{name}}, your dose is {{dose}} mg.",
        })
        _, result = self.h.call(
            "POST", f"/api/prompts/{tpl['id']}/render",
            {"variables": {"name": "Sara"}})
        self.assertFalse(result["complete"])
        self.assertEqual(result["missing_variables"], ["dose"])
        self.assertIn("{{dose}}", result["rendered"])  # placeholder kept
        self.assertIn("Sara", result["rendered"])

        _, full = self.h.call(
            "POST", f"/api/prompts/{tpl['id']}/render",
            {"variables": {"name": "Sara", "dose": "250", "unused": "x"}})
        self.assertTrue(full["complete"])
        self.assertEqual(full["extra_variables"], ["unused"])
        self.assertEqual(full["rendered"], "Dear Sara, your dose is 250 mg.")


class OptimizerTests(Base):
    def test_preserves_url_and_quotes_byte_identical(self):
        url = "https://example.com/a_b?q=hello__world&x=1__2#frag__ment"
        dq = '"keep  these   spaces  and trailing  "'
        sq = "'also   keep    this '"
        text = (
            "Please   summarize   this .   \n"
            f"See {url}   for   details.\n"
            f"He said {dq}   and {sq} exactly.\n"
            "\n\n\n\n"
            "Final   line   here   \n"
        )
        _, result = self.h.call("POST", "/api/prompts/optimize", {"text": text})
        after = result["after"]
        self.assertIn(url, after)          # URL byte-identical
        self.assertIn(dq, after)           # double-quoted span byte-identical
        self.assertIn(sq, after)           # single-quoted span byte-identical
        self.assertEqual(result["preserved"]["urls"], [url])
        self.assertEqual(result["preserved"]["quoted_spans"], 2)
        self.assertNotIn("\n\n\n", after)  # blank lines collapsed
        self.assertNotIn("summarize   this", after)
        self.assertIn("summarize this.", after)
        self.assertTrue(result["changed"])
        self.assertTrue(result["changes"])
        kinds = {c["type"] for c in result["changes"]}
        self.assertIn("blank_lines_collapsed", kinds)
        self.assertIn("extra_spaces_collapsed", kinds)

    def test_apostrophes_are_not_quote_spans(self):
        result = prompt_studio.optimize_text("I   don't   know ,  really .")
        self.assertEqual(result["after"], "I don't know, really.")

    def test_unchanged_text_reports_no_changes(self):
        result = prompt_studio.optimize_text("Already clean.\n\nTwo paragraphs.")
        self.assertFalse(result["changed"])
        self.assertEqual(result["changes"], [])


class BridgeTests(Base):
    SOURCE = ("The patient received 250 mg of the drug twice daily. "
              "Blood pressure fell from 160 to 130 after treatment.")

    def _prepare(self):
        status, session = self.h.call("POST", "/api/bridge/sessions", {
            "title": "BP note",
            "source_text": self.SOURCE,
            "instruction": "Summarize the treatment.",
        })
        self.assertEqual(status, 201)
        self.assertEqual(session["status"], "prepared")
        self.assertIn("SOURCE-ONLY", session["composed_prompt"])
        self.assertIn(self.SOURCE, session["composed_prompt"])
        return session

    def test_allow_outside_bypass_blocked_and_number_warning(self):
        session = self._prepare()
        _, imported = self.h.call(
            "POST", f"/api/bridge/sessions/{session['id']}/import",
            {"reply_json": {
                "answer": "The patient received 500 mg and blood pressure "
                          "improved greatly thanks to outside knowledge.",
                "allow_outside": True,
            }})
        self.assertEqual(imported["status"], "imported")  # not auto-approved
        validation = imported["validation"]
        self.assertTrue(validation["source_only"])
        self.assertTrue(validation["allow_outside_ignored"])
        self.assertFalse(validation["trusted"])
        self.assertIn("500", validation["unsupported_numbers"])
        joined = " ".join(validation["warnings"])
        self.assertIn("allow_outside=true", joined)
        self.assertIn("IGNORED", joined)
        self.assertIn("500", joined)
        self.assertIn("lexical_overlap", validation)
        # Nothing is a trusted artifact before human approval.
        _, artifacts = self.h.call("GET", "/api/bridge/artifacts")
        self.assertEqual(artifacts["count"], 0)

    def test_approve_gate_flow(self):
        session = self._prepare()
        # Cannot approve before importing.
        with self.assertRaises(ApiError) as cm:
            self.h.call("POST", f"/api/bridge/sessions/{session['id']}/approve", {})
        self.assertEqual(cm.exception.status, 409)

        self.h.call("POST", f"/api/bridge/sessions/{session['id']}/import",
                    {"reply_text": "The patient received 250 mg twice daily; "
                                   "blood pressure fell from 160 to 130."})
        _, approved = self.h.call(
            "POST", f"/api/bridge/sessions/{session['id']}/approve", {})
        self.assertEqual(approved["status"], "approved")
        self.assertIsNotNone(approved["approved_at"])

        _, artifacts = self.h.call("GET", "/api/bridge/artifacts")
        self.assertEqual(artifacts["count"], 1)
        self.assertEqual(artifacts["artifacts"][0]["id"], session["id"])

        # Approved artifact is locked against re-import.
        with self.assertRaises(ApiError) as cm:
            self.h.call("POST", f"/api/bridge/sessions/{session['id']}/import",
                        {"reply_text": "something else"})
        self.assertEqual(cm.exception.status, 409)

    def test_reject_flow_and_pasted_json_text(self):
        session = self._prepare()
        _, imported = self.h.call(
            "POST", f"/api/bridge/sessions/{session['id']}/import",
            {"reply_text": '{"answer": "Dose was 999 mg.", '
                           '"allow_outside": true}'})
        self.assertTrue(imported["validation"]["allow_outside_ignored"])
        self.assertIn("999", imported["validation"]["unsupported_numbers"])
        _, rejected = self.h.call(
            "POST", f"/api/bridge/sessions/{session['id']}/reject", {})
        self.assertEqual(rejected["status"], "rejected")
        _, artifacts = self.h.call("GET", "/api/bridge/artifacts")
        self.assertEqual(artifacts["count"], 0)


class LocalAiTests(Base):
    def test_non_loopback_urls_rejected(self):
        for bad in ("http://192.168.1.10:8080", "http://example.com:8080",
                    "http://0.0.0.0:8080", "http://8.8.8.8:8080",
                    "file:///etc/passwd", "http://user:pass@127.0.0.1:8080",
                    "127.0.0.1:8080", ""):
            with self.assertRaises(ApiError, msg=bad) as cm:
                local_ai.validate_loopback_url(bad)
            self.assertEqual(cm.exception.status, 400, bad)
            with self.assertRaises(ApiError, msg=bad):
                self.h.call("POST", "/api/local-ai/config",
                            {"llamacpp_url": bad})

    def test_loopback_urls_accepted(self):
        self.assertEqual(local_ai.validate_loopback_url("http://127.0.0.1:8080/"),
                         "http://127.0.0.1:8080")
        self.assertEqual(local_ai.validate_loopback_url("http://localhost:8080"),
                         "http://localhost:8080")
        self.assertEqual(local_ai.validate_loopback_url("http://[::1]:8080"),
                         "http://[::1]:8080")
        self.assertEqual(local_ai.validate_loopback_url("http://127.0.0.2:9090"),
                         "http://127.0.0.2:9090")

    def test_bad_preseeded_setting_reported_not_probed(self):
        self.h.ctx.set_setting("llamacpp_url", "http://192.168.1.10:8080")
        _, status = self.h.call("GET", "/api/local-ai/status")
        self.assertFalse(status["configured"])
        self.assertFalse(status["reachable"])
        self.assertIn("non-loopback", status["reason"])
        self.assertTrue(status["deterministic_features_available"])

    @staticmethod
    def _closed_loopback_port():
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return port

    def test_chat_unavailable_503_and_status_honest(self):
        port = self._closed_loopback_port()
        self.h.call("POST", "/api/local-ai/config",
                    {"llamacpp_url": f"http://127.0.0.1:{port}"})
        _, status = self.h.call("GET", "/api/local-ai/status")
        self.assertTrue(status["configured"])
        self.assertFalse(status["reachable"])
        self.assertTrue(status["reason"])
        self.assertIn("Qwen 2B", status["model_note"])

        with self.assertRaises(ApiError) as cm:
            self.h.call("POST", "/api/local-ai/chat",
                        {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(cm.exception.status, 503)
        self.assertIn("unavailable", cm.exception.message.lower())
        # Heavy-job lock must be released after the failure.
        self.assertFalse(self.h.ctx.heavy_job.locked())

    def test_heavy_job_busy_409(self):
        self.h.ctx.heavy_job.acquire()
        try:
            with self.assertRaises(ApiError) as cm:
                self.h.call("POST", "/api/local-ai/chat",
                            {"messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(cm.exception.status, 409)
        finally:
            self.h.ctx.heavy_job.release()

    def test_memory_admission_pure_logic(self):
        low = local_ai.check_memory_admission(free_gb=1.0, needed_gb=2.1)
        self.assertFalse(low["ok"])
        self.assertEqual(low["required_ram_gb"], 2.8)
        self.assertIn("1.0", low["message"])
        self.assertIn("2.1", low["message"])

        enough = local_ai.check_memory_admission(free_gb=4.0, needed_gb=2.1)
        self.assertTrue(enough["ok"])

        boundary = local_ai.check_memory_admission(free_gb=2.8, needed_gb=2.1)
        self.assertTrue(boundary["ok"])

        unknown = local_ai.check_memory_admission(free_gb=None, needed_gb=2.1)
        self.assertIsNone(unknown["ok"])  # never silently proceeds

    def test_memory_admission_refuses_chat_when_reachable(self):
        original_probe = local_ai._probe
        original_free = local_ai.free_ram_gb
        local_ai._probe = lambda url: {"reachable": True, "reason": "ok"}
        local_ai.free_ram_gb = lambda: 1.0
        try:
            with self.assertRaises(ApiError) as cm:
                self.h.call("POST", "/api/local-ai/chat",
                            {"messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(cm.exception.status, 409)
            self.assertIn("1.0", cm.exception.message)
            self.assertIn("2.1", cm.exception.message)
        finally:
            local_ai._probe = original_probe
            local_ai.free_ram_gb = original_free
        self.assertFalse(self.h.ctx.heavy_job.locked())

    def test_chat_success_against_fake_llama_server(self):
        import json as json_mod
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class FakeLlama(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = b'{"status":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                payload = json_mod.loads(self.rfile.read(length) or b"{}")
                assert payload["messages"][-1]["content"] == "hello"
                body = json_mod.dumps({
                    "choices": [{"message": {"role": "assistant",
                                             "content": "hello from local"}}]
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLlama)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        original_free = local_ai.free_ram_gb
        local_ai.free_ram_gb = lambda: 8.0
        try:
            port = server.server_address[1]
            self.h.call("POST", "/api/local-ai/config",
                        {"llamacpp_url": f"http://127.0.0.1:{port}"})
            _, status = self.h.call("GET", "/api/local-ai/status")
            self.assertTrue(status["reachable"])
            _, result = self.h.call(
                "POST", "/api/local-ai/chat",
                {"messages": [{"role": "user", "content": "hello"}]})
            self.assertEqual(result["reply"], "hello from local")
            _, history = self.h.call("GET", "/api/local-ai/history")
            self.assertEqual(history["count"], 1)
            self.assertFalse(self.h.ctx.heavy_job.locked())
        finally:
            local_ai.free_ram_gb = original_free
            server.shutdown()
            server.server_close()

    def test_parse_meminfo(self):
        text = "MemTotal:       16384000 kB\nMemAvailable:    4194304 kB\n"
        self.assertAlmostEqual(local_ai.parse_meminfo(text), 4.295, places=2)
        self.assertIsNone(local_ai.parse_meminfo("nothing here"))


if __name__ == "__main__":
    unittest.main()
