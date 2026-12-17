"""Data Extraction: datasets, reviewed records, safe regex rules, CSV export.

Imported (and manually added) records always enter as ``pending`` — a status
in the payload is ignored, never auto-approved — until a human approves or
rejects them. Regex extraction is bounded (pattern/text/field caps) and
rejects obvious nested-quantifier patterns such as ``(a+)+``. CSV export
formula-guards every string cell so spreadsheet apps cannot execute it.
"""
from __future__ import annotations

import csv
import io
import json
import re

from ..core import ApiError, new_id, now_iso, require

NAME = "data-extraction"

STATUSES = ("pending", "approved", "rejected")
MAX_RECORD_JSON_CHARS = 100_000
MAX_IMPORT_RECORDS = 5_000
MAX_EXTRACT_TEXT_CHARS = 100_000
MAX_PATTERN_CHARS = 500
MAX_FIELDS = 50

# Obvious catastrophic-backtracking shapes:
#   (a+)+  (.*)*  (\w+\s?)*  (a+){2,}   -- quantified group containing a quantifier
_NESTED_QUANTIFIER = re.compile(
    r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*(?:[+*?]|\{\d+(?:,\d*)?\})"
)
#   ((a)+)+  -- quantified group whose content ends in a quantified group
_NESTED_GROUP = re.compile(r"\)\s*[+*]\s*\)\s*(?:[+*?]|\{\d+(?:,\d*)?\})")
# Backreferences make matching cost hard to bound; rules don't need them.
_BACKREFERENCE = re.compile(r"\\[1-9]|\(\?P=")


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS datasets (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY,
                dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
                data_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_records_dataset "
            "ON records(dataset_id, status)"
        )


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _dataset(row, record_count=None) -> dict:
    out = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "created_at": row["created_at"],
    }
    if record_count is not None:
        out["record_count"] = record_count
    return out


def _record(row) -> dict:
    return {
        "id": row["id"],
        "dataset_id": row["dataset_id"],
        "data": json.loads(row["data_json"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _require_dataset(ctx, dataset_id: str):
    row = ctx.db(NAME).execute(
        "SELECT * FROM datasets WHERE id=?", (dataset_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Dataset not found.")
    return row


def _validate_record_data(data) -> str:
    if not isinstance(data, dict) or not data:
        raise ApiError(400, "Record data must be a non-empty JSON object.")
    encoded = json.dumps(data, ensure_ascii=False)
    if len(encoded) > MAX_RECORD_JSON_CHARS:
        raise ApiError(413, "Record too large (100,000 character JSON limit).")
    return encoded


def _insert_record(conn, dataset_id: str, encoded: str) -> str:
    record_id = new_id()
    ts = now_iso()
    conn.execute(
        "INSERT INTO records(id,dataset_id,data_json,status,created_at,updated_at) "
        "VALUES(?,?,?,'pending',?,?)",
        (record_id, dataset_id, encoded, ts, ts),
    )
    return record_id


# --------------------------------------------------------------------------
# Datasets & records
# --------------------------------------------------------------------------

def list_datasets(req):
    rows = req.ctx.db(NAME).execute(
        "SELECT d.*, (SELECT COUNT(*) FROM records r WHERE r.dataset_id=d.id) "
        "AS record_count FROM datasets d ORDER BY d.rowid"
    ).fetchall()
    sets = [_dataset(r, record_count=r["record_count"]) for r in rows]
    return {"datasets": sets, "count": len(sets)}


def create_dataset(req):
    name = str(require(req.body, "name")).strip()
    description = str(req.body.get("description") or "").strip()
    with req.ctx.write(NAME) as conn:
        clash = conn.execute(
            "SELECT id FROM datasets WHERE lower(name)=lower(?)", (name,)
        ).fetchone()
        if clash is not None:
            raise ApiError(409, f"A dataset named '{name}' already exists.")
        dataset_id = new_id()
        conn.execute(
            "INSERT INTO datasets(id,name,description,created_at) VALUES(?,?,?,?)",
            (dataset_id, name, description, now_iso()),
        )
        row = conn.execute("SELECT * FROM datasets WHERE id=?", (dataset_id,)).fetchone()
    return 201, _dataset(row, record_count=0)


def delete_dataset(req):
    dataset_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM datasets WHERE id=?", (dataset_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Dataset not found.")
    return {"deleted": True, "id": dataset_id}


def list_records(req):
    dataset_id = req.params["id"]
    _require_dataset(req.ctx, dataset_id)
    status = (req.query.get("status") or "").strip().lower()
    if status and status not in STATUSES:
        raise ApiError(400, f"Status must be one of: {', '.join(STATUSES)}.")
    clauses, params = ["dataset_id=?"], [dataset_id]
    if status:
        clauses.append("status=?")
        params.append(status)
    rows = req.ctx.db(NAME).execute(
        f"SELECT * FROM records WHERE {' AND '.join(clauses)} "
        "ORDER BY rowid LIMIT 5000",
        params,
    ).fetchall()
    records = [_record(r) for r in rows]
    return {"records": records, "count": len(records), "dataset_id": dataset_id}


def create_record(req):
    dataset_id = req.params["id"]
    _require_dataset(req.ctx, dataset_id)
    # {"data": {...}} wraps the record; a bare object is the record itself.
    data = req.body["data"] if set(req.body) == {"data"} else req.body
    encoded = _validate_record_data(data)
    with req.ctx.write(NAME) as conn:
        record_id = _insert_record(conn, dataset_id, encoded)
        row = conn.execute("SELECT * FROM records WHERE id=?", (record_id,)).fetchone()
    return 201, _record(row)


def _records_from_csv(csv_text: str) -> tuple[list, list]:
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames or not any((f or "").strip() for f in reader.fieldnames):
        raise ApiError(400, "CSV import needs a header row.")
    records, errors = [], []
    for index, row in enumerate(reader):
        cleaned = {
            (k or "").strip(): (v if v is not None else "")
            for k, v in row.items() if k is not None
        }
        if not any(str(v).strip() for v in cleaned.values()):
            continue  # blank line, not an error
        if None in row or (row.get(None)):
            errors.append({"index": index, "error": "Row has more cells than the header."})
            continue
        records.append(cleaned)
    return records, errors


def import_records(req):
    """Import from {records:[...]}, {json_text:"[...]"} or {csv_text:"..."}.

    Every imported record lands as pending; per-item failures are reported,
    never silently dropped.
    """
    dataset_id = req.params["id"]
    _require_dataset(req.ctx, dataset_id)
    body = req.body
    errors: list = []
    if isinstance(body.get("records"), list):
        items = body["records"]
    elif isinstance(body.get("json_text"), str):
        try:
            parsed = json.loads(body["json_text"])
        except ValueError as exc:
            raise ApiError(400, f"json_text is not valid JSON: {exc}")
        if isinstance(parsed, dict) and isinstance(parsed.get("records"), list):
            parsed = parsed["records"]
        if not isinstance(parsed, list):
            raise ApiError(400, "json_text must be a JSON list of objects.")
        items = parsed
    elif isinstance(body.get("csv_text"), str):
        items, errors = _records_from_csv(body["csv_text"])
    else:
        raise ApiError(400, "Provide one of: records (list), json_text, or csv_text.")
    if not items and not errors:
        raise ApiError(400, "Nothing to import: the provided list/text is empty.")
    if len(items) > MAX_IMPORT_RECORDS:
        raise ApiError(413, f"Import too large (max {MAX_IMPORT_RECORDS} records per request).")

    imported = 0
    with req.ctx.write(NAME) as conn:
        for index, item in enumerate(items):
            try:
                encoded = _validate_record_data(item)
            except ApiError as exc:
                errors.append({"index": index, "error": exc.message})
                continue
            _insert_record(conn, dataset_id, encoded)
            imported += 1
    return {
        "imported": imported,
        "skipped": len(errors),
        "errors": errors,
        "status": "pending",
        "dataset_id": dataset_id,
    }


def _set_record_status(req, status: str):
    record_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute(
            "UPDATE records SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), record_id),
        )
        if cur.rowcount == 0:
            raise ApiError(404, "Record not found.")
        row = conn.execute("SELECT * FROM records WHERE id=?", (record_id,)).fetchone()
    return _record(row)


def approve_record(req):
    return _set_record_status(req, "approved")


def reject_record(req):
    return _set_record_status(req, "rejected")


def delete_record(req):
    record_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM records WHERE id=?", (record_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Record not found.")
    return {"deleted": True, "id": record_id}


# --------------------------------------------------------------------------
# CSV export with formula-injection guard
# --------------------------------------------------------------------------

_FORMULA_LEADERS = ("=", "+", "-", "@", "|")


def guard_cell(value) -> str:
    """Stringify a cell and neutralise spreadsheet formula injection.

    String cells whose first meaningful character is =, +, -, @ or | (after
    any leading spaces), or that start with a tab/CR, get an apostrophe
    prefix. Genuine JSON numbers/booleans are not formulas and pass through.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    stripped = text.lstrip(" ")
    if text[:1] in ("\t", "\r") or stripped[:1] in _FORMULA_LEADERS:
        return "'" + text
    return text


def export_dataset(req):
    dataset_id = req.params["id"]
    dataset = _require_dataset(req.ctx, dataset_id)
    fmt = (req.query.get("format") or "csv").strip().lower()
    status = (req.query.get("status") or "approved").strip().lower()
    if fmt not in ("csv", "json"):
        raise ApiError(400, "Export format must be 'csv' or 'json'.")
    if status not in STATUSES + ("all",):
        raise ApiError(400, f"Status must be one of: {', '.join(STATUSES)}, all.")

    clauses, params = ["dataset_id=?"], [dataset_id]
    if status != "all":
        clauses.append("status=?")
        params.append(status)
    rows = req.ctx.db(NAME).execute(
        f"SELECT * FROM records WHERE {' AND '.join(clauses)} ORDER BY rowid",
        params,
    ).fetchall()
    records = [_record(r) for r in rows]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", dataset["name"]).strip("-") or "dataset"

    if fmt == "json":
        content = json.dumps([r["data"] for r in records], indent=2, ensure_ascii=False)
        return {"filename": f"{stem}.json", "content": content,
                "count": len(records), "status_filter": status}

    columns: list[str] = []
    for record in records:
        for key in record["data"]:
            if key not in columns:
                columns.append(key)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    if columns:
        writer.writerow([guard_cell(c) for c in columns])
        for record in records:
            writer.writerow([guard_cell(record["data"].get(c)) for c in columns])
    return {"filename": f"{stem}.csv", "content": buffer.getvalue(),
            "count": len(records), "status_filter": status}


# --------------------------------------------------------------------------
# Rules extraction (bounded regex)
# --------------------------------------------------------------------------

def _compile_field(field) -> tuple[str, re.Pattern, int | None]:
    if not isinstance(field, dict):
        raise ApiError(400, "Each field must be an object {name, pattern}.")
    name = str(require(field, "name")).strip()
    pattern = require(field, "pattern")
    if not isinstance(pattern, str) or not pattern:
        raise ApiError(400, f"Field '{name}': pattern must be a non-empty string.")
    if len(pattern) > MAX_PATTERN_CHARS:
        raise ApiError(
            400,
            f"Field '{name}': pattern too long ({len(pattern)} chars, "
            f"max {MAX_PATTERN_CHARS}).",
        )
    if _NESTED_QUANTIFIER.search(pattern) or _NESTED_GROUP.search(pattern):
        raise ApiError(
            400,
            f"Field '{name}': pattern rejected — nested quantifiers like "
            "(a+)+ can hang the matcher (catastrophic backtracking). "
            "Rewrite it without quantifying a group that already contains "
            "a quantifier.",
        )
    if _BACKREFERENCE.search(pattern):
        raise ApiError(
            400,
            f"Field '{name}': pattern rejected — backreferences are not "
            "allowed in extraction rules.",
        )
    group = field.get("group")
    if group is not None and (not isinstance(group, int) or isinstance(group, bool) or group < 0):
        raise ApiError(400, f"Field '{name}': group must be a non-negative integer.")
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise ApiError(400, f"Field '{name}': invalid regex: {exc}")
    if group is not None and group > compiled.groups:
        raise ApiError(
            400,
            f"Field '{name}': group {group} does not exist "
            f"(pattern has {compiled.groups} group(s)).",
        )
    return name, compiled, group


def extract(req):
    text = require(req.body, "text")
    if not isinstance(text, str):
        raise ApiError(400, "text must be a string.")
    if len(text) > MAX_EXTRACT_TEXT_CHARS:
        raise ApiError(
            413,
            f"text too large ({len(text)} chars, max {MAX_EXTRACT_TEXT_CHARS}).",
        )
    fields = req.body.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ApiError(400, "Provide a non-empty 'fields' list of {name, pattern}.")
    if len(fields) > MAX_FIELDS:
        raise ApiError(413, f"Too many fields (max {MAX_FIELDS} per request).")

    results, values, missing = [], {}, []
    seen_names: set[str] = set()
    for field in fields:
        name, compiled, group = _compile_field(field)
        if name in seen_names:
            raise ApiError(400, f"Duplicate field name: '{name}'.")
        seen_names.add(name)
        match = compiled.search(text)
        if match is None:
            results.append({"name": name, "found": False, "value": None})
            values[name] = None
            missing.append(name)
        else:
            use_group = group if group is not None else (1 if compiled.groups else 0)
            value = match.group(use_group)
            results.append({"name": name, "found": value is not None, "value": value})
            values[name] = value
            if value is None:
                missing.append(name)
    return {
        "results": results,
        "values": values,
        "found_count": len(fields) - len(missing),
        "missing": missing,
    }


def routes():
    return [
        ("GET", "/api/data/datasets", list_datasets),
        ("POST", "/api/data/datasets", create_dataset),
        ("DELETE", "/api/data/datasets/{id}", delete_dataset),
        ("GET", "/api/data/datasets/{id}/records", list_records),
        ("POST", "/api/data/datasets/{id}/records", create_record),
        ("POST", "/api/data/datasets/{id}/import", import_records),
        ("GET", "/api/data/datasets/{id}/export", export_dataset),
        ("POST", "/api/data/records/{id}/approve", approve_record),
        ("POST", "/api/data/records/{id}/reject", reject_record),
        ("DELETE", "/api/data/records/{id}", delete_record),
        ("POST", "/api/data/extract", extract),
    ]
