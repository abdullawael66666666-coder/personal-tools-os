"""Workflow import: strict validation, values stripped, needs-review gate.

Imported workflows must land disabled + needs-review, never carry variable
or secret values, and cannot run/trigger/enable before explicit human
approval of the import (then the normal enable path applies).
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ptos.core import ApiError, Context, Request  # noqa: E402
from ptos.modules import automation, backup, settings  # noqa: E402

IMPORT = "/api/automation/workflows/import"
APPROVE = "/api/automation/workflows/{id}/approve-import"


def call(method, pattern, ctx, params=None, body=None, query=None):
    handler = {(m, p): h for m, p, h in automation.routes()}[(method, pattern)]
    result = handler(Request(ctx, params or {}, query or {}, body or {}, b"", {}))
    return result if isinstance(result, tuple) else (200, result)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ptos-test-")
        self.ctx = Context(Path(self.tmp.name) / "data")
        automation.init(self.ctx)
        backup.init(self.ctx)
        settings.init(self.ctx)

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def make_workflow(self, **overrides):
        body = {"name": "wf", "steps": [{"action": "log_message",
                                         "params": {"message": "hello"}}]}
        body.update(overrides)
        status, wf = call("POST", "/api/automation/workflows", self.ctx, body=body)
        self.assertEqual(status, 201)
        return wf

    def workflows(self):
        _, out = call("GET", "/api/automation/workflows", self.ctx)
        return out["workflows"]

    def import_payload(self, payload):
        return call("POST", IMPORT, self.ctx, body=payload)

    def valid_payload(self, **overrides):
        payload = {
            "name": "imported one",
            "steps": [{"action": "log_message",
                       "params": {"message": "hi {{region}}"}}],
            "variable_keys": ["region"],
            "requires_approval": False,
            "enabled": True,
            "trigger_event": None,
        }
        payload.update(overrides)
        return payload


class RoundTrip(Base):
    def test_export_import_round_trip_values_stripped_disabled_needs_review(self):
        original = self.make_workflow(
            name="daily", trigger_event="daily.review", requires_approval=True,
            variables={"api_key": "SECRET-VALUE-1", "region": "eu"},
            steps=[{"action": "set_variable",
                    "params": {"key": "token", "value": "SECRET-VALUE-2"}},
                   {"action": "log_message", "params": {"message": "hi"}},
                   {"action": "wait_ms", "params": {"ms": 10}}])
        _, out = call("GET", "/api/automation/workflows/{id}/export", self.ctx,
                      params={"id": original["id"]})
        exported = out["workflow"]
        call("DELETE", "/api/automation/workflows/{id}", self.ctx,
             params={"id": original["id"]})

        # Paste/file path: raw JSON text, exactly as downloaded.
        status, result = self.import_payload({"json": json.dumps(exported)})
        self.assertEqual(status, 201)
        wf, report = result["workflow"], result["import_report"]
        self.assertEqual(wf["name"], "daily")  # no collision after delete
        self.assertFalse(report["name_collision"])
        self.assertFalse(wf["enabled"])
        self.assertEqual(wf["status"], "needs-review")
        self.assertTrue(wf["requires_approval"])
        self.assertEqual(wf["trigger_event"], "daily.review")
        # Structure equal to the export, values blank.
        self.assertEqual([s["action"] for s in wf["steps"]],
                         [s["action"] for s in exported["steps"]])
        self.assertEqual(wf["steps"][0]["params"], {"key": "token", "value": ""})
        self.assertEqual(wf["steps"][1]["params"], {"message": "hi"})
        self.assertEqual(wf["steps"][2]["params"], {"ms": 10})
        self.assertEqual(wf["variables"], {"api_key": "", "region": ""})
        self.assertNotIn("SECRET-VALUE", json.dumps(result))
        self.assertTrue(any("api_key" in item
                            for item in report["needs_reentry"]))

    def test_name_collision_gets_imported_suffix(self):
        self.make_workflow(name="daily")
        status, result = self.import_payload(
            {"workflow": self.valid_payload(name="daily")})
        self.assertEqual(status, 201)
        self.assertTrue(result["import_report"]["name_collision"])
        self.assertEqual(result["workflow"]["name"], "daily (imported)")
        _, result2 = self.import_payload(self.valid_payload(name="daily"))
        self.assertEqual(result2["workflow"]["name"], "daily (imported 2)")
        self.assertEqual(len(self.workflows()), 3)  # nothing overwritten


class Validation(Base):
    def test_invalid_and_shell_actions_rejected_all_problems_listed(self):
        payload = self.valid_payload(name="", steps=[
            {"action": "shell", "params": {"cmd": "id"}},
            {"action": "wait_ms", "params": {"ms": 99999}},
            {"action": "log_message", "params": {}},
        ])
        status, result = self.import_payload(payload)
        self.assertEqual(status, 400)
        self.assertFalse(result["imported"])
        self.assertGreaterEqual(len(result["problems"]), 4)  # name + 3 steps
        joined = " ".join(result["problems"])
        self.assertIn("shell", joined)
        self.assertIn("not allowed", joined)
        self.assertIn("wait_ms", joined)
        self.assertEqual(self.workflows(), [])  # never partially imported

    def test_unknown_trigger_rejected(self):
        for payload in (self.valid_payload(trigger_type="cron"),
                        self.valid_payload(trigger_event="bad event!"),
                        self.valid_payload(trigger_type="event",
                                           trigger_event=None)):
            status, result = self.import_payload(payload)
            self.assertEqual(status, 400, payload)
            self.assertTrue(any("trigger" in p for p in result["problems"]),
                            result["problems"])
        self.assertEqual(self.workflows(), [])

    def test_unknown_fields_and_caps_rejected(self):
        cases = [
            self.valid_payload(surprise=True),
            self.valid_payload(steps=[{"action": "wait_ms",
                                       "params": {"ms": 1}}] * 51),
            self.valid_payload(variable_keys=[f"k{i}" for i in range(101)]),
            self.valid_payload(name="x" * 121),
            {"workflows": [self.valid_payload()]},  # export-all: one at a time
        ]
        for payload in cases:
            status, result = self.import_payload(payload)
            self.assertEqual(status, 400, str(payload)[:80])
            self.assertTrue(result["problems"])
        status, result = self.import_payload(
            {"json": json.dumps(self.valid_payload(
                steps=[{"action": "log_message",
                        "params": {"message": "x" * 300000}}]))})
        self.assertEqual(status, 400)
        self.assertIn("cap", " ".join(result["problems"]))
        self.assertEqual(self.workflows(), [])

    def test_malformed_json_honest_400(self):
        for body in ({"json": "{not json"}, {"json": "[1,2]"},
                     {"json": ""}, {}, {"workflow": "nope"}):
            status, result = self.import_payload(body)
            self.assertEqual(status, 400, body)
            self.assertTrue(result["problems"], body)
            self.assertIn("nothing was imported", result["error"])
        self.assertEqual(self.workflows(), [])


class ValuesStripped(Base):
    def test_values_in_payload_stripped_and_reported(self):
        payload = self.valid_payload(
            variables={"api_key": "SECRET-A", "region": "eu"},
            steps=[
                {"action": "set_variable",
                 "params": {"key": "token", "value": "SECRET-B"}},
                {"action": "log_message",
                 "params": {"message": "key is password=hunter2 ok",
                            "api_key": "SECRET-C"}},
            ])
        status, result = self.import_payload(payload)
        self.assertEqual(status, 201)
        wf, report = result["workflow"], result["import_report"]
        blob = json.dumps(result)
        for secret in ("SECRET-A", "SECRET-B", "SECRET-C", "hunter2"):
            self.assertNotIn(secret, blob)
        self.assertEqual(wf["variables"], {"region": "", "api_key": ""})
        self.assertEqual(wf["steps"][0]["params"], {"key": "token", "value": ""})
        self.assertIn("[blanked", wf["steps"][1]["params"]["message"])
        self.assertNotIn("api_key", wf["steps"][1]["params"])
        # variables.api_key, variables.region, set_variable value,
        # secret param, secret in message.
        self.assertEqual(report["stripped_values"], 5)
        self.assertTrue(report["needs_reentry"])
        self.assertTrue(any("secret" in w for w in report["warnings"]))


class ApprovalGate(Base):
    def import_one(self, **overrides):
        status, result = self.import_payload(self.valid_payload(**overrides))
        self.assertEqual(status, 201)
        return result["workflow"]

    def test_cannot_run_trigger_or_enable_before_approval(self):
        wf = self.import_one(trigger_event="ping")
        # Manual run blocked and recorded.
        _, run = call("POST", "/api/automation/workflows/{id}/run", self.ctx,
                      params={"id": wf["id"]})
        self.assertEqual(run["status"], "blocked")
        self.assertIn("needs-review", run["reason"])
        # Triggered run blocked too.
        _, out = call("POST", "/api/automation/events", self.ctx,
                      body={"event": "ping"})
        self.assertEqual(out["triggered_runs"][0]["status"], "blocked")
        self.assertIn("needs-review", out["triggered_runs"][0]["reason"])
        # Enabling directly from needs-review refused.
        with self.assertRaises(ApiError) as cm:
            call("POST", "/api/automation/workflows/{id}", self.ctx,
                 params={"id": wf["id"]}, body={"enabled": True})
        self.assertEqual(cm.exception.status, 409)
        # Even flipping enabled in the DB cannot make it run.
        with self.ctx.write("automation") as conn:
            conn.execute("UPDATE workflows SET enabled=1 WHERE id=?",
                         (wf["id"],))
        _, run = call("POST", "/api/automation/workflows/{id}/run", self.ctx,
                      params={"id": wf["id"]})
        self.assertEqual(run["status"], "blocked")
        self.assertIn("needs-review", run["reason"])

    def test_approve_then_enable_then_run(self):
        wf = self.import_one()
        _, approved = call("POST", APPROVE, self.ctx, params={"id": wf["id"]})
        self.assertEqual(approved["workflow"]["status"], "disabled-approved")
        self.assertFalse(approved["workflow"]["enabled"])  # approval != enable
        _, run = call("POST", "/api/automation/workflows/{id}/run", self.ctx,
                      params={"id": wf["id"]})
        self.assertEqual(run["status"], "blocked")  # still disabled
        with self.assertRaises(ApiError) as cm:  # cannot approve twice
            call("POST", APPROVE, self.ctx, params={"id": wf["id"]})
        self.assertEqual(cm.exception.status, 409)
        # Existing enable path now works; fill the blanked variable first.
        _, updated = call("POST", "/api/automation/workflows/{id}", self.ctx,
                          params={"id": wf["id"]},
                          body={"enabled": True,
                                "variables": {"region": "eu"}})
        self.assertTrue(updated["enabled"])
        self.assertEqual(updated["status"], "active")
        _, run = call("POST", "/api/automation/workflows/{id}/run", self.ctx,
                      params={"id": wf["id"]})
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["step_results"][0]["output"]["message"], "hi eu")

    def test_approve_non_import_refused(self):
        wf = self.make_workflow()
        self.assertEqual(wf["status"], "active")
        with self.assertRaises(ApiError) as cm:
            call("POST", APPROVE, self.ctx, params={"id": wf["id"]})
        self.assertEqual(cm.exception.status, 409)


if __name__ == "__main__":
    unittest.main()
