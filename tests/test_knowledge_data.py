"""Knowledge Engine + Data Extraction tests: direct handlers, temp dirs."""
import csv
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _load_module(name):
    """Import ptos.modules.<name> without executing the registry __init__
    (other streams may not have landed yet)."""
    import importlib
    try:
        return importlib.import_module(f"ptos.modules.{name}")
    except ImportError:
        import ptos
        pkg = types.ModuleType("ptos.modules")
        pkg.__path__ = [str(Path(ptos.__file__).parent / "modules")]
        sys.modules["ptos.modules"] = pkg
        try:
            return importlib.import_module(f"ptos.modules.{name}")
        finally:
            if sys.modules.get("ptos.modules") is pkg:
                del sys.modules["ptos.modules"]


knowledge = _load_module("knowledge")
data_extraction = _load_module("data_extraction")
from ptos.core import ApiError, Context, Request  # noqa: E402


class HandlerCase(unittest.TestCase):
    module = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        self.module.init(self.ctx)
        self.handlers = {(m, p): fn for m, p, fn in self.module.routes()}

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def call(self, method, pattern, params=None, query=None, body=None):
        req = Request(self.ctx, params or {}, query or {}, body or {}, b"", {})
        result = self.handlers[(method, pattern)](req)
        if isinstance(result, tuple):
            return result
        return 200, result


class KnowledgeTest(HandlerCase):
    module = knowledge

    def make_collection(self, name):
        status, col = self.call("POST", "/api/knowledge/collections", body={"name": name})
        self.assertEqual(status, 201)
        return col

    def add_note(self, col_id, title, body, source="", **extra):
        payload = {"collection_id": col_id, "title": title, "body": body, "source": source}
        payload.update(extra)
        status, note = self.call("POST", "/api/knowledge/notes", body=payload)
        self.assertEqual(status, 201)
        return note

    def approve(self, note_id):
        _, note = self.call("POST", "/api/knowledge/notes/{id}/approve",
                            params={"id": note_id})
        self.assertEqual(note["status"], "approved")
        return note

    def ask(self, col_id, query):
        _, res = self.call("POST", "/api/knowledge/ask",
                           body={"collection_id": col_id, "query": query})
        return res

    def test_notes_default_pending_even_if_payload_claims_approved(self):
        col = self.make_collection("Physiology")
        note = self.add_note(col["id"], "N1", "The heart pumps blood.",
                             status="approved", allow_outside=True)
        self.assertEqual(note["status"], "pending")

    def test_pending_notes_not_asked_until_approved(self):
        col = self.make_collection("Physiology")
        note = self.add_note(col["id"], "Heart", "The heart pumps blood through arteries.")
        res = self.ask(col["id"], "what pumps blood")
        self.assertFalse(res["found"])
        self.assertEqual(res["sentences"], [])
        self.assertEqual(res["answer"], "")
        self.assertIsNotNone(res["message"])
        self.approve(note["id"])
        res = self.ask(col["id"], "what pumps blood")
        self.assertTrue(res["found"])
        self.assertIn("heart pumps blood", res["answer"])
        self.assertEqual(res["citations"][0]["note_id"], note["id"])

    def test_scope_isolation_search_and_ask(self):
        a = self.make_collection("Scope A")
        b = self.make_collection("Scope B")
        note_a = self.add_note(a["id"], "A note", "Zebra stripes are unique patterns.")
        note_b = self.add_note(b["id"], "B note", "Zebra crossings help pedestrians.")
        self.approve(note_a["id"])
        self.approve(note_b["id"])

        _, res = self.call("GET", "/api/knowledge/notes",
                           query={"collection_id": a["id"], "q": "zebra"})
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["notes"][0]["id"], note_a["id"])

        res = self.ask(a["id"], "zebra")
        self.assertTrue(res["found"])
        self.assertTrue(all(s["note_id"] == note_a["id"] for s in res["sentences"]))
        self.assertNotIn("crossings", res["answer"])

        res = self.ask(b["id"], "stripes patterns")
        self.assertFalse(res["found"])  # that sentence lives only in scope A

    def test_ask_no_match_honest_empty_and_citations(self):
        col = self.make_collection("Biochem")
        note = self.add_note(col["id"], "Enzymes",
                             "Amylase breaks down starch. Lipase breaks down fats.",
                             source="Lecture 3")
        self.approve(note["id"])
        res = self.ask(col["id"], "quantum entanglement")
        self.assertFalse(res["found"])
        self.assertEqual(res["citations"], [])
        res = self.ask(col["id"], "starch")
        self.assertTrue(res["found"])
        self.assertEqual(res["sentences"][0]["source"], "Lecture 3")
        self.assertIn("Amylase", res["answer"])
        self.assertNotIn("Lipase", res["answer"])

    def test_import_pending_and_partial_errors(self):
        col = self.make_collection("Imports")
        _, res = self.call("POST", "/api/knowledge/import", body={
            "collection_id": col["id"],
            "notes": [
                {"title": "Good", "body": "Valid body text."},
                {"title": "Bad"},  # missing body
                {"title": "Also good", "body": "More valid text.", "status": "approved"},
            ],
        })
        self.assertEqual(res["imported"], 2)
        self.assertEqual(res["skipped"], 1)
        self.assertEqual(res["status"], "pending")
        _, listing = self.call("GET", "/api/knowledge/notes",
                               query={"collection_id": col["id"], "status": "approved"})
        self.assertEqual(listing["count"], 0)

    def test_collection_crud_and_errors(self):
        col = self.make_collection("Anatomy")
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/knowledge/collections", body={"name": "anatomy"})
        self.assertEqual(cm.exception.status, 409)
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/knowledge/notes",
                      body={"collection_id": "nope", "title": "T", "body": "B"})
        self.assertEqual(cm.exception.status, 404)
        note = self.add_note(col["id"], "Bones", "The femur is the longest bone.")
        _, rejected = self.call("POST", "/api/knowledge/notes/{id}/reject",
                                params={"id": note["id"]})
        self.assertEqual(rejected["status"], "rejected")
        self.assertFalse(self.ask(col["id"], "femur longest")["found"])
        _, out = self.call("DELETE", "/api/knowledge/collections/{id}",
                           params={"id": col["id"]})
        self.assertTrue(out["deleted"])
        with self.assertRaises(ApiError):
            self.call("GET", "/api/knowledge/notes/{id}", params={"id": note["id"]})


class DataExtractionTest(HandlerCase):
    module = data_extraction

    def make_dataset(self, name="Patients"):
        status, ds = self.call("POST", "/api/data/datasets", body={"name": name})
        self.assertEqual(status, 201)
        return ds

    def import_records(self, ds_id, **payload):
        return self.call("POST", "/api/data/datasets/{id}/import",
                         params={"id": ds_id}, body=payload)

    def list_records(self, ds_id, status=None):
        query = {"status": status} if status else {}
        _, res = self.call("GET", "/api/data/datasets/{id}/records",
                           params={"id": ds_id}, query=query)
        return res

    def test_import_json_pending_default_never_auto_approved(self):
        ds = self.make_dataset()
        _, res = self.import_records(ds["id"], records=[
            {"name": "A", "age": 30, "status": "approved"},
            {"name": "B", "age": 41},
            "not-an-object",
        ])
        self.assertEqual(res["imported"], 2)
        self.assertEqual(res["skipped"], 1)
        self.assertEqual(res["status"], "pending")
        self.assertEqual(self.list_records(ds["id"], "pending")["count"], 2)
        self.assertEqual(self.list_records(ds["id"], "approved")["count"], 0)

    def test_import_csv_and_json_text(self):
        ds = self.make_dataset()
        _, res = self.import_records(ds["id"], csv_text="name,age\nA,30\nB,41\n\n")
        self.assertEqual(res["imported"], 2)
        recs = self.list_records(ds["id"])["records"]
        self.assertEqual(recs[0]["data"], {"name": "A", "age": "30"})
        self.assertTrue(all(r["status"] == "pending" for r in recs))

        _, res = self.import_records(ds["id"], json_text='[{"x": 1}]')
        self.assertEqual(res["imported"], 1)
        with self.assertRaises(ApiError) as cm:
            self.import_records(ds["id"], json_text="{broken")
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(ApiError):
            self.import_records(ds["id"], csv_text="")

    def test_approve_reject_delete_record(self):
        ds = self.make_dataset()
        self.import_records(ds["id"], records=[{"n": 1}, {"n": 2}])
        recs = self.list_records(ds["id"])["records"]
        _, approved = self.call("POST", "/api/data/records/{id}/approve",
                                params={"id": recs[0]["id"]})
        self.assertEqual(approved["status"], "approved")
        _, rejected = self.call("POST", "/api/data/records/{id}/reject",
                                params={"id": recs[1]["id"]})
        self.assertEqual(rejected["status"], "rejected")
        _, out = self.call("DELETE", "/api/data/records/{id}",
                           params={"id": recs[1]["id"]})
        self.assertTrue(out["deleted"])
        with self.assertRaises(ApiError):
            self.call("POST", "/api/data/records/{id}/approve",
                      params={"id": recs[1]["id"]})

    def test_csv_export_formula_guard_variants(self):
        ds = self.make_dataset("Guarded")
        dangerous = [
            "=2+2", "+SUM(A1:A9)", "-2+3", "@SUM(1+1)", "|calc",
            " =2+2", "  +cmd", "\t=2+2", "\r=2+2", " |pipe",
        ]
        records = [{"v": v, "n": i} for i, v in enumerate(dangerous)]
        records.append({"v": "safe text", "n": -5})  # numeric negative stays numeric
        self.import_records(ds["id"], records=records)
        for rec in self.list_records(ds["id"])["records"]:
            self.call("POST", "/api/data/records/{id}/approve", params={"id": rec["id"]})

        _, out = self.call("GET", "/api/data/datasets/{id}/export",
                           params={"id": ds["id"]}, query={"format": "csv"})
        self.assertEqual(out["filename"], "Guarded.csv")
        self.assertEqual(out["count"], len(records))
        rows = list(csv.reader(io.StringIO(out["content"])))
        self.assertEqual(rows[0], ["v", "n"])
        for row, original in zip(rows[1:], dangerous):
            self.assertEqual(row[0], "'" + original, f"unguarded cell: {original!r}")
        self.assertEqual(rows[-1], ["safe text", "-5"])

    def test_csv_export_defaults_to_approved_only(self):
        ds = self.make_dataset()
        self.import_records(ds["id"], records=[{"v": "pending-one"}])
        _, out = self.call("GET", "/api/data/datasets/{id}/export",
                           params={"id": ds["id"]}, query={"format": "csv"})
        self.assertEqual(out["count"], 0)
        self.assertEqual(out["content"], "")
        _, out = self.call("GET", "/api/data/datasets/{id}/export",
                           params={"id": ds["id"]},
                           query={"format": "csv", "status": "all"})
        self.assertEqual(out["count"], 1)
        self.assertIn("pending-one", out["content"])

    def test_extract_found_and_not_found(self):
        _, res = self.call("POST", "/api/data/extract", body={
            "text": "Patient: Ahmed, age 34, email ahmed@example.com",
            "fields": [
                {"name": "age", "pattern": r"age (\d+)"},
                {"name": "email", "pattern": r"[\w.]+@[\w.]+"},
                {"name": "phone", "pattern": r"phone: (\d+)"},
            ],
        })
        self.assertEqual(res["values"]["age"], "34")
        self.assertEqual(res["values"]["email"], "ahmed@example.com")
        self.assertIsNone(res["values"]["phone"])
        self.assertEqual(res["missing"], ["phone"])
        self.assertEqual(res["found_count"], 2)
        by_name = {r["name"]: r for r in res["results"]}
        self.assertTrue(by_name["age"]["found"])
        self.assertFalse(by_name["phone"]["found"])

    def test_extract_regex_safety_rejections(self):
        bad_patterns = [r"(a+)+$", r"(.*)*", r"(\w+\s?)*$", r"((a)+)+", r"(a+){2,}"]
        for pattern in bad_patterns:
            with self.assertRaises(ApiError, msg=pattern) as cm:
                self.call("POST", "/api/data/extract", body={
                    "text": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaab",
                    "fields": [{"name": "x", "pattern": pattern}],
                })
            self.assertEqual(cm.exception.status, 400, pattern)
            self.assertIn("nested quantifiers", cm.exception.message)
        # Backreferences and invalid regex are rejected too.
        for pattern in [r"(\w+) \1", r"([unclosed"]:
            with self.assertRaises(ApiError, msg=pattern) as cm:
                self.call("POST", "/api/data/extract", body={
                    "text": "hello hello",
                    "fields": [{"name": "x", "pattern": pattern}],
                })
            self.assertEqual(cm.exception.status, 400, pattern)
        # Caps: pattern length and text length.
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/data/extract", body={
                "text": "x", "fields": [{"name": "x", "pattern": "a" * 501}],
            })
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/data/extract", body={
                "text": "x" * 100_001, "fields": [{"name": "x", "pattern": "x"}],
            })
        self.assertEqual(cm.exception.status, 413)

    def test_dataset_errors(self):
        ds = self.make_dataset()
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/data/datasets", body={"name": "patients"})
        self.assertEqual(cm.exception.status, 409)
        with self.assertRaises(ApiError) as cm:
            self.list_records("missing-id")
        self.assertEqual(cm.exception.status, 404)
        _, out = self.call("DELETE", "/api/data/datasets/{id}", params={"id": ds["id"]})
        self.assertTrue(out["deleted"])


if __name__ == "__main__":
    unittest.main()
