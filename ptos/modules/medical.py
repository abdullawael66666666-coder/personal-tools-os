"""Medical Study Studio: lectures, sources, marks, flashcards, mind maps,
exam tutor (question bank + snapshotted attempts), analytics, and
source-only extractive explanation.

Design lessons honoured here (see docs/SPEC.md):
- A lecture source attach is committed immediately in its own table; it never
  waits for a later "Save lecture" step.
- Question dedupe fingerprint includes the correct answer. Same stem+options
  with a different key is a reported conflict, never a silent merge.
- Blank/whitespace options are rejected per question with an errors list.
- Import is capped and the truncated count is reported, never silent.
- Attempts snapshot stem/options/correct-answer (after option shuffling with
  remapping); later bank edits cannot change a past attempt's grading.
- Analytics labels measured vs inferred; readiness needs >=20 distinct items.
- Explain is extractive only from attached source text, with citations; a
  no-match is stated honestly instead of inventing outside knowledge.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from ..core import ApiError, new_id, now_iso, require

NAME = "medical"

IMPORT_CAP = 2000
ATTEMPT_CAP = 200
READINESS_MIN_DISTINCT = 20
MARK_KINDS = ("heading", "mark", "note", "question", "exam_point")
GRADE_QUALITY = {"again": 1, "hard": 3, "good": 4, "easy": 5}


# --------------------------------------------------------------------------
# schema
# --------------------------------------------------------------------------

def init(ctx):
    with ctx.write(NAME) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS lectures (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS lecture_sources (
                id TEXT PRIMARY KEY,
                lecture_id TEXT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                text TEXT NOT NULL DEFAULT '',
                document_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sources_lecture
                ON lecture_sources(lecture_id);
            CREATE TABLE IF NOT EXISTS marks (
                id TEXT PRIMARY KEY,
                lecture_id TEXT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'heading',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_marks_lecture ON marks(lecture_id);
            CREATE TABLE IF NOT EXISTS flashcards (
                id TEXT PRIMARY KEY,
                lecture_id TEXT REFERENCES lectures(id) ON DELETE SET NULL,
                front TEXT NOT NULL,
                back TEXT NOT NULL,
                topic TEXT NOT NULL DEFAULT '',
                ease REAL NOT NULL DEFAULT 2.5,
                interval_days REAL NOT NULL DEFAULT 0,
                reps INTEGER NOT NULL DEFAULT 0,
                lapses INTEGER NOT NULL DEFAULT 0,
                due_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_cards_due ON flashcards(due_at);
            CREATE TABLE IF NOT EXISTS mind_nodes (
                id TEXT PRIMARY KEY,
                lecture_id TEXT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
                label TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS mind_edges (
                id TEXT PRIMARY KEY,
                lecture_id TEXT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES mind_nodes(id) ON DELETE CASCADE,
                target_id TEXT NOT NULL REFERENCES mind_nodes(id) ON DELETE CASCADE,
                label TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(source_id, target_id)
            );
            CREATE TABLE IF NOT EXISTS questions (
                id TEXT PRIMARY KEY,
                stem TEXT NOT NULL,
                options_json TEXT NOT NULL,
                correct_index INTEGER NOT NULL,
                explanation TEXT NOT NULL DEFAULT '',
                topic TEXT NOT NULL DEFAULT '',
                fingerprint TEXT NOT NULL UNIQUE,
                stem_options_fingerprint TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_questions_stemopts
                ON questions(stem_options_fingerprint);
            CREATE TABLE IF NOT EXISTS attempts (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                topic TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'in_progress',
                score INTEGER,
                total INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                submitted_at TEXT
            );
            CREATE TABLE IF NOT EXISTS attempt_items (
                id TEXT PRIMARY KEY,
                attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
                question_id TEXT,
                position INTEGER NOT NULL,
                stem_snapshot TEXT NOT NULL,
                options_snapshot_json TEXT NOT NULL,
                correct_index_snapshot INTEGER NOT NULL,
                explanation_snapshot TEXT NOT NULL DEFAULT '',
                topic_snapshot TEXT NOT NULL DEFAULT '',
                selected_index INTEGER,
                is_correct INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_items_attempt
                ON attempt_items(attempt_id, position);
            """
        )


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _db(req):
    return req.ctx.db(NAME)


def _opt_str(body, field, default=""):
    value = body.get(field, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ApiError(400, f"Field '{field}' must be a string.")
    return value.strip()


def _lecture_or_404(conn, lecture_id):
    row = conn.execute("SELECT * FROM lectures WHERE id=?", (lecture_id,)).fetchone()
    if row is None:
        raise ApiError(404, "Lecture not found.")
    return row


def _lecture_dict(conn, row):
    counts = conn.execute(
        "SELECT (SELECT COUNT(*) FROM lecture_sources WHERE lecture_id=?) AS sources,"
        " (SELECT COUNT(*) FROM marks WHERE lecture_id=?) AS marks,"
        " (SELECT COUNT(*) FROM flashcards WHERE lecture_id=?) AS flashcards,"
        " (SELECT COUNT(*) FROM mind_nodes WHERE lecture_id=?) AS mind_nodes",
        (row["id"],) * 4,
    ).fetchone()
    return {
        "id": row["id"], "title": row["title"], "subject": row["subject"],
        "notes": row["notes"], "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "source_count": counts["sources"], "mark_count": counts["marks"],
        "flashcard_count": counts["flashcards"],
        "mind_node_count": counts["mind_nodes"],
    }


def _source_dict(row, full=False):
    out = {
        "id": row["id"], "lecture_id": row["lecture_id"], "title": row["title"],
        "document_id": row["document_id"], "char_count": len(row["text"]),
        "preview": row["text"][:200], "created_at": row["created_at"],
    }
    if full:
        out["text"] = row["text"]
    return out


def _mark_dict(row):
    return {"id": row["id"], "lecture_id": row["lecture_id"], "title": row["title"],
            "note": row["note"], "kind": row["kind"], "created_at": row["created_at"]}


def _card_dict(row):
    return {
        "id": row["id"], "lecture_id": row["lecture_id"], "front": row["front"],
        "back": row["back"], "topic": row["topic"], "ease": row["ease"],
        "interval_days": row["interval_days"], "reps": row["reps"],
        "lapses": row["lapses"], "due_at": row["due_at"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _question_dict(row):
    return {
        "id": row["id"], "stem": row["stem"],
        "options": json.loads(row["options_json"]),
        "correct_index": row["correct_index"],
        "explanation": row["explanation"], "topic": row["topic"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _norm(text):
    return re.sub(r"\s+", " ", str(text).strip().lower())


def _fingerprints(stem, options, correct_index):
    """(full, stem_options). Full includes the correct answer TEXT, so a
    reordered copy dedupes, while the same stem+options with a different key
    shares only the stem_options fingerprint -> reported as a conflict."""
    base = _norm(stem) + "\x1f" + "\x1f".join(sorted(_norm(o) for o in options))
    stem_options = hashlib.sha256(base.encode("utf-8")).hexdigest()
    full = hashlib.sha256(
        (base + "\x1f" + _norm(options[correct_index])).encode("utf-8")
    ).hexdigest()
    return full, stem_options


def _validate_question(raw):
    """Return cleaned dict or raise ValueError with a per-question message."""
    if not isinstance(raw, dict):
        raise ValueError("question must be an object")
    stem = raw.get("stem")
    if not isinstance(stem, str) or not stem.strip():
        raise ValueError("stem is blank")
    options = raw.get("options")
    if not isinstance(options, list) or len(options) < 2:
        raise ValueError("options must be a list of at least 2")
    cleaned = []
    for i, opt in enumerate(options):
        if not isinstance(opt, str) or not opt.strip():
            raise ValueError(f"option {i} is blank")
        cleaned.append(opt.strip())
    if len({_norm(o) for o in cleaned}) != len(cleaned):
        raise ValueError("options contain duplicates")
    correct = raw.get("correct_index")
    if isinstance(correct, bool) or not isinstance(correct, int):
        raise ValueError("correct_index must be an integer")
    if not 0 <= correct < len(cleaned):
        raise ValueError("correct_index out of range")
    explanation = raw.get("explanation", "")
    topic = raw.get("topic", "")
    if not isinstance(explanation, str) or not isinstance(topic, str):
        raise ValueError("explanation/topic must be strings")
    return {"stem": stem.strip(), "options": cleaned, "correct_index": correct,
            "explanation": explanation.strip(), "topic": topic.strip()}


# --------------------------------------------------------------------------
# lectures
# --------------------------------------------------------------------------

def list_lectures(req):
    conn = _db(req)
    rows = conn.execute("SELECT * FROM lectures ORDER BY created_at, title").fetchall()
    return {"lectures": [_lecture_dict(conn, r) for r in rows]}


def create_lecture(req):
    title = str(require(req.body, "title")).strip()
    subject = _opt_str(req.body, "subject")
    notes = _opt_str(req.body, "notes")
    lid, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO lectures(id,title,subject,notes,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?)", (lid, title, subject, notes, ts, ts))
        row = _lecture_or_404(conn, lid)
        return 201, {"lecture": _lecture_dict(conn, row)}


def get_lecture(req):
    conn = _db(req)
    row = _lecture_or_404(conn, req.params["id"])
    return {"lecture": _lecture_dict(conn, row)}


def update_lecture(req):
    lid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        row = _lecture_or_404(conn, lid)
        title = _opt_str(req.body, "title", row["title"]) or row["title"]
        subject = _opt_str(req.body, "subject", row["subject"])
        notes = _opt_str(req.body, "notes", row["notes"])
        conn.execute(
            "UPDATE lectures SET title=?,subject=?,notes=?,updated_at=? WHERE id=?",
            (title, subject, notes, now_iso(), lid))
        return {"lecture": _lecture_dict(conn, _lecture_or_404(conn, lid))}


def delete_lecture(req):
    lid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        _lecture_or_404(conn, lid)
        conn.execute("DELETE FROM lectures WHERE id=?", (lid,))
    return {"deleted": True, "id": lid}


# --------------------------------------------------------------------------
# lecture sources — attach persists IMMEDIATELY in its own table
# --------------------------------------------------------------------------

def attach_source(req):
    """POST {title, text} and/or {document_id}. Committed in this request;
    there is no later Save step that the association depends on."""
    lid = req.params["id"]
    text = req.body.get("text", "")
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise ApiError(400, "Field 'text' must be a string.")
    document_id = req.body.get("document_id")
    if document_id is not None and not isinstance(document_id, str):
        raise ApiError(400, "Field 'document_id' must be a string.")
    document_id = (document_id or "").strip() or None
    if not text.strip() and not document_id:
        raise ApiError(400, "Provide source 'text' and/or 'document_id'.")
    title = _opt_str(req.body, "title") or (
        f"Document {document_id}" if document_id else "Untitled source")
    sid, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as conn:
        _lecture_or_404(conn, lid)
        conn.execute(
            "INSERT INTO lecture_sources(id,lecture_id,title,text,document_id,created_at)"
            " VALUES(?,?,?,?,?,?)", (sid, lid, title, text, document_id, ts))
        row = conn.execute(
            "SELECT * FROM lecture_sources WHERE id=?", (sid,)).fetchone()
        return 201, {"source": _source_dict(row, full=True), "persisted": True}


def list_sources(req):
    conn = _db(req)
    _lecture_or_404(conn, req.params["id"])
    full = req.query.get("full") in ("1", "true")
    rows = conn.execute(
        "SELECT * FROM lecture_sources WHERE lecture_id=? ORDER BY created_at",
        (req.params["id"],)).fetchall()
    return {"sources": [_source_dict(r, full=full) for r in rows]}


def detach_source(req):
    lid, sid = req.params["id"], req.params["source_id"]
    with req.ctx.write(NAME) as conn:
        _lecture_or_404(conn, lid)
        cur = conn.execute(
            "DELETE FROM lecture_sources WHERE id=? AND lecture_id=?", (sid, lid))
        if cur.rowcount == 0:
            raise ApiError(404, "Source not found on this lecture.")
    return {"detached": True, "id": sid, "lecture_id": lid}


# --------------------------------------------------------------------------
# headings / marks
# --------------------------------------------------------------------------

def list_marks(req):
    conn = _db(req)
    _lecture_or_404(conn, req.params["id"])
    rows = conn.execute(
        "SELECT * FROM marks WHERE lecture_id=? ORDER BY created_at",
        (req.params["id"],)).fetchall()
    return {"marks": [_mark_dict(r) for r in rows]}


def create_mark(req):
    lid = req.params["id"]
    title = str(require(req.body, "title")).strip()
    note = _opt_str(req.body, "note")
    kind = _opt_str(req.body, "kind", "heading") or "heading"
    if kind not in MARK_KINDS:
        raise ApiError(400, f"kind must be one of: {', '.join(MARK_KINDS)}")
    mid = new_id()
    with req.ctx.write(NAME) as conn:
        _lecture_or_404(conn, lid)
        conn.execute(
            "INSERT INTO marks(id,lecture_id,title,note,kind,created_at)"
            " VALUES(?,?,?,?,?,?)", (mid, lid, title, note, kind, now_iso()))
        row = conn.execute("SELECT * FROM marks WHERE id=?", (mid,)).fetchone()
        return 201, {"mark": _mark_dict(row)}


def update_mark(req):
    lid, mid = req.params["id"], req.params["mark_id"]
    with req.ctx.write(NAME) as conn:
        row = conn.execute(
            "SELECT * FROM marks WHERE id=? AND lecture_id=?", (mid, lid)).fetchone()
        if row is None:
            raise ApiError(404, "Mark not found on this lecture.")
        title = _opt_str(req.body, "title", row["title"]) or row["title"]
        note = _opt_str(req.body, "note", row["note"])
        kind = _opt_str(req.body, "kind", row["kind"]) or row["kind"]
        if kind not in MARK_KINDS:
            raise ApiError(400, f"kind must be one of: {', '.join(MARK_KINDS)}")
        conn.execute("UPDATE marks SET title=?,note=?,kind=? WHERE id=?",
                     (title, note, kind, mid))
        row = conn.execute("SELECT * FROM marks WHERE id=?", (mid,)).fetchone()
        return {"mark": _mark_dict(row)}


def delete_mark(req):
    lid, mid = req.params["id"], req.params["mark_id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute(
            "DELETE FROM marks WHERE id=? AND lecture_id=?", (mid, lid))
        if cur.rowcount == 0:
            raise ApiError(404, "Mark not found on this lecture.")
    return {"deleted": True, "id": mid}


# --------------------------------------------------------------------------
# source-only extractive explanation
# --------------------------------------------------------------------------

_STOP = {"the", "and", "for", "with", "what", "how", "why", "does", "are",
         "is", "in", "of", "to", "a", "an", "explain", "describe"}


def _resolve_document_source(ctx, document_id):
    """Resolve a lecture source's document_id through the documents
    module's storage (documents.db, table ``documents``), read directly
    to avoid a circular import. Returns (text, citation_label, note):
    exactly one of text/note is set — a missing or deleted document is
    reported honestly, never silently skipped."""
    if not (ctx.data_dir / "documents.db").exists():
        return None, None, (
            f"Document {document_id} could not be searched: the documents "
            "library does not exist yet (no documents imported).")
    try:
        row = ctx.db("documents").execute(
            "SELECT id, title, filename, content_text FROM documents WHERE id=?",
            (document_id,)).fetchone()
    except sqlite3.OperationalError:
        return None, None, (
            f"Document {document_id} could not be searched: the documents "
            "library table is not available.")
    if row is None:
        return None, None, (
            f"Document {document_id} was not found in the documents "
            "library (it may have been deleted), so it could not be searched.")
    label = f"{row['title']} ({row['filename']})"
    if not row["content_text"].strip():
        return "", label, (
            f"Document '{row['title']}' has no extractable text stored, "
            "so no passage could be taken from it.")
    return row["content_text"], label, None


def explain(req):
    lid = req.params["id"]
    query = str(require(req.body, "query")).strip()
    conn = _db(req)
    _lecture_or_404(conn, lid)
    rows = conn.execute(
        "SELECT * FROM lecture_sources WHERE lecture_id=? ORDER BY created_at",
        (lid,)).fetchall()
    terms = [t for t in re.findall(r"[^\W_]+", query.lower(), flags=re.UNICODE)
             if len(t) >= 3 and t not in _STOP]
    if not terms:
        terms = [t for t in re.findall(r"[^\W_]+", query.lower(), flags=re.UNICODE) if t]
    extracts = []
    sources_without_text = 0
    unresolved_document_sources = []
    for row in rows:
        text = row["text"]
        citation_title = row["title"]
        if row["document_id"]:
            doc_text, doc_label, doc_note = _resolve_document_source(
                req.ctx, row["document_id"])
            if doc_note:
                unresolved_document_sources.append({
                    "source_id": row["id"], "source_title": row["title"],
                    "document_id": row["document_id"], "note": doc_note,
                })
            if doc_text:
                text = (text + "\n" + doc_text) if text.strip() else doc_text
                citation_title = (
                    doc_label if row["title"] == f"Document {row['document_id']}"
                    else f"{row['title']} [document: {doc_label}]")
        if not text.strip():
            sources_without_text += 1
            continue
        sentences = re.split(r"(?<=[.!?؟])\s+|\n+", text)
        for sentence in sentences:
            s = sentence.strip()
            if not s:
                continue
            low = s.lower()
            matched = [t for t in terms if t in low]
            if matched:
                extracts.append({
                    "text": s, "source_id": row["id"],
                    "source_title": citation_title,
                    "document_id": row["document_id"],
                    "matched_terms": sorted(set(matched)),
                    "_score": (len(set(matched)), sum(low.count(t) for t in matched)),
                })
    extracts.sort(key=lambda e: e["_score"], reverse=True)
    extracts = extracts[:5]
    for e in extracts:
        del e["_score"]
    citations = sorted({e["source_title"] for e in extracts})
    if extracts:
        message = ("Extractive passages from the attached source(s) only; "
                   "no outside knowledge was used.")
    elif not rows:
        message = ("No sources are attached to this lecture, so there is "
                   "nothing source-only to explain from. Attach a source first.")
    elif sources_without_text == len(rows):
        message = ("Attached source(s) carry no searchable text, so no "
                   "passage could be extracted.")
    else:
        message = ("No passage in the attached source(s) matches this query. "
                   "Nothing was invented from outside knowledge.")
    if unresolved_document_sources:
        message += " " + " ".join(
            u["note"] for u in unresolved_document_sources)
    return {
        "source_only": True, "found": bool(extracts), "query": query,
        "extracts": extracts, "citations": citations, "message": message,
        "sources_searched": len(rows),
        "sources_without_text": sources_without_text,
        "unresolved_document_sources": unresolved_document_sources,
    }


# --------------------------------------------------------------------------
# flashcards (SM-2-lite)
# --------------------------------------------------------------------------

def list_flashcards(req):
    conn = _db(req)
    sql, args = "SELECT * FROM flashcards WHERE 1=1", []
    if req.query.get("lecture_id"):
        sql += " AND lecture_id=?"; args.append(req.query["lecture_id"])
    if req.query.get("topic"):
        sql += " AND topic=?"; args.append(req.query["topic"])
    rows = conn.execute(sql + " ORDER BY created_at", args).fetchall()
    return {"flashcards": [_card_dict(r) for r in rows]}


def create_flashcard(req):
    front = str(require(req.body, "front")).strip()
    back = str(require(req.body, "back")).strip()
    topic = _opt_str(req.body, "topic")
    lecture_id = req.body.get("lecture_id") or None
    if lecture_id is not None and not isinstance(lecture_id, str):
        raise ApiError(400, "Field 'lecture_id' must be a string.")
    cid, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as conn:
        if lecture_id:
            _lecture_or_404(conn, lecture_id)
        conn.execute(
            "INSERT INTO flashcards(id,lecture_id,front,back,topic,due_at,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (cid, lecture_id, front, back, topic, ts, ts, ts))
        row = conn.execute("SELECT * FROM flashcards WHERE id=?", (cid,)).fetchone()
        return 201, {"flashcard": _card_dict(row)}


def _card_or_404(conn, cid):
    row = conn.execute("SELECT * FROM flashcards WHERE id=?", (cid,)).fetchone()
    if row is None:
        raise ApiError(404, "Flashcard not found.")
    return row


def update_flashcard(req):
    cid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        row = _card_or_404(conn, cid)
        front = _opt_str(req.body, "front", row["front"]) or row["front"]
        back = _opt_str(req.body, "back", row["back"]) or row["back"]
        topic = _opt_str(req.body, "topic", row["topic"])
        conn.execute(
            "UPDATE flashcards SET front=?,back=?,topic=?,updated_at=? WHERE id=?",
            (front, back, topic, now_iso(), cid))
        return {"flashcard": _card_dict(_card_or_404(conn, cid))}


def delete_flashcard(req):
    cid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        if conn.execute("DELETE FROM flashcards WHERE id=?", (cid,)).rowcount == 0:
            raise ApiError(404, "Flashcard not found.")
    return {"deleted": True, "id": cid}


def due_flashcards(req):
    conn = _db(req)
    rows = conn.execute(
        "SELECT * FROM flashcards WHERE due_at<=? ORDER BY due_at",
        (now_iso(),)).fetchall()
    return {"due": [_card_dict(r) for r in rows], "count": len(rows)}


def review_flashcard(req):
    """SM-2-lite. Body: {quality: 0..5} or {grade: again|hard|good|easy}."""
    cid = req.params["id"]
    if "quality" in req.body:
        quality = req.body["quality"]
        if isinstance(quality, bool) or not isinstance(quality, int) \
                or not 0 <= quality <= 5:
            raise ApiError(400, "quality must be an integer 0..5.")
    else:
        grade = str(req.body.get("grade", "")).strip().lower()
        if grade not in GRADE_QUALITY:
            raise ApiError(400, "Provide quality 0..5 or grade again|hard|good|easy.")
        quality = GRADE_QUALITY[grade]
    with req.ctx.write(NAME) as conn:
        row = _card_or_404(conn, cid)
        ease, reps, lapses = row["ease"], row["reps"], row["lapses"]
        # SM-2 ease adjustment, floored at 1.3.
        ease = max(1.3, ease + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)))
        if quality < 3:
            reps, lapses, interval = 0, lapses + 1, 1.0
        else:
            reps += 1
            if reps == 1:
                interval = 1.0
            elif reps == 2:
                interval = 6.0
            else:
                interval = max(1.0, round(row["interval_days"] * ease))
        due = (datetime.now(timezone.utc) + timedelta(days=interval)) \
            .isoformat(timespec="seconds")
        conn.execute(
            "UPDATE flashcards SET ease=?,interval_days=?,reps=?,lapses=?,"
            "due_at=?,updated_at=? WHERE id=?",
            (round(ease, 3), interval, reps, lapses, due, now_iso(), cid))
        return {"flashcard": _card_dict(_card_or_404(conn, cid)),
                "quality": quality}


def flashcard_stats(req):
    conn = _db(req)
    row = conn.execute(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN due_at<=? THEN 1 ELSE 0 END) AS due,"
        " SUM(CASE WHEN reps=0 THEN 1 ELSE 0 END) AS new_cards,"
        " SUM(CASE WHEN interval_days>=21 THEN 1 ELSE 0 END) AS mature,"
        " AVG(ease) AS avg_ease, SUM(lapses) AS lapses FROM flashcards",
        (now_iso(),)).fetchone()
    return {"stats": {
        "total": row["total"], "due": row["due"] or 0,
        "new": row["new_cards"] or 0, "mature": row["mature"] or 0,
        "avg_ease": round(row["avg_ease"], 3) if row["avg_ease"] else None,
        "total_lapses": row["lapses"] or 0,
    }}


# --------------------------------------------------------------------------
# mind map (nodes + edges per lecture)
# --------------------------------------------------------------------------

def get_mindmap(req):
    conn = _db(req)
    lid = req.params["id"]
    _lecture_or_404(conn, lid)
    nodes = conn.execute(
        "SELECT * FROM mind_nodes WHERE lecture_id=? ORDER BY created_at",
        (lid,)).fetchall()
    edges = conn.execute(
        "SELECT * FROM mind_edges WHERE lecture_id=? ORDER BY created_at",
        (lid,)).fetchall()
    return {
        "lecture_id": lid,
        "nodes": [{"id": n["id"], "label": n["label"], "note": n["note"]}
                  for n in nodes],
        "edges": [{"id": e["id"], "source_id": e["source_id"],
                   "target_id": e["target_id"], "label": e["label"]}
                  for e in edges],
    }


def create_node(req):
    lid = req.params["id"]
    label = str(require(req.body, "label")).strip()
    note = _opt_str(req.body, "note")
    nid = new_id()
    with req.ctx.write(NAME) as conn:
        _lecture_or_404(conn, lid)
        conn.execute(
            "INSERT INTO mind_nodes(id,lecture_id,label,note,created_at)"
            " VALUES(?,?,?,?,?)", (nid, lid, label, note, now_iso()))
    return 201, {"node": {"id": nid, "lecture_id": lid, "label": label, "note": note}}


def update_node(req):
    lid, nid = req.params["id"], req.params["node_id"]
    with req.ctx.write(NAME) as conn:
        row = conn.execute(
            "SELECT * FROM mind_nodes WHERE id=? AND lecture_id=?",
            (nid, lid)).fetchone()
        if row is None:
            raise ApiError(404, "Node not found on this lecture.")
        label = _opt_str(req.body, "label", row["label"]) or row["label"]
        note = _opt_str(req.body, "note", row["note"])
        conn.execute("UPDATE mind_nodes SET label=?,note=? WHERE id=?",
                     (label, note, nid))
    return {"node": {"id": nid, "lecture_id": lid, "label": label, "note": note}}


def delete_node(req):
    lid, nid = req.params["id"], req.params["node_id"]
    with req.ctx.write(NAME) as conn:
        if conn.execute("DELETE FROM mind_nodes WHERE id=? AND lecture_id=?",
                        (nid, lid)).rowcount == 0:
            raise ApiError(404, "Node not found on this lecture.")
    return {"deleted": True, "id": nid}


def create_edge(req):
    lid = req.params["id"]
    source_id = str(require(req.body, "source_id")).strip()
    target_id = str(require(req.body, "target_id")).strip()
    label = _opt_str(req.body, "label")
    if source_id == target_id:
        raise ApiError(400, "An edge cannot connect a node to itself.")
    eid = new_id()
    with req.ctx.write(NAME) as conn:
        _lecture_or_404(conn, lid)
        for nid in (source_id, target_id):
            if conn.execute("SELECT 1 FROM mind_nodes WHERE id=? AND lecture_id=?",
                            (nid, lid)).fetchone() is None:
                raise ApiError(400, "Both edge endpoints must be nodes of this lecture.")
        dup = conn.execute(
            "SELECT 1 FROM mind_edges WHERE source_id=? AND target_id=?",
            (source_id, target_id)).fetchone()
        if dup:
            raise ApiError(409, "That edge already exists.")
        conn.execute(
            "INSERT INTO mind_edges(id,lecture_id,source_id,target_id,label,created_at)"
            " VALUES(?,?,?,?,?,?)", (eid, lid, source_id, target_id, label, now_iso()))
    return 201, {"edge": {"id": eid, "lecture_id": lid, "source_id": source_id,
                          "target_id": target_id, "label": label}}


def delete_edge(req):
    lid, eid = req.params["id"], req.params["edge_id"]
    with req.ctx.write(NAME) as conn:
        if conn.execute("DELETE FROM mind_edges WHERE id=? AND lecture_id=?",
                        (eid, lid)).rowcount == 0:
            raise ApiError(404, "Edge not found on this lecture.")
    return {"deleted": True, "id": eid}


# --------------------------------------------------------------------------
# question bank + import
# --------------------------------------------------------------------------

def list_questions(req):
    conn = _db(req)
    sql, args = "SELECT * FROM questions WHERE 1=1", []
    if req.query.get("topic"):
        sql += " AND topic=?"; args.append(req.query["topic"])
    rows = conn.execute(sql + " ORDER BY created_at", args).fetchall()
    return {"questions": [_question_dict(r) for r in rows], "count": len(rows)}


def _insert_question(conn, q):
    """Return 'imported' | 'duplicate' | 'conflict'."""
    full, stem_options = _fingerprints(q["stem"], q["options"], q["correct_index"])
    if conn.execute("SELECT 1 FROM questions WHERE fingerprint=?",
                    (full,)).fetchone():
        return "duplicate"
    if conn.execute("SELECT 1 FROM questions WHERE stem_options_fingerprint=?",
                    (stem_options,)).fetchone():
        return "conflict"
    ts = now_iso()
    conn.execute(
        "INSERT INTO questions(id,stem,options_json,correct_index,explanation,"
        "topic,fingerprint,stem_options_fingerprint,created_at,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (new_id(), q["stem"], json.dumps(q["options"]), q["correct_index"],
         q["explanation"], q["topic"], full, stem_options, ts, ts))
    return "imported"


def import_questions(req):
    questions = req.body.get("questions")
    if not isinstance(questions, list):
        raise ApiError(400, "Body must be {questions: [...]}.")
    truncated = max(0, len(questions) - IMPORT_CAP)
    batch = questions[:IMPORT_CAP]
    imported = duplicates = 0
    conflicts, errors = [], []
    with req.ctx.write(NAME) as conn:
        for index, raw in enumerate(batch):
            try:
                q = _validate_question(raw)
            except ValueError as exc:
                errors.append({"index": index, "error": str(exc)})
                continue
            outcome = _insert_question(conn, q)
            if outcome == "imported":
                imported += 1
            elif outcome == "duplicate":
                duplicates += 1
            else:
                conflicts.append({
                    "index": index, "stem": q["stem"],
                    "error": "same stem and options already in bank with a "
                             "different correct answer; not merged",
                })
    return {
        "received": len(questions), "processed": len(batch),
        "imported": imported, "duplicates": duplicates,
        "conflicts": conflicts, "errors": errors,
        "truncated": truncated, "cap": IMPORT_CAP,
    }


def create_question(req):
    try:
        q = _validate_question(req.body)
    except ValueError as exc:
        raise ApiError(400, str(exc))
    with req.ctx.write(NAME) as conn:
        outcome = _insert_question(conn, q)
        if outcome == "duplicate":
            raise ApiError(409, "An identical question (including correct answer) already exists.")
        if outcome == "conflict":
            raise ApiError(409, "Same stem and options already exist with a different correct answer.")
        full, _ = _fingerprints(q["stem"], q["options"], q["correct_index"])
        row = conn.execute("SELECT * FROM questions WHERE fingerprint=?",
                           (full,)).fetchone()
        return 201, {"question": _question_dict(row)}


def update_question(req):
    qid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        row = conn.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
        if row is None:
            raise ApiError(404, "Question not found.")
        merged = {
            "stem": req.body.get("stem", row["stem"]),
            "options": req.body.get("options", json.loads(row["options_json"])),
            "correct_index": req.body.get("correct_index", row["correct_index"]),
            "explanation": req.body.get("explanation", row["explanation"]),
            "topic": req.body.get("topic", row["topic"]),
        }
        try:
            q = _validate_question(merged)
        except ValueError as exc:
            raise ApiError(400, str(exc))
        full, stem_options = _fingerprints(q["stem"], q["options"], q["correct_index"])
        clash = conn.execute(
            "SELECT id FROM questions WHERE fingerprint=? AND id<>?",
            (full, qid)).fetchone()
        if clash:
            raise ApiError(409, "Edit would duplicate another question (including its correct answer).")
        clash = conn.execute(
            "SELECT id FROM questions WHERE stem_options_fingerprint=? AND id<>?",
            (stem_options, qid)).fetchone()
        if clash:
            raise ApiError(409, "Edit conflicts with another question: same stem/options, different correct answer.")
        conn.execute(
            "UPDATE questions SET stem=?,options_json=?,correct_index=?,"
            "explanation=?,topic=?,fingerprint=?,stem_options_fingerprint=?,"
            "updated_at=? WHERE id=?",
            (q["stem"], json.dumps(q["options"]), q["correct_index"],
             q["explanation"], q["topic"], full, stem_options, now_iso(), qid))
        row = conn.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
        return {"question": _question_dict(row)}


def delete_question(req):
    qid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        if conn.execute("DELETE FROM questions WHERE id=?", (qid,)).rowcount == 0:
            raise ApiError(404, "Question not found.")
    return {"deleted": True, "id": qid}


# --------------------------------------------------------------------------
# attempts — snapshotted, option-shuffled with correct-answer remapping
# --------------------------------------------------------------------------

def _attempt_dict(conn, row, reveal):
    items = conn.execute(
        "SELECT * FROM attempt_items WHERE attempt_id=? ORDER BY position",
        (row["id"],)).fetchall()
    out_items = []
    for it in items:
        item = {
            "id": it["id"], "position": it["position"],
            "question_id": it["question_id"], "stem": it["stem_snapshot"],
            "options": json.loads(it["options_snapshot_json"]),
            "topic": it["topic_snapshot"],
            "selected_index": it["selected_index"],
        }
        if reveal:
            item["correct_index"] = it["correct_index_snapshot"]
            item["explanation"] = it["explanation_snapshot"]
            item["is_correct"] = (bool(it["is_correct"])
                                  if it["is_correct"] is not None else None)
        out_items.append(item)
    return {
        "id": row["id"], "title": row["title"], "topic": row["topic"],
        "status": row["status"], "score": row["score"], "total": row["total"],
        "created_at": row["created_at"], "submitted_at": row["submitted_at"],
        "items": out_items,
    }


def create_attempt(req):
    topic = _opt_str(req.body, "topic")
    title = _opt_str(req.body, "title")
    count = req.body.get("count")
    if count is not None and (isinstance(count, bool)
                              or not isinstance(count, int) or count < 1):
        raise ApiError(400, "count must be a positive integer.")
    shuffle_options = req.body.get("shuffle_options", True)
    if not isinstance(shuffle_options, bool):
        raise ApiError(400, "shuffle_options must be a boolean.")
    seed = req.body.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise ApiError(400, "seed must be an integer.")
    rng = random.Random(seed)
    question_ids = req.body.get("question_ids")
    if question_ids is not None and not (
            isinstance(question_ids, list)
            and all(isinstance(x, str) for x in question_ids)):
        raise ApiError(400, "question_ids must be a list of strings.")

    conn = _db(req)
    if question_ids:
        rows = []
        for qid in question_ids:
            row = conn.execute("SELECT * FROM questions WHERE id=?",
                               (qid,)).fetchone()
            if row is None:
                raise ApiError(400, f"Unknown question_id: {qid}")
            rows.append(row)
    else:
        sql, args = "SELECT * FROM questions WHERE 1=1", []
        if topic:
            sql += " AND topic=?"; args.append(topic)
        rows = conn.execute(sql + " ORDER BY created_at", args).fetchall()
        rng.shuffle(rows)
    if not rows:
        raise ApiError(400, "No questions available for an attempt"
                            + (f" in topic '{topic}'." if topic else "."))
    if count:
        rows = rows[:count]
    rows = rows[:ATTEMPT_CAP]

    aid, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as wconn:
        wconn.execute(
            "INSERT INTO attempts(id,title,topic,status,total,created_at)"
            " VALUES(?,?,?,'in_progress',?,?)", (aid, title, topic, len(rows), ts))
        for position, row in enumerate(rows):
            options = json.loads(row["options_json"])
            correct_text = options[row["correct_index"]]
            shuffled = list(options)
            if shuffle_options:
                rng.shuffle(shuffled)
            # Remap by answer text (options are validated duplicate-free).
            correct_snapshot = shuffled.index(correct_text)
            wconn.execute(
                "INSERT INTO attempt_items(id,attempt_id,question_id,position,"
                "stem_snapshot,options_snapshot_json,correct_index_snapshot,"
                "explanation_snapshot,topic_snapshot) VALUES(?,?,?,?,?,?,?,?,?)",
                (new_id(), aid, row["id"], position, row["stem"],
                 json.dumps(shuffled), correct_snapshot,
                 row["explanation"], row["topic"]))
        arow = wconn.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()
        return 201, {"attempt": _attempt_dict(wconn, arow, reveal=False)}


def list_attempts(req):
    conn = _db(req)
    rows = conn.execute(
        "SELECT * FROM attempts ORDER BY created_at DESC").fetchall()
    return {"attempts": [{
        "id": r["id"], "title": r["title"], "topic": r["topic"],
        "status": r["status"], "score": r["score"], "total": r["total"],
        "created_at": r["created_at"], "submitted_at": r["submitted_at"],
    } for r in rows]}


def get_attempt(req):
    conn = _db(req)
    row = conn.execute("SELECT * FROM attempts WHERE id=?",
                       (req.params["id"],)).fetchone()
    if row is None:
        raise ApiError(404, "Attempt not found.")
    return {"attempt": _attempt_dict(conn, row,
                                     reveal=row["status"] == "submitted")}


def submit_attempt(req):
    aid = req.params["id"]
    answers = req.body.get("answers")
    if isinstance(answers, dict):
        answers = [{"item_id": k, "selected_index": v} for k, v in answers.items()]
    if not isinstance(answers, list):
        raise ApiError(400, "Body must be {answers: [{item_id, selected_index}]}.")
    with req.ctx.write(NAME) as conn:
        row = conn.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()
        if row is None:
            raise ApiError(404, "Attempt not found.")
        if row["status"] == "submitted":
            raise ApiError(409, "Attempt already submitted; results are immutable.")
        items = {it["id"]: it for it in conn.execute(
            "SELECT * FROM attempt_items WHERE attempt_id=?", (aid,)).fetchall()}
        seen = set()
        for ans in answers:
            if not isinstance(ans, dict) or ans.get("item_id") not in items:
                raise ApiError(400, "Each answer needs an item_id from this attempt.")
            item_id = ans["item_id"]
            if item_id in seen:
                raise ApiError(400, f"Duplicate answer for item {item_id}.")
            seen.add(item_id)
            selected = ans.get("selected_index")
            n_options = len(json.loads(items[item_id]["options_snapshot_json"]))
            if selected is not None and (isinstance(selected, bool)
                                         or not isinstance(selected, int)
                                         or not 0 <= selected < n_options):
                raise ApiError(400, "selected_index out of range for an item.")
            # Graded against the snapshot, never the live bank.
            is_correct = 1 if selected == items[item_id]["correct_index_snapshot"] else 0
            conn.execute(
                "UPDATE attempt_items SET selected_index=?,is_correct=? WHERE id=?",
                (selected, is_correct, item_id))
        # Unanswered items grade as incorrect, explicitly.
        conn.execute(
            "UPDATE attempt_items SET is_correct=0 WHERE attempt_id=?"
            " AND is_correct IS NULL", (aid,))
        score = conn.execute(
            "SELECT COUNT(*) AS c FROM attempt_items WHERE attempt_id=?"
            " AND is_correct=1", (aid,)).fetchone()["c"]
        conn.execute(
            "UPDATE attempts SET status='submitted',score=?,submitted_at=?"
            " WHERE id=?", (score, now_iso(), aid))
        row = conn.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()
        result = _attempt_dict(conn, row, reveal=True)
        result["accuracy"] = (score / row["total"]) if row["total"] else None
        return {"attempt": result}


def delete_attempt(req):
    aid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        if conn.execute("DELETE FROM attempts WHERE id=?", (aid,)).rowcount == 0:
            raise ApiError(404, "Attempt not found.")
    return {"deleted": True, "id": aid}


# --------------------------------------------------------------------------
# analytics — measured vs inferred, readiness gated on distinct items
# --------------------------------------------------------------------------

def analytics(req):
    conn = _db(req)
    bank_total = conn.execute("SELECT COUNT(*) AS c FROM questions").fetchone()["c"]
    agg = conn.execute(
        "SELECT COUNT(DISTINCT a.id) AS attempts_submitted,"
        " COUNT(i.id) AS items_answered,"
        " SUM(CASE WHEN i.is_correct=1 THEN 1 ELSE 0 END) AS correct,"
        " COUNT(DISTINCT i.question_id) AS distinct_items"
        " FROM attempts a JOIN attempt_items i ON i.attempt_id=a.id"
        " WHERE a.status='submitted' AND i.selected_index IS NOT NULL"
    ).fetchone()
    in_progress = conn.execute(
        "SELECT COUNT(*) AS c FROM attempts WHERE status='in_progress'"
    ).fetchone()["c"]
    answered, correct = agg["items_answered"], agg["correct"] or 0
    distinct = agg["distinct_items"] or 0
    accuracy = (correct / answered) if answered else None
    coverage = (distinct / bank_total) if bank_total else None
    topics = conn.execute(
        "SELECT i.topic_snapshot AS topic, COUNT(*) AS answered,"
        " SUM(CASE WHEN i.is_correct=1 THEN 1 ELSE 0 END) AS correct,"
        " COUNT(DISTINCT i.question_id) AS distinct_items"
        " FROM attempts a JOIN attempt_items i ON i.attempt_id=a.id"
        " WHERE a.status='submitted' AND i.selected_index IS NOT NULL"
        " GROUP BY i.topic_snapshot ORDER BY i.topic_snapshot").fetchall()
    measured = {
        "bank_questions": bank_total,
        "attempts_submitted": agg["attempts_submitted"] or 0,
        "attempts_in_progress": in_progress,
        "items_answered": answered,
        "items_correct": correct,
        "accuracy": accuracy,
        "distinct_items_attempted": distinct,
        "coverage": coverage,
        "by_topic": [{
            "topic": t["topic"], "answered": t["answered"],
            "correct": t["correct"] or 0,
            "accuracy": (t["correct"] or 0) / t["answered"] if t["answered"] else None,
            "distinct_items": t["distinct_items"],
        } for t in topics],
    }
    if distinct >= READINESS_MIN_DISTINCT and accuracy is not None:
        readiness = round(accuracy, 3)
        reason = (f"Inferred from measured accuracy over {distinct} distinct "
                  "items; an estimate, not a guarantee of exam outcome.")
    else:
        readiness = None
        reason = (f"Readiness needs at least {READINESS_MIN_DISTINCT} distinct "
                  f"items attempted; only {distinct} so far. Accuracy on few "
                  "items is measured, but not enough to infer readiness.")
    return {
        "measured": measured,
        "inferred": {"readiness": readiness, "reason": reason,
                     "basis": "measured accuracy over distinct items"},
        # Top-level mirror of the gated inference, per contract.
        "readiness": readiness, "reason": reason,
        "labels": {"measured": "counted directly from submitted attempts",
                   "inferred": "estimated from measured data; treat with caution"},
    }


def overview(req):
    conn = _db(req)
    def count(sql, args=()):
        return conn.execute(sql, args).fetchone()["c"]
    return {"overview": {
        "lectures": count("SELECT COUNT(*) AS c FROM lectures"),
        "sources": count("SELECT COUNT(*) AS c FROM lecture_sources"),
        "flashcards": count("SELECT COUNT(*) AS c FROM flashcards"),
        "flashcards_due": count(
            "SELECT COUNT(*) AS c FROM flashcards WHERE due_at<=?", (now_iso(),)),
        "questions": count("SELECT COUNT(*) AS c FROM questions"),
        "attempts": count("SELECT COUNT(*) AS c FROM attempts"),
    }}


# --------------------------------------------------------------------------
# routes (POST aliases for updates: frontend api exposes get/post/del only)
# --------------------------------------------------------------------------

def routes():
    return [
        ("GET", "/api/medical/overview", overview),
        ("GET", "/api/medical/analytics", analytics),
        # lectures
        ("GET", "/api/medical/lectures", list_lectures),
        ("POST", "/api/medical/lectures", create_lecture),
        ("GET", "/api/medical/lectures/{id}", get_lecture),
        ("PUT", "/api/medical/lectures/{id}", update_lecture),
        ("POST", "/api/medical/lectures/{id}", update_lecture),
        ("DELETE", "/api/medical/lectures/{id}", delete_lecture),
        # sources (attach persists immediately)
        ("GET", "/api/medical/lectures/{id}/sources", list_sources),
        ("POST", "/api/medical/lectures/{id}/sources", attach_source),
        ("DELETE", "/api/medical/lectures/{id}/sources/{source_id}", detach_source),
        # headings / marks
        ("GET", "/api/medical/lectures/{id}/marks", list_marks),
        ("POST", "/api/medical/lectures/{id}/marks", create_mark),
        ("PUT", "/api/medical/lectures/{id}/marks/{mark_id}", update_mark),
        ("POST", "/api/medical/lectures/{id}/marks/{mark_id}", update_mark),
        ("DELETE", "/api/medical/lectures/{id}/marks/{mark_id}", delete_mark),
        # source-only explanation
        ("POST", "/api/medical/lectures/{id}/explain", explain),
        # mind map
        ("GET", "/api/medical/lectures/{id}/mindmap", get_mindmap),
        ("POST", "/api/medical/lectures/{id}/mindmap/nodes", create_node),
        ("PUT", "/api/medical/lectures/{id}/mindmap/nodes/{node_id}", update_node),
        ("POST", "/api/medical/lectures/{id}/mindmap/nodes/{node_id}", update_node),
        ("DELETE", "/api/medical/lectures/{id}/mindmap/nodes/{node_id}", delete_node),
        ("POST", "/api/medical/lectures/{id}/mindmap/edges", create_edge),
        ("DELETE", "/api/medical/lectures/{id}/mindmap/edges/{edge_id}", delete_edge),
        # flashcards
        ("GET", "/api/medical/flashcards", list_flashcards),
        ("POST", "/api/medical/flashcards", create_flashcard),
        ("GET", "/api/medical/flashcards/due", due_flashcards),
        ("GET", "/api/medical/flashcards/stats", flashcard_stats),
        ("PUT", "/api/medical/flashcards/{id}", update_flashcard),
        ("POST", "/api/medical/flashcards/{id}", update_flashcard),
        ("DELETE", "/api/medical/flashcards/{id}", delete_flashcard),
        ("POST", "/api/medical/flashcards/{id}/review", review_flashcard),
        # question bank
        ("GET", "/api/medical/questions", list_questions),
        ("POST", "/api/medical/questions", create_question),
        ("POST", "/api/medical/questions/import", import_questions),
        ("PUT", "/api/medical/questions/{id}", update_question),
        ("POST", "/api/medical/questions/{id}", update_question),
        ("DELETE", "/api/medical/questions/{id}", delete_question),
        # attempts
        ("GET", "/api/medical/attempts", list_attempts),
        ("POST", "/api/medical/attempts", create_attempt),
        ("GET", "/api/medical/attempts/{id}", get_attempt),
        ("DELETE", "/api/medical/attempts/{id}", delete_attempt),
        ("POST", "/api/medical/attempts/{id}/submit", submit_attempt),
    ]
