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
            CREATE TABLE IF NOT EXISTS mistakes (
                id TEXT PRIMARY KEY,
                identity_key TEXT NOT NULL UNIQUE,
                question_id TEXT,
                lecture_id TEXT REFERENCES lectures(id) ON DELETE SET NULL,
                stem TEXT NOT NULL,
                options_json TEXT NOT NULL DEFAULT '[]',
                your_answer TEXT NOT NULL DEFAULT '',
                correct_answer TEXT NOT NULL DEFAULT '',
                explanation TEXT NOT NULL DEFAULT '',
                topic TEXT NOT NULL DEFAULT '',
                origin TEXT NOT NULL DEFAULT 'attempt',
                times_missed INTEGER NOT NULL DEFAULT 1,
                last_missed_at TEXT,
                resolved INTEGER NOT NULL DEFAULT 0,
                reviewed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS mistake_events (
                attempt_item_id TEXT PRIMARY KEY,
                mistake_id TEXT NOT NULL REFERENCES mistakes(id) ON DELETE CASCADE,
                missed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS glossary_terms (
                id TEXT PRIMARY KEY,
                lecture_id TEXT REFERENCES lectures(id) ON DELETE CASCADE,
                term TEXT NOT NULL,
                term_key TEXT NOT NULL,
                definition TEXT NOT NULL DEFAULT '',
                excerpt TEXT NOT NULL DEFAULT '',
                source_id TEXT,
                source_title TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                origin TEXT NOT NULL DEFAULT 'extracted',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_glossary_lecture
                ON glossary_terms(lecture_id, status);
            CREATE TABLE IF NOT EXISTS feynman_explanations (
                id TEXT PRIMARY KEY,
                lecture_id TEXT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
                topic TEXT NOT NULL DEFAULT '',
                explanation TEXT NOT NULL,
                self_rating INTEGER,
                created_at TEXT NOT NULL
            );
            """
        )
        # Migration-safe: confidence arrived in v1.2.0; old DBs lack it.
        cols = {r["name"] for r in
                conn.execute("PRAGMA table_info(attempt_items)")}
        if "confidence" not in cols:
            conn.execute(
                "ALTER TABLE attempt_items ADD COLUMN confidence INTEGER")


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
            "confidence": (it["confidence"]
                           if "confidence" in it.keys() else None),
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
            confidence = ans.get("confidence")
            if confidence is not None and (isinstance(confidence, bool)
                                           or not isinstance(confidence, int)
                                           or confidence not in (1, 2, 3)):
                raise ApiError(
                    400, "confidence must be 1 (guessing), 2 (unsure) "
                         "or 3 (confident), or omitted.")
            # Graded against the snapshot, never the live bank.
            is_correct = 1 if selected == items[item_id]["correct_index_snapshot"] else 0
            if _has_column(conn, "attempt_items", "confidence"):
                conn.execute(
                    "UPDATE attempt_items SET selected_index=?,is_correct=?,"
                    "confidence=? WHERE id=?",
                    (selected, is_correct, confidence, item_id))
            else:  # pre-v1.2 DB whose init has not rerun
                conn.execute(
                    "UPDATE attempt_items SET selected_index=?,is_correct=?"
                    " WHERE id=?", (selected, is_correct, item_id))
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
    calibration = _confidence_calibration(conn)
    measured = {
        "confidence_calibration": calibration,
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
                  "items; a heuristic estimate, not a validated "
                  "prediction or guarantee of exam outcome.")
    else:
        readiness = None
        reason = (f"Readiness needs at least {READINESS_MIN_DISTINCT} distinct "
                  f"items attempted; only {distinct} so far. Accuracy on few "
                  "items is measured, but not enough to infer readiness.")
    return {
        "measured": measured,
        "inferred": {"readiness": readiness, "reason": reason,
                     "basis": "measured accuracy over distinct items"},
        "confidence_calibration": calibration,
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
        "mistakes_unresolved": count(
            "SELECT COUNT(*) AS c FROM mistakes WHERE resolved=0")
            if _has_column(conn, "mistakes", "resolved") else 0,
        "glossary_approved": count(
            "SELECT COUNT(*) AS c FROM glossary_terms WHERE status='approved'")
            if _has_column(conn, "glossary_terms", "status") else 0,
        "glossary_pending": count(
            "SELECT COUNT(*) AS c FROM glossary_terms WHERE status='pending'")
            if _has_column(conn, "glossary_terms", "status") else 0,
    }}


# --------------------------------------------------------------------------
# v1.2.0 extras: mistake notebook, teach-me, cram, interleaved practice,
# confidence calibration, glossary, Feynman scaffold, topic coverage.
# All derived/extractive: no medical facts are generated here. Definitions
# and key points are copied from attached source sentences (cited) or are
# the user's own text. Prioritisations are labelled heuristics, never
# validated predictions.
# --------------------------------------------------------------------------

CONFIDENCE_SCALE = {1: "guessing", 2: "unsure", 3: "confident"}


def _has_column(conn, table, column):
    return any(r["name"] == column
               for r in conn.execute(f"PRAGMA table_info({table})"))


def _mistake_dict(row):
    return {
        "id": row["id"], "question_id": row["question_id"],
        "lecture_id": row["lecture_id"], "stem": row["stem"],
        "options": json.loads(row["options_json"] or "[]"),
        "your_answer": row["your_answer"],
        "correct_answer": row["correct_answer"],
        "explanation": row["explanation"], "topic": row["topic"],
        "origin": row["origin"], "times_missed": row["times_missed"],
        "last_missed_at": row["last_missed_at"],
        "resolved": bool(row["resolved"]),
        "reviewed_at": row["reviewed_at"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _mistake_identity(question_id, stem, correct_answer):
    if question_id:
        return f"q:{question_id}"
    return "s:" + hashlib.sha256(
        (_norm(stem) + "\x1f" + _norm(correct_answer)).encode("utf-8")
    ).hexdigest()


def _sync_mistakes(conn):
    """Fold submitted wrong answers into the notebook, idempotently.

    Each attempt item is recorded once in mistake_events, so re-listing
    never inflates times_missed; a genuinely new miss of a resolved
    question reopens it. Unanswered items are not counted as mistakes
    (no answer was chosen); they remain visible in the attempt itself."""
    rows = conn.execute(
        "SELECT i.*, a.submitted_at FROM attempt_items i"
        " JOIN attempts a ON a.id=i.attempt_id"
        " WHERE a.status='submitted' AND i.is_correct=0"
        " AND i.selected_index IS NOT NULL"
        " AND i.id NOT IN (SELECT attempt_item_id FROM mistake_events)"
        " ORDER BY a.submitted_at, i.position").fetchall()
    added = 0
    for it in rows:
        options = json.loads(it["options_snapshot_json"])
        correct = options[it["correct_index_snapshot"]]
        yours = options[it["selected_index"]] \
            if 0 <= it["selected_index"] < len(options) else ""
        identity = _mistake_identity(it["question_id"], it["stem_snapshot"], correct)
        ts = it["submitted_at"] or now_iso()
        existing = conn.execute(
            "SELECT * FROM mistakes WHERE identity_key=?", (identity,)).fetchone()
        if existing is None:
            mid = new_id()
            conn.execute(
                "INSERT INTO mistakes(id,identity_key,question_id,lecture_id,stem,"
                "options_json,your_answer,correct_answer,explanation,topic,origin,"
                "times_missed,last_missed_at,resolved,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,'attempt',1,?,0,?,?)",
                (mid, identity, it["question_id"], None, it["stem_snapshot"],
                 it["options_snapshot_json"], yours, correct,
                 it["explanation_snapshot"], it["topic_snapshot"], ts, ts, ts))
        else:
            mid = existing["id"]
            conn.execute(
                "UPDATE mistakes SET your_answer=?,correct_answer=?,"
                "explanation=?,topic=?,times_missed=times_missed+1,"
                "last_missed_at=?,resolved=0,updated_at=? WHERE id=?",
                (yours, correct, it["explanation_snapshot"],
                 it["topic_snapshot"], ts, now_iso(), mid))
        conn.execute(
            "INSERT INTO mistake_events(attempt_item_id,mistake_id,missed_at)"
            " VALUES(?,?,?)", (it["id"], mid, ts))
        added += 1
    return added


def list_mistakes(req):
    resolved_q = req.query.get("resolved", "all")
    if resolved_q not in ("all", "0", "1", "true", "false"):
        raise ApiError(400, "resolved must be all, 0 or 1.")
    with req.ctx.write(NAME) as conn:
        _sync_mistakes(conn)
        sql, args = "SELECT * FROM mistakes WHERE 1=1", []
        if resolved_q in ("0", "false"):
            sql += " AND resolved=0"
        elif resolved_q in ("1", "true"):
            sql += " AND resolved=1"
        if req.query.get("topic"):
            sql += " AND topic=?"; args.append(req.query["topic"])
        rows = conn.execute(
            sql + " ORDER BY resolved, times_missed DESC, last_missed_at DESC",
            args).fetchall()
        groups = conn.execute(
            "SELECT topic, COUNT(*) AS total,"
            " SUM(CASE WHEN resolved=0 THEN 1 ELSE 0 END) AS unresolved,"
            " SUM(times_missed) AS misses FROM mistakes"
            " GROUP BY topic ORDER BY unresolved DESC, misses DESC").fetchall()
    mistakes = [_mistake_dict(r) for r in rows]
    return {
        "mistakes": mistakes, "count": len(mistakes),
        "unresolved_count": sum(1 for m in mistakes if not m["resolved"]),
        "by_topic": [{"topic": g["topic"], "total": g["total"],
                      "unresolved": g["unresolved"] or 0,
                      "total_misses": g["misses"] or 0} for g in groups],
        "note": "Derived from submitted wrong answers (deduplicated by "
                "question, repeats counted) plus manual entries. "
                "Unanswered items are not counted here.",
    }


def create_mistake(req):
    stem = str(require(req.body, "stem")).strip()
    correct = str(require(req.body, "correct_answer")).strip()
    yours = _opt_str(req.body, "your_answer")
    explanation = _opt_str(req.body, "explanation")
    topic = _opt_str(req.body, "topic")
    lecture_id = req.body.get("lecture_id") or None
    if lecture_id is not None and not isinstance(lecture_id, str):
        raise ApiError(400, "Field 'lecture_id' must be a string.")
    options = req.body.get("options") or []
    if not isinstance(options, list) or not all(
            isinstance(o, str) for o in options):
        raise ApiError(400, "options must be a list of strings.")
    identity = _mistake_identity(None, stem, correct)
    ts = now_iso()
    with req.ctx.write(NAME) as conn:
        _sync_mistakes(conn)
        if lecture_id:
            _lecture_or_404(conn, lecture_id)
        existing = conn.execute(
            "SELECT * FROM mistakes WHERE identity_key=?", (identity,)).fetchone()
        if existing is not None:
            conn.execute(
                "UPDATE mistakes SET times_missed=times_missed+1,"
                "last_missed_at=?,resolved=0,your_answer=?,updated_at=?"
                " WHERE id=?", (ts, yours or existing["your_answer"], ts,
                                existing["id"]))
            row = conn.execute("SELECT * FROM mistakes WHERE id=?",
                               (existing["id"],)).fetchone()
            return {"mistake": _mistake_dict(row), "deduplicated": True}
        mid = new_id()
        conn.execute(
            "INSERT INTO mistakes(id,identity_key,question_id,lecture_id,stem,"
            "options_json,your_answer,correct_answer,explanation,topic,origin,"
            "times_missed,last_missed_at,resolved,created_at,updated_at)"
            " VALUES(?,?,NULL,?,?,?,?,?,?,?,'manual',1,?,0,?,?)",
            (mid, identity, lecture_id, stem, json.dumps(options), yours,
             correct, explanation, topic, ts, ts, ts))
        row = conn.execute("SELECT * FROM mistakes WHERE id=?", (mid,)).fetchone()
        return 201, {"mistake": _mistake_dict(row), "deduplicated": False}


def _mistake_or_404(conn, mid):
    row = conn.execute("SELECT * FROM mistakes WHERE id=?", (mid,)).fetchone()
    if row is None:
        raise ApiError(404, "Mistake not found.")
    return row


def set_mistake_resolved(req, resolved=None):
    if resolved is None:
        value = req.body.get("resolved", True)
        if not isinstance(value, bool):
            raise ApiError(400, "resolved must be a boolean.")
        resolved = value
    with req.ctx.write(NAME) as conn:
        _sync_mistakes(conn)
        _mistake_or_404(conn, req.params["id"])
        conn.execute("UPDATE mistakes SET resolved=?,updated_at=? WHERE id=?",
                     (1 if resolved else 0, now_iso(), req.params["id"]))
        row = _mistake_or_404(conn, req.params["id"])
    return {"mistake": _mistake_dict(row)}


def reopen_mistake(req):
    return set_mistake_resolved(req, resolved=False)


def review_mistake(req):
    """Mark reviewed in a teach-me session; does NOT resolve the mistake."""
    with req.ctx.write(NAME) as conn:
        _sync_mistakes(conn)
        _mistake_or_404(conn, req.params["id"])
        conn.execute("UPDATE mistakes SET reviewed_at=?,updated_at=? WHERE id=?",
                     (now_iso(), now_iso(), req.params["id"]))
        row = _mistake_or_404(conn, req.params["id"])
    return {"mistake": _mistake_dict(row)}


def delete_mistake(req):
    with req.ctx.write(NAME) as conn:
        _sync_mistakes(conn)
        if conn.execute("DELETE FROM mistakes WHERE id=?",
                        (req.params["id"],)).rowcount == 0:
            raise ApiError(404, "Mistake not found.")
    return {"deleted": True, "id": req.params["id"]}


def _source_excerpt_for(req, conn, mistake):
    """First attached-source sentence mentioning the correct answer/topic.
    Extractive only; returns None honestly when nothing matches."""
    terms = [t for t in re.findall(r"[^\W_]+",
             (mistake["correct_answer"] + " " + mistake["topic"]).lower(),
             flags=re.UNICODE) if len(t) >= 4 and t not in _STOP]
    if not terms:
        return None
    if mistake["lecture_id"]:
        rows = conn.execute(
            "SELECT s.*, l.title AS lecture_title FROM lecture_sources s"
            " JOIN lectures l ON l.id=s.lecture_id WHERE s.lecture_id=?"
            " ORDER BY s.created_at", (mistake["lecture_id"],)).fetchall()
    else:
        rows = conn.execute(
            "SELECT s.*, l.title AS lecture_title FROM lecture_sources s"
            " JOIN lectures l ON l.id=s.lecture_id"
            " ORDER BY s.created_at LIMIT 50").fetchall()
    for row in rows:
        text = row["text"]
        if row["document_id"]:
            doc_text, _label, _note = _resolve_document_source(
                req.ctx, row["document_id"])
            if doc_text:
                text = (text + "\n" + doc_text) if text.strip() else doc_text
        for sentence in re.split(r"(?<=[.!?؟])\s+|\n+", text):
            s = sentence.strip()
            if s and any(t in s.lower() for t in terms):
                return {"text": s, "source_title": row["title"],
                        "lecture_title": row["lecture_title"],
                        "source_id": row["id"]}
    return None


def teach_mistakes(req):
    limit = req.query.get("limit")
    try:
        limit = int(limit) if limit else 20
    except ValueError:
        raise ApiError(400, "limit must be an integer.")
    if not 1 <= limit <= 100:
        raise ApiError(400, "limit must be 1..100.")
    with req.ctx.write(NAME) as conn:
        _sync_mistakes(conn)
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM mistakes WHERE resolved=0"
        ).fetchone()["c"]
        rows = conn.execute(
            "SELECT * FROM mistakes WHERE resolved=0"
            " ORDER BY times_missed DESC, last_missed_at DESC LIMIT ?",
            (limit,)).fetchall()
        items = []
        for r in rows:
            item = _mistake_dict(r)
            item["source_excerpt"] = _source_excerpt_for(req, conn, r)
            items.append(item)
    return {
        "items": items, "count": len(items), "unresolved_total": total,
        "ordering": "most repeats first, then most recently missed",
        "note": "Explanations come from the question snapshot; excerpts are "
                "copied from attached lecture sources when a match exists, "
                "otherwise source_excerpt is null — nothing is invented.",
    }


def _weak_topics(conn, threshold=0.7):
    rows = conn.execute(
        "SELECT i.topic_snapshot AS topic, COUNT(*) AS answered,"
        " SUM(CASE WHEN i.is_correct=1 THEN 1 ELSE 0 END) AS correct"
        " FROM attempts a JOIN attempt_items i ON i.attempt_id=a.id"
        " WHERE a.status='submitted' AND i.selected_index IS NOT NULL"
        " GROUP BY i.topic_snapshot").fetchall()
    weak = []
    for t in rows:
        acc = (t["correct"] or 0) / t["answered"] if t["answered"] else None
        if acc is not None and acc < threshold:
            weak.append({"topic": t["topic"], "answered": t["answered"],
                         "correct": t["correct"] or 0, "accuracy": acc,
                         "label": "measured"})
    weak.sort(key=lambda w: (w["accuracy"], -w["answered"]))
    return weak


def cram_plan(req):
    limit_q = req.query.get("limit")
    try:
        limit = int(limit_q) if limit_q else 30
    except ValueError:
        raise ApiError(400, "limit must be an integer.")
    if not 1 <= limit <= 200:
        raise ApiError(400, "limit must be 1..200.")
    with req.ctx.write(NAME) as conn:
        _sync_mistakes(conn)
        due_total = conn.execute(
            "SELECT COUNT(*) AS c FROM flashcards WHERE due_at<=?",
            (now_iso(),)).fetchone()["c"]
        due = conn.execute(
            "SELECT * FROM flashcards WHERE due_at<=? ORDER BY due_at LIMIT ?",
            (now_iso(), limit)).fetchall()
        mistake_total = conn.execute(
            "SELECT COUNT(*) AS c FROM mistakes WHERE resolved=0"
        ).fetchone()["c"]
        mistakes = conn.execute(
            "SELECT * FROM mistakes WHERE resolved=0"
            " ORDER BY times_missed DESC, last_missed_at DESC LIMIT ?",
            (limit,)).fetchall()
        weak = _weak_topics(conn)
        weak_questions = {}
        for w in weak:
            weak_questions[w["topic"]] = conn.execute(
                "SELECT COUNT(*) AS c FROM questions WHERE topic=?",
                (w["topic"],)).fetchone()["c"]
    plan = []
    for r in mistakes:
        plan.append({"kind": "mistake", "id": r["id"], "topic": r["topic"],
                     "title": r["stem"], "times_missed": r["times_missed"],
                     "why": f"missed {r['times_missed']} time(s), unresolved"})
    for r in due:
        plan.append({"kind": "flashcard", "id": r["id"], "topic": r["topic"],
                     "title": r["front"], "due_at": r["due_at"],
                     "why": "due for spaced-repetition review"})
    for w in weak:
        plan.append({"kind": "weak_topic", "id": None, "topic": w["topic"],
                     "title": w["topic"] or "(no topic)",
                     "accuracy": w["accuracy"], "answered": w["answered"],
                     "questions_in_bank": weak_questions.get(w["topic"], 0),
                     "why": "measured accuracy below 70% on submitted answers"})
    estimated_items = len(mistakes) + len(due) + sum(
        min(10, weak_questions.get(w["topic"], 0)) for w in weak)
    return {
        "label": "prioritization heuristic — not a validated prediction "
                 "of exam performance or readiness",
        "counts": {"due_flashcards": due_total,
                   "unresolved_mistakes": mistake_total,
                   "weak_topics": len(weak)},
        "shown": {"due_flashcards": len(due), "mistakes": len(mistakes),
                  "weak_topics": len(weak)},
        "estimated_items": estimated_items,
        "estimated_minutes": len(due) + 2 * len(mistakes) + 5 * len(weak),
        "estimated_minutes_basis": "rough heuristic: 1 min/card, "
                                   "2 min/mistake, 5 min/weak topic",
        "plan": plan,
        "due_flashcards": [_card_dict(r) for r in due],
        "mistakes": [_mistake_dict(r) for r in mistakes],
        "weak_topics": weak,
    }


def interleaved_practice(req):
    """Round-robin across topics so same-topic questions are not adjacent
    where the bank allows it; reuses the snapshotted attempt machinery."""
    count = req.body.get("count", 20)
    if isinstance(count, bool) or not isinstance(count, int) \
            or not 1 <= count <= ATTEMPT_CAP:
        raise ApiError(400, f"count must be an integer 1..{ATTEMPT_CAP}.")
    topics = req.body.get("topics")
    if topics is not None and not (isinstance(topics, list)
                                   and all(isinstance(t, str) for t in topics)):
        raise ApiError(400, "topics must be a list of strings.")
    seed = req.body.get("seed")
    if seed is not None and (isinstance(seed, bool)
                             or not isinstance(seed, int)):
        raise ApiError(400, "seed must be an integer.")
    rng = random.Random(seed)
    conn = _db(req)
    if topics:
        placeholders = ",".join("?" * len(topics))
        rows = conn.execute(
            f"SELECT * FROM questions WHERE topic IN ({placeholders})"
            " ORDER BY created_at", topics).fetchall() if topics else []
    else:
        rows = conn.execute(
            "SELECT * FROM questions ORDER BY created_at").fetchall()
    if not rows:
        raise ApiError(400, "No questions available for interleaved practice.")
    buckets = {}
    for r in rows:
        buckets.setdefault(r["topic"], []).append(r)
    for bucket in buckets.values():
        rng.shuffle(bucket)
    topic_order = sorted(buckets, key=lambda t: -len(buckets[t]))
    picked = []
    while len(picked) < count and any(buckets[t] for t in topic_order):
        for t in topic_order:
            if buckets[t] and len(picked) < count:
                picked.append(buckets[t].pop())
    distribution = {}
    for r in picked:
        distribution[r["topic"]] = distribution.get(r["topic"], 0) + 1
    adjacency = sum(1 for a, b in zip(picked, picked[1:])
                    if a["topic"] == b["topic"])
    # Reuse attempt creation with explicit ordered question_ids.
    sub = type(req)(req.ctx, {}, {}, {
        "title": _opt_str(req.body, "title") or "Interleaved practice",
        "question_ids": [r["id"] for r in picked],
        "seed": seed, "shuffle_options": True,
    }, b"", {})
    status, body = create_attempt(sub)
    return status, {
        "attempt": body["attempt"],
        "topic_distribution": distribution,
        "topics_used": sorted(distribution),
        "same_topic_adjacencies": adjacency,
        "note": ("Round-robin by topic; same-topic adjacency only remains "
                 "when one topic dominates the available bank."
                 if adjacency else
                 "No two neighbouring questions share a topic."),
    }


def _confidence_calibration(conn):
    if not _has_column(conn, "attempt_items", "confidence"):
        return {"label": "measured", "scale": CONFIDENCE_SCALE,
                "by_level": [], "overconfidence": None,
                "answers_with_confidence": 0,
                "excluded_without_confidence": 0,
                "note": "Confidence column not present yet (pre-v1.2 data)."}
    rows = conn.execute(
        "SELECT i.confidence AS level, COUNT(*) AS answered,"
        " SUM(CASE WHEN i.is_correct=1 THEN 1 ELSE 0 END) AS correct"
        " FROM attempts a JOIN attempt_items i ON i.attempt_id=a.id"
        " WHERE a.status='submitted' AND i.selected_index IS NOT NULL"
        " AND i.confidence IS NOT NULL GROUP BY i.confidence"
        " ORDER BY i.confidence").fetchall()
    excluded = conn.execute(
        "SELECT COUNT(*) AS c FROM attempts a"
        " JOIN attempt_items i ON i.attempt_id=a.id"
        " WHERE a.status='submitted' AND i.selected_index IS NOT NULL"
        " AND i.confidence IS NULL").fetchone()["c"]
    by_level = [{
        "confidence": r["level"], "label_text": CONFIDENCE_SCALE.get(r["level"], ""),
        "answered": r["answered"], "correct": r["correct"] or 0,
        "accuracy": (r["correct"] or 0) / r["answered"] if r["answered"] else None,
    } for r in rows]
    high = next((b for b in by_level if b["confidence"] == 3), None)
    over = None
    if high:
        wrong = high["answered"] - high["correct"]
        over = {"high_confidence_answered": high["answered"],
                "high_confidence_wrong": wrong,
                "high_confidence_accuracy": high["accuracy"],
                "flag": wrong > 0,
                "note": "Measured count of confident-but-wrong answers; "
                        "review these first in the mistake notebook."}
    return {
        "label": "measured",
        "scale": {str(k): v for k, v in CONFIDENCE_SCALE.items()},
        "by_level": by_level, "overconfidence": over,
        "answers_with_confidence": sum(b["answered"] for b in by_level),
        "excluded_without_confidence": excluded,
        "note": "Older attempts without a confidence value are excluded "
                "from calibration and counted here, never guessed.",
    }


# -- glossary ---------------------------------------------------------------

_DEF_RE = re.compile(
    r"^(?:The|A|An)\s+(.{2,80}?)\s+(is|are|refers to|means)\s+(.+)$", re.I)
_DEF_RE2 = re.compile(r"^([A-Z][\w\- ]{1,60}?)\s+(is|are|refers to|means)\s+(.+)$")
_ABBR_RE = re.compile(r"^(.{3,80}?)\s*\(([A-Z][A-Z0-9\-]{1,9})\)")
_ABBR_RE2 = re.compile(r"\b([A-Z][A-Z0-9\-]{1,9})\s*\(([^)]{3,80})\)")
_CAP_PHRASE_RE = re.compile(r"\b(?:[A-Z][a-z]{2,})(?:\s+(?:of|the|and)\s+|\s+)"
                            r"(?:[A-Z][a-z]{2,})(?:\s+[A-Z][a-z]{2,})*\b")
_GLOSSARY_STOP = {"the", "this", "that", "it", "they", "there", "these",
                  "those", "in", "on", "for", "when", "if", "a", "an"}


def _glossary_dict(row):
    return {"id": row["id"], "lecture_id": row["lecture_id"],
            "term": row["term"], "definition": row["definition"],
            "excerpt": row["excerpt"], "source_id": row["source_id"],
            "source_title": row["source_title"], "status": row["status"],
            "origin": row["origin"], "created_at": row["created_at"],
            "updated_at": row["updated_at"]}


def _lecture_source_texts(req, conn, lecture_id):
    rows = conn.execute(
        "SELECT * FROM lecture_sources WHERE lecture_id=? ORDER BY created_at",
        (lecture_id,)).fetchall()
    out, unresolved = [], []
    for row in rows:
        text, title = row["text"], row["title"]
        if row["document_id"]:
            doc_text, doc_label, doc_note = _resolve_document_source(
                req.ctx, row["document_id"])
            if doc_note:
                unresolved.append({"source_id": row["id"],
                                   "document_id": row["document_id"],
                                   "note": doc_note})
            if doc_text:
                text = (text + "\n" + doc_text) if text.strip() else doc_text
                title = doc_label or title
        if text.strip():
            out.append((row["id"], title, text))
    return out, unresolved, len(rows)


def extract_glossary(req):
    lid = req.params["id"]
    conn = _db(req)
    _lecture_or_404(conn, lid)
    texts, unresolved, source_count = _lecture_source_texts(req, conn, lid)
    candidates = {}  # term_key -> dict (definition-bearing wins)
    for source_id, source_title, text in texts:
        for sentence in re.split(r"(?<=[.!?؟])\s+|\n+", text):
            s = sentence.strip().rstrip(".")
            if len(s) < 8 or len(s) > 600:
                continue
            found = []
            m = _DEF_RE.match(s) or _DEF_RE2.match(s)
            if m and _norm(m.group(1)) not in _GLOSSARY_STOP:
                found.append((m.group(1).strip(), s + "."))
            m = _ABBR_RE.match(s)
            if m:
                found.append((m.group(2).strip(),
                              f"{m.group(1).strip()} — {s}."))
            for abbr, expansion in _ABBR_RE2.findall(s):
                found.append((abbr, f"{expansion.strip()} — {s}."))
            for phrase in _CAP_PHRASE_RE.findall(s):
                found.append((phrase.strip(), ""))
            for term, definition in found:
                term = re.sub(r"\s+", " ", term).strip(" ,;:")
                if len(term) < 2 or len(term) > 80:
                    continue
                key = _norm(term)
                if key in _GLOSSARY_STOP:
                    continue
                prev = candidates.get(key)
                if prev is None or (definition and not prev["definition"]):
                    candidates[key] = {
                        "term": term, "definition": definition,
                        "excerpt": s + ".", "source_id": source_id,
                        "source_title": source_title}
    created = skipped = 0
    ts = now_iso()
    with req.ctx.write(NAME) as wconn:
        for key, cand in list(candidates.items())[:500]:
            exists = wconn.execute(
                "SELECT 1 FROM glossary_terms WHERE lecture_id=? AND term_key=?",
                (lid, key)).fetchone()
            if exists:
                skipped += 1
                continue
            wconn.execute(
                "INSERT INTO glossary_terms(id,lecture_id,term,term_key,definition,"
                "excerpt,source_id,source_title,status,origin,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,'pending','extracted',?,?)",
                (new_id(), lid, cand["term"], key, cand["definition"],
                 cand["excerpt"], cand["source_id"], cand["source_title"],
                 ts, ts))
            created += 1
    return {
        "lecture_id": lid, "candidates_found": len(candidates),
        "created_pending": created, "skipped_existing": skipped,
        "sources_searched": source_count,
        "unresolved_document_sources": unresolved,
        "note": "Candidates are pending until you approve/edit them. "
                "Definitions are copied from the source sentence shown in "
                "the excerpt; terms without a source definition have an "
                "empty definition for you to fill — none was invented.",
    }


def list_glossary(req):
    conn = _db(req)
    status = req.query.get("status", "approved")
    if status not in ("approved", "pending", "rejected", "all"):
        raise ApiError(400, "status must be approved, pending, rejected or all.")
    sql, args = "SELECT * FROM glossary_terms WHERE 1=1", []
    if status != "all":
        sql += " AND status=?"; args.append(status)
    if req.query.get("lecture_id"):
        sql += " AND lecture_id=?"; args.append(req.query["lecture_id"])
    if req.query.get("search"):
        sql += " AND (term LIKE ? OR definition LIKE ?)"
        like = f"%{req.query['search']}%"
        args += [like, like]
    rows = conn.execute(sql + " ORDER BY term COLLATE NOCASE LIMIT 500",
                        args).fetchall()
    return {"terms": [_glossary_dict(r) for r in rows], "count": len(rows),
            "status": status}


def create_glossary_term(req):
    term = str(require(req.body, "term")).strip()
    definition = _opt_str(req.body, "definition")
    lecture_id = req.body.get("lecture_id") or None
    if lecture_id is not None and not isinstance(lecture_id, str):
        raise ApiError(400, "Field 'lecture_id' must be a string.")
    ts = now_iso()
    with req.ctx.write(NAME) as conn:
        if lecture_id:
            _lecture_or_404(conn, lecture_id)
        dup = conn.execute(
            "SELECT 1 FROM glossary_terms WHERE term_key=?"
            " AND IFNULL(lecture_id,'')=IFNULL(?,'')",
            (_norm(term), lecture_id)).fetchone()
        if dup:
            raise ApiError(409, "That term already exists for this lecture.")
        gid = new_id()
        conn.execute(
            "INSERT INTO glossary_terms(id,lecture_id,term,term_key,definition,"
            "excerpt,source_id,source_title,status,origin,created_at,updated_at)"
            " VALUES(?,?,?,?,?,'',NULL,'','approved','manual',?,?)",
            (gid, lecture_id, term, _norm(term), definition, ts, ts))
        row = conn.execute("SELECT * FROM glossary_terms WHERE id=?",
                           (gid,)).fetchone()
        return 201, {"term": _glossary_dict(row)}


def update_glossary_term(req, approve=False):
    gid = req.params["id"]
    with req.ctx.write(NAME) as conn:
        row = conn.execute("SELECT * FROM glossary_terms WHERE id=?",
                           (gid,)).fetchone()
        if row is None:
            raise ApiError(404, "Glossary term not found.")
        term = _opt_str(req.body, "term", row["term"]) or row["term"]
        definition = _opt_str(req.body, "definition", row["definition"])
        status = row["status"]
        if approve:
            status = "approved"
        elif "status" in req.body:
            status = _opt_str(req.body, "status")
            if status not in ("pending", "approved", "rejected"):
                raise ApiError(400, "status must be pending, approved or rejected.")
        clash = conn.execute(
            "SELECT 1 FROM glossary_terms WHERE term_key=? AND id<>?"
            " AND IFNULL(lecture_id,'')=IFNULL(?,'')",
            (_norm(term), gid, row["lecture_id"])).fetchone()
        if clash:
            raise ApiError(409, "Another term with that name exists here.")
        conn.execute(
            "UPDATE glossary_terms SET term=?,term_key=?,definition=?,"
            "status=?,updated_at=? WHERE id=?",
            (term, _norm(term), definition, status, now_iso(), gid))
        row = conn.execute("SELECT * FROM glossary_terms WHERE id=?",
                           (gid,)).fetchone()
    return {"term": _glossary_dict(row)}


def approve_glossary_term(req):
    return update_glossary_term(req, approve=True)


def delete_glossary_term(req):
    with req.ctx.write(NAME) as conn:
        if conn.execute("DELETE FROM glossary_terms WHERE id=?",
                        (req.params["id"],)).rowcount == 0:
            raise ApiError(404, "Glossary term not found.")
    return {"deleted": True, "id": req.params["id"]}


# -- Feynman explain mode -----------------------------------------------------

def feynman_scaffold(req):
    lid = req.params["id"]
    topic = _opt_str(req.body, "topic")
    conn = _db(req)
    lecture = _lecture_or_404(conn, lid)
    texts, unresolved, source_count = _lecture_source_texts(req, conn, lid)
    terms = [t for t in re.findall(r"[^\W_]+", topic.lower(), flags=re.UNICODE)
             if len(t) >= 3 and t not in _STOP]
    points = []
    for source_id, source_title, text in texts:
        for sentence in re.split(r"(?<=[.!?؟])\s+|\n+", text):
            s = sentence.strip()
            if not s or len(s) < 15:
                continue
            if terms and not any(t in s.lower() for t in terms):
                continue
            points.append({"text": s, "source_id": source_id,
                           "source_title": source_title,
                           "citation": source_title})
            if len(points) >= 8:
                break
        if len(points) >= 8:
            break
    subject = topic or lecture["title"]
    return {
        "source_only": True, "lecture_id": lid,
        "lecture_title": lecture["title"], "topic": topic,
        "found": bool(points), "key_points": points,
        "citations": sorted({p["source_title"] for p in points}),
        "sources_searched": source_count,
        "unresolved_document_sources": unresolved,
        "prompts": [
            f"Explain '{subject}' in your own simple words, as if teaching "
            "a beginner. Use only what the cited source points say.",
            "Invent your own everyday analogy for it (your analogy, not a "
            "medical claim), then check it against the source points.",
            "Walk through one example step by step, naming which source "
            "point each step comes from.",
            "Say what would happen if one part of the process failed — "
            "only if the source covers it; otherwise write 'not in source'.",
        ],
        "gaps_checklist": [
            "Which key point above could I not explain without looking?",
            "Which term did I use but cannot define from the source?",
            "Where did I add something the source does not say?",
            "What question would an examiner ask that I still cannot answer?",
        ],
        "note": "Scaffold only: key points are copied extractively from "
                "attached sources with citations. The system generates no "
                "medical facts here; your explanation is your own text.",
        "message": ("Extractive key points from attached source(s) only."
                    if points else
                    "No matching source passage found, so no key points "
                    "are shown. Attach a source or try another topic — "
                    "nothing was invented."),
    }


def save_feynman_explanation(req):
    lid = req.params["id"]
    explanation = str(require(req.body, "explanation")).strip()
    if len(explanation) > 20000:
        raise ApiError(400, "explanation is too long (max 20000 chars).")
    topic = _opt_str(req.body, "topic")
    rating = req.body.get("self_rating")
    if rating is not None and (isinstance(rating, bool)
                               or not isinstance(rating, int)
                               or not 1 <= rating <= 5):
        raise ApiError(400, "self_rating must be an integer 1..5.")
    fid, ts = new_id(), now_iso()
    with req.ctx.write(NAME) as conn:
        _lecture_or_404(conn, lid)
        conn.execute(
            "INSERT INTO feynman_explanations(id,lecture_id,topic,explanation,"
            "self_rating,created_at) VALUES(?,?,?,?,?,?)",
            (fid, lid, topic, explanation, rating, ts))
    return 201, {"explanation": {"id": fid, "lecture_id": lid, "topic": topic,
                                 "explanation": explanation,
                                 "self_rating": rating, "created_at": ts}}


def list_feynman_explanations(req):
    conn = _db(req)
    _lecture_or_404(conn, req.params["id"])
    rows = conn.execute(
        "SELECT * FROM feynman_explanations WHERE lecture_id=?"
        " ORDER BY created_at DESC LIMIT 100", (req.params["id"],)).fetchall()
    return {"explanations": [{
        "id": r["id"], "lecture_id": r["lecture_id"], "topic": r["topic"],
        "explanation": r["explanation"], "self_rating": r["self_rating"],
        "created_at": r["created_at"]} for r in rows]}


# -- past-paper / topic coverage ----------------------------------------------

def topic_coverage(req):
    conn = _db(req)
    bank = conn.execute(
        "SELECT topic, COUNT(*) AS questions FROM questions"
        " GROUP BY topic ORDER BY questions DESC, topic").fetchall()
    attempted = {r["topic"]: r for r in conn.execute(
        "SELECT i.topic_snapshot AS topic, COUNT(*) AS answered,"
        " SUM(CASE WHEN i.is_correct=1 THEN 1 ELSE 0 END) AS correct,"
        " COUNT(DISTINCT i.question_id) AS distinct_items"
        " FROM attempts a JOIN attempt_items i ON i.attempt_id=a.id"
        " WHERE a.status='submitted' AND i.selected_index IS NOT NULL"
        " GROUP BY i.topic_snapshot").fetchall()}
    lectures = conn.execute(
        "SELECT id,title,subject FROM lectures ORDER BY title").fetchall()
    total_q = sum(r["questions"] for r in bank)
    topics, matched_lectures = [], set()
    for r in bank:
        topic = r["topic"]
        covering = []
        for lec in lectures:
            hay = _norm(lec["title"] + " " + lec["subject"])
            if topic and (_norm(topic) in hay or hay in _norm(topic)):
                covering.append({"id": lec["id"], "title": lec["title"]})
                matched_lectures.add(lec["id"])
        att = attempted.get(topic)
        topics.append({
            "topic": topic, "questions": r["questions"],
            "share_of_bank": (r["questions"] / total_q) if total_q else None,
            "answered": att["answered"] if att else 0,
            "accuracy": ((att["correct"] or 0) / att["answered"]
                         if att and att["answered"] else None),
            "distinct_attempted": att["distinct_items"] if att else 0,
            "covering_lectures": covering,
            "covered_by_lecture": bool(covering),
        })
    return {
        "label": "measured counts from the question bank and submitted "
                 "attempts; lecture matching is a name-matching heuristic",
        "total_questions": total_q, "topics": topics,
        "topics_without_lecture": [t["topic"] for t in topics
                                   if not t["covered_by_lecture"]],
        "lectures_without_questions": [
            {"id": l["id"], "title": l["title"], "subject": l["subject"]}
            for l in lectures if l["id"] not in matched_lectures],
        "note": "Frequency here is frequency in your imported bank (e.g. "
                "past papers you imported), not a claim about any exam.",
    }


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
        # v1.2.0 extras
        ("GET", "/api/medical/mistakes", list_mistakes),
        ("POST", "/api/medical/mistakes", create_mistake),
        ("GET", "/api/medical/mistakes/teach", teach_mistakes),
        ("POST", "/api/medical/mistakes/{id}/resolve", set_mistake_resolved),
        ("POST", "/api/medical/mistakes/{id}/reopen", reopen_mistake),
        ("POST", "/api/medical/mistakes/{id}/reviewed", review_mistake),
        ("DELETE", "/api/medical/mistakes/{id}", delete_mistake),
        ("GET", "/api/medical/cram", cram_plan),
        ("POST", "/api/medical/practice/interleaved", interleaved_practice),
        ("GET", "/api/medical/coverage", topic_coverage),
        ("GET", "/api/medical/glossary", list_glossary),
        ("POST", "/api/medical/glossary", create_glossary_term),
        ("POST", "/api/medical/glossary/{id}", update_glossary_term),
        ("POST", "/api/medical/glossary/{id}/approve", approve_glossary_term),
        ("DELETE", "/api/medical/glossary/{id}", delete_glossary_term),
        ("POST", "/api/medical/lectures/{id}/glossary/extract", extract_glossary),
        ("POST", "/api/medical/lectures/{id}/feynman", feynman_scaffold),
        ("GET", "/api/medical/lectures/{id}/feynman/explanations",
         list_feynman_explanations),
        ("POST", "/api/medical/lectures/{id}/feynman/explanations",
         save_feynman_explanation),
    ]
