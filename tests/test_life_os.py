"""Personal Life OS tests: direct handlers, temp dirs, injected dates.

A fixed Wednesday in the recent past is used as "today" (passed via the
``?today=`` override) so streak/week math is deterministic and check-ins
are never in the future relative to the real clock.
"""
import sys
import tempfile
import types
import unittest
from datetime import date, timedelta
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


life_os = _load_module("life_os")
from ptos.core import ApiError, Context, Request  # noqa: E402

# Wednesday of the week containing (real today - 30 days): safely past.
_base = date.today() - timedelta(days=30)
TODAY = _base - timedelta(days=_base.weekday()) + timedelta(days=2)
assert TODAY.weekday() == 2 and TODAY < date.today()
MONDAY = TODAY - timedelta(days=2)


def iso(day):
    return day.isoformat()


class LifeCase(unittest.TestCase):
    module = life_os

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        self.module.init(self.ctx)
        self.handlers = {(m, p): fn for m, p, fn in self.module.routes()}

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def call(self, method, pattern, params=None, query=None, body=None):
        query = dict(query or {})
        query.setdefault("today", iso(TODAY))
        req = Request(self.ctx, params or {}, query, body or {}, b"", {})
        result = self.handlers[(method, pattern)](req)
        if isinstance(result, tuple):
            return result
        return 200, result

    def assertApiError(self, status, method, pattern, **kwargs):
        with self.assertRaises(ApiError) as cm:
            self.call(method, pattern, **kwargs)
        self.assertEqual(cm.exception.status, status, cm.exception.message)
        return cm.exception

    # -- factories ---------------------------------------------------------
    def make_task(self, title="Task", **extra):
        status, task = self.call("POST", "/api/life-os/tasks",
                                 body={"title": title, **extra})
        self.assertEqual(status, 201)
        return task

    def make_habit(self, name="Read", **extra):
        status, habit = self.call("POST", "/api/life-os/habits",
                                  body={"name": name, **extra})
        self.assertEqual(status, 201)
        return habit

    def checkin(self, habit_id, day):
        return self.call("POST", "/api/life-os/habits/{id}/checkins",
                         params={"id": habit_id}, body={"date": iso(day)})

    def make_entry(self, body="Dear diary", **extra):
        status, entry = self.call("POST", "/api/life-os/journal",
                                  body={"body": body, **extra})
        self.assertEqual(status, 201)
        return entry

    def make_goal(self, title="Goal", **extra):
        status, goal = self.call("POST", "/api/life-os/goals",
                                 body={"title": title, **extra})
        self.assertEqual(status, 201)
        return goal


class TaskTest(LifeCase):
    def test_crud_and_complete_reopen(self):
        task = self.make_task("Pay rent", notes="via bank",
                              due_date=iso(TODAY + timedelta(days=3)),
                              priority="high")
        self.assertEqual(task["status"], "open")
        self.assertIsNone(task["completed_at"])
        self.assertFalse(task["overdue"])

        _, fetched = self.call("GET", "/api/life-os/tasks/{id}",
                               params={"id": task["id"]})
        self.assertEqual(fetched["title"], "Pay rent")

        _, done = self.call("PUT", "/api/life-os/tasks/{id}",
                            params={"id": task["id"]}, body={"status": "done"})
        self.assertEqual(done["status"], "done")
        self.assertIsNotNone(done["completed_at"])

        # Completing again keeps the original completed_at.
        _, done2 = self.call("PUT", "/api/life-os/tasks/{id}",
                             params={"id": task["id"]}, body={"status": "done"})
        self.assertEqual(done2["completed_at"], done["completed_at"])

        _, reopened = self.call("PUT", "/api/life-os/tasks/{id}",
                                params={"id": task["id"]},
                                body={"status": "open", "title": "Pay rent late"})
        self.assertIsNone(reopened["completed_at"])
        self.assertEqual(reopened["title"], "Pay rent late")

        _, out = self.call("DELETE", "/api/life-os/tasks/{id}",
                           params={"id": task["id"]})
        self.assertTrue(out["deleted"])
        self.assertApiError(404, "GET", "/api/life-os/tasks/{id}",
                            params={"id": task["id"]})
        self.assertApiError(404, "DELETE", "/api/life-os/tasks/{id}",
                            params={"id": task["id"]})

    def test_overdue_flag_and_status_filter(self):
        overdue = self.make_task("Late", due_date=iso(TODAY - timedelta(days=1)))
        due_today = self.make_task("Today", due_date=iso(TODAY))
        no_due = self.make_task("Someday")
        done_late = self.make_task("Done late",
                                   due_date=iso(TODAY - timedelta(days=5)),
                                   status="done")
        self.assertTrue(overdue["overdue"])
        self.assertFalse(due_today["overdue"])   # due today is not overdue
        self.assertFalse(no_due["overdue"])
        self.assertFalse(done_late["overdue"])   # done tasks are never overdue
        self.assertIsNotNone(done_late["completed_at"])

        _, res = self.call("GET", "/api/life-os/tasks", query={"status": "open"})
        self.assertEqual(res["count"], 3)
        self.assertTrue(all(t["status"] == "open" for t in res["tasks"]))
        _, res = self.call("GET", "/api/life-os/tasks", query={"status": "done"})
        self.assertEqual([t["id"] for t in res["tasks"]], [done_late["id"]])
        _, res = self.call("GET", "/api/life-os/tasks")
        self.assertEqual(res["count"], 4)
        self.assertApiError(400, "GET", "/api/life-os/tasks",
                            query={"status": "pending"})

    def test_task_validation(self):
        self.assertApiError(400, "POST", "/api/life-os/tasks", body={})
        self.assertApiError(400, "POST", "/api/life-os/tasks",
                            body={"title": "  "})
        self.assertApiError(400, "POST", "/api/life-os/tasks",
                            body={"title": "X", "priority": "urgent"})
        self.assertApiError(400, "POST", "/api/life-os/tasks",
                            body={"title": "X", "status": "doing"})
        for bad in ("17/12/2026", "2026-13-01", "2026-02-30", "tomorrow", 20261217):
            self.assertApiError(400, "POST", "/api/life-os/tasks",
                                body={"title": "X", "due_date": bad})
        task = self.make_task("Editable")
        self.assertApiError(400, "PUT", "/api/life-os/tasks/{id}",
                            params={"id": task["id"]}, body={})
        self.assertApiError(400, "PUT", "/api/life-os/tasks/{id}",
                            params={"id": task["id"]}, body={"due_date": "nope"})
        # Clearing the due date explicitly works.
        _, cleared = self.call("PUT", "/api/life-os/tasks/{id}",
                               params={"id": task["id"]}, body={"due_date": None})
        self.assertIsNone(cleared["due_date"])


class HabitTest(LifeCase):
    def test_crud_and_target_bounds(self):
        habit = self.make_habit("Exercise", target_per_week=3)
        self.assertEqual(habit["target_per_week"], 3)
        self.assertFalse(habit["done_today"])
        self.assertEqual(habit["streak"], 0)
        self.assertEqual(len(habit["last_7_days"]), 7)
        self.assertEqual(habit["last_7_days"][-1]["date"], iso(TODAY))

        _, updated = self.call("PUT", "/api/life-os/habits/{id}",
                               params={"id": habit["id"]},
                               body={"name": "Gym", "target_per_week": 4})
        self.assertEqual(updated["name"], "Gym")
        self.assertEqual(updated["target_per_week"], 4)

        for bad in (0, 8, -1, 2.5, "many", True):
            self.assertApiError(400, "POST", "/api/life-os/habits",
                                body={"name": "X", "target_per_week": bad})
        self.assertApiError(400, "POST", "/api/life-os/habits", body={})

        _, out = self.call("DELETE", "/api/life-os/habits/{id}",
                           params={"id": habit["id"]})
        self.assertTrue(out["deleted"])
        self.assertApiError(404, "GET", "/api/life-os/habits/{id}",
                            params={"id": habit["id"]})

    def test_checkin_idempotent_and_uncheck(self):
        habit = self.make_habit("Read")
        status, first = self.checkin(habit["id"], TODAY)
        self.assertEqual(status, 201)
        self.assertTrue(first["created"])
        self.assertTrue(first["checked"])

        status, second = self.checkin(habit["id"], TODAY)
        self.assertEqual(status, 200)          # idempotent, not an error
        self.assertFalse(second["created"])    # ...and honestly reported
        self.assertEqual(second["habit"]["total_checkins"], 1)
        self.assertTrue(second["habit"]["done_today"])

        _, out = self.call("DELETE", "/api/life-os/habits/{id}/checkins/{date}",
                           params={"id": habit["id"], "date": iso(TODAY)})
        self.assertTrue(out["deleted"])
        self.assertFalse(out["checked"])
        self.assertFalse(out["habit"]["done_today"])
        # Unchecking again reports deleted=False rather than faking success.
        _, out = self.call("DELETE", "/api/life-os/habits/{id}/checkins/{date}",
                           params={"id": habit["id"], "date": iso(TODAY)})
        self.assertFalse(out["deleted"])

        self.assertApiError(404, "POST", "/api/life-os/habits/{id}/checkins",
                            params={"id": "missing"}, body={"date": iso(TODAY)})
        self.assertApiError(400, "POST", "/api/life-os/habits/{id}/checkins",
                            params={"id": habit["id"]}, body={"date": "16-12-2026"})
        future = date.today() + timedelta(days=1)
        self.assertApiError(400, "POST", "/api/life-os/habits/{id}/checkins",
                            params={"id": habit["id"]}, body={"date": iso(future)})

    def test_streak_math_and_weekly_count(self):
        # Checked Sat, Sun, Mon, Tue, Wed(=TODAY): streak crosses the week
        # boundary, but the weekly count only includes Mon–Wed.
        habit = self.make_habit("Daily", target_per_week=3)
        for offset in (4, 3, 2, 1, 0):  # TODAY-4 .. TODAY
            self.checkin(habit["id"], TODAY - timedelta(days=offset))
        _, fetched = self.call("GET", "/api/life-os/habits/{id}",
                               params={"id": habit["id"]})
        self.assertEqual(fetched["streak"], 5)
        self.assertTrue(fetched["done_today"])
        self.assertEqual(fetched["week_start"], iso(MONDAY))
        self.assertEqual(fetched["week_count"], 3)
        self.assertTrue(fetched["target_met"])
        self.assertEqual(fetched["last_7_count"], 5)
        checked_flags = [d["checked"] for d in fetched["last_7_days"]]
        self.assertEqual(checked_flags,
                         [False, False, True, True, True, True, True])

        # Not checked today, but yesterday + day before: streak survives.
        yesterday = self.make_habit("Yesterday")
        self.checkin(yesterday["id"], TODAY - timedelta(days=1))
        self.checkin(yesterday["id"], TODAY - timedelta(days=2))
        _, fetched = self.call("GET", "/api/life-os/habits/{id}",
                               params={"id": yesterday["id"]})
        self.assertFalse(fetched["done_today"])
        self.assertEqual(fetched["streak"], 2)

        # Gap yesterday: streak is honestly 0 even with an older check-in.
        gapped = self.make_habit("Gapped")
        self.checkin(gapped["id"], TODAY - timedelta(days=2))
        self.checkin(gapped["id"], TODAY - timedelta(days=3))
        _, fetched = self.call("GET", "/api/life-os/habits/{id}",
                               params={"id": gapped["id"]})
        self.assertEqual(fetched["streak"], 0)
        self.assertEqual(fetched["week_count"], 1)  # Monday still counts

        # Unchecking today drops the streak to the run ending yesterday.
        _, out = self.call("DELETE", "/api/life-os/habits/{id}/checkins/{date}",
                           params={"id": habit["id"], "date": iso(TODAY)})
        self.assertEqual(out["habit"]["streak"], 4)
        self.assertEqual(out["habit"]["week_count"], 2)
        self.assertFalse(out["habit"]["target_met"])


class JournalTest(LifeCase):
    def test_crud(self):
        entry = self.make_entry("Studied cardiology all morning.",
                                title="Study day", mood=4, date=iso(TODAY))
        self.assertEqual(entry["mood"], 4)
        self.assertEqual(entry["date"], iso(TODAY))

        _, fetched = self.call("GET", "/api/life-os/journal/{id}",
                               params={"id": entry["id"]})
        self.assertEqual(fetched["title"], "Study day")

        _, updated = self.call("PUT", "/api/life-os/journal/{id}",
                               params={"id": entry["id"]},
                               body={"mood": None, "body": "Revised."})
        self.assertIsNone(updated["mood"])  # explicit null clears mood
        self.assertEqual(updated["body"], "Revised.")

        _, out = self.call("DELETE", "/api/life-os/journal/{id}",
                           params={"id": entry["id"]})
        self.assertTrue(out["deleted"])
        self.assertApiError(404, "GET", "/api/life-os/journal/{id}",
                            params={"id": entry["id"]})

    def test_search_title_and_body(self):
        self.make_entry("Ran 5k along the Nile.", title="Morning run",
                        date=iso(TODAY))
        self.make_entry("Quiet evening, read a novel.", title="Rest",
                        date=iso(TODAY - timedelta(days=1)))
        self.make_entry("Nile cruise photos sorted.", date=iso(TODAY - timedelta(days=2)))

        _, res = self.call("GET", "/api/life-os/journal", query={"q": "nile"})
        self.assertEqual(res["count"], 2)  # body matches, case-insensitive
        _, res = self.call("GET", "/api/life-os/journal", query={"q": "MORNING"})
        self.assertEqual(res["count"], 1)  # title match
        _, res = self.call("GET", "/api/life-os/journal", query={"q": "quantum"})
        self.assertEqual(res["count"], 0)
        self.assertEqual(res["entries"], [])
        # LIKE wildcards in the query are literal, not patterns.
        _, res = self.call("GET", "/api/life-os/journal", query={"q": "%"})
        self.assertEqual(res["count"], 0)

    def test_journal_validation(self):
        self.assertApiError(400, "POST", "/api/life-os/journal", body={})
        self.assertApiError(400, "POST", "/api/life-os/journal",
                            body={"body": "   "})
        for bad_mood in (0, 6, 3.5, "happy"):
            self.assertApiError(400, "POST", "/api/life-os/journal",
                                body={"body": "x", "mood": bad_mood})
        self.assertApiError(400, "POST", "/api/life-os/journal",
                            body={"body": "x", "date": "2026/12/16"})
        # Title and mood are optional; date defaults to a real date.
        entry = self.make_entry("No title, no mood.")
        self.assertEqual(entry["title"], "")
        self.assertIsNone(entry["mood"])
        self.assertRegex(entry["date"], r"^\d{4}-\d{2}-\d{2}$")


class GoalTest(LifeCase):
    def test_crud_and_filter(self):
        goal = self.make_goal("Pass PAT module", description="All blocks",
                              target_date=iso(TODAY + timedelta(days=30)),
                              progress=40)
        self.assertEqual(goal["status"], "active")
        self.assertEqual(goal["progress"], 40)

        _, updated = self.call("PUT", "/api/life-os/goals/{id}",
                               params={"id": goal["id"]},
                               body={"progress": 100, "status": "done"})
        self.assertEqual(updated["progress"], 100)
        self.assertEqual(updated["status"], "done")

        self.make_goal("Paused one", status="paused")
        _, res = self.call("GET", "/api/life-os/goals", query={"status": "active"})
        self.assertEqual(res["count"], 0)
        _, res = self.call("GET", "/api/life-os/goals")
        self.assertEqual(res["count"], 2)
        self.assertApiError(400, "GET", "/api/life-os/goals",
                            query={"status": "archived"})

        _, out = self.call("DELETE", "/api/life-os/goals/{id}",
                           params={"id": goal["id"]})
        self.assertTrue(out["deleted"])
        self.assertApiError(404, "GET", "/api/life-os/goals/{id}",
                            params={"id": goal["id"]})

    def test_progress_bounds_validation(self):
        for bad in (-1, 101, 1000, 50.5, "half", True):
            self.assertApiError(400, "POST", "/api/life-os/goals",
                                body={"title": "X", "progress": bad})
        self.assertEqual(self.make_goal("Zero", progress=0)["progress"], 0)
        self.assertEqual(self.make_goal("Full", progress=100)["progress"], 100)
        goal = self.make_goal("Editable", progress=10)
        self.assertApiError(400, "PUT", "/api/life-os/goals/{id}",
                            params={"id": goal["id"]}, body={"progress": 101})
        # Failed update leaves the stored value untouched.
        _, fetched = self.call("GET", "/api/life-os/goals/{id}",
                               params={"id": goal["id"]})
        self.assertEqual(fetched["progress"], 10)
        self.assertApiError(400, "POST", "/api/life-os/goals",
                            body={"title": "X", "status": "someday"})
        self.assertApiError(400, "POST", "/api/life-os/goals",
                            body={"title": "X", "target_date": "next year"})


class SummaryTest(LifeCase):
    def test_summary_counts(self):
        self.make_task("Open future", due_date=iso(TODAY + timedelta(days=2)))
        self.make_task("Open overdue", due_date=iso(TODAY - timedelta(days=1)))
        self.make_task("Open no due")
        self.make_task("Done", due_date=iso(TODAY - timedelta(days=9)),
                       status="done")

        streaky = self.make_habit("Streaky")
        for offset in (2, 1, 0):
            self.checkin(streaky["id"], TODAY - timedelta(days=offset))
        idle = self.make_habit("Idle")
        self.checkin(idle["id"], TODAY - timedelta(days=3))  # Sunday, prev week

        self.make_entry("This week entry", date=iso(TODAY - timedelta(days=1)))
        self.make_entry("Also this week", date=iso(MONDAY))
        self.make_entry("Last week", date=iso(MONDAY - timedelta(days=1)))

        self.make_goal("Active 1")
        self.make_goal("Active 2")
        self.make_goal("Paused", status="paused")
        self.make_goal("Done", status="done", progress=100)

        _, summary = self.call("GET", "/api/life-os/summary")
        self.assertEqual(summary["date"], iso(TODAY))
        self.assertEqual(summary["open_tasks"], 3)
        self.assertEqual(summary["overdue_count"], 1)
        self.assertEqual(summary["habits_done_today"], 1)
        self.assertEqual(summary["habits_total"], 2)
        self.assertEqual(summary["best_streak"], 3)
        self.assertEqual(summary["journal_entries_this_week"], 2)
        self.assertEqual(summary["active_goals"], 2)

    def test_summary_empty_is_honest_zeros(self):
        _, summary = self.call("GET", "/api/life-os/summary")
        self.assertEqual(summary["open_tasks"], 0)
        self.assertEqual(summary["overdue_count"], 0)
        self.assertEqual(summary["habits_done_today"], 0)
        self.assertEqual(summary["habits_total"], 0)
        self.assertEqual(summary["best_streak"], 0)
        self.assertEqual(summary["journal_entries_this_week"], 0)
        self.assertEqual(summary["active_goals"], 0)

    def test_bad_today_override_rejected(self):
        self.assertApiError(400, "GET", "/api/life-os/summary",
                            query={"today": "yesterday"})


if __name__ == "__main__":
    unittest.main()
