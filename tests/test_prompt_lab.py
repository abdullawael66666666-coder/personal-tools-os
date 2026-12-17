"""Prompt Laboratory tests (v1.2.0): versions, auditor, blocks, composer,
chains, experiments, model profiles.

Direct handler calls through the module's own route table, like
tests/test_medical.py. The module is loaded from its file so sibling
registry state cannot affect these tests.
"""
import importlib.util
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ptos.core import ApiError, Context, Request  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "prompt_studio_lab_under_test",
    ROOT / "ptos" / "modules" / "prompt_studio.py")
prompt_studio = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prompt_studio)


class Client:
    """Minimal router mimic: matches prompt_studio.routes() like server.py."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.routes = []
        for method, pattern, handler in prompt_studio.routes():
            names = re.findall(r"\{(\w+)\}", pattern)
            regex = re.compile(
                "^" + re.sub(r"\{\w+\}", r"([^/]+)", pattern) + "$")
            self.routes.append((method, regex, names, handler))

    def call(self, method, path, body=None, query=None):
        for m, regex, names, handler in self.routes:
            if m != method:
                continue
            hit = regex.match(path)
            if hit:
                req = Request(self.ctx, dict(zip(names, hit.groups())),
                              query or {}, body or {}, b"", {})
                result = handler(req)
                if isinstance(result, tuple):
                    return result
                return 200, result
        raise AssertionError(f"no route {method} {path}")

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None):
        return self.call("POST", path, body)

    def put(self, path, body=None):
        return self.call("PUT", path, body)

    def delete(self, path):
        return self.call("DELETE", path)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        prompt_studio.init(self.ctx)
        self.api = Client(self.ctx)

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def make_template(self, title="Explain", body="Explain {{topic}}.",
                      **kw):
        status, t = self.api.post(
            "/api/prompts", {"title": title, "body": body, **kw})
        self.assertEqual(status, 201)
        return t

    def assertApiError(self, status, fn, *args, **kw):
        with self.assertRaises(ApiError) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.status, status)
        return cm.exception


class VersionTests(Base):
    def test_create_and_update_snapshot_versions(self):
        t = self.make_template(body="Line one.\nExplain {{topic}}.")
        self.assertEqual(t["version"], 1)
        self.assertEqual(t["version_count"], 1)
        _, t2 = self.api.post(f"/api/prompts/{t['id']}/update", {
            "body": "Line one.\nExplain {{topic}} simply.\nUse a table.",
            "change_note": "Added format."})
        self.assertEqual(t2["version"], 2)
        _, listing = self.api.get(f"/api/prompt/templates/{t['id']}/versions")
        self.assertEqual([v["version"] for v in listing["versions"]], [2, 1])
        self.assertEqual(listing["versions"][0]["change_note"],
                         "Added format.")
        self.assertNotIn("body", listing["versions"][0])
        _, v1 = self.api.get(f"/api/prompt/templates/{t['id']}/versions/1")
        self.assertEqual(v1["body"], "Line one.\nExplain {{topic}}.")
        self.assertEqual(v1["variables"], ["topic"])

    def test_restore_creates_new_version_never_rewrites(self):
        t = self.make_template(body="Original {{x}}.")
        self.api.post(f"/api/prompts/{t['id']}/update",
                      {"body": "Changed {{x}}."})
        _, restored = self.api.post(
            f"/api/prompt/templates/{t['id']}/versions/1/restore", {})
        self.assertEqual(restored["body"], "Original {{x}}.")
        self.assertEqual(restored["restored_from_version"], 1)
        self.assertEqual(restored["new_version"], 3)
        _, listing = self.api.get(f"/api/prompt/templates/{t['id']}/versions")
        self.assertEqual([v["version"] for v in listing["versions"]],
                         [3, 2, 1])
        self.assertIn("Restored from version 1",
                      listing["versions"][0]["change_note"])
        _, v2 = self.api.get(f"/api/prompt/templates/{t['id']}/versions/2")
        self.assertEqual(v2["body"], "Changed {{x}}.")  # history intact

    def test_compare_versions_unified_diff_and_stats(self):
        t = self.make_template(body="alpha\nbeta\ngamma")
        self.api.post(f"/api/prompts/{t['id']}/update",
                      {"body": "alpha\nBETA\ngamma\ndelta {{extra}}"})
        _, cmp = self.api.post(
            f"/api/prompt/templates/{t['id']}/versions/compare",
            {"from_version": 1, "to_version": 2})
        self.assertFalse(cmp["identical"])
        self.assertEqual(cmp["added_lines"], 2)     # BETA + delta line
        self.assertEqual(cmp["removed_lines"], 1)   # beta
        self.assertIn("-beta", cmp["diff"])
        self.assertIn("+BETA", cmp["diff"])
        self.assertEqual(cmp["variables_added"], ["extra"])
        _, same = self.api.post(
            f"/api/prompt/templates/{t['id']}/versions/compare",
            {"from_version": 2, "to_version": 2})
        self.assertTrue(same["identical"])
        self.assertEqual(same["added_lines"], 0)

    def test_legacy_template_gets_v1_on_first_edit_and_lazily(self):
        # Simulate a pre-v1.2 template: insert directly, no version rows.
        conn = sqlite3.connect(Path(self.tmp.name) / "prompt-studio.db")
        conn.execute(
            "INSERT INTO templates(id,title,body,tags,created_at,updated_at)"
            " VALUES('legacy1','Old','Old body {{x}}','[]','2026-01-01',"
            "'2026-01-01')")
        conn.commit()
        conn.close()
        # Lazy snapshot on listing versions.
        _, listing = self.api.get("/api/prompt/templates/legacy1/versions")
        self.assertEqual([v["version"] for v in listing["versions"]], [1])
        self.assertIn("migration", listing["versions"][0]["change_note"])
        # First edit after that becomes v2.
        _, updated = self.api.post("/api/prompts/legacy1/update",
                                   {"body": "New body {{x}}."})
        self.assertEqual(updated["version"], 2)

        # Another legacy template edited before any version listing:
        # pre-edit state must be preserved as v1.
        conn = sqlite3.connect(Path(self.tmp.name) / "prompt-studio.db")
        conn.execute(
            "INSERT INTO templates(id,title,body,tags,created_at,updated_at)"
            " VALUES('legacy2','Old2','Before {{y}}','[]','2026-01-01',"
            "'2026-01-01')")
        conn.commit()
        conn.close()
        _, updated = self.api.post("/api/prompts/legacy2/update",
                                   {"body": "After {{y}}."})
        self.assertEqual(updated["version"], 2)
        _, v1 = self.api.get("/api/prompt/templates/legacy2/versions/1")
        self.assertEqual(v1["body"], "Before {{y}}")

    def test_version_errors(self):
        t = self.make_template()
        self.assertApiError(
            404, self.api.get, f"/api/prompt/templates/{t['id']}/versions/9")
        err = self.assertApiError(
            400, self.api.post,
            f"/api/prompt/templates/{t['id']}/versions/compare", {})
        self.assertIn("from_version", err.message)


class AuditorTests(Base):
    def audit(self, body, **kw):
        _, result = self.api.post("/api/prompt/audit",
                                  {"body": body, **kw})
        return result

    def codes(self, result):
        return [f["code"] for f in result["findings"]]

    def test_undefined_unused_vague_placeholder(self):
        result = self.audit(
            "Write a good summary about {{topic}} for {{audience}}. "
            "TODO: add details XXX.",
            variables={"topic": "ECG", "unused_thing": "x"})
        codes = self.codes(result)
        self.assertIn("undefined_variables", codes)
        self.assertIn("unused_variables", codes)
        self.assertIn("vague_words", codes)
        self.assertIn("placeholders_left", codes)
        undef = [f for f in result["findings"]
                 if f["code"] == "undefined_variables"][0]
        self.assertEqual(undef["detail"]["variables"], ["audience"])
        self.assertEqual(undef["severity"], "error")
        self.assertTrue(result["heuristic"])
        self.assertLess(result["score"], 100)
        for f in result["findings"]:
            self.assertTrue(f["suggestion"])

    def test_missing_format_constraints_role_and_conflict(self):
        result = self.audit(
            "Give a brief but detailed explanation of heart failure.")
        codes = self.codes(result)
        self.assertIn("missing_output_format", codes)
        self.assertIn("missing_constraints", codes)
        self.assertIn("missing_role_context", codes)
        self.assertIn("conflicting_instructions", codes)

    def test_clean_prompt_scores_high(self):
        result = self.audit(
            "You are a cardiology tutor. Context: third-year medical "
            "students. Explain {{topic}} in exactly 5 bullet points, "
            "markdown format with headings. You must only use standard "
            "terminology and do not add drug doses.",
            variables={"topic": "ECG"})
        self.assertEqual(result["counts"]["error"], 0)
        self.assertGreaterEqual(result["score"], 90)

    def test_sensitive_data_flagged_without_echoing_value(self):
        secret = "sk-abcdefghijklmnopqrstuvwxyz0123456789"
        result = self.audit(
            f"You are a helper. Use this key {secret} and email "
            "someone@example.com. Reply in JSON format only.")
        codes = self.codes(result)
        self.assertIn("possible_sensitive_data", codes)
        blob = str(result)
        self.assertNotIn(secret, blob)
        self.assertNotIn("someone@example.com", blob)

    def test_audit_template_by_id_and_bad_input(self):
        t = self.make_template(body="Explain {{topic}}.")
        _, result = self.api.post("/api/prompt/audit",
                                  {"template_id": t["id"]})
        self.assertEqual(result["template_id"], t["id"])
        self.assertIn("variables_present", self.codes(result))
        self.assertApiError(400, self.api.post, "/api/prompt/audit", {})


class BlockComposerTests(Base):
    def make_block(self, name, body, category="style"):
        status, b = self.api.post("/api/prompt/blocks", {
            "name": name, "category": category, "body": body})
        self.assertEqual(status, 201)
        return b

    def test_block_crud_and_filter(self):
        b = self.make_block("No doses", "Do not include drug doses.")
        self.make_block("Role tutor", "You are a tutor.", category="role")
        _, listing = self.api.get("/api/prompt/blocks",
                                  query={"category": "role"})
        self.assertEqual([x["name"] for x in listing["blocks"]],
                         ["Role tutor"])
        _, updated = self.api.post(f"/api/prompt/blocks/{b['id']}/update",
                                   {"body": "Never include drug doses."})
        self.assertEqual(updated["body"], "Never include drug doses.")
        _, deleted = self.api.delete(f"/api/prompt/blocks/{b['id']}")
        self.assertTrue(deleted["deleted"])
        self.assertApiError(404, self.api.get, f"/api/prompt/blocks/{b['id']}")
        err = self.assertApiError(400, self.api.post, "/api/prompt/blocks",
                                  {"name": "", "body": ""})
        self.assertIn("name", err.message)

    def test_insert_block_into_template_snapshots(self):
        b = self.make_block("Format", "Reply as a markdown table.")
        t = self.make_template(body="Explain {{topic}}.")
        _, updated = self.api.post(f"/api/prompt/blocks/{b['id']}/insert",
                                   {"template_id": t["id"],
                                    "position": "end"})
        self.assertTrue(updated["body"].endswith(
            "Reply as a markdown table."))
        self.assertEqual(updated["new_version"], 2)
        self.assertApiError(400, self.api.post,
                            f"/api/prompt/blocks/{b['id']}/insert",
                            {"template_id": t["id"], "position": "middle"})

    def test_composer_order_preview_and_save(self):
        role = self.make_block("Role", "You are a tutor.", category="role")
        fmt = self.make_block("Format", "Use bullet points.")
        t = self.make_template(body="Explain {{topic}}.")
        _, result = self.api.post("/api/prompt/compose", {
            "block_ids": [role["id"], fmt["id"]],
            "template_id": t["id"],
            "variables": {"topic": "ECG"},
            "save_as_title": "Composed explain",
        })
        self.assertEqual(result["order"],
                         ["block:Role", "block:Format", "template:Explain"])
        self.assertLess(result["composed"].index("You are a tutor."),
                        result["composed"].index("Use bullet points."))
        self.assertLess(result["composed"].index("Use bullet points."),
                        result["composed"].index("Explain {{topic}}."))
        self.assertIn("Explain ECG.", result["rendered"])
        self.assertTrue(result["complete"])
        saved = result["saved_template"]
        self.assertIn("{{topic}}", saved["body"])  # unrendered, reusable
        self.assertEqual(saved["version"], 1)

    def test_composer_items_exact_order_and_missing_vars(self):
        fmt = self.make_block("Format", "Use bullet points.")
        _, result = self.api.post("/api/prompt/compose", {
            "items": [
                {"type": "text", "text": "Explain {{topic}}."},
                {"type": "block", "id": fmt["id"]},
            ],
            "variables": {},
        })
        self.assertTrue(result["composed"].startswith("Explain {{topic}}."))
        self.assertEqual(result["missing_variables"], ["topic"])
        self.assertIn("{{topic}}", result["rendered"])  # never blanked
        self.assertApiError(400, self.api.post, "/api/prompt/compose", {})


class ProfileTests(Base):
    def make_profile(self, **kw):
        payload = {"name": "Claude careful", "target_tool": "Claude",
                   "max_chars": 50, "prefix": "Be precise.",
                   "suffix": "Cite sources.", **kw}
        status, p = self.api.post("/api/prompt/profiles", payload)
        self.assertEqual(status, 201)
        return p

    def test_profile_crud_wrap_and_length_warning(self):
        p = self.make_profile()
        _, applied = self.api.post(f"/api/prompt/profiles/{p['id']}/apply",
                                   {"text": "Explain ECG in detail please."})
        self.assertTrue(applied["wrapped"].startswith("Be precise."))
        self.assertTrue(applied["wrapped"].endswith("Cite sources."))
        self.assertTrue(applied["exceeds_profile_max_chars"])
        self.assertIn("warning", applied)
        _, updated = self.api.put(f"/api/prompt/profiles/{p['id']}",
                                  {"max_chars": 100000})
        self.assertEqual(updated["max_chars"], 100000)
        _, applied = self.api.post(f"/api/prompt/profiles/{p['id']}/apply",
                                   {"text": "Explain ECG."})
        self.assertFalse(applied["exceeds_profile_max_chars"])
        _, deleted = self.api.delete(f"/api/prompt/profiles/{p['id']}")
        self.assertTrue(deleted["deleted"])
        self.assertApiError(400, self.api.post, "/api/prompt/profiles",
                            {"name": "x", "max_chars": -5})

    def test_profile_wrap_on_render_and_auditor_length_warning(self):
        p = self.make_profile(max_chars=40)
        t = self.make_template(body="Explain {{topic}} thoroughly please.")
        _, rendered = self.api.post(f"/api/prompts/{t['id']}/render", {
            "variables": {"topic": "ECG"}, "model_profile_id": p["id"]})
        self.assertIn("Be precise.", rendered["rendered"])
        self.assertNotIn("Be precise.", rendered["rendered_unwrapped"])
        self.assertTrue(rendered["exceeds_profile_max_chars"])
        _, audit = self.api.post("/api/prompt/audit", {
            "body": "You are a tutor. Explain ECG in markdown bullet "
                    "format only, exactly five points, must be accurate.",
            "model_profile_id": p["id"]})
        codes = [f["code"] for f in audit["findings"]]
        self.assertIn("exceeds_profile_guidance", codes)


class ChainTests(Base):
    def make_chain(self, steps, name="Chain"):
        status, c = self.api.post("/api/prompt/chains",
                                  {"name": name, "steps": steps})
        self.assertEqual(status, 201)
        return c

    def test_manual_run_approval_gate_variable_passing(self):
        t = self.make_template(title="Summarize",
                               body="Summarize: {{source}}")
        chain = self.make_chain([
            {"name": "Draft", "template_id": t["id"], "mode": "manual",
             "require_approval": True, "output_name": "draft"},
            {"name": "Polish",
             "raw_prompt": "Polish this: {{prev_output}} "
                           "(also: {{draft}}) for {{audience}}",
             "mode": "manual", "output_name": "final"},
        ])
        status, run = self.api.post(f"/api/prompt/chains/{chain['id']}/runs",
                                    {"inputs": {"source": "ECG text",
                                                "audience": "students"}})
        self.assertEqual(status, 201)
        self.assertEqual(run["status"], "awaiting_input")
        self.assertEqual(run["steps"][0]["rendered_prompt"],
                         "Summarize: ECG text")
        # Submit step 1 -> approval gate pauses before step 2 renders.
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/submit",
                               {"output": "draft summary"})
        self.assertEqual(run["status"], "awaiting_approval")
        self.assertIsNone(run["steps"][1]["rendered_prompt"])
        # Approver edits, then approves -> step 2 renders with passing.
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/approve",
                               {"output": "edited draft"})
        self.assertEqual(run["status"], "awaiting_input")
        self.assertEqual(run["current_step"], 1)
        self.assertEqual(
            run["steps"][1]["rendered_prompt"],
            "Polish this: edited draft (also: edited draft) for students")
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/submit",
                               {"output": "final polished"})
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["final_output"], "final polished")
        self.assertEqual(run["outputs"]["draft"], "edited draft")
        # Persisted: a fresh GET (resume view) sees the finished run.
        _, fetched = self.api.get(f"/api/prompt/runs/{run['id']}")
        self.assertEqual(fetched["status"], "done")
        self.assertApiError(409, self.api.post,
                            f"/api/prompt/runs/{run['id']}/cancel", {})

    def test_input_mapping_and_reject_redo(self):
        chain = self.make_chain([
            {"name": "One", "raw_prompt": "First {{topic}}",
             "output_name": "one", "require_approval": True},
            {"name": "Two", "raw_prompt": "Rewrite {{text}}",
             "input_mapping": {"text": "one"}, "output_name": "two"},
        ])
        _, run = self.api.post(f"/api/prompt/chains/{chain['id']}/runs",
                               {"inputs": {"topic": "ECG"}})
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/submit",
                               {"output": "bad draft"})
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/reject",
                               {"reason": "too vague"})
        self.assertEqual(run["status"], "awaiting_input")
        self.assertIsNone(run["steps"][0]["output"])
        self.assertIn("too vague", run["steps"][0]["note"])
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/submit",
                               {"output": "good draft"})
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/approve", {})
        self.assertEqual(run["steps"][1]["rendered_prompt"],
                         "Rewrite good draft")

    def test_pending_resume_and_cancel(self):
        chain = self.make_chain([
            {"name": "Only", "raw_prompt": "Do {{thing}}"}])
        _, run = self.api.post(f"/api/prompt/chains/{chain['id']}/runs",
                               {"inputs": {"thing": "x"}, "start": False})
        self.assertEqual(run["status"], "pending")
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/resume", {})
        self.assertEqual(run["status"], "awaiting_input")
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/cancel", {})
        self.assertEqual(run["status"], "cancelled")
        self.assertApiError(409, self.api.post,
                            f"/api/prompt/runs/{run['id']}/resume", {})

    def test_chain_validation_and_missing_run_inputs(self):
        err = self.assertApiError(400, self.api.post, "/api/prompt/chains", {
            "name": "Bad",
            "steps": [{"name": "S", "mode": "telepathy"}]})
        self.assertIn("exactly one of", err.message)
        self.assertIn("mode", err.message)
        chain = self.make_chain([
            {"name": "S", "raw_prompt": "Need {{missing_var}}"}])
        err = self.assertApiError(
            400, self.api.post, f"/api/prompt/chains/{chain['id']}/runs",
            {"inputs": {}})
        self.assertIn("missing_var", err.message)

    def test_local_ai_step_success_via_monkeypatch(self):
        calls = []
        original = prompt_studio._local_ai_chat
        prompt_studio._local_ai_chat = (
            lambda ctx, prompt: calls.append(prompt) or "local reply")
        try:
            chain = self.make_chain([
                {"name": "Local", "raw_prompt": "Answer {{q}}",
                 "mode": "local_ai", "require_approval": True,
                 "output_name": "answer"},
                {"name": "Next", "raw_prompt": "Expand {{prev_output}}"},
            ])
            _, run = self.api.post(
                f"/api/prompt/chains/{chain['id']}/runs",
                {"inputs": {"q": "why?"}})
        finally:
            prompt_studio._local_ai_chat = original
        self.assertEqual(calls, ["Answer why?"])
        self.assertEqual(run["status"], "awaiting_approval")
        self.assertEqual(run["steps"][0]["output"], "local reply")
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/approve", {})
        self.assertEqual(run["steps"][1]["rendered_prompt"],
                         "Expand local reply")

    def test_local_ai_unavailable_falls_back_to_manual(self):
        original = prompt_studio._local_ai_chat

        def unavailable(ctx, prompt):
            raise ApiError(503, "Local AI unavailable: connection refused")

        prompt_studio._local_ai_chat = unavailable
        try:
            chain = self.make_chain([
                {"name": "Local", "raw_prompt": "Answer {{q}}",
                 "mode": "local_ai"}])
            _, run = self.api.post(
                f"/api/prompt/chains/{chain['id']}/runs",
                {"inputs": {"q": "why?"}})
        finally:
            prompt_studio._local_ai_chat = original
        # Honest pause for manual paste — never a faked success.
        self.assertEqual(run["status"], "awaiting_input")
        self.assertIn("Local AI unavailable", run["steps"][0]["note"])
        self.assertIsNone(run["steps"][0]["output"])
        _, run = self.api.post(f"/api/prompt/runs/{run['id']}/submit",
                               {"output": "pasted answer"})
        self.assertEqual(run["status"], "done")

    def test_chain_crud_and_delete_removes_runs(self):
        chain = self.make_chain([{"name": "S", "raw_prompt": "Hi"}])
        _, run = self.api.post(f"/api/prompt/chains/{chain['id']}/runs", {})
        _, listing = self.api.get(f"/api/prompt/chains/{chain['id']}/runs")
        self.assertEqual(listing["count"], 1)
        _, updated = self.api.post(f"/api/prompt/chains/{chain['id']}/update",
                                   {"name": "Renamed"})
        self.assertEqual(updated["name"], "Renamed")
        self.api.delete(f"/api/prompt/chains/{chain['id']}")
        self.assertApiError(404, self.api.get, f"/api/prompt/runs/{run['id']}")


class ExperimentTests(Base):
    def test_log_filter_compare(self):
        t = self.make_template(body="Explain {{topic}}.")
        self.api.post(f"/api/prompts/{t['id']}/update",
                      {"body": "Explain {{topic}} simply."})
        status, e1 = self.api.post("/api/prompt/experiments", {
            "template_id": t["id"], "version": 1,
            "model_label": "ChatGPT", "input_variables": {"topic": "ECG"},
            "output": "line a\nline b", "rating": 3, "notes": "ok"})
        self.assertEqual(status, 201)
        self.assertEqual(e1["template_title"], "Explain")
        self.assertIn("ECG", e1["rendered_prompt"])  # auto-rendered
        _, e2 = self.api.post("/api/prompt/experiments", {
            "template_id": t["id"],  # version defaults to latest (2)
            "model_label": "Claude", "input_variables": {"topic": "ECG"},
            "output": "line a\nline B improved", "rating": 5})
        self.assertEqual(e2["version"], 2)
        _, listing = self.api.get("/api/prompt/experiments",
                                  query={"template_id": t["id"],
                                         "min_rating": "4"})
        self.assertEqual([e["id"] for e in listing["experiments"]],
                         [e2["id"]])
        _, cmp = self.api.post("/api/prompt/experiments/compare",
                               {"a_id": e1["id"], "b_id": e2["id"]})
        self.assertEqual(cmp["added_lines"], 1)
        self.assertEqual(cmp["removed_lines"], 1)
        self.assertIn("-line b", cmp["diff"])
        self.assertEqual(cmp["rating_delta"], 2)
        self.assertTrue(cmp["same_template"])
        self.assertFalse(cmp["same_version"])
        _, updated = self.api.post(
            f"/api/prompt/experiments/{e1['id']}/update", {"rating": 4})
        self.assertEqual(updated["rating"], 4)
        self.assertApiError(400, self.api.post, "/api/prompt/experiments",
                            {"output": "x", "rating": 9})
        self.assertApiError(400, self.api.post,
                            "/api/prompt/experiments/compare",
                            {"a_id": e1["id"], "b_id": e1["id"]})


class ExistingFlowTests(Base):
    def test_existing_template_optimizer_bridge_still_work(self):
        t = self.make_template(body="Explain  {{topic}} .")
        _, rendered = self.api.post(f"/api/prompts/{t['id']}/render",
                                    {"variables": {}})
        self.assertFalse(rendered["complete"])
        self.assertIn("{{topic}}", rendered["rendered"])
        _, opt = self.api.post("/api/prompts/optimize",
                               {"text": "see  https://example.com/a  b"})
        self.assertIn("https://example.com/a", opt["after"])
        status, session = self.api.post("/api/bridge/sessions", {
            "title": "S", "source_text": "The dose is 5 mg.",
            "instruction": "Explain."})
        self.assertEqual(status, 201)
        _, imported = self.api.post(
            f"/api/bridge/sessions/{session['id']}/import",
            {"reply_text": "The dose is 5 mg."})
        self.assertEqual(imported["status"], "imported")
        _, approved = self.api.post(
            f"/api/bridge/sessions/{session['id']}/approve", {})
        self.assertEqual(approved["status"], "approved")


if __name__ == "__main__":
    unittest.main()
