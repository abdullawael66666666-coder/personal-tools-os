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
- Import is the mirror gate: an imported workflow lands DISABLED with
  status 'needs-review', variable/secret values in the payload are stripped
  (never stored) and reported, and it cannot run, be triggered, or be
  enabled until a human explicitly approves the import
  (needs-review -> disabled-approved); only then may the normal enable
  path (update with enabled=true) turn it on (status -> 'active').
  Name collisions get an " (imported)" suffix, never an overwrite.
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
MAX_IMPORT_BYTES = 256 * 1024
MAX_VARIABLE_KEYS = 100
MAX_MESSAGE_CHARS = 2000
STATUS_ACTIVE = "active"
STATUS_NEEDS_REVIEW = "needs-review"
STATUS_DISABLED_APPROVED = "disabled-approved"
# Import accepts only the export shape (plus value-bearing fields, which are
# stripped). Anything else is a validation problem, listed, never ignored.
_IMPORT_FIELDS = {"name", "steps", "variable_keys", "variables",
                  "requires_approval", "enabled", "trigger_event",
                  "trigger_type", "exported_at", "note"}
_ALLOWED_TRIGGER_TYPES = (None, "manual", "event")
_SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|secret|token|passw(or)?d|credential|auth|private[_-]?key"
    r"|access[_-]?key|client[_-]?secret)", re.IGNORECASE)
_SECRET_VALUE_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|AKIA[0-9A-Z]{12,}"
    r"|Bearer\s+\S+|(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+)",
    re.IGNORECASE)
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
    status TEXT NOT NULL DEFAULT 'active',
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


def _ensure_status_column(ctx):
    """Add workflows.status to pre-import databases (incl. restored ones)."""
    with ctx.write(NAME) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(workflows)")}
        if cols and "status" not in cols:
            conn.execute(
                "ALTER TABLE workflows ADD COLUMN status TEXT NOT NULL"
                " DEFAULT 'active'")


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.executescript(_SCHEMA)
    _ensure_status_column(ctx)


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
        # Tolerate a restored pre-import DB that lacks the column.
        "status": row["status"] if "status" in row.keys() else STATUS_ACTIVE,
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
    if workflow.get("status") == STATUS_NEEDS_REVIEW:
        # Defense in depth: even if `enabled` were flipped in the DB, an
        # unapproved import never runs or triggers.
        return _blocked(
            ctx, workflow, origin, depth, chain,
            "Workflow is needs-review (imported, not yet approved); "
            "run blocked until a human approves the import.")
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
    _ensure_status_column(req.ctx)
    data = _validate_workflow(req.body or {})
    workflow_id, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO workflows(id,name,steps_json,variables_json,requires_approval,"
            "enabled,status,trigger_event,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (workflow_id, data["name"], json.dumps(data["steps"]),
             json.dumps(data["variables"]), int(data["requires_approval"]),
             int(data["enabled"]), STATUS_ACTIVE, data["trigger_event"], ts, ts),
        )
    return 201, _get_workflow(req.ctx, workflow_id)


def get_workflow(req):
    return _get_workflow(req.ctx, req.params["id"])


def update_workflow(req):
    _ensure_status_column(req.ctx)
    existing = _get_workflow(req.ctx, req.params["id"])
    data = _validate_workflow(req.body or {}, existing=existing)
    status = existing.get("status", STATUS_ACTIVE)
    if status == STATUS_NEEDS_REVIEW and data["enabled"]:
        raise ApiError(
            409, "This workflow is needs-review (imported, not yet approved). "
                 "Approve the import first; enabling directly from "
                 "needs-review is refused.")
    if status == STATUS_DISABLED_APPROVED and data["enabled"]:
        status = STATUS_ACTIVE  # approved import now joins the normal lifecycle
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE workflows SET name=?, steps_json=?, variables_json=?,"
            " requires_approval=?, enabled=?, status=?, trigger_event=?,"
            " updated=? WHERE id=?",
            (data["name"], json.dumps(data["steps"]), json.dumps(data["variables"]),
             int(data["requires_approval"]), int(data["enabled"]), status,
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
    if workflow.get("status") == STATUS_NEEDS_REVIEW:
        _update_run(req.ctx, run["id"], status="blocked", finished=now_iso(),
                    error="Workflow is needs-review (imported, not yet "
                          "approved); run blocked.",
                    reason="Imported workflow not yet approved; run blocked.")
        return _get_run(req.ctx, run["id"])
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


# -- import -------------------------------------------------------------------
# Strict, all-problems validation. Nothing is imported when any problem is
# found (no partial/silent import); value-bearing fields are stripped and
# reported instead of rejected, because exports strip them by design and a
# hand-assembled payload must not smuggle secrets into storage either.

def _import_rejected(problems):
    message = (f"Import rejected ({len(problems)} problem(s)); "
               "nothing was imported:\n"
               + "\n".join(f"- {p}" for p in problems))
    return 400, {"error": message, "problems": problems, "imported": False}


def _unwrap_import_body(body):
    """Return (payload_dict, problems). Accepts the export shape directly,
    {"workflow": {...}}, or {"json"|"content": "<pasted/file text>"}."""
    if not isinstance(body, dict) or not body:
        return None, ["Request body must be a workflow object, "
                      "{\"workflow\": {...}}, or {\"json\": \"<exported JSON text>\"}."]
    raw_text = None
    for key in ("json", "content"):
        if key in body:
            raw_text = body[key]
            break
    if raw_text is not None:
        if not isinstance(raw_text, str) or not raw_text.strip():
            return None, ["Pasted/file content is empty; provide exported "
                          "workflow JSON text."]
        if len(raw_text.encode("utf-8")) > MAX_IMPORT_BYTES:
            return None, [f"Import payload exceeds the {MAX_IMPORT_BYTES} byte cap."]
        try:
            parsed = json.loads(raw_text)
        except ValueError as exc:
            return None, [f"Malformed JSON: {exc}. Fix the JSON and retry; "
                          "nothing was imported."]
        body = parsed
    else:
        if len(json.dumps(body).encode("utf-8")) > MAX_IMPORT_BYTES:
            return None, [f"Import payload exceeds the {MAX_IMPORT_BYTES} byte cap."]
    if not isinstance(body, dict):
        return None, ["Imported JSON must be an object (one exported workflow), "
                      f"not {type(body).__name__}."]
    if "workflows" in body:
        return None, ["This looks like an export-all file (\"workflows\" list). "
                      "Import one workflow at a time so each can be reviewed."]
    if "workflow" in body:
        extra = sorted(set(body) - {"workflow"})
        if extra:
            return None, [f"Unknown top-level field(s) beside \"workflow\": "
                          f"{', '.join(extra)}."]
        if not isinstance(body["workflow"], dict):
            return None, ["\"workflow\" must be an object (the exported shape)."]
        return body["workflow"], []
    return body, []


def _validate_import(payload):
    """Return (cleaned, problems, report). cleaned is None when problems."""
    problems, warnings, stripped, needs_reentry = [], [], [], []

    unknown = sorted(set(payload) - _IMPORT_FIELDS)
    if unknown:
        problems.append(f"Unknown field(s): {', '.join(unknown)}. Allowed: "
                        f"{', '.join(sorted(_IMPORT_FIELDS))}.")

    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        problems.append("name is required and must be a non-empty string.")
        name = ""
    elif len(name.strip()) > 120:
        problems.append("name exceeds 120 characters.")
    name = name.strip() if isinstance(name, str) else ""

    for flag in ("requires_approval", "enabled"):
        if flag in payload and not isinstance(payload[flag], bool):
            problems.append(f"{flag} must be true or false.")
    if payload.get("enabled") is True:
        warnings.append("Payload had enabled=true; imported workflows always "
                        "land disabled (needs-review) regardless.")
    for text_field in ("exported_at", "note"):
        if text_field in payload and not isinstance(payload[text_field], str):
            problems.append(f"{text_field} must be a string when present.")

    trigger_type = payload.get("trigger_type")
    if trigger_type not in _ALLOWED_TRIGGER_TYPES:
        problems.append(f"Unknown trigger type {trigger_type!r}. Allowed: "
                        "\"manual\", \"event\", or omitted (trigger_event).")
    trigger = payload.get("trigger_event")
    if trigger is not None and (not isinstance(trigger, str)
                                or not _EVENT_RE.match(trigger)):
        problems.append("trigger_event must be a valid event name "
                        "([A-Za-z0-9_.:-], max 80 chars) or null.")
        trigger = None
    if trigger_type == "event" and not trigger:
        problems.append("trigger_type \"event\" needs a trigger_event name.")
    if trigger_type == "manual" and trigger:
        problems.append("trigger_type \"manual\" conflicts with trigger_event; "
                        "use one or the other.")

    # Variable keys are kept (blank values); values are NEVER imported.
    variable_keys = []
    raw_keys = payload.get("variable_keys", [])
    if not isinstance(raw_keys, list):
        problems.append("variable_keys must be a list of key names.")
        raw_keys = []
    for key in raw_keys:
        if not isinstance(key, str) or not re.fullmatch(r"[\w.-]{1,80}", key):
            problems.append(f"Invalid variable key in variable_keys: {key!r}.")
        elif key in variable_keys:
            warnings.append(f"Duplicate variable key {key!r} ignored.")
        else:
            variable_keys.append(key)
    raw_vars = payload.get("variables", {})
    if not isinstance(raw_vars, dict):
        problems.append("variables must be an object when present.")
        raw_vars = {}
    for key, value in raw_vars.items():
        if not isinstance(key, str) or not re.fullmatch(r"[\w.-]{1,80}", key):
            problems.append(f"Invalid variable key: {key!r}.")
            continue
        if key not in variable_keys:
            variable_keys.append(key)
        if value is not None and value != "":
            stripped.append(f"variables.{key} value stripped (not imported)")
    if len(variable_keys) > MAX_VARIABLE_KEYS:
        problems.append(f"variables is limited to {MAX_VARIABLE_KEYS} keys.")
    for key in variable_keys:
        needs_reentry.append(f"variable '{key}' value (blank; re-enter it)")
        if _SECRET_KEY_RE.search(key):
            warnings.append(f"Variable '{key}' looks secret-bearing; its value "
                            "was blanked and must be re-entered locally.")

    steps_in = payload.get("steps")
    cleaned_steps = []
    if not isinstance(steps_in, list) or not steps_in:
        problems.append("steps must be a non-empty list.")
        steps_in = []
    if len(steps_in) > MAX_STEPS:
        problems.append(f"steps is limited to {MAX_STEPS} per workflow "
                        f"(got {len(steps_in)}).")
    for i, step in enumerate(steps_in[:MAX_STEPS]):
        label = f"Step {i + 1}"
        if not isinstance(step, dict):
            problems.append(f"{label} must be an object with action and params.")
            continue
        extra_keys = sorted(set(step) - {"action", "params"})
        if extra_keys:
            problems.append(f"{label}: unknown field(s): {', '.join(extra_keys)}.")
        action = step.get("action")
        if action not in ALLOWED_ACTIONS:
            problems.append(
                f"{label}: action {action!r} is not allowed. Allowed actions: "
                f"{', '.join(ALLOWED_ACTIONS)}. Shell/code actions do not "
                "exist in this system.")
            continue
        params = step.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            problems.append(f"{label}: params must be an object.")
            continue
        known = {"log_message": {"message"}, "set_variable": {"key", "value"},
                 "wait_ms": {"ms"}, "emit_event": {"event"},
                 "create_backup": set()}[action]
        for key in sorted(set(params) - known):
            value = params[key]
            if _SECRET_KEY_RE.search(str(key)) or (
                    isinstance(value, str) and _SECRET_VALUE_RE.search(value)):
                stripped.append(f"{label} param '{key}' blanked "
                                "(secret-looking; not imported)")
                needs_reentry.append(f"{label} param '{key}' (blanked; "
                                     "re-enter locally if needed)")
            else:
                problems.append(f"{label}: unknown param {key!r} for {action}.")
        if action == "log_message":
            message = params.get("message")
            if not isinstance(message, str) or not message.strip():
                problems.append(f"{label}: log_message needs a non-empty message.")
                continue
            if len(message) > MAX_MESSAGE_CHARS:
                problems.append(f"{label}: message exceeds "
                                f"{MAX_MESSAGE_CHARS} characters.")
                continue
            if _SECRET_VALUE_RE.search(message):
                message = _SECRET_VALUE_RE.sub("[blanked: re-enter secret]",
                                               message)
                stripped.append(f"{label} message contained a secret-looking "
                                "value; it was blanked")
                needs_reentry.append(f"{label} message secret (blanked; "
                                     "re-enter locally)")
            cleaned_steps.append({"action": action,
                                  "params": {"message": message}})
        elif action == "set_variable":
            key = params.get("key")
            if not isinstance(key, str) or not re.fullmatch(r"[\w.-]{1,80}", key):
                problems.append(f"{label}: set_variable needs a valid key.")
                continue
            if params.get("value") is not None and params.get("value") != "":
                stripped.append(f"{label} set_variable '{key}' value stripped "
                                "(not imported)")
            needs_reentry.append(f"{label} set_variable '{key}' value "
                                 "(blank; re-enter it)")
            if _SECRET_KEY_RE.search(key):
                warnings.append(f"{label} set_variable key '{key}' looks "
                                "secret-bearing; value blanked for re-entry.")
            cleaned_steps.append({"action": action,
                                  "params": {"key": key, "value": ""}})
        elif action == "wait_ms":
            ms = params.get("ms")
            if isinstance(ms, bool) or not isinstance(ms, int) \
                    or not (0 <= ms <= MAX_WAIT_MS):
                problems.append(f"{label}: wait_ms ms must be an integer "
                                f"0..{MAX_WAIT_MS}.")
                continue
            cleaned_steps.append({"action": action, "params": {"ms": ms}})
        elif action == "emit_event":
            event = params.get("event")
            if not isinstance(event, str) or not _EVENT_RE.match(event):
                problems.append(f"{label}: emit_event needs a valid event name.")
                continue
            cleaned_steps.append({"action": action, "params": {"event": event}})
        else:  # create_backup
            cleaned_steps.append({"action": action, "params": {}})

    report = {"stripped_values": len(stripped), "stripped": stripped,
              "warnings": warnings, "needs_reentry": needs_reentry}
    if problems:
        return None, problems, report
    cleaned = {
        "name": name,
        "steps": cleaned_steps,
        "variables": {key: "" for key in variable_keys},
        "requires_approval": bool(payload.get("requires_approval", False)),
        "trigger_event": trigger,
    }
    return cleaned, [], report


def import_workflow(req):
    _ensure_status_column(req.ctx)
    payload, problems = _unwrap_import_body(req.body or {})
    if problems:
        return _import_rejected(problems)
    cleaned, problems, report = _validate_import(payload)
    if problems:
        return _import_rejected(problems)
    # Name collision: suffix, never overwrite ("Name (imported)", then 2, 3…).
    existing = {row["name"] for row in req.ctx.db(NAME).execute(
        "SELECT name FROM workflows").fetchall()}
    original_name = cleaned["name"]
    final_name, collision = original_name, original_name in existing
    if collision:
        suffix, n = " (imported)", 1
        while final_name in existing:
            suffix = " (imported)" if n == 1 else f" (imported {n})"
            final_name = original_name[:120 - len(suffix)].rstrip() + suffix
            n += 1
    workflow_id, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO workflows(id,name,steps_json,variables_json,"
            "requires_approval,enabled,status,trigger_event,created,updated)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (workflow_id, final_name, json.dumps(cleaned["steps"]),
             json.dumps(cleaned["variables"]),
             int(cleaned["requires_approval"]), 0, STATUS_NEEDS_REVIEW,
             cleaned["trigger_event"], ts, ts),
        )
    report.update({
        "status": STATUS_NEEDS_REVIEW, "enabled": False,
        "name_collision": collision, "original_name": original_name,
        "imported_name": final_name,
        "next_step": "Review the workflow, re-enter blanked values, then "
                     "approve the import; it stays disabled until you "
                     "explicitly enable it after approval.",
    })
    return 201, {"workflow": _get_workflow(req.ctx, workflow_id),
                 "import_report": report}


def approve_import(req):
    """Human approval gate: needs-review -> disabled-approved (still off)."""
    _ensure_status_column(req.ctx)
    workflow = _get_workflow(req.ctx, req.params["id"])
    if workflow.get("status") != STATUS_NEEDS_REVIEW:
        raise ApiError(
            409, f"Workflow status is '{workflow.get('status')}', not "
                 "needs-review; only an unapproved import can be approved.")
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE workflows SET status=?, enabled=0, updated=? WHERE id=?",
            (STATUS_DISABLED_APPROVED, now_iso(), req.params["id"]))
    approved = _get_workflow(req.ctx, req.params["id"])
    return {"workflow": approved,
            "note": "Import approved. The workflow is still disabled; "
                    "enable it explicitly when ready."}


def routes():
    return [
        ("GET", "/api/automation/workflows", list_workflows),
        ("POST", "/api/automation/workflows", create_workflow),
        # Must precede /workflows/{id} so "import" is not taken as an id.
        ("POST", "/api/automation/workflows/import", import_workflow),
        ("GET", "/api/automation/workflows/{id}", get_workflow),
        ("PUT", "/api/automation/workflows/{id}", update_workflow),
        ("POST", "/api/automation/workflows/{id}", update_workflow),
        ("DELETE", "/api/automation/workflows/{id}", delete_workflow),
        ("POST", "/api/automation/workflows/{id}/run", run_workflow),
        ("POST", "/api/automation/workflows/{id}/approve-import", approve_import),
        ("GET", "/api/automation/workflows/{id}/export", export_workflow),
        ("GET", "/api/automation/export", export_all),
        ("POST", "/api/automation/events", emit),
        ("GET", "/api/automation/runs", list_runs),
        ("GET", "/api/automation/runs/{id}", get_run),
        ("GET", "/api/automation/approvals", list_approvals),
        ("POST", "/api/automation/runs/{id}/approve", approve_run),
        ("POST", "/api/automation/runs/{id}/reject", reject_run),
    ]
