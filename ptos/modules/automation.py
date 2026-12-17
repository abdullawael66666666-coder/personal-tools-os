"""Automation: allowlisted workflow actions with loop protection.

Safety design (audit D-02 / A-01 lessons):
- Action allowlist ONLY: log_message, set_variable, wait_ms (cap 5000),
  create_backup, emit_event. There is no shell/code action, ever; an
  unknown action is rejected with 400 at save time.
- Trigger chains carry an origin chain (workflow ids) and a depth budget
  (max depth 3). A workflow already in the chain cannot be triggered again
  (direct self-trigger and indirect loops alike); the attempt is recorded
  as a blocked run with the reason instead of silently dropped.
- Per-workflow hourly run cap (settings: automation_hourly_cap, default 60).
- requires_approval workflows create a pending_approval run that executes
  nothing until explicitly approved; rejection is a recorded terminal state.
- Export strips variable VALUES (keys only), including set_variable step
  values, so an exported workflow never leaks stored secrets.
- Partial failure is reported as a failed step + skipped remainder and a
  failed run — never as fake success.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone

from ..core import ApiError, new_id, now_iso, require
from . import backup as backup_module

NAME = "automation"

ALLOWED_ACTIONS = ("log_message", "set_variable", "wait_ms", "create_backup", "emit_event")
MAX_DEPTH = 3
MAX_WAIT_MS = 5000
MAX_STEPS = 50
DEFAULT_HOURLY_CAP = 60
_EVENT_RE = re.compile(r"^[\w.:-]{1,80}$")
_VAR_RE = re.compile(r"\{\{\s*([\w.-]+)\s*\}\}")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    steps_json TEXT NOT NULL,
    variables_json TEXT NOT NULL DEFAULT '{}',
    requires_approval INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    trigger_event TEXT,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    workflow_name TEXT NOT NULL,
    status TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'manual',
    depth INTEGER NOT NULL DEFAULT 0,
    chain_json TEXT NOT NULL DEFAULT '[]',
    step_results_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    reason TEXT,
    created TEXT NOT NULL,
    started TEXT,
    finished TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_workflow_created ON runs(workflow_id, created);
"""


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.executescript(_SCHEMA)


# -- validation -------------------------------------------------------------

def _validate_steps(steps):
    if not isinstance(steps, list) or not steps:
        raise ApiError(400, "steps must be a non-empty list.")
    if len(steps) > MAX_STEPS:
        raise ApiError(400, f"steps is limited to {MAX_STEPS} per workflow.")
    cleaned = []
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ApiError(400, f"Step {i + 1} must be an object with action and params.")
        action = step.get("action")
        if action not in ALLOWED_ACTIONS:
            raise ApiError(
                400,
                f"Step {i + 1}: action {action!r} is not allowed. "
                f"Allowed actions: {', '.join(ALLOWED_ACTIONS)}. "
                "Shell/code actions do not exist in this system.",
            )
        params = step.get("params") or {}
        if not isinstance(params, dict):
            raise ApiError(400, f"Step {i + 1}: params must be an object.")
        if action == "log_message":
            if not isinstance(params.get("message"), str) or not params["message"].strip():
                raise ApiError(400, f"Step {i + 1}: log_message needs a non-empty message.")
            params = {"message": params["message"][:2000]}
        elif action == "set_variable":
            key = params.get("key")
            if not isinstance(key, str) or not re.fullmatch(r"[\w.-]{1,80}", key):
                raise ApiError(400, f"Step {i + 1}: set_variable needs a valid key.")
            if "value" not in params:
                raise ApiError(400, f"Step {i + 1}: set_variable needs a value.")
            params = {"key": key, "value": params["value"]}
        elif action == "wait_ms":
            ms = params.get("ms")
            if isinstance(ms, bool) or not isinstance(ms, int) or not (0 <= ms <= MAX_WAIT_MS):
                raise ApiError(
                    400, f"Step {i + 1}: wait_ms ms must be an integer 0..{MAX_WAIT_MS}."
                )
            params = {"ms": ms}
        elif action == "emit_event":
            event = params.get("event")
            if not isinstance(event, str) or not _EVENT_RE.match(event):
                raise ApiError(400, f"Step {i + 1}: emit_event needs a valid event name.")
            params = {"event": event}
        elif action == "create_backup":
            params = {}
        cleaned.append({"action": action, "params": params})
    return cleaned


def _validate_workflow(body, existing=None):
    merged = dict(existing or {})
    for field in ("name", "steps", "variables", "requires_approval", "enabled",
                  "trigger_event"):
        if field in body:
            merged[field] = body[field]
    name = merged.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ApiError(400, "name is required (max 120 characters).")
    variables = merged.get("variables") or {}
    if not isinstance(variables, dict) or len(variables) > 100:
        raise ApiError(400, "variables must be an object with at most 100 keys.")
    for key in variables:
        if not isinstance(key, str) or not re.fullmatch(r"[\w.-]{1,80}", key):
            raise ApiError(400, f"Invalid variable key: {key!r}.")
    trigger = merged.get("trigger_event") or None
    if trigger is not None and (not isinstance(trigger, str) or not _EVENT_RE.match(trigger)):
        raise ApiError(400, "trigger_event must be a valid event name or null.")
    return {
        "name": name.strip(),
        "steps": _validate_steps(merged.get("steps")),
        "variables": variables,
        "requires_approval": bool(merged.get("requires_approval", False)),
        "enabled": bool(merged.get("enabled", True)),
        "trigger_event": trigger,
    }


# -- row helpers --------------------------------------------------------------

def _workflow_dict(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "steps": json.loads(row["steps_json"]),
        "variables": json.loads(row["variables_json"]),
        "requires_approval": bool(row["requires_approval"]),
        "enabled": bool(row["enabled"]),
        "trigger_event": row["trigger_event"],
        "created": row["created"],
        "updated": row["updated"],
    }


def _run_dict(row):
    return {
        "id": row["id"],
        "workflow_id": row["workflow_id"],
        "workflow_name": row["workflow_name"],
        "status": row["status"],
        "origin": row["origin"],
        "depth": row["depth"],
        "chain": json.loads(row["chain_json"]),
        "step_results": json.loads(row["step_results_json"]),
        "error": row["error"],
        "reason": row["reason"],
        "created": row["created"],
        "started": row["started"],
        "finished": row["finished"],
    }


def _get_workflow(ctx, workflow_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM workflows WHERE id=?", (workflow_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Workflow not found.")
    return _workflow_dict(row)


def _get_run(ctx, run_id):
    row = ctx.db(NAME).execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Run not found.")
    return _run_dict(row)


def _insert_run(ctx, workflow, status, origin, depth, chain, reason=None):
    run_id = new_id()
    with ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO runs(id, workflow_id, workflow_name, status, origin, depth,"
            " chain_json, reason, created) VALUES(?,?,?,?,?,?,?,?,?)",
            (run_id, workflow["id"], workflow["name"], status, origin, depth,
             json.dumps(chain), reason, now_iso()),
        )
    return run_id


def _update_run(ctx, run_id, **fields):
    assignments = ", ".join(f"{key}=?" for key in fields)
    with ctx.write(NAME) as conn:
        conn.execute(
            f"UPDATE runs SET {assignments} WHERE id=?",
            (*fields.values(), run_id),
        )


def _hourly_cap(ctx):
    cap = ctx.get_setting("automation_hourly_cap", DEFAULT_HOURLY_CAP)
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        return DEFAULT_HOURLY_CAP
    return cap


def _runs_last_hour(ctx, workflow_id):
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    row = ctx.db(NAME).execute(
        "SELECT COUNT(*) AS n FROM runs WHERE workflow_id=? AND created>=?"
        " AND status NOT IN ('blocked','rejected','needs_review')",
        (workflow_id, since),
    ).fetchone()
    return row["n"]


# -- execution ----------------------------------------------------------------

def _blocked(ctx, workflow, origin, depth, chain, reason):
    run_id = _insert_run(ctx, workflow, "blocked", origin, depth, chain, reason=reason)
    _update_run(ctx, run_id, finished=now_iso(), error=reason)
    return _get_run(ctx, run_id)


def request_run(ctx, workflow, origin="manual", depth=0, chain=None):
    """Gate-check then execute (or park for approval). Always records a run."""
    chain = list(chain or [])
    if not workflow["enabled"]:
        return _blocked(ctx, workflow, origin, depth, chain,
                        "Workflow is disabled; run blocked.")
    if workflow["id"] in chain:
        return _blocked(
            ctx, workflow, origin, depth, chain,
            "Loop blocked: this workflow is already in the trigger chain "
            f"({' -> '.join(chain)}); a workflow cannot trigger itself.",
        )
    if depth > MAX_DEPTH:
        return _blocked(
            ctx, workflow, origin, depth, chain,
            f"Trigger chain depth {depth} exceeds the maximum of {MAX_DEPTH}; run blocked.",
        )
    cap = _hourly_cap(ctx)
    if _runs_last_hour(ctx, workflow["id"]) >= cap:
        return _blocked(
            ctx, workflow, origin, depth, chain,
            f"Hourly run cap reached ({cap} runs/hour for this workflow); run blocked.",
        )
    if workflow["requires_approval"]:
        run_id = _insert_run(ctx, workflow, "pending_approval", origin, depth, chain,
                             reason="Waiting for human approval; nothing has executed.")
        return _get_run(ctx, run_id)
    run_id = _insert_run(ctx, workflow, "running", origin, depth, chain)
    return _execute(ctx, workflow, run_id, depth, chain)


def _execute(ctx, workflow, run_id, depth, chain):
    _update_run(ctx, run_id, status="running", started=now_iso(), reason=None)
    variables = dict(workflow["variables"])
    results = []
    failure = None
    for index, step in enumerate(workflow["steps"]):
        if failure is not None:
            results.append({"index": index, "action": step["action"],
                            "status": "skipped", "output": None,
                            "error": "Skipped after an earlier step failed."})
            continue
        try:
            output = _run_step(ctx, workflow, step, variables, depth, chain)
            results.append({"index": index, "action": step["action"],
                            "status": "ok", "output": output, "error": None})
        except Exception as exc:  # partial failure must surface, never fake done
            failure = f"Step {index + 1} ({step['action']}) failed: {exc}"
            results.append({"index": index, "action": step["action"],
                            "status": "failed", "output": None, "error": str(exc)})
    _update_run(
        ctx, run_id,
        status="failed" if failure else "completed",
        step_results_json=json.dumps(results),
        error=failure,
        finished=now_iso(),
    )
    return _get_run(ctx, run_id)


def _run_step(ctx, workflow, step, variables, depth, chain):
    action, params = step["action"], step["params"]
    if action == "log_message":
        def substitute(match):
            key = match.group(1)
            if key not in variables:
                raise ValueError(f"variable '{key}' is not set")
            return str(variables[key])
        return {"message": _VAR_RE.sub(substitute, params["message"])}
    if action == "set_variable":
        variables[params["key"]] = params["value"]
        with ctx.write(NAME) as conn:
            row = conn.execute("SELECT variables_json FROM workflows WHERE id=?",
                               (workflow["id"],)).fetchone()
            stored = json.loads(row["variables_json"]) if row else {}
            stored[params["key"]] = params["value"]
            conn.execute("UPDATE workflows SET variables_json=?, updated=? WHERE id=?",
                         (json.dumps(stored), now_iso(), workflow["id"]))
        return {"key": params["key"]}  # value deliberately not echoed into history
    if action == "wait_ms":
        ms = min(int(params["ms"]), MAX_WAIT_MS)
        time.sleep(ms / 1000.0)
        return {"waited_ms": ms}
    if action == "create_backup":
        created = backup_module.create_backup(ctx)
        return {"backup_id": created["id"], "files": len(created["files"])}
    if action == "emit_event":
        triggered = emit_event(ctx, params["event"],
                               origin=f"workflow:{workflow['id']}",
                               depth=depth + 1, chain=chain + [workflow["id"]])
        return {"event": params["event"], "triggered_runs": [
            {"workflow_id": r["workflow_id"], "run_id": r["id"],
             "status": r["status"], "reason": r["reason"]} for r in triggered]}
    raise ValueError(f"action {action!r} is not in the allowlist")  # unreachable post-validation


def emit_event(ctx, event, origin="external", depth=1, chain=None):
    """Trigger every workflow listening for `event`; returns their runs."""
    rows = ctx.db(NAME).execute(
        "SELECT * FROM workflows WHERE trigger_event=? ORDER BY created", (event,)
    ).fetchall()
    return [
        request_run(ctx, _workflow_dict(row), origin=origin, depth=depth, chain=chain)
        for row in rows
    ]


# -- handlers -------------------------------------------------------------------

def list_workflows(req):
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM workflows ORDER BY created"
    ).fetchall()
    return {"workflows": [_workflow_dict(r) for r in rows],
            "allowed_actions": list(ALLOWED_ACTIONS), "max_depth": MAX_DEPTH,
            "hourly_cap": _hourly_cap(req.ctx)}


def create_workflow(req):
    data = _validate_workflow(req.body or {})
    workflow_id, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO workflows(id,name,steps_json,variables_json,requires_approval,"
            "enabled,trigger_event,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
            (workflow_id, data["name"], json.dumps(data["steps"]),
             json.dumps(data["variables"]), int(data["requires_approval"]),
             int(data["enabled"]), data["trigger_event"], ts, ts),
        )
    return 201, _get_workflow(req.ctx, workflow_id)


def get_workflow(req):
    return _get_workflow(req.ctx, req.params["id"])


def update_workflow(req):
    existing = _get_workflow(req.ctx, req.params["id"])
    data = _validate_workflow(req.body or {}, existing=existing)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE workflows SET name=?, steps_json=?, variables_json=?,"
            " requires_approval=?, enabled=?, trigger_event=?, updated=? WHERE id=?",
            (data["name"], json.dumps(data["steps"]), json.dumps(data["variables"]),
             int(data["requires_approval"]), int(data["enabled"]),
             data["trigger_event"], now_iso(), req.params["id"]),
        )
    return _get_workflow(req.ctx, req.params["id"])


def delete_workflow(req):
    _get_workflow(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM workflows WHERE id=?", (req.params["id"],))
    return {"deleted": req.params["id"],
            "note": "Run history is kept for audit."}


def run_workflow(req):
    workflow = _get_workflow(req.ctx, req.params["id"])
    return 201, request_run(req.ctx, workflow, origin="manual", depth=0, chain=[])


def emit(req):
    event = require(req.body or {}, "event")
    if not isinstance(event, str) or not _EVENT_RE.match(event):
        raise ApiError(400, "event must be a valid event name.")
    triggered = emit_event(req.ctx, event, origin="external", depth=1, chain=[])
    return {"event": event, "triggered_runs": triggered}


def list_runs(req):
    limit = req.query.get("limit", "100")
    try:
        limit = max(1, min(int(limit), 500))
    except ValueError:
        raise ApiError(400, "limit must be an integer.")
    clauses, args = [], []
    if req.query.get("workflow_id"):
        clauses.append("workflow_id=?")
        args.append(req.query["workflow_id"])
    if req.query.get("status"):
        clauses.append("status=?")
        args.append(req.query["status"])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = req.ctx.db(NAME).execute(
        f"SELECT * FROM runs{where} ORDER BY created DESC, rowid DESC LIMIT ?",
        (*args, limit),
    ).fetchall()
    return {"runs": [_run_dict(r) for r in rows]}


def get_run(req):
    return _get_run(req.ctx, req.params["id"])


def list_approvals(req):
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM runs WHERE status='pending_approval' ORDER BY created"
    ).fetchall()
    return {"pending_approvals": [_run_dict(r) for r in rows]}


def approve_run(req):
    run = _get_run(req.ctx, req.params["id"])
    if run["status"] != "pending_approval":
        raise ApiError(409, f"Run is '{run['status']}', not pending approval.")
    workflow = _get_workflow(req.ctx, run["workflow_id"])
    if not workflow["enabled"]:
        _update_run(req.ctx, run["id"], status="blocked", finished=now_iso(),
                    error="Workflow was disabled before approval; run blocked.",
                    reason="Workflow is disabled; run blocked.")
        return _get_run(req.ctx, run["id"])
    return _execute(req.ctx, workflow, run["id"], run["depth"], run["chain"])


def reject_run(req):
    run = _get_run(req.ctx, req.params["id"])
    if run["status"] != "pending_approval":
        raise ApiError(409, f"Run is '{run['status']}', not pending approval.")
    _update_run(req.ctx, run["id"], status="rejected", finished=now_iso(),
                reason="Rejected by human reviewer; nothing executed.")
    return _get_run(req.ctx, run["id"])


def _exportable(workflow):
    """Workflow shape with variable VALUES stripped (keys only)."""
    steps = []
    for step in workflow["steps"]:
        params = dict(step["params"])
        if step["action"] == "set_variable":
            params = {"key": params.get("key")}  # value never exported
        steps.append({"action": step["action"], "params": params})
    return {
        "name": workflow["name"],
        "steps": steps,
        "variable_keys": sorted(workflow["variables"]),
        "requires_approval": workflow["requires_approval"],
        "enabled": workflow["enabled"],
        "trigger_event": workflow["trigger_event"],
        "exported_at": now_iso(),
        "note": "Variable values are stripped from exports; re-enter them after import.",
    }


def export_workflow(req):
    return {"workflow": _exportable(_get_workflow(req.ctx, req.params["id"]))}


def export_all(req):
    rows = req.ctx.db(NAME).execute("SELECT * FROM workflows ORDER BY created").fetchall()
    return {"workflows": [_exportable(_workflow_dict(r)) for r in rows]}


def routes():
    return [
        ("GET", "/api/automation/workflows", list_workflows),
        ("POST", "/api/automation/workflows", create_workflow),
        ("GET", "/api/automation/workflows/{id}", get_workflow),
        ("PUT", "/api/automation/workflows/{id}", update_workflow),
        ("POST", "/api/automation/workflows/{id}", update_workflow),
        ("DELETE", "/api/automation/workflows/{id}", delete_workflow),
        ("POST", "/api/automation/workflows/{id}/run", run_workflow),
        ("GET", "/api/automation/workflows/{id}/export", export_workflow),
        ("GET", "/api/automation/export", export_all),
        ("POST", "/api/automation/events", emit),
        ("GET", "/api/automation/runs", list_runs),
        ("GET", "/api/automation/runs/{id}", get_run),
        ("GET", "/api/automation/approvals", list_approvals),
        ("POST", "/api/automation/runs/{id}/approve", approve_run),
        ("POST", "/api/automation/runs/{id}/reject", reject_run),
    ]
