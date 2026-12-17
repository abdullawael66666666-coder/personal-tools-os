"""Automation loop/approval/export safety, backup allowlist/quarantine,
settings allowlist. All restore work happens in temp data dirs only."""
import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ptos.core import ApiError, Context, Request  # noqa: E402
from ptos.modules import automation, backup, settings  # noqa: E402


def call(module, method, pattern, ctx, params=None, body=None, query=None):
    handler = {(m, p): h for m, p, h in module.routes()}[(method, pattern)]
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
        status, wf = call(automation, "POST", "/api/automation/workflows",
                          self.ctx, body=body)
        self.assertEqual(status, 201)
        return wf

    def runs(self, **query):
        _, out = call(automation, "GET", "/api/automation/runs", self.ctx, query=query)
        return out["runs"]


class AutomationSafety(Base):
    def test_unknown_and_shell_actions_rejected_at_save(self):
        for action in ("shell", "run_command", "exec", "python", "http_request"):
            with self.assertRaises(ApiError) as cm:
                call(automation, "POST", "/api/automation/workflows", self.ctx,
                     body={"name": "evil",
                           "steps": [{"action": action, "params": {"cmd": "id"}}]})
            self.assertEqual(cm.exception.status, 400, action)
        _, out = call(automation, "GET", "/api/automation/workflows", self.ctx)
        self.assertEqual(out["workflows"], [])

    def test_wait_ms_cap_validated(self):
        with self.assertRaises(ApiError):
            self.make_workflow(steps=[{"action": "wait_ms", "params": {"ms": 5001}}])

    def test_self_trigger_blocked_and_recorded(self):
        wf = self.make_workflow(
            name="loopy", trigger_event="ping",
            steps=[{"action": "emit_event", "params": {"event": "ping"}}])
        status, run = call(automation, "POST",
                           "/api/automation/workflows/{id}/run", self.ctx,
                           params={"id": wf["id"]})
        self.assertEqual(run["status"], "completed")  # the manual run itself
        blocked = [r for r in self.runs() if r["status"] == "blocked"]
        self.assertEqual(len(blocked), 1)
        self.assertIn("cannot trigger itself", blocked[0]["reason"])
        self.assertEqual(blocked[0]["workflow_id"], wf["id"])

    def test_chain_depth_max_three(self):
        # A(depth1) -> B(2) -> C(3) -> D(4 blocked)
        specs = [("A", "go", "b"), ("B", "b", "c"), ("C", "c", "d"),
                 ("D", "d", None)]
        ids = {}
        for name, trigger, emits in specs:
            steps = ([{"action": "emit_event", "params": {"event": emits}}]
                     if emits else [{"action": "log_message",
                                     "params": {"message": "end"}}])
            ids[name] = self.make_workflow(name=name, trigger_event=trigger,
                                           steps=steps)["id"]
        call(automation, "POST", "/api/automation/events", self.ctx,
             body={"event": "go"})
        by_name = {}
        for run in self.runs():
            by_name.setdefault(run["workflow_name"], []).append(run)
        self.assertEqual(by_name["A"][0]["status"], "completed")
        self.assertEqual(by_name["A"][0]["depth"], 1)
        self.assertEqual(by_name["C"][0]["status"], "completed")
        self.assertEqual(by_name["C"][0]["depth"], 3)
        self.assertEqual(by_name["D"][0]["status"], "blocked")
        self.assertEqual(by_name["D"][0]["depth"], 4)
        self.assertIn("depth", by_name["D"][0]["reason"])

    def test_indirect_loop_blocked(self):
        self.make_workflow(name="A", trigger_event="a",
                           steps=[{"action": "emit_event", "params": {"event": "b"}}])
        self.make_workflow(name="B", trigger_event="b",
                           steps=[{"action": "emit_event", "params": {"event": "a"}}])
        call(automation, "POST", "/api/automation/events", self.ctx, body={"event": "a"})
        blocked = [r for r in self.runs() if r["status"] == "blocked"]
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0]["workflow_name"], "A")

    def test_hourly_cap_blocks_and_records(self):
        self.ctx.set_setting("automation_hourly_cap", 2)
        wf = self.make_workflow()
        for _ in range(2):
            _, run = call(automation, "POST", "/api/automation/workflows/{id}/run",
                          self.ctx, params={"id": wf["id"]})
            self.assertEqual(run["status"], "completed")
        _, run = call(automation, "POST", "/api/automation/workflows/{id}/run",
                      self.ctx, params={"id": wf["id"]})
        self.assertEqual(run["status"], "blocked")
        self.assertIn("Hourly run cap", run["reason"])

    def test_approval_gate_blocks_execution_until_approved(self):
        wf = self.make_workflow(
            requires_approval=True,
            steps=[{"action": "set_variable",
                    "params": {"key": "done", "value": "yes"}}])
        _, run = call(automation, "POST", "/api/automation/workflows/{id}/run",
                      self.ctx, params={"id": wf["id"]})
        self.assertEqual(run["status"], "pending_approval")
        self.assertEqual(run["step_results"], [])
        _, current = call(automation, "GET", "/api/automation/workflows/{id}",
                          self.ctx, params={"id": wf["id"]})
        self.assertNotIn("done", current["variables"])  # nothing executed
        _, approved = call(automation, "POST", "/api/automation/runs/{id}/approve",
                           self.ctx, params={"id": run["id"]})
        self.assertEqual(approved["status"], "completed")
        _, current = call(automation, "GET", "/api/automation/workflows/{id}",
                          self.ctx, params={"id": wf["id"]})
        self.assertEqual(current["variables"]["done"], "yes")

    def test_reject_path_executes_nothing(self):
        wf = self.make_workflow(requires_approval=True)
        _, run = call(automation, "POST", "/api/automation/workflows/{id}/run",
                      self.ctx, params={"id": wf["id"]})
        _, rejected = call(automation, "POST", "/api/automation/runs/{id}/reject",
                           self.ctx, params={"id": run["id"]})
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["step_results"], [])
        with self.assertRaises(ApiError):  # cannot approve a rejected run
            call(automation, "POST", "/api/automation/runs/{id}/approve",
                 self.ctx, params={"id": run["id"]})

    def test_export_strips_variable_values(self):
        wf = self.make_workflow(
            variables={"api_key": "SECRET-VALUE-1"},
            steps=[{"action": "set_variable",
                    "params": {"key": "token", "value": "SECRET-VALUE-2"}},
                   {"action": "log_message", "params": {"message": "hi"}}])
        _, out = call(automation, "GET", "/api/automation/workflows/{id}/export",
                      self.ctx, params={"id": wf["id"]})
        blob = json.dumps(out)
        self.assertNotIn("SECRET-VALUE-1", blob)
        self.assertNotIn("SECRET-VALUE-2", blob)
        self.assertEqual(out["workflow"]["variable_keys"], ["api_key"])
        self.assertEqual(out["workflow"]["steps"][0]["params"], {"key": "token"})

    def test_partial_failure_reported_honestly(self):
        wf = self.make_workflow(steps=[
            {"action": "log_message", "params": {"message": "first ok"}},
            {"action": "log_message", "params": {"message": "{{missing}}"}},
            {"action": "log_message", "params": {"message": "never reached"}},
        ])
        _, run = call(automation, "POST", "/api/automation/workflows/{id}/run",
                      self.ctx, params={"id": wf["id"]})
        self.assertEqual(run["status"], "failed")
        self.assertEqual([s["status"] for s in run["step_results"]],
                         ["ok", "failed", "skipped"])
        self.assertIn("missing", run["error"])

    def test_disabled_workflow_run_blocked(self):
        wf = self.make_workflow(enabled=False)
        _, run = call(automation, "POST", "/api/automation/workflows/{id}/run",
                      self.ctx, params={"id": wf["id"]})
        self.assertEqual(run["status"], "blocked")
        self.assertIn("disabled", run["reason"])


class BackupRestore(Base):
    def craft_zip(self, backup_id, entries, manifest_files=None):
        """entries: {name: bytes}; manifest auto-built from manifest_files."""
        if manifest_files is None:
            manifest_files = [n for n in entries if n.endswith(".db")]
        manifest = {"created": "2026-01-01T00:00:00+00:00", "app_version": "1.0.0",
                    "files": [{"name": n,
                               "sha256": hashlib.sha256(entries[n]).hexdigest(),
                               "bytes": len(entries[n])} for n in manifest_files]}
        path = self.ctx.data_dir / "backups" / f"{backup_id}.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
            for name, data in entries.items():
                zf.writestr(name, data)
        return path

    def test_create_backup_manifest_and_no_sidecars(self):
        self.make_workflow()
        # Force WAL content, then back up: archive must hold only .db + manifest.
        status, created = call(backup, "POST", "/api/backup", self.ctx)
        self.assertEqual(status, 201)
        names = {f["name"] for f in created["files"]}
        self.assertIn("automation.db", names)
        self.assertTrue(all(n.endswith(".db") for n in names))
        with zipfile.ZipFile(self.ctx.data_dir / "backups" / created["file"]) as zf:
            entries = zf.namelist()
            manifest = json.loads(zf.read("manifest.json"))
        self.assertEqual(set(entries), {"manifest.json"} | names)
        for entry in manifest["files"]:
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
        _, listing = call(backup, "GET", "/api/backup", self.ctx)
        self.assertTrue(listing["backups"][0]["valid"])
        self.assertIsNone(listing["restore_journal"])

    def test_allowlist_rejects_wal_extra_traversal_tmp(self):
        real_db = (self.ctx.data_dir / "automation.db").read_bytes()
        cases = {
            "evil-wal": {"automation.db": real_db, "automation.db-wal": b"x"},
            "evil-journal": {"automation.db": real_db, "automation.db-journal": b"x"},
            "evil-extra": {"automation.db": real_db, "notes.txt": b"x"},
            "evil-traversal": {"automation.db": real_db, "../evil.db": b"x"},
            "evil-tmp": {"automation.db": real_db, "scratch.tmp": b"x"},
            "evil-nested": {"automation.db": real_db, "sub/core.db": b"x"},
        }
        for backup_id, entries in cases.items():
            self.craft_zip(backup_id, entries, manifest_files=["automation.db"])
            status, preview = call(backup, "POST", "/api/backup/{id}/preview",
                                   self.ctx, params={"id": backup_id})
            self.assertEqual(status, 400, backup_id)
            self.assertFalse(preview["valid"])
            self.assertTrue(preview["reasons"], backup_id)
            with self.assertRaises(ApiError) as cm:
                call(backup, "POST", "/api/backup/{id}/restore", self.ctx,
                     params={"id": backup_id}, body={"confirm": True})
            self.assertEqual(cm.exception.status, 400, backup_id)

    def test_checksum_mismatch_rejected(self):
        _, created = call(backup, "POST", "/api/backup", self.ctx)
        path = self.ctx.data_dir / "backups" / created["file"]
        with zipfile.ZipFile(path) as zf:
            contents = {n: zf.read(n) for n in zf.namelist()}
        tampered = bytearray(contents["automation.db"])
        tampered[-1] ^= 0xFF
        contents["automation.db"] = bytes(tampered)  # manifest now lies
        with zipfile.ZipFile(path, "w") as zf:
            for name, data in contents.items():
                zf.writestr(name, data)
        status, preview = call(backup, "POST", "/api/backup/{id}/preview",
                               self.ctx, params={"id": created["id"]})
        self.assertEqual(status, 400)
        self.assertTrue(any("checksum" in r for r in preview["reasons"]))
        with self.assertRaises(ApiError):
            call(backup, "POST", "/api/backup/{id}/restore", self.ctx,
                 params={"id": created["id"]}, body={"confirm": True})

    def test_restore_requires_confirm(self):
        _, created = call(backup, "POST", "/api/backup", self.ctx)
        with self.assertRaises(ApiError) as cm:
            call(backup, "POST", "/api/backup/{id}/restore", self.ctx,
                 params={"id": created["id"]}, body={})
        self.assertEqual(cm.exception.status, 400)

    def test_restore_quarantines_automations_and_parks_runs(self):
        wf = self.make_workflow(name="armed", requires_approval=True)
        _, pending = call(automation, "POST", "/api/automation/workflows/{id}/run",
                          self.ctx, params={"id": wf["id"]})
        self.assertEqual(pending["status"], "pending_approval")
        # A queued run as an older/crashed state might contain.
        with self.ctx.write("automation") as conn:
            conn.execute(
                "INSERT INTO runs(id,workflow_id,workflow_name,status,created)"
                " VALUES('queued-run',?,?,'queued','2026-01-01T00:00:00+00:00')",
                (wf["id"], "armed"))
        _, created = call(backup, "POST", "/api/backup", self.ctx)

        status, preview = call(backup, "POST", "/api/backup/{id}/preview",
                               self.ctx, params={"id": created["id"]})
        self.assertEqual(status, 200)
        self.assertEqual(preview["quarantine"]["workflows_to_disable"], 1)
        self.assertEqual(preview["quarantine"]["runs_to_park"], 2)
        self.assertEqual(preview["quarantine"]["pending_approvals_to_clear"], 1)

        # Mutate live state after backup; restore must bring back + quarantine.
        self.make_workflow(name="added-later")
        _, report = call(backup, "POST", "/api/backup/{id}/restore", self.ctx,
                         params={"id": created["id"]}, body={"confirm": True})
        self.assertTrue(report["restored"])
        self.assertEqual(report["quarantine"]["workflows_disabled"], 1)
        self.assertEqual(report["quarantine"]["runs_parked_needs_review"], 2)
        self.assertEqual(report["quarantine"]["pending_approvals_cleared"], 1)
        self.assertTrue((self.ctx.data_dir / report["pre_restore_copies"]).is_dir())
        self.assertFalse((self.ctx.data_dir / "restore-journal.json").exists())

        _, out = call(automation, "GET", "/api/automation/workflows", self.ctx)
        self.assertEqual([w["name"] for w in out["workflows"]], ["armed"])
        self.assertFalse(out["workflows"][0]["enabled"])  # quarantined
        statuses = {r["id"]: r["status"] for r in self.runs()}
        self.assertEqual(statuses[pending["id"]], "needs_review")
        self.assertEqual(statuses["queued-run"], "needs_review")
        _, approvals = call(automation, "GET", "/api/automation/approvals", self.ctx)
        self.assertEqual(approvals["pending_approvals"], [])

    def test_crash_journal_rolls_back_on_init(self):
        wf = self.make_workflow(name="before")
        _, created = call(backup, "POST", "/api/backup", self.ctx)
        # Simulate: pre-restore copies taken, swap half-done, process died.
        pre_dir = self.ctx.data_dir / "pre-restore" / "sim-crash"
        pre_dir.mkdir(parents=True)
        backup._checkpoint(self.ctx, self.ctx.data_dir / "automation.db")
        (pre_dir / "automation.db").write_bytes(
            (self.ctx.data_dir / "automation.db").read_bytes())
        with self.ctx.write("automation") as conn:  # half-swapped damage
            conn.execute("DELETE FROM workflows")
        journal = {"backup_id": created["id"], "phase": "swapping",
                   "files": ["automation.db"], "pre_restore_id": "sim-crash",
                   "absent_before": []}
        (self.ctx.data_dir / "restore-journal.json").write_text(json.dumps(journal))
        backup.init(self.ctx)  # next startup detects + recovers
        _, out = call(automation, "GET", "/api/automation/workflows", self.ctx)
        self.assertEqual([w["name"] for w in out["workflows"]], ["before"])
        _, listing = call(backup, "GET", "/api/backup", self.ctx)
        self.assertIsNone(listing["restore_journal"])
        self.assertEqual(listing["last_restore_status"]["state"], "rolled_back")

    def test_create_backup_action_step(self):
        wf = self.make_workflow(steps=[{"action": "create_backup", "params": {}}])
        _, run = call(automation, "POST", "/api/automation/workflows/{id}/run",
                      self.ctx, params={"id": wf["id"]})
        self.assertEqual(run["status"], "completed")
        self.assertTrue(run["step_results"][0]["output"]["backup_id"])
        _, listing = call(backup, "GET", "/api/backup", self.ctx)
        self.assertEqual(len(listing["backups"]), 1)


class SettingsRules(Base):
    def test_allowlist_and_no_partial_write(self):
        with self.assertRaises(ApiError) as cm:
            call(settings, "PUT", "/api/settings", self.ctx,
                 body={"theme": "dark", "shell_command": "id"})
        self.assertEqual(cm.exception.status, 400)
        _, out = call(settings, "GET", "/api/settings", self.ctx)
        self.assertEqual(out["settings"]["theme"], "system")  # not partially applied

    def test_llamacpp_url_loopback_only(self):
        for bad in ("http://example.com:8080", "http://192.168.1.5:8080",
                    "https://10.0.0.2", "ftp://127.0.0.1", "http://user:pw@127.0.0.1"):
            with self.assertRaises(ApiError, msg=bad):
                call(settings, "PUT", "/api/settings", self.ctx,
                     body={"llamacpp_url": bad})
        for good in ("http://127.0.0.1:8080", "http://localhost:11434",
                     "http://[::1]:8080", ""):
            _, out = call(settings, "PUT", "/api/settings", self.ctx,
                          body={"llamacpp_url": good})
            self.assertEqual(out["settings"]["llamacpp_url"], good)

    def test_value_validation(self):
        bad_bodies = [{"theme": "neon"}, {"language": "fr"},
                      {"automation_hourly_cap": 0}, {"automation_hourly_cap": True},
                      {"model_ram_gb": -1}, {"model_ram_gb": "lots"},
                      {"model_label": "x" * 201}]
        for body in bad_bodies:
            with self.assertRaises(ApiError, msg=str(body)):
                call(settings, "PUT", "/api/settings", self.ctx, body=body)
        _, out = call(settings, "PUT", "/api/settings", self.ctx,
                      body={"theme": "dark", "language": "ar",
                            "automation_hourly_cap": 5, "model_ram_gb": 4.5,
                            "model_label": "Qwen 3.5 4B"})
        self.assertEqual(out["settings"]["automation_hourly_cap"], 5)
        self.assertEqual(out["settings"]["model_ram_gb"], 4.5)

    def test_resources_honest_shape(self):
        self.make_workflow()
        _, out = call(settings, "GET", "/api/settings/resources", self.ctx)
        self.assertIn("automation", {d["name"] for d in out["databases"]})
        self.assertGreater(out["total_db_bytes"], 0)
        self.assertFalse(out["heavy_job_running"])
        # RAM is either real numbers or honest nulls — never invented.
        if out["ram_total_bytes"] is not None:
            self.assertGreater(out["ram_total_bytes"], 0)
            self.assertIsNotNone(out["ram_source"])


if __name__ == "__main__":
    unittest.main()
