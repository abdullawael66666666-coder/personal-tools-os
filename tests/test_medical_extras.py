"""Medical v1.2.0 extras tests: mistake notebook, teach-me, cram,
interleaved practice, confidence calibration, glossary, Feynman, coverage.
Same route-table client pattern as tests/test_medical.py."""
import re
import tempfile
import unittest
from pathlib import Path

from ptos.core import ApiError, Context, Request

try:
    from ptos.modules import medical
except ImportError:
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
                return result if isinstance(result, tuple) else (200, result)
        raise AssertionError(f"no route {method} {path}")

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None):
        return self.call("POST", path, body)

    def delete(self, path):
        return self.call("DELETE", path)


def question(i, topic="cardio"):
    return {"stem": f"Question {i}: which is correct?",
            "options": [f"right-{i}", f"wrong-a-{i}", f"wrong-b-{i}"],
            "correct_index": 0, "explanation": f"Because right-{i}.",
            "topic": topic}


class MedicalExtrasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(Path(self.tmp.name))
        medical.init(self.ctx)
        self.api = Client(self.ctx)

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def make_lecture_with_source(self):
        _, body = self.api.post("/api/medical/lectures",
                                {"title": "Cardio physiology",
                                 "subject": "cardio"})
        lec = body["lecture"]
        self.api.post(f"/api/medical/lectures/{lec['id']}/sources", {
            "title": "Handout",
            "text": "The sinoatrial node is the natural pacemaker of the heart. "
                    "Cardiac output (CO) is the volume pumped per minute. "
                    "The Frank Starling Mechanism describes increased force "
                    "with stretch. right-1 is mentioned in this source line."})
        return lec

    def import_questions(self, qs):
        _, body = self.api.post("/api/medical/questions/import",
                                {"questions": qs})
        return body

    def attempt_answer(self, wrong_stems=(), confidence=None, seed=1,
                       count=None):
        body_req = {"seed": seed}
        if count:
            body_req["count"] = count
        _, body = self.api.post("/api/medical/attempts", body_req)
        attempt = body["attempt"]
        answers = []
        for item in attempt["items"]:
            want_wrong = any(s in item["stem"] for s in wrong_stems)
            prefix = "wrong-" if want_wrong else "right-"
            idx = next(i for i, o in enumerate(item["options"])
                       if o.startswith(prefix))
            ans = {"item_id": item["id"], "selected_index": idx}
            if confidence is not None:
                ans["confidence"] = confidence(item) if callable(confidence) \
                    else confidence
            answers.append(ans)
        _, body = self.api.post(
            f"/api/medical/attempts/{attempt['id']}/submit",
            {"answers": answers})
        return body["attempt"]

    # -- 1. mistake notebook ---------------------------------------------

    def test_mistake_notebook_dedupe_counts_resolve_reopen(self):
        self.import_questions([question(1), question(2)])
        self.attempt_answer(wrong_stems=["Question 1"], seed=1)
        self.attempt_answer(wrong_stems=["Question 1", "Question 2"], seed=2)
        _, body = self.api.get("/api/medical/mistakes")
        self.assertEqual(body["count"], 2)  # deduped by question
        by_stem = {m["stem"]: m for m in body["mistakes"]}
        m1 = by_stem["Question 1: which is correct?"]
        self.assertEqual(m1["times_missed"], 2)  # repeats counted
        self.assertEqual(m1["correct_answer"], "right-1")
        self.assertTrue(m1["your_answer"].startswith("wrong-"))
        self.assertEqual(m1["explanation"], "Because right-1.")
        self.assertEqual(m1["topic"], "cardio")
        self.assertFalse(m1["resolved"])
        self.assertIsNotNone(m1["last_missed_at"])
        # Listing again must not inflate counts (idempotent sync).
        _, body = self.api.get("/api/medical/mistakes")
        self.assertEqual({m["stem"]: m["times_missed"]
                          for m in body["mistakes"]}[m1["stem"]], 2)
        # Grouped by topic with counts.
        self.assertEqual(body["by_topic"][0]["topic"], "cardio")
        self.assertEqual(body["by_topic"][0]["unresolved"], 2)
        self.assertEqual(body["by_topic"][0]["total_misses"], 3)
        # Resolve / reopen.
        _, body = self.api.post(f"/api/medical/mistakes/{m1['id']}/resolve",
                                {"resolved": True})
        self.assertTrue(body["mistake"]["resolved"])
        _, body = self.api.get("/api/medical/mistakes",
                               query={"resolved": "0"})
        self.assertEqual(body["count"], 1)
        _, body = self.api.post(f"/api/medical/mistakes/{m1['id']}/reopen", {})
        self.assertFalse(body["mistake"]["resolved"])
        # A new miss after resolving reopens automatically.
        self.api.post(f"/api/medical/mistakes/{m1['id']}/resolve",
                      {"resolved": True})
        self.attempt_answer(wrong_stems=["Question 1"], seed=3)
        _, body = self.api.get("/api/medical/mistakes")
        m1 = {m["stem"]: m for m in body["mistakes"]}[m1["stem"]]
        self.assertFalse(m1["resolved"])
        self.assertEqual(m1["times_missed"], 3)

    def test_manual_mistake_add_and_dedupe(self):
        lec = self.make_lecture_with_source()
        status, body = self.api.post("/api/medical/mistakes", {
            "stem": "Manual Q?", "your_answer": "x", "correct_answer": "y",
            "explanation": "because", "topic": "renal",
            "lecture_id": lec["id"]})
        self.assertEqual(status, 201)
        self.assertEqual(body["mistake"]["origin"], "manual")
        _, body = self.api.post("/api/medical/mistakes", {
            "stem": "Manual Q?", "your_answer": "z", "correct_answer": "y",
            "topic": "renal"})
        self.assertTrue(body["deduplicated"])
        self.assertEqual(body["mistake"]["times_missed"], 2)
        with self.assertRaises(ApiError):
            self.api.post("/api/medical/mistakes", {"stem": "no answer"})

    # -- 2. teach-me-my-mistakes ------------------------------------------

    def test_teach_list_ordering_excerpt_and_reviewed(self):
        self.make_lecture_with_source()
        self.import_questions([question(1), question(2), question(3)])
        self.attempt_answer(wrong_stems=["Question 2"], seed=1)
        self.attempt_answer(wrong_stems=["Question 1", "Question 2"], seed=2)
        _, body = self.api.get("/api/medical/mistakes/teach")
        self.assertEqual(body["unresolved_total"], 2)
        # Most repeats first.
        self.assertIn("Question 2", body["items"][0]["stem"])
        self.assertEqual(body["items"][0]["times_missed"], 2)
        self.assertIn("Because", body["items"][0]["explanation"])
        # Source excerpt found for right-1, honestly null otherwise.
        q1 = next(i for i in body["items"] if "Question 1" in i["stem"])
        self.assertIsNotNone(q1["source_excerpt"])
        self.assertEqual(q1["source_excerpt"]["source_title"], "Handout")
        # Mark reviewed: sets reviewed_at, does not resolve.
        _, body = self.api.post(
            f"/api/medical/mistakes/{q1['id']}/reviewed", {})
        self.assertIsNotNone(body["mistake"]["reviewed_at"])
        self.assertFalse(body["mistake"]["resolved"])

    # -- 3. cram mode -------------------------------------------------------

    def test_cram_combines_due_mistakes_weak_topics(self):
        self.import_questions([question(i, topic="cardio") for i in range(1, 4)]
                              + [question(i, topic="renal")
                                 for i in range(4, 7)])
        # cardio all wrong (weak), renal all right.
        self.attempt_answer(wrong_stems=["Question 1", "Question 2",
                                         "Question 3"], seed=5)
        self.api.post("/api/medical/flashcards",
                      {"front": "SA rate?", "back": "60-100", "topic": "cardio"})
        _, body = self.api.get("/api/medical/cram")
        self.assertIn("heuristic", body["label"])
        self.assertIn("not a validated prediction", body["label"])
        self.assertEqual(body["counts"]["due_flashcards"], 1)
        self.assertEqual(body["counts"]["unresolved_mistakes"], 3)
        self.assertEqual(body["counts"]["weak_topics"], 1)
        self.assertEqual(body["weak_topics"][0]["topic"], "cardio")
        self.assertEqual(body["weak_topics"][0]["accuracy"], 0.0)
        kinds = {p["kind"] for p in body["plan"]}
        self.assertEqual(kinds, {"mistake", "flashcard", "weak_topic"})
        self.assertGreaterEqual(body["estimated_items"], 4)
        self.assertGreater(body["estimated_minutes"], 0)

    # -- 4. interleaved practice ---------------------------------------------

    def test_interleaved_avoids_adjacency_and_reports_distribution(self):
        qs = ([question(i, topic="cardio") for i in range(1, 5)]
              + [question(i, topic="renal") for i in range(5, 9)]
              + [question(i, topic="neuro") for i in range(9, 13)])
        self.import_questions(qs)
        status, body = self.api.post("/api/medical/practice/interleaved",
                                     {"count": 9, "seed": 7})
        self.assertEqual(status, 201)
        items = body["attempt"]["items"]
        self.assertEqual(len(items), 9)
        topics = [i["topic"] for i in items]
        for a, b in zip(topics, topics[1:]):
            self.assertNotEqual(a, b)  # no same-topic adjacency
        self.assertEqual(body["same_topic_adjacencies"], 0)
        self.assertEqual(sum(body["topic_distribution"].values()), 9)
        self.assertEqual(set(body["topic_distribution"]),
                         {"cardio", "renal", "neuro"})
        # Answers hidden until submit (attempt machinery reused).
        self.assertNotIn("correct_index", items[0])
        answers = [{"item_id": i["id"],
                    "selected_index": next(
                        j for j, o in enumerate(i["options"])
                        if o.startswith("right-"))} for i in items]
        _, body = self.api.post(
            f"/api/medical/attempts/{body['attempt']['id']}/submit",
            {"answers": answers})
        self.assertEqual(body["attempt"]["score"], 9)
        with self.assertRaises(ApiError):
            self.api.post("/api/medical/practice/interleaved", {"count": 0})

    def test_interleaved_single_topic_reports_adjacency_honestly(self):
        self.import_questions([question(i) for i in range(1, 5)])
        _, body = self.api.post("/api/medical/practice/interleaved",
                                {"count": 4, "seed": 1})
        self.assertEqual(body["same_topic_adjacencies"], 3)
        self.assertIn("dominates", body["note"])

    # -- 5. confidence tracking ----------------------------------------------

    def test_confidence_stored_calibration_and_old_attempt_exclusion(self):
        self.import_questions([question(i) for i in range(1, 5)])
        # Old-style attempt: no confidence at all (backward compatible).
        self.attempt_answer(wrong_stems=["Question 1"], seed=1)
        # Confident+wrong on Q1, confident+right elsewhere; guessing on none.
        result = self.attempt_answer(
            wrong_stems=["Question 1"], seed=2,
            confidence=lambda item: 3)
        for item in result["items"]:
            self.assertEqual(item["confidence"], 3)
        # Guessing: 4 answers, 2 wrong.
        self.attempt_answer(wrong_stems=["Question 1", "Question 2"],
                            seed=3, confidence=1)
        _, body = self.api.get("/api/medical/analytics")
        cal = body["confidence_calibration"]
        self.assertEqual(cal["label"], "measured")
        self.assertEqual(cal["excluded_without_confidence"], 4)
        self.assertEqual(cal["answers_with_confidence"], 8)
        by_level = {b["confidence"]: b for b in cal["by_level"]}
        self.assertEqual(by_level[3]["answered"], 4)
        self.assertEqual(by_level[3]["correct"], 3)
        self.assertAlmostEqual(by_level[3]["accuracy"], 0.75)
        self.assertAlmostEqual(by_level[1]["accuracy"], 0.5)
        over = cal["overconfidence"]
        self.assertTrue(over["flag"])
        self.assertEqual(over["high_confidence_wrong"], 1)
        # Invalid confidence rejected.
        _, att = self.api.post("/api/medical/attempts", {"seed": 9})
        item = att["attempt"]["items"][0]
        with self.assertRaises(ApiError):
            self.api.post(
                f"/api/medical/attempts/{att['attempt']['id']}/submit",
                {"answers": [{"item_id": item["id"], "selected_index": 0,
                              "confidence": 9}]})

    # -- 6. glossary ------------------------------------------------------------

    def test_glossary_extraction_citation_pending_then_approve(self):
        lec = self.make_lecture_with_source()
        _, body = self.api.post(
            f"/api/medical/lectures/{lec['id']}/glossary/extract", {})
        self.assertGreaterEqual(body["created_pending"], 2)
        self.assertIn("none was invented", body["note"])
        # Pending, not yet in approved glossary.
        _, approved = self.api.get("/api/medical/glossary",
                                   query={"lecture_id": lec["id"]})
        self.assertEqual(approved["count"], 0)
        _, pending = self.api.get(
            "/api/medical/glossary",
            query={"lecture_id": lec["id"], "status": "pending"})
        terms = {t["term"].lower(): t for t in pending["terms"]}
        self.assertIn("sinoatrial node", terms)
        sa = terms["sinoatrial node"]
        # Definition copied from source sentence, with excerpt citation.
        self.assertIn("natural pacemaker", sa["definition"])
        self.assertIn("sinoatrial node is", sa["excerpt"].lower())
        self.assertEqual(sa["source_title"], "Handout")
        self.assertEqual(sa["status"], "pending")
        # Abbreviation with expansion found.
        self.assertTrue(any(t["term"] == "CO" for t in pending["terms"]))
        # Approve with a user edit; then it is searchable as approved.
        _, body = self.api.post(f"/api/medical/glossary/{sa['id']}/approve",
                                {"definition": "User-edited definition."})
        self.assertEqual(body["term"]["status"], "approved")
        self.assertEqual(body["term"]["definition"],
                         "User-edited definition.")
        _, found = self.api.get("/api/medical/glossary",
                                query={"search": "sinoatrial"})
        self.assertEqual(found["count"], 1)
        # Re-extracting does not duplicate or clobber the approved edit.
        _, body = self.api.post(
            f"/api/medical/lectures/{lec['id']}/glossary/extract", {})
        self.assertEqual(body["created_pending"], 0)
        _, found = self.api.get("/api/medical/glossary",
                                query={"search": "sinoatrial"})
        self.assertEqual(found["terms"][0]["definition"],
                         "User-edited definition.")

    def test_glossary_manual_add_and_reject(self):
        lec = self.make_lecture_with_source()
        status, body = self.api.post("/api/medical/glossary", {
            "term": "Afterload", "definition": "My own words.",
            "lecture_id": lec["id"]})
        self.assertEqual(status, 201)
        self.assertEqual(body["term"]["status"], "approved")
        gid = body["term"]["id"]
        _, body = self.api.post(f"/api/medical/glossary/{gid}",
                                {"status": "rejected"})
        self.assertEqual(body["term"]["status"], "rejected")
        with self.assertRaises(ApiError):
            self.api.post("/api/medical/glossary", {"definition": "no term"})

    # -- 7. Feynman -------------------------------------------------------------

    def test_feynman_scaffold_cited_points_and_save_explanation(self):
        lec = self.make_lecture_with_source()
        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/feynman",
                                {"topic": "sinoatrial node"})
        self.assertTrue(body["source_only"])
        self.assertTrue(body["found"])
        self.assertTrue(any("pacemaker" in p["text"]
                            for p in body["key_points"]))
        self.assertEqual(body["citations"], ["Handout"])
        self.assertTrue(body["prompts"])
        self.assertTrue(body["gaps_checklist"])
        self.assertIn("generates no", body["note"])
        # No-match topic: honest, no invented points.
        _, body = self.api.post(f"/api/medical/lectures/{lec['id']}/feynman",
                                {"topic": "quantum chromodynamics"})
        self.assertFalse(body["found"])
        self.assertEqual(body["key_points"], [])
        # Save own explanation + self-rating.
        status, body = self.api.post(
            f"/api/medical/lectures/{lec['id']}/feynman/explanations",
            {"topic": "sinoatrial node",
             "explanation": "It is the heart's natural pacemaker.",
             "self_rating": 4})
        self.assertEqual(status, 201)
        _, body = self.api.get(
            f"/api/medical/lectures/{lec['id']}/feynman/explanations")
        self.assertEqual(len(body["explanations"]), 1)
        self.assertEqual(body["explanations"][0]["self_rating"], 4)
        with self.assertRaises(ApiError):
            self.api.post(
                f"/api/medical/lectures/{lec['id']}/feynman/explanations",
                {"explanation": "x", "self_rating": 9})

    # -- 8. coverage --------------------------------------------------------------

    def test_topic_coverage_frequency_and_lecture_matching(self):
        self.make_lecture_with_source()  # title/subject mention cardio
        self.import_questions([question(i, topic="cardio") for i in range(1, 4)]
                              + [question(4, topic="renal")])
        self.attempt_answer(wrong_stems=["Question 1"], seed=1)
        _, body = self.api.get("/api/medical/coverage")
        self.assertEqual(body["total_questions"], 4)
        by_topic = {t["topic"]: t for t in body["topics"]}
        self.assertEqual(by_topic["cardio"]["questions"], 3)
        self.assertAlmostEqual(by_topic["cardio"]["share_of_bank"], 0.75)
        self.assertTrue(by_topic["cardio"]["covered_by_lecture"])
        self.assertFalse(by_topic["renal"]["covered_by_lecture"])
        self.assertEqual(body["topics_without_lecture"], ["renal"])
        self.assertIn("not a claim about any exam", body["note"])


if __name__ == "__main__":
    unittest.main()
