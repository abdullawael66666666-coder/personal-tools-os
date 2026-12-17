"""Medical Study Studio tests. Direct handler calls through the module's own
route table (the full registry may not exist yet while other streams build).
"""
import re
import tempfile
import unittest
from pathlib import Path

from ptos.core import ApiError, Context, Request

try:
    from ptos.modules import medical
except ImportError:
    # Registry imports every stream's module; while sibling modules are
    # still landing, load medical.py directly without ptos.modules.__init__.
    import importlib.util
    import sys
    _path = Path(__file__).resolve().parent.parent / "ptos" / "modules" / "medical.py"
    _spec = importlib.util.spec_from_file_location(
        "ptos.modules.medical", _path, submodule_search_locations=[])
    medical = importlib.util.module_from_spec(_spec)
    medical.__package__ = "ptos.modules"
    sys.modules["ptos.modules.medical"] = medical
    _spec.loader.exec_module(medical)


class Client:
    """Minimal router mimic: matches medical.routes() patterns like server.py."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.routes = []
        for method, pattern, handler in medical.routes():
            names = re.findall(r"\{(\w+)\}", pattern)
            regex = re.compile("^" + re.sub(r"\{\w+\}", r"([^/]+)", pattern) + "$")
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

    def delete(self, path):
        return self.call("DELETE", path)


def question(i, correct=0, topic="cardio"):
    return {"stem": f"Question {i}: which is correct?",
            "options": [f"right-{i}", f"wrong-a-{i}", f"wrong-b-{i}"],
            "correct_index": correct,
            "explanation": f"Because right-{i}.", "topic": topic}


class MedicalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.ctx = Context(self.data_dir)
        medical.init(self.ctx)
        self.api = Client(self.ctx)

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def make_lecture(self, title="ECG basics"):
        status, body = self.api.post("/api/medical/lectures",
                                     {"title": title, "subject": "Cardiology"})
        self.assertEqual(status, 201)
        return body["lecture"]

    # -- lectures / sources / marks --------------------------------------

    def test_lecture_crud_and_counts(self):
        lec = self.make_lecture()
        status, body = self.api.get("/api/medical/lectures")
        self.assertEqual([l["id"] for l in body["lectures"]], [lec["id"]])
        status, body = self.api.post(f"/api/medical/lectures/{lec['id']}",
                                     {"title": "ECG advanced"})
        self.assertEqual(body["lecture"]["title"], "ECG advanced")
        status, body = self.api.delete(f"/api/medical/lectures/{lec['id']}")
        self.assertTrue(body["deleted"])
        with self.assertRaises(ApiError) as cm:
            self.api.get(f"/api/medical/lectures/{lec['id']}")
        self.assertEqual(cm.exception.status, 404)

    def test_attach_source_persists_immediately_across_reopen(self):
        lec = self.make_lecture()
        status, body = self.api.post(
            f"/api/medical/lectures/{lec['id']}/sources",
            {"title": "Handout", "text": "The SA node is the pacemaker."})
        self.assertEqual(status, 201)
        self.assertTrue(body["persisted"])
        # No "save lecture" step: a brand-new Context on the same data dir
        # (simulating app restart) must already see the association.
        ctx2 = Context(self.data_dir)
        try:
            medical.init(ctx2)
            api2 = Client(ctx2)
            _, listing = api2.get(f"/api/medical/lectures/{lec['id']}/sources")
            self.assertEqual(len(listing["sources"]), 1)
            self.assertEqual(listing["sources"][0]["title"], "Handout")
            _, lecture = api2.get(f"/api/medical/lectures/{lec['id']}")
            self.assertEqual(lecture["lecture"]["source_count"], 1)
        finally:
            ctx2.close()

    def test_attach_document_id_only_and_detach(self):
        lec = self.make_lecture()
        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/sources",
                                {"document_id": "doc-123"})
        sid = body["source"]["id"]
        self.assertEqual(body["source"]["document_id"], "doc-123")
        _, body = self.api.delete(
            f"/api/medical/lectures/{lec['id']}/sources/{sid}")
        self.assertTrue(body["detached"])
        _, listing = self.api.get(f"/api/medical/lectures/{lec['id']}/sources")
        self.assertEqual(listing["sources"], [])
        with self.assertRaises(ApiError):  # empty attach is an honest error
            self.api.post(f"/api/medical/lectures/{lec['id']}/sources", {})

    def test_marks_crud_lite(self):
        lec = self.make_lecture()
        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/marks",
                                {"title": "Heart block", "kind": "exam_point",
                                 "note": "Mobitz II -> pacing"})
        mid = body["mark"]["id"]
        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/marks/{mid}",
                                {"note": "updated"})
        self.assertEqual(body["mark"]["note"], "updated")
        with self.assertRaises(ApiError):
            self.api.post(f"/api/medical/lectures/{lec['id']}/marks",
                          {"title": "x", "kind": "bogus"})
        self.api.delete(f"/api/medical/lectures/{lec['id']}/marks/{mid}")
        _, listing = self.api.get(f"/api/medical/lectures/{lec['id']}/marks")
        self.assertEqual(listing["marks"], [])

    # -- source-only explain ----------------------------------------------

    def test_explain_match_cites_source_and_no_match_is_honest(self):
        lec = self.make_lecture()
        self.api.post(f"/api/medical/lectures/{lec['id']}/sources",
                      {"title": "Handout",
                       "text": "The sinoatrial node initiates each heartbeat. "
                               "The liver produces bile."})
        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/explain",
                                {"query": "sinoatrial node heartbeat"})
        self.assertTrue(body["source_only"])
        self.assertTrue(body["found"])
        self.assertEqual(body["citations"], ["Handout"])
        self.assertIn("sinoatrial", body["extracts"][0]["text"])

        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/explain",
                                {"query": "quantum chromodynamics"})
        self.assertTrue(body["source_only"])
        self.assertFalse(body["found"])
        self.assertEqual(body["extracts"], [])
        self.assertIn("No passage", body["message"])

    def test_explain_without_sources_says_so(self):
        lec = self.make_lecture()
        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/explain",
                                {"query": "anything"})
        self.assertFalse(body["found"])
        self.assertIn("No sources", body["message"])

    # -- flashcards ---------------------------------------------------------

    def test_flashcard_review_scheduling_sm2_lite(self):
        _, body = self.api.post("/api/medical/flashcards",
                                {"front": "SA node rate?", "back": "60-100"})
        card = body["flashcard"]
        _, due = self.api.get("/api/medical/flashcards/due")
        self.assertEqual(due["count"], 1)  # new cards are due immediately

        _, body = self.api.post(f"/api/medical/flashcards/{card['id']}/review",
                                {"grade": "good"})
        card = body["flashcard"]
        self.assertEqual((card["reps"], card["interval_days"]), (1, 1.0))
        _, due = self.api.get("/api/medical/flashcards/due")
        self.assertEqual(due["count"], 0)  # pushed into the future

        _, body = self.api.post(f"/api/medical/flashcards/{card['id']}/review",
                                {"quality": 5})
        card = body["flashcard"]
        self.assertEqual((card["reps"], card["interval_days"]), (2, 6.0))
        self.assertGreater(card["ease"], 2.5)

        _, body = self.api.post(f"/api/medical/flashcards/{card['id']}/review",
                                {"grade": "again"})
        card = body["flashcard"]
        self.assertEqual((card["reps"], card["lapses"]), (0, 1))
        self.assertEqual(card["interval_days"], 1.0)

        _, body = self.api.get("/api/medical/flashcards/stats")
        self.assertEqual(body["stats"]["total"], 1)
        self.assertEqual(body["stats"]["total_lapses"], 1)
        with self.assertRaises(ApiError):
            self.api.post(f"/api/medical/flashcards/{card['id']}/review",
                          {"quality": 9})

    # -- mind map -----------------------------------------------------------

    def test_mindmap_nodes_edges(self):
        lec = self.make_lecture()
        _, a = self.api.post(f"/api/medical/lectures/{lec['id']}/mindmap/nodes",
                             {"label": "Heart"})
        _, b = self.api.post(f"/api/medical/lectures/{lec['id']}/mindmap/nodes",
                             {"label": "SA node"})
        _, edge = self.api.post(f"/api/medical/lectures/{lec['id']}/mindmap/edges",
                                {"source_id": a["node"]["id"],
                                 "target_id": b["node"]["id"], "label": "contains"})
        _, mm = self.api.get(f"/api/medical/lectures/{lec['id']}/mindmap")
        self.assertEqual(len(mm["nodes"]), 2)
        self.assertEqual(len(mm["edges"]), 1)
        with self.assertRaises(ApiError) as cm:  # duplicate edge
            self.api.post(f"/api/medical/lectures/{lec['id']}/mindmap/edges",
                          {"source_id": a["node"]["id"],
                           "target_id": b["node"]["id"]})
        self.assertEqual(cm.exception.status, 409)
        # Deleting a node cascades its edges.
        self.api.delete(
            f"/api/medical/lectures/{lec['id']}/mindmap/nodes/{b['node']['id']}")
        _, mm = self.api.get(f"/api/medical/lectures/{lec['id']}/mindmap")
        self.assertEqual((len(mm["nodes"]), len(mm["edges"])), (1, 0))

    # -- question import ------------------------------------------------------

    def test_import_dedupe_includes_correct_answer_conflict(self):
        q = question(1)
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": [q]})
        self.assertEqual(body["imported"], 1)
        # Exact copy -> duplicate.
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": [dict(q)]})
        self.assertEqual((body["imported"], body["duplicates"]), (0, 1))
        # Reordered options, same correct answer text -> still duplicate.
        reordered = dict(q, options=[q["options"][1], q["options"][0],
                                     q["options"][2]], correct_index=1)
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": [reordered]})
        self.assertEqual(body["duplicates"], 1)
        # Same stem+options, DIFFERENT key -> conflict, not silently merged.
        conflict = dict(q, correct_index=1)
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": [conflict]})
        self.assertEqual(body["imported"], 0)
        self.assertEqual(len(body["conflicts"]), 1)
        _, bank = self.api.get("/api/medical/questions")
        self.assertEqual(bank["count"], 1)
        self.assertEqual(bank["questions"][0]["correct_index"], 0)  # unchanged

    def test_import_blank_option_rejected_per_question(self):
        bad = {"stem": "Pick one", "options": ["alpha", "   ", "gamma"],
               "correct_index": 0}
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": [question(1), bad, question(2)]})
        self.assertEqual(body["imported"], 2)
        self.assertEqual(len(body["errors"]), 1)
        self.assertEqual(body["errors"][0]["index"], 1)
        self.assertIn("blank", body["errors"][0]["error"])

    def test_import_truncation_is_reported_not_silent(self):
        many = [question(i) for i in range(medical.IMPORT_CAP + 5)]
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": many})
        self.assertEqual(body["received"], medical.IMPORT_CAP + 5)
        self.assertEqual(body["processed"], medical.IMPORT_CAP)
        self.assertEqual(body["truncated"], 5)
        self.assertEqual(body["imported"], medical.IMPORT_CAP)

    # -- attempts -------------------------------------------------------------

    def test_attempt_shuffle_remaps_correct_answer_and_grades(self):
        self.api.post("/api/medical/questions/import",
                      {"questions": [question(i) for i in range(10)]})
        # Find a seed where at least one correct answer actually moved.
        moved_attempt = None
        for seed in range(50):
            _, body = self.api.post("/api/medical/attempts", {"seed": seed})
            attempt = body["attempt"]
            # Correct answers are hidden while in progress.
            self.assertNotIn("correct_index", attempt["items"][0])
            # Answer by locating the known-correct option text in the
            # shuffled snapshot; grading must follow the remapping.
            answers = []
            moved = False
            for item in attempt["items"]:
                correct_text = next(o for o in item["options"]
                                    if o.startswith("right-"))
                idx = item["options"].index(correct_text)
                moved = moved or idx != 0
                answers.append({"item_id": item["id"], "selected_index": idx})
            if moved:
                moved_attempt = (attempt, answers)
                break
            self.api.delete(f"/api/medical/attempts/{attempt['id']}")
        self.assertIsNotNone(moved_attempt, "no seed shuffled an answer")
        attempt, answers = moved_attempt
        _, body = self.api.post(f"/api/medical/attempts/{attempt['id']}/submit",
                                {"answers": answers})
        result = body["attempt"]
        self.assertEqual(result["score"], result["total"])
        self.assertEqual(result["accuracy"], 1.0)
        for item in result["items"]:
            self.assertTrue(item["is_correct"])
            self.assertTrue(item["options"][item["correct_index"]]
                            .startswith("right-"))
            self.assertIn("Because", item["explanation"])
        with self.assertRaises(ApiError) as cm:  # immutable once submitted
            self.api.post(f"/api/medical/attempts/{attempt['id']}/submit",
                          {"answers": answers})
        self.assertEqual(cm.exception.status, 409)

    def test_attempt_snapshot_immune_to_later_bank_edits(self):
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": [question(1)]})
        _, bank = self.api.get("/api/medical/questions")
        qid = bank["questions"][0]["id"]
        _, body = self.api.post("/api/medical/attempts",
                                {"question_ids": [qid], "seed": 7})
        attempt = body["attempt"]
        item = attempt["items"][0]
        correct_idx = item["options"].index("right-1")
        # Edit the bank AFTER the attempt snapshot: new stem, flipped key.
        self.api.post(f"/api/medical/questions/{qid}",
                      {"stem": "Edited stem?", "correct_index": 1})
        _, body = self.api.post(f"/api/medical/attempts/{attempt['id']}/submit",
                                {"answers": [{"item_id": item["id"],
                                              "selected_index": correct_idx}]})
        result = body["attempt"]
        self.assertEqual(result["score"], 1)  # graded vs snapshot key
        self.assertEqual(result["items"][0]["stem"],
                         "Question 1: which is correct?")  # original stem

    def test_attempt_unanswered_counts_wrong_and_wrong_answer_grades(self):
        self.api.post("/api/medical/questions/import",
                      {"questions": [question(1), question(2)]})
        _, body = self.api.post("/api/medical/attempts", {"seed": 3})
        attempt = body["attempt"]
        item = attempt["items"][0]
        wrong_idx = next(i for i, o in enumerate(item["options"])
                         if o.startswith("wrong-"))
        _, body = self.api.post(
            f"/api/medical/attempts/{attempt['id']}/submit",
            {"answers": [{"item_id": item["id"], "selected_index": wrong_idx}]})
        self.assertEqual(body["attempt"]["score"], 0)
        self.assertEqual(body["attempt"]["total"], 2)

    # -- analytics --------------------------------------------------------------

    def test_analytics_readiness_gated_on_distinct_items(self):
        self.api.post("/api/medical/questions/import",
                      {"questions": [question(i) for i in range(25)]})
        _, body = self.api.get("/api/medical/analytics")
        self.assertIsNone(body["readiness"])
        self.assertIn("distinct", body["reason"])
        self.assertEqual(body["measured"]["distinct_items_attempted"], 0)
        self.assertIsNone(body["measured"]["accuracy"])

        # Answer only 5 distinct items (repeatedly would not help): still gated.
        self._attempt_and_answer(count=5)
        _, body = self.api.get("/api/medical/analytics")
        self.assertEqual(body["measured"]["distinct_items_attempted"], 5)
        self.assertEqual(body["measured"]["accuracy"], 1.0)
        self.assertAlmostEqual(body["measured"]["coverage"], 5 / 25)
        self.assertIsNone(body["readiness"])
        self.assertIsNone(body["inferred"]["readiness"])

        # Cross the >=20 distinct-item gate.
        self._attempt_and_answer(count=25)
        _, body = self.api.get("/api/medical/analytics")
        self.assertGreaterEqual(body["measured"]["distinct_items_attempted"], 20)
        self.assertIsNotNone(body["readiness"])
        self.assertEqual(body["inferred"]["readiness"], body["readiness"])
        self.assertIn("measured", body["labels"])
        self.assertIn("inferred", body["labels"])
        self.assertEqual(body["measured"]["by_topic"][0]["topic"], "cardio")

    def _attempt_and_answer(self, count):
        _, body = self.api.post("/api/medical/attempts",
                                {"count": count, "seed": count})
        attempt = body["attempt"]
        answers = []
        for item in attempt["items"]:
            idx = next(i for i, o in enumerate(item["options"])
                       if o.startswith("right-"))
            answers.append({"item_id": item["id"], "selected_index": idx})
        self.api.post(f"/api/medical/attempts/{attempt['id']}/submit",
                      {"answers": answers})


if __name__ == "__main__":
    unittest.main()
