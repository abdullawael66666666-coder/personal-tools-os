"""Personal Life OS: tasks, habits, journal, and goals — all local.

Everything lives in one SQLite file (``life-os.db``). Dates are plain
calendar dates in strict ISO ``YYYY-MM-DD`` form; anything else is a 400,
never silently coerced. Derived values are computed honestly at read time:
a task is ``overdue`` only when it is still open and its due date is before
today, a habit streak counts consecutive checked days ending today (or
yesterday, so an unchecked morning does not break it), and weekly counts
use the Monday–Sunday calendar week containing today.

List/summary endpoints accept an optional ``?today=YYYY-MM-DD`` override so
the date math is testable and reproducible; it defaults to the server's
local date.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from ..core import ApiError, new_id, now_iso, require

NAME = "life-os"

PRIORITIES = ("low", "normal", "high")
TASK_STATUSES = ("open", "done")
GOAL_STATUSES = ("active", "done", "paused")
MAX_TITLE_CHARS = 300
MAX_TEXT_CHARS = 100_000
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                due_date TEXT,
                priority TEXT NOT NULL DEFAULT 'normal',
                status TEXT NOT NULL DEFAULT 'open',
                completed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS habits (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                target_per_week INTEGER NOT NULL DEFAULT 7,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS habit_checkins (
                habit_id TEXT NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
                checkin_date TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (habit_id, checkin_date)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS journal_entries (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL,
                mood INTEGER,
                entry_date TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS goals (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                target_date TEXT,
                progress INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tasks_status_due "
            "ON tasks(status, due_date)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_checkins_date "
            "ON habit_checkins(checkin_date)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_journal_date "
            "ON journal_entries(entry_date)"
        )


# --------------------------------------------------------------------------
# Validation helpers
# --------------------------------------------------------------------------

def _parse_date(value, field: str) -> date:
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise ApiError(400, f"{field} must be a date in YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ApiError(400, f"{field} is not a real calendar date: {value!r}.")


def _optional_date(body: dict, field: str):
    """Return ISO string or None; absent/empty means no date."""
    if field not in body or body.get(field) is None or body.get(field) == "":
        return None
    return _parse_date(body[field], field).isoformat()


def _today(req) -> date:
    raw = (req.query.get("today") or "").strip()
    if raw:
        return _parse_date(raw, "today")
    return date.today()


def _text(body: dict, field: str, *, required: bool = False,
          max_chars: int = MAX_TITLE_CHARS) -> str:
    if required:
        value = require(body, field)
    else:
        value = body.get(field)
        if value is None:
            return ""
    if not isinstance(value, str):
        raise ApiError(400, f"{field} must be text.")
    value = value.strip()
    if required and not value:
        raise ApiError(400, f"Missing required field: {field}")
    if len(value) > max_chars:
        raise ApiError(413, f"{field} too long ({max_chars:,} character limit).")
    return value


def _choice(body: dict, field: str, allowed: tuple, default: str) -> str:
    value = body.get(field)
    if value is None or value == "":
        return default
    if not isinstance(value, str) or value.strip().lower() not in allowed:
        raise ApiError(400, f"{field} must be one of: {', '.join(allowed)}.")
    return value.strip().lower()


def _int_in_range(body: dict, field: str, lo: int, hi: int, default):
    value = body.get(field)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ApiError(400, f"{field} must be an integer between {lo} and {hi}.")
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        value = int(value.strip())
    if not isinstance(value, int):
        raise ApiError(400, f"{field} must be an integer between {lo} and {hi}.")
    if not lo <= value <= hi:
        raise ApiError(400, f"{field} must be between {lo} and {hi} (got {value}).")
    return value


def _week_bounds(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.weekday())  # Monday
    return start, start + timedelta(days=6)


def _like(query: str) -> str:
    return "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# --------------------------------------------------------------------------
# Tasks
# --------------------------------------------------------------------------

def _task(row, today: date) -> dict:
    due = row["due_date"]
    return {
        "id": row["id"],
        "title": row["title"],
        "notes": row["notes"],
        "due_date": due,
        "priority": row["priority"],
        "status": row["status"],
        "completed_at": row["completed_at"],
        "overdue": bool(
            row["status"] == "open" and due and date.fromisoformat(due) < today
        ),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_task_row(ctx, task_id: str):
    row = ctx.db(NAME).execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Task not found.")
    return row


def list_tasks(req):
    status = (req.query.get("status") or "").strip().lower()
    if status and status not in TASK_STATUSES:
        raise ApiError(400, f"Status must be one of: {', '.join(TASK_STATUSES)}.")
    today = _today(req)
    where, params = (" WHERE status=?", [status]) if status else ("", [])
    rows = req.ctx.db(NAME).execute(
        f"SELECT * FROM tasks{where} ORDER BY "
        "CASE status WHEN 'open' THEN 0 ELSE 1 END, "
        "due_date IS NULL, due_date, "
        "CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, "
        "rowid",
        params,
    ).fetchall()
    tasks = [_task(r, today) for r in rows]
    return {"tasks": tasks, "count": len(tasks), "today": today.isoformat()}


def create_task(req):
    title = _text(req.body, "title", required=True)
    notes = _text(req.body, "notes", max_chars=MAX_TEXT_CHARS)
    due_date = _optional_date(req.body, "due_date")
    priority = _choice(req.body, "priority", PRIORITIES, "normal")
    status = _choice(req.body, "status", TASK_STATUSES, "open")
    ts = now_iso()
    completed_at = ts if status == "done" else None
    task_id = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO tasks(id,title,notes,due_date,priority,status,"
            "completed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (task_id, title, notes, due_date, priority, status,
             completed_at, ts, ts),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    return 201, _task(row, _today(req))


def get_task(req):
    return _task(_get_task_row(req.ctx, req.params["id"]), _today(req))


def update_task(req):
    task_id = req.params["id"]
    row = _get_task_row(req.ctx, task_id)
    updates: dict = {}
    if "title" in req.body:
        updates["title"] = _text(req.body, "title", required=True)
    if "notes" in req.body:
        updates["notes"] = _text(req.body, "notes", max_chars=MAX_TEXT_CHARS)
    if "due_date" in req.body:
        updates["due_date"] = _optional_date(req.body, "due_date")
    if "priority" in req.body:
        updates["priority"] = _choice(req.body, "priority", PRIORITIES, row["priority"])
    if "status" in req.body:
        status = _choice(req.body, "status", TASK_STATUSES, row["status"])
        updates["status"] = status
        if status == "done" and row["status"] != "done":
            updates["completed_at"] = now_iso()
        elif status == "open":
            updates["completed_at"] = None
        elif status == "done" and not row["completed_at"]:
            updates["completed_at"] = now_iso()
    if not updates:
        raise ApiError(
            400,
            "Nothing to update: send at least one of "
            "title, notes, due_date, priority, status.",
        )
    updates["updated_at"] = now_iso()
    assignments = ", ".join(f"{col}=?" for col in updates)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            f"UPDATE tasks SET {assignments} WHERE id=?",
            (*updates.values(), task_id),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    return _task(row, _today(req))


def delete_task(req):
    task_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Task not found.")
    return {"deleted": True, "id": task_id}


# --------------------------------------------------------------------------
# Habits + check-ins
# --------------------------------------------------------------------------

def _streak(checked: set[date], today: date) -> int:
    """Consecutive checked days ending today, or yesterday if today is
    not checked yet (the day is not over)."""
    cursor = today if today in checked else today - timedelta(days=1)
    streak = 0
    while cursor in checked:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def _habit(ctx, row, today: date) -> dict:
    rows = ctx.db(NAME).execute(
        "SELECT checkin_date FROM habit_checkins WHERE habit_id=?",
        (row["id"],),
    ).fetchall()
    checked = {date.fromisoformat(r["checkin_date"]) for r in rows}
    week_start, week_end = _week_bounds(today)
    week_count = sum(1 for d in checked if week_start <= d <= week_end)
    last_7 = [
        {
            "date": (today - timedelta(days=offset)).isoformat(),
            "checked": (today - timedelta(days=offset)) in checked,
        }
        for offset in range(6, -1, -1)
    ]
    return {
        "id": row["id"],
        "name": row["name"],
        "target_per_week": row["target_per_week"],
        "done_today": today in checked,
        "streak": _streak(checked, today),
        "last_7_days": last_7,
        "last_7_count": sum(1 for day in last_7 if day["checked"]),
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "week_count": week_count,
        "target_met": week_count >= row["target_per_week"],
        "total_checkins": len(checked),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_habit_row(ctx, habit_id: str):
    row = ctx.db(NAME).execute("SELECT * FROM habits WHERE id=?", (habit_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Habit not found.")
    return row


def list_habits(req):
    today = _today(req)
    rows = req.ctx.db(NAME).execute("SELECT * FROM habits ORDER BY rowid").fetchall()
    habits = [_habit(req.ctx, r, today) for r in rows]
    return {"habits": habits, "count": len(habits), "today": today.isoformat()}


def create_habit(req):
    name = _text(req.body, "name", required=True)
    target = _int_in_range(req.body, "target_per_week", 1, 7, 7)
    ts = now_iso()
    habit_id = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO habits(id,name,target_per_week,created_at,updated_at) "
            "VALUES(?,?,?,?,?)",
            (habit_id, name, target, ts, ts),
        )
        row = conn.execute("SELECT * FROM habits WHERE id=?", (habit_id,)).fetchone()
    return 201, _habit(req.ctx, row, _today(req))


def get_habit(req):
    return _habit(req.ctx, _get_habit_row(req.ctx, req.params["id"]), _today(req))


def update_habit(req):
    habit_id = req.params["id"]
    row = _get_habit_row(req.ctx, habit_id)
    updates: dict = {}
    if "name" in req.body:
        updates["name"] = _text(req.body, "name", required=True)
    if "target_per_week" in req.body:
        updates["target_per_week"] = _int_in_range(
            req.body, "target_per_week", 1, 7, row["target_per_week"]
        )
    if not updates:
        raise ApiError(400, "Nothing to update: send name and/or target_per_week.")
    updates["updated_at"] = now_iso()
    assignments = ", ".join(f"{col}=?" for col in updates)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            f"UPDATE habits SET {assignments} WHERE id=?",
            (*updates.values(), habit_id),
        )
        row = conn.execute("SELECT * FROM habits WHERE id=?", (habit_id,)).fetchone()
    return _habit(req.ctx, row, _today(req))


def delete_habit(req):
    habit_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM habits WHERE id=?", (habit_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Habit not found.")
        # Check-ins cascade via the foreign key.
    return {"deleted": True, "id": habit_id}


def check_in(req):
    """Idempotent: checking the same habit+date twice creates one row."""
    habit_id = req.params["id"]
    _get_habit_row(req.ctx, habit_id)
    raw = req.body.get("date")
    day = _parse_date(raw, "date") if raw else date.today()
    if day > date.today():
        raise ApiError(400, "Cannot check in for a future date.")
    with req.ctx.write(NAME) as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO habit_checkins(habit_id,checkin_date,created_at) "
            "VALUES(?,?,?)",
            (habit_id, day.isoformat(), now_iso()),
        )
        created = cur.rowcount == 1
    habit = _habit(req.ctx, _get_habit_row(req.ctx, habit_id), _today(req))
    payload = {
        "habit_id": habit_id,
        "date": day.isoformat(),
        "checked": True,
        "created": created,
        "habit": habit,
    }
    return (201, payload) if created else payload


def uncheck(req):
    habit_id = req.params["id"]
    _get_habit_row(req.ctx, habit_id)
    day = _parse_date(req.params["date"], "date")
    with req.ctx.write(NAME) as conn:
        cur = conn.execute(
            "DELETE FROM habit_checkins WHERE habit_id=? AND checkin_date=?",
            (habit_id, day.isoformat()),
        )
        deleted = cur.rowcount == 1
    habit = _habit(req.ctx, _get_habit_row(req.ctx, habit_id), _today(req))
    return {
        "habit_id": habit_id,
        "date": day.isoformat(),
        "checked": False,
        "deleted": deleted,
        "habit": habit,
    }


# --------------------------------------------------------------------------
# Journal
# --------------------------------------------------------------------------

def _entry(row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "body": row["body"],
        "mood": row["mood"],
        "date": row["entry_date"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_entry_row(ctx, entry_id: str):
    row = ctx.db(NAME).execute(
        "SELECT * FROM journal_entries WHERE id=?", (entry_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Journal entry not found.")
    return row


def _mood(body: dict):
    return _int_in_range(body, "mood", 1, 5, None)


def list_journal(req):
    query = (req.query.get("q") or "").strip()
    clauses, params = [], []
    if query:
        like = _like(query)
        clauses.append("(title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\')")
        params.extend([like, like])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = req.ctx.db(NAME).execute(
        f"SELECT * FROM journal_entries{where} "
        "ORDER BY entry_date DESC, rowid DESC LIMIT 500",
        params,
    ).fetchall()
    entries = [_entry(r) for r in rows]
    return {"entries": entries, "count": len(entries)}


def create_journal(req):
    body_text = _text(req.body, "body", required=True, max_chars=MAX_TEXT_CHARS)
    title = _text(req.body, "title")
    mood = _mood(req.body)
    raw_date = req.body.get("date")
    entry_date = _parse_date(raw_date, "date") if raw_date else date.today()
    ts = now_iso()
    entry_id = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO journal_entries(id,title,body,mood,entry_date,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (entry_id, title, body_text, mood, entry_date.isoformat(), ts, ts),
        )
        row = conn.execute(
            "SELECT * FROM journal_entries WHERE id=?", (entry_id,)
        ).fetchone()
    return 201, _entry(row)


def get_journal(req):
    return _entry(_get_entry_row(req.ctx, req.params["id"]))


def update_journal(req):
    entry_id = req.params["id"]
    _get_entry_row(req.ctx, entry_id)
    updates: dict = {}
    if "title" in req.body:
        updates["title"] = _text(req.body, "title")
    if "body" in req.body:
        updates["body"] = _text(
            req.body, "body", required=True, max_chars=MAX_TEXT_CHARS
        )
    if "mood" in req.body:
        updates["mood"] = _mood(req.body)  # null/"" clears the mood
    if "date" in req.body:
        if not req.body.get("date"):
            raise ApiError(400, "date must be a date in YYYY-MM-DD format.")
        updates["entry_date"] = _parse_date(req.body["date"], "date").isoformat()
    if not updates:
        raise ApiError(
            400, "Nothing to update: send at least one of title, body, mood, date."
        )
    updates["updated_at"] = now_iso()
    assignments = ", ".join(f"{col}=?" for col in updates)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            f"UPDATE journal_entries SET {assignments} WHERE id=?",
            (*updates.values(), entry_id),
        )
        row = conn.execute(
            "SELECT * FROM journal_entries WHERE id=?", (entry_id,)
        ).fetchone()
    return _entry(row)


def delete_journal(req):
    entry_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM journal_entries WHERE id=?", (entry_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Journal entry not found.")
    return {"deleted": True, "id": entry_id}


# --------------------------------------------------------------------------
# Goals
# --------------------------------------------------------------------------

def _goal(row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "target_date": row["target_date"],
        "progress": row["progress"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_goal_row(ctx, goal_id: str):
    row = ctx.db(NAME).execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Goal not found.")
    return row


def list_goals(req):
    status = (req.query.get("status") or "").strip().lower()
    if status and status not in GOAL_STATUSES:
        raise ApiError(400, f"Status must be one of: {', '.join(GOAL_STATUSES)}.")
    where, params = (" WHERE status=?", [status]) if status else ("", [])
    rows = req.ctx.db(NAME).execute(
        f"SELECT * FROM goals{where} ORDER BY "
        "CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END, "
        "target_date IS NULL, target_date, rowid",
        params,
    ).fetchall()
    goals = [_goal(r) for r in rows]
    return {"goals": goals, "count": len(goals)}


def create_goal(req):
    title = _text(req.body, "title", required=True)
    description = _text(req.body, "description", max_chars=MAX_TEXT_CHARS)
    target_date = _optional_date(req.body, "target_date")
    progress = _int_in_range(req.body, "progress", 0, 100, 0)
    status = _choice(req.body, "status", GOAL_STATUSES, "active")
    ts = now_iso()
    goal_id = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO goals(id,title,description,target_date,progress,"
            "status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (goal_id, title, description, target_date, progress, status, ts, ts),
        )
        row = conn.execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
    return 201, _goal(row)


def get_goal(req):
    return _goal(_get_goal_row(req.ctx, req.params["id"]))


def update_goal(req):
    goal_id = req.params["id"]
    row = _get_goal_row(req.ctx, goal_id)
    updates: dict = {}
    if "title" in req.body:
        updates["title"] = _text(req.body, "title", required=True)
    if "description" in req.body:
        updates["description"] = _text(
            req.body, "description", max_chars=MAX_TEXT_CHARS
        )
    if "target_date" in req.body:
        updates["target_date"] = _optional_date(req.body, "target_date")
    if "progress" in req.body:
        updates["progress"] = _int_in_range(
            req.body, "progress", 0, 100, row["progress"]
        )
    if "status" in req.body:
        updates["status"] = _choice(req.body, "status", GOAL_STATUSES, row["status"])
    if not updates:
        raise ApiError(
            400,
            "Nothing to update: send at least one of "
            "title, description, target_date, progress, status.",
        )
    updates["updated_at"] = now_iso()
    assignments = ", ".join(f"{col}=?" for col in updates)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            f"UPDATE goals SET {assignments} WHERE id=?",
            (*updates.values(), goal_id),
        )
        row = conn.execute("SELECT * FROM goals WHERE id=?", (goal_id,)).fetchone()
    return _goal(row)


def delete_goal(req):
    goal_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM goals WHERE id=?", (goal_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Goal not found.")
    return {"deleted": True, "id": goal_id}


# --------------------------------------------------------------------------
# Summary (dashboard-style header)
# --------------------------------------------------------------------------

def summary(req):
    today = _today(req)
    db = req.ctx.db(NAME)
    open_tasks = db.execute(
        "SELECT COUNT(*) AS n FROM tasks WHERE status='open'"
    ).fetchone()["n"]
    overdue = db.execute(
        "SELECT COUNT(*) AS n FROM tasks "
        "WHERE status='open' AND due_date IS NOT NULL AND due_date < ?",
        (today.isoformat(),),
    ).fetchone()["n"]
    habit_rows = db.execute("SELECT * FROM habits ORDER BY rowid").fetchall()
    habits = [_habit(req.ctx, r, today) for r in habit_rows]
    week_start, week_end = _week_bounds(today)
    journal_this_week = db.execute(
        "SELECT COUNT(*) AS n FROM journal_entries "
        "WHERE entry_date >= ? AND entry_date <= ?",
        (week_start.isoformat(), week_end.isoformat()),
    ).fetchone()["n"]
    active_goals = db.execute(
        "SELECT COUNT(*) AS n FROM goals WHERE status='active'"
    ).fetchone()["n"]
    return {
        "date": today.isoformat(),
        "open_tasks": open_tasks,
        "overdue_count": overdue,
        "habits_done_today": sum(1 for h in habits if h["done_today"]),
        "habits_total": len(habits),
        "best_streak": max((h["streak"] for h in habits), default=0),
        "journal_entries_this_week": journal_this_week,
        "active_goals": active_goals,
    }


def routes():
    return [
        ("GET", "/api/life-os/summary", summary),
        ("GET", "/api/life-os/tasks", list_tasks),
        ("POST", "/api/life-os/tasks", create_task),
        ("GET", "/api/life-os/tasks/{id}", get_task),
        ("PUT", "/api/life-os/tasks/{id}", update_task),
        ("DELETE", "/api/life-os/tasks/{id}", delete_task),
        ("GET", "/api/life-os/habits", list_habits),
        ("POST", "/api/life-os/habits", create_habit),
        ("GET", "/api/life-os/habits/{id}", get_habit),
        ("PUT", "/api/life-os/habits/{id}", update_habit),
        ("DELETE", "/api/life-os/habits/{id}", delete_habit),
        ("POST", "/api/life-os/habits/{id}/checkins", check_in),
        ("DELETE", "/api/life-os/habits/{id}/checkins/{date}", uncheck),
        ("GET", "/api/life-os/journal", list_journal),
        ("POST", "/api/life-os/journal", create_journal),
        ("GET", "/api/life-os/journal/{id}", get_journal),
        ("PUT", "/api/life-os/journal/{id}", update_journal),
        ("DELETE", "/api/life-os/journal/{id}", delete_journal),
        ("GET", "/api/life-os/goals", list_goals),
        ("POST", "/api/life-os/goals", create_goal),
        ("GET", "/api/life-os/goals/{id}", get_goal),
        ("PUT", "/api/life-os/goals/{id}", update_goal),
        ("DELETE", "/api/life-os/goals/{id}", delete_goal),
    ]
