"""Knowledge Engine: scoped collections, reviewed notes, source-only answers.

Collections are hard scopes: when a ``collection_id`` is given, search and
asking never look outside it. Notes always enter as ``pending`` (any status
in the payload is ignored) and only become usable after a human approves
them. ``/ask`` is extractive only — sentences copied from approved notes in
the requested scope, each with its note citation; no match means an honest
empty answer, never invented text.
"""
from __future__ import annotations

import re

from ..core import ApiError, new_id, now_iso, require

NAME = "knowledge"

STATUSES = ("pending", "approved", "rejected")
MAX_BODY_CHARS = 1_000_000
MAX_IMPORT_NOTES = 500
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "was",
    "were", "what", "which", "who", "how", "why", "when", "where", "does",
    "do", "did", "for", "with", "on", "at", "by", "from", "that", "this",
    "it", "as", "be", "can", "should", "would", "about", "into", "than",
}


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS collections (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_notes_collection "
            "ON notes(collection_id, status)"
        )


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _collection(row, note_count=None) -> dict:
    out = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "created_at": row["created_at"],
    }
    if note_count is not None:
        out["note_count"] = note_count
    return out


def _note(row) -> dict:
    return {
        "id": row["id"],
        "collection_id": row["collection_id"],
        "title": row["title"],
        "body": row["body"],
        "source": row["source"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _require_collection(ctx, collection_id: str):
    row = ctx.db(NAME).execute(
        "SELECT * FROM collections WHERE id=?", (collection_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Collection not found.")
    return row


def _get_note_row(ctx, note_id: str):
    row = ctx.db(NAME).execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Note not found.")
    return row


def _validate_note_payload(item) -> tuple[str, str, str]:
    if not isinstance(item, dict):
        raise ApiError(400, "Each note must be an object with title and body.")
    title = str(require(item, "title")).strip()
    body = require(item, "body")
    if not isinstance(body, str) or not body.strip():
        raise ApiError(400, "Missing required field: body")
    if len(body) > MAX_BODY_CHARS:
        raise ApiError(413, "Note body too large (1,000,000 character limit).")
    source = str(item.get("source") or "").strip()
    return title, body, source


def _insert_note(conn, collection_id: str, title: str, body: str, source: str) -> str:
    note_id = new_id()
    ts = now_iso()
    conn.execute(
        "INSERT INTO notes(id,collection_id,title,body,source,status,created_at,updated_at) "
        "VALUES(?,?,?,?,?,'pending',?,?)",
        (note_id, collection_id, title, body, source, ts, ts),
    )
    return note_id


# --------------------------------------------------------------------------
# Collections
# --------------------------------------------------------------------------

def list_collections(req):
    rows = req.ctx.db(NAME).execute(
        "SELECT c.*, (SELECT COUNT(*) FROM notes n WHERE n.collection_id=c.id) "
        "AS note_count FROM collections c ORDER BY c.rowid"
    ).fetchall()
    cols = [_collection(r, note_count=r["note_count"]) for r in rows]
    return {"collections": cols, "count": len(cols)}


def create_collection(req):
    name = str(require(req.body, "name")).strip()
    description = str(req.body.get("description") or "").strip()
    with req.ctx.write(NAME) as conn:
        clash = conn.execute(
            "SELECT id FROM collections WHERE lower(name)=lower(?)", (name,)
        ).fetchone()
        if clash is not None:
            raise ApiError(409, f"A collection named '{name}' already exists.")
        col_id = new_id()
        conn.execute(
            "INSERT INTO collections(id,name,description,created_at) VALUES(?,?,?,?)",
            (col_id, name, description, now_iso()),
        )
        row = conn.execute("SELECT * FROM collections WHERE id=?", (col_id,)).fetchone()
    return 201, _collection(row, note_count=0)


def delete_collection(req):
    col_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM collections WHERE id=?", (col_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Collection not found.")
    return {"deleted": True, "id": col_id}


# --------------------------------------------------------------------------
# Notes
# --------------------------------------------------------------------------

def list_notes(req):
    collection_id = (req.query.get("collection_id") or "").strip()
    status = (req.query.get("status") or "").strip().lower()
    query = (req.query.get("q") or "").strip()
    if status and status not in STATUSES:
        raise ApiError(400, f"Status must be one of: {', '.join(STATUSES)}.")
    if collection_id:
        _require_collection(req.ctx, collection_id)

    clauses, params = [], []
    if collection_id:  # scope isolation: never search outside the scope
        clauses.append("collection_id=?")
        params.append(collection_id)
    if status:
        clauses.append("status=?")
        params.append(status)
    if query:
        like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        clauses.append(
            "(title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' OR source LIKE ? ESCAPE '\\')"
        )
        params.extend([like, like, like])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = req.ctx.db(NAME).execute(
        f"SELECT * FROM notes{where} ORDER BY rowid DESC LIMIT 500",
        params,
    ).fetchall()
    notes = [_note(r) for r in rows]
    return {"notes": notes, "count": len(notes)}


def create_note(req):
    collection_id = str(require(req.body, "collection_id")).strip()
    _require_collection(req.ctx, collection_id)
    title, body, source = _validate_note_payload(req.body)
    with req.ctx.write(NAME) as conn:
        note_id = _insert_note(conn, collection_id, title, body, source)
        row = conn.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
    return 201, _note(row)


def import_notes(req):
    """Bulk import into one collection; every note lands as pending."""
    collection_id = str(require(req.body, "collection_id")).strip()
    _require_collection(req.ctx, collection_id)
    items = req.body.get("notes")
    if not isinstance(items, list) or not items:
        raise ApiError(400, "Provide a non-empty 'notes' list to import.")
    if len(items) > MAX_IMPORT_NOTES:
        raise ApiError(413, f"Import too large (max {MAX_IMPORT_NOTES} notes per request).")
    imported, errors = 0, []
    with req.ctx.write(NAME) as conn:
        for index, item in enumerate(items):
            try:
                title, body, source = _validate_note_payload(item)
            except ApiError as exc:
                errors.append({"index": index, "error": exc.message})
                continue
            _insert_note(conn, collection_id, title, body, source)
            imported += 1
    return {
        "imported": imported,
        "skipped": len(errors),
        "errors": errors,
        "status": "pending",
    }


def get_note(req):
    return _note(_get_note_row(req.ctx, req.params["id"]))


def delete_note(req):
    note_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Note not found.")
    return {"deleted": True, "id": note_id}


def _set_status(req, status: str):
    note_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute(
            "UPDATE notes SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), note_id),
        )
        if cur.rowcount == 0:
            raise ApiError(404, "Note not found.")
        row = conn.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
    return _note(row)


def approve_note(req):
    return _set_status(req, "approved")


def reject_note(req):
    return _set_status(req, "rejected")


# --------------------------------------------------------------------------
# Source-only ask (extractive, approved notes in scope only)
# --------------------------------------------------------------------------

_SENTENCE_RE = re.compile(r"[^.!?؟\n]+(?:[.!?؟]+|$)")


def _sentences(body: str) -> list[str]:
    out = []
    for match in _SENTENCE_RE.finditer(body):
        text = " ".join(match.group(0).split())
        if len(text) >= 3:
            out.append(text)
    return out


def ask(req):
    collection_id = str(require(req.body, "collection_id")).strip()
    query = str(require(req.body, "query")).strip()
    _require_collection(req.ctx, collection_id)
    try:
        limit = int(req.body.get("limit") or 5)
    except (TypeError, ValueError):
        raise ApiError(400, "limit must be an integer.")
    limit = max(1, min(limit, 10))

    terms = [t for t in re.findall(r"[^\W_]+", query.lower(), flags=re.UNICODE)]
    meaningful = [t for t in terms if t not in _STOPWORDS and len(t) >= 2]
    search_terms = meaningful or terms
    if not search_terms:
        raise ApiError(400, "Query contains no searchable terms.")

    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM notes WHERE collection_id=? AND status='approved' "
        "ORDER BY rowid",
        (collection_id,),
    ).fetchall()

    scored = []  # (score, order, sentence_dict)
    order = 0
    seen: set[str] = set()
    for row in rows:
        for sentence in _sentences(row["body"]):
            order += 1
            lowered = sentence.lower()
            score = sum(1 for t in set(search_terms) if t in lowered)
            if score == 0 or lowered in seen:
                continue
            seen.add(lowered)
            scored.append((score, order, {
                "text": sentence,
                "note_id": row["id"],
                "note_title": row["title"],
                "source": row["source"],
                "score": score,
            }))
    scored.sort(key=lambda item: (-item[0], item[1]))
    picked = [item[2] for item in scored[:limit]]

    citations, cited = [], set()
    for item in picked:
        if item["note_id"] not in cited:
            cited.add(item["note_id"])
            citations.append({
                "note_id": item["note_id"],
                "note_title": item["note_title"],
                "source": item["source"],
            })
    return {
        "found": bool(picked),
        "answer": " ".join(item["text"] for item in picked),
        "sentences": picked,
        "citations": citations,
        "collection_id": collection_id,
        "message": (
            None if picked else
            "No approved note in this collection matches the query. "
            "Nothing was generated; approve relevant notes or rephrase."
        ),
    }


def routes():
    return [
        ("GET", "/api/knowledge/collections", list_collections),
        ("POST", "/api/knowledge/collections", create_collection),
        ("DELETE", "/api/knowledge/collections/{id}", delete_collection),
        ("GET", "/api/knowledge/notes", list_notes),
        ("POST", "/api/knowledge/notes", create_note),
        ("POST", "/api/knowledge/import", import_notes),
        ("GET", "/api/knowledge/notes/{id}", get_note),
        ("DELETE", "/api/knowledge/notes/{id}", delete_note),
        ("POST", "/api/knowledge/notes/{id}/approve", approve_note),
        ("POST", "/api/knowledge/notes/{id}/reject", reject_note),
        ("POST", "/api/knowledge/ask", ask),
    ]
