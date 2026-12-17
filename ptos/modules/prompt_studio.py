"""Prompt Studio + Prompt Laboratory: templates, deterministic optimizer,
external-AI bridge, version history, heuristic auditor, instruction blocks,
master composer, prompt chains, experiment tracking, model profiles.

Safety invariants (from audit lessons):
- The optimizer never rewrites URLs or quoted spans: they are tokenised out
  before any cleanup and re-inserted byte-identical.
- Rendering never silently blanks a missing variable: the placeholder stays
  in the output and the missing names are reported.
- The external-AI bridge is source-only. An ``allow_outside`` flag inside a
  pasted reply payload is ignored (and reported), never honoured. Imported
  replies are untrusted until a human explicitly approves them; nothing is
  auto-saved as a trusted artifact.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from ptos.core import ApiError, Request, new_id, now_iso, require

NAME = "prompt-studio"

_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_-]*)\s*\}\}")
_MAX_TEXT = 200_000


# --------------------------------------------------------------------------
# Schema
# --------------------------------------------------------------------------

def init(ctx):
    with ctx.write(NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS templates (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bridge_sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source_text TEXT NOT NULL,
                instruction TEXT NOT NULL,
                composed_prompt TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'prepared',
                reply_text TEXT,
                validation TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                approved_at TEXT
            )
            """
        )
        # --- Prompt Laboratory tables (v1.2.0, same prompt-studio.db) ---
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS template_versions (
                id TEXT PRIMARY KEY,
                template_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '[]',
                variables TEXT NOT NULL DEFAULT '[]',
                change_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(template_id, version)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS instruction_blocks (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS model_profiles (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                target_tool TEXT NOT NULL DEFAULT '',
                max_chars INTEGER,
                prefix TEXT NOT NULL DEFAULT '',
                suffix TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS prompt_chains (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                steps TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chain_runs (
                id TEXT PRIMARY KEY,
                chain_id TEXT NOT NULL,
                chain_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                current_step INTEGER NOT NULL DEFAULT 0,
                inputs TEXT NOT NULL DEFAULT '{}',
                steps_state TEXT NOT NULL DEFAULT '[]',
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                finished_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY,
                template_id TEXT,
                template_title TEXT NOT NULL DEFAULT '',
                version INTEGER,
                model_profile_id TEXT,
                model_label TEXT NOT NULL DEFAULT '',
                input_variables TEXT NOT NULL DEFAULT '{}',
                rendered_prompt TEXT NOT NULL DEFAULT '',
                output TEXT NOT NULL,
                rating INTEGER,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _check_text(value, field, *, required=True):
    if value is None:
        if required:
            raise ApiError(400, f"Missing required field: {field}")
        return ""
    if not isinstance(value, str):
        raise ApiError(400, f"Field {field} must be a string.")
    if required and not value.strip():
        raise ApiError(400, f"Missing required field: {field}")
    if len(value) > _MAX_TEXT:
        raise ApiError(413, f"Field {field} is too large (limit {_MAX_TEXT} characters).")
    return value


def _norm_tags(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [t for t in re.split(r"[,\n]", raw)]
    if not isinstance(raw, list):
        raise ApiError(400, "Field tags must be a list of strings.")
    tags, seen = [], set()
    for tag in raw:
        if not isinstance(tag, str):
            raise ApiError(400, "Field tags must be a list of strings.")
        tag = tag.strip().lower()
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag[:60])
    return tags[:30]


def extract_variables(body: str) -> list[str]:
    """Variable names in first-appearance order."""
    seen, out = set(), []
    for name in _VAR_RE.findall(body or ""):
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def render_template(body: str, variables: dict) -> dict:
    """Substitute {{variables}}; missing ones stay visible and are reported."""
    if not isinstance(variables, dict):
        raise ApiError(400, "Field variables must be an object.")
    names = extract_variables(body)
    missing = [n for n in names
               if n not in variables or variables[n] is None
               or (isinstance(variables[n], str) and variables[n] == "")]
    extra = sorted(str(k) for k in variables if k not in names)

    def sub(match):
        name = match.group(1)
        if name in missing:
            return match.group(0)  # never silently blank
        value = variables[name]
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

    return {
        "rendered": _VAR_RE.sub(sub, body),
        "variables": names,
        "missing_variables": missing,
        "extra_variables": extra,
        "complete": not missing,
    }


def _template_row(row, version_info=None):
    data = {
        "id": row["id"],
        "title": row["title"],
        "body": row["body"],
        "tags": json.loads(row["tags"] or "[]"),
        "variables": extract_variables(row["body"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if version_info is not None:
        data["version"], data["version_count"] = version_info
    return data


def _version_info(ctx, template_id):
    row = ctx.db(NAME).execute(
        "SELECT MAX(version) AS latest, COUNT(*) AS n FROM template_versions"
        " WHERE template_id=?",
        (template_id,),
    ).fetchone()
    return (row["latest"], row["n"])


def _snapshot_version(conn, template_id, title, body, tags, change_note=""):
    """Append the next version snapshot. History is never rewritten."""
    row = conn.execute(
        "SELECT COALESCE(MAX(version),0)+1 AS nxt FROM template_versions"
        " WHERE template_id=?",
        (template_id,),
    ).fetchone()
    version = row["nxt"]
    conn.execute(
        "INSERT INTO template_versions(id,template_id,version,title,body,tags,"
        "variables,change_note,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (new_id(), template_id, version, title, body, json.dumps(tags),
         json.dumps(extract_variables(body)), change_note or "", now_iso()),
    )
    return version


def _ensure_versions(ctx, template_row):
    """Migration-safe lazy v1 snapshot for pre-versioning templates."""
    latest, count = _version_info(ctx, template_row["id"])
    if count == 0:
        with ctx.write(NAME) as conn:
            # Re-check inside the write lock so we never double-snapshot.
            again = conn.execute(
                "SELECT COUNT(*) AS n FROM template_versions WHERE template_id=?",
                (template_row["id"],),
            ).fetchone()["n"]
            if again == 0:
                _snapshot_version(
                    conn, template_row["id"], template_row["title"],
                    template_row["body"],
                    json.loads(template_row["tags"] or "[]"),
                    "Snapshot of pre-versioning template (migration).",
                )
        latest, count = _version_info(ctx, template_row["id"])
    return latest, count


def _get_template(ctx, template_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM templates WHERE id=?", (template_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Template not found.")
    return row


# --------------------------------------------------------------------------
# Templates CRUD
# --------------------------------------------------------------------------

def list_templates(req):
    q = (req.query.get("q") or "").strip().lower()
    tag = (req.query.get("tag") or "").strip().lower()
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM templates ORDER BY updated_at DESC, title COLLATE NOCASE"
    ).fetchall()
    counts = {
        r["template_id"]: (r["latest"], r["n"])
        for r in req.ctx.db(NAME).execute(
            "SELECT template_id, MAX(version) AS latest, COUNT(*) AS n"
            " FROM template_versions GROUP BY template_id"
        ).fetchall()
    }
    items = [_template_row(r, counts.get(r["id"], (None, 0))) for r in rows]
    if q:
        items = [t for t in items
                 if q in t["title"].lower() or q in t["body"].lower()
                 or any(q in tg for tg in t["tags"])]
    if tag:
        items = [t for t in items if tag in t["tags"]]
    return {"templates": items, "count": len(items)}


def create_template(req):
    title = _check_text(require(req.body, "title"), "title").strip()
    body = _check_text(require(req.body, "body"), "body")
    tags = _norm_tags(req.body.get("tags"))
    note = req.body.get("change_note") or ""
    if not isinstance(note, str) or len(note) > 1000:
        raise ApiError(400, "Field change_note must be a string (max 1000 chars).")
    now = now_iso()
    tid = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO templates(id,title,body,tags,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?)",
            (tid, title, body, json.dumps(tags), now, now),
        )
        _snapshot_version(conn, tid, title, body, tags, note or "Created.")
    return 201, _template_row(_get_template(req.ctx, tid),
                               _version_info(req.ctx, tid))


def get_template(req):
    row = _get_template(req.ctx, req.params["id"])
    return _template_row(row, _version_info(req.ctx, row["id"]))


def update_template(req):
    row = _get_template(req.ctx, req.params["id"])
    title = row["title"]
    body = row["body"]
    tags = json.loads(row["tags"] or "[]")
    if "title" in req.body:
        title = _check_text(req.body["title"], "title").strip()
    if "body" in req.body:
        body = _check_text(req.body["body"], "body")
    if "tags" in req.body:
        tags = _norm_tags(req.body["tags"])
    note = req.body.get("change_note") or ""
    if not isinstance(note, str) or len(note) > 1000:
        raise ApiError(400, "Field change_note must be a string (max 1000 chars).")
    with req.ctx.write(NAME) as conn:
        # Legacy template with no history: snapshot its pre-edit state as v1
        # first, so the edit itself becomes v2 and nothing is lost.
        existing = conn.execute(
            "SELECT COUNT(*) AS n FROM template_versions WHERE template_id=?",
            (req.params["id"],),
        ).fetchone()["n"]
        if existing == 0:
            _snapshot_version(
                conn, req.params["id"], row["title"], row["body"],
                json.loads(row["tags"] or "[]"),
                "Snapshot of pre-versioning template (migration).",
            )
        conn.execute(
            "UPDATE templates SET title=?, body=?, tags=?, updated_at=? WHERE id=?",
            (title, body, json.dumps(tags), now_iso(), req.params["id"]),
        )
        _snapshot_version(conn, req.params["id"], title, body, tags,
                          note or "Edited.")
    return _template_row(_get_template(req.ctx, req.params["id"]),
                         _version_info(req.ctx, req.params["id"]))


def delete_template(req):
    _get_template(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM template_versions WHERE template_id=?",
                     (req.params["id"],))
        conn.execute("DELETE FROM templates WHERE id=?", (req.params["id"],))
    return {"deleted": True, "id": req.params["id"]}


def _maybe_wrap_profile(req, result):
    """Optional model_profile_id on render: wrap + length guidance check."""
    profile_id = req.body.get("model_profile_id")
    if not profile_id:
        return result
    profile = _profile_row(_get_profile(req.ctx, profile_id))
    wrapped = _apply_profile(profile, result["rendered"])
    result["rendered_unwrapped"] = result["rendered"]
    result["rendered"] = wrapped
    result["model_profile"] = {"id": profile["id"], "name": profile["name"],
                               "target_tool": profile["target_tool"],
                               "max_chars": profile["max_chars"]}
    result["char_count"] = len(wrapped)
    result["exceeds_profile_max_chars"] = bool(
        profile["max_chars"] and len(wrapped) > profile["max_chars"])
    if result["exceeds_profile_max_chars"]:
        result["warning"] = (
            f"Rendered prompt is {len(wrapped)} characters, over the "
            f"'{profile['name']}' profile guidance of "
            f"{profile['max_chars']} characters.")
    return result


def render_saved(req):
    row = _get_template(req.ctx, req.params["id"])
    result = render_template(row["body"], req.body.get("variables") or {})
    result["template_id"] = row["id"]
    result["title"] = row["title"]
    return _maybe_wrap_profile(req, result)


def render_adhoc(req):
    body = _check_text(require(req.body, "body"), "body")
    return _maybe_wrap_profile(
        req, render_template(body, req.body.get("variables") or {}))


# --------------------------------------------------------------------------
# Deterministic optimizer (protected spans preserved byte-identical)
# --------------------------------------------------------------------------

# Order matters: fenced code, URLs, inline code, double quotes, single quotes.
# A single-quoted span only counts when the opening quote is not glued to a
# word character (so apostrophes in "don't" are not treated as quote starts).
_PROTECTED_RE = re.compile(
    r"```.*?```"
    r"|https?://[^\s<>\"'\)\]]+"
    r"|`[^`\n]+`"
    r"|\"[^\"\n]*\""
    r"|(?<![A-Za-z0-9])'[^'\n]*'(?![A-Za-z0-9])",
    re.DOTALL,
)


def _clean_segment(seg: str, changes: dict) -> str:
    """Cleanup applied only to unprotected text. Counts go into `changes`."""
    def bump(kind, n):
        if n:
            changes[kind] = changes.get(kind, 0) + n

    # CRLF / CR -> LF
    n = len(re.findall(r"\r\n|\r", seg))
    bump("line_endings_normalized", n)
    seg = seg.replace("\r\n", "\n").replace("\r", "\n")

    # Trailing whitespace on each line
    bump("trailing_whitespace_removed",
         len(re.findall(r"[ \t]+(?=\n|$)", seg)))
    seg = re.sub(r"[ \t]+(?=\n|$)", "", seg)

    # Tabs -> single space (outside protected spans only)
    bump("tabs_replaced", seg.count("\t"))
    seg = seg.replace("\t", " ")

    # Collapse runs of spaces, preserving a short leading indent (<= 4 spaces,
    # so list nesting survives) and never touching line starts beyond that.
    def collapse(match):
        indent, rest = match.group(1), match.group(2)
        fixed = re.sub(r" {2,}", " ", rest)
        bump("extra_spaces_collapsed", len(re.findall(r" {2,}", rest)))
        return indent + fixed

    seg = re.sub(r"(?m)^( {0,4})(.*)$", collapse, seg)

    # Space before punctuation: "word ." -> "word." (not after digits, so
    # things like "3 .5" are left alone rather than guessed at).
    bump("space_before_punctuation_removed",
         len(re.findall(r"(?<=[A-Za-z]) +(?=[.,;:!?])", seg)))
    seg = re.sub(r"(?<=[A-Za-z]) +(?=[.,;:!?])", "", seg)

    # Bullet / numbered-list marker spacing: "-    item" -> "- item"
    bump("list_marker_spacing_normalized",
         len(re.findall(r"(?m)^([ \t]*[-*+]|\d+[.)]) {2,}", seg)))
    seg = re.sub(r"(?m)^([ \t]*[-*+]|\d+[.)]) {2,}", r"\1 ", seg)

    # 3+ consecutive newlines (2+ blank lines) -> one blank line. Only when
    # the whole run is inside this segment; runs split by a protected span
    # are handled by the caller's boundary pass below.
    bump("blank_lines_collapsed", len(re.findall(r"\n{3,}", seg)))
    seg = re.sub(r"\n{3,}", "\n\n", seg)
    return seg


_CHANGE_DESCRIPTIONS = {
    "line_endings_normalized": "Normalized CRLF/CR line endings to LF",
    "trailing_whitespace_removed": "Removed trailing whitespace at line ends",
    "tabs_replaced": "Replaced tab characters with a space",
    "extra_spaces_collapsed": "Collapsed runs of multiple spaces to one",
    "space_before_punctuation_removed": "Removed space before punctuation",
    "list_marker_spacing_normalized": "Normalized spacing after list markers",
    "blank_lines_collapsed": "Collapsed 2+ blank lines to a single blank line",
    "leading_trailing_blank_lines_trimmed": "Trimmed blank lines at start/end",
}


def optimize_text(text: str) -> dict:
    """Deterministic cleanup. URLs and quoted spans survive byte-identical."""
    if not isinstance(text, str):
        raise ApiError(400, "Field text must be a string.")
    if len(text) > _MAX_TEXT:
        raise ApiError(413, f"Field text is too large (limit {_MAX_TEXT} characters).")

    changes: dict[str, int] = {}
    parts: list[str] = []
    preserved_urls: list[str] = []
    preserved_quoted = 0
    pos = 0
    for match in _PROTECTED_RE.finditer(text):
        parts.append(_clean_segment(text[pos:match.start()], changes))
        span = match.group(0)
        parts.append(span)  # byte-identical, never cleaned
        if span.startswith(("http://", "https://")):
            preserved_urls.append(span)
        elif span[:1] in ("\"", "'"):
            preserved_quoted += 1
        pos = match.end()
    parts.append(_clean_segment(text[pos:], changes))
    after = "".join(parts)

    # Trim blank lines at the very start/end (protected spans cannot be
    # blank, so this cannot eat into one).
    trimmed = after.strip("\n")
    if trimmed != after:
        changes["leading_trailing_blank_lines_trimmed"] = 1
        after = trimmed

    change_list = [
        {"type": kind, "count": count,
         "description": _CHANGE_DESCRIPTIONS.get(kind, kind)}
        for kind, count in sorted(changes.items()) if count
    ]
    return {
        "before": text,
        "after": after,
        "changed": after != text,
        "changes": change_list,
        "preserved": {
            "urls": preserved_urls,
            "quoted_spans": preserved_quoted,
            "note": "URLs, quoted strings and code spans are preserved byte-identical.",
        },
    }


def optimize(req):
    text = _check_text(require(req.body, "text"), "text", required=False)
    if text == "" and "text" not in req.body:
        raise ApiError(400, "Missing required field: text")
    return optimize_text(text)


# --------------------------------------------------------------------------
# External-AI bridge (source-only, human approve gate)
# --------------------------------------------------------------------------

SOURCE_ONLY_RULES = (
    "SOURCE-ONLY RULES (mandatory):\n"
    "- Use ONLY the source text below. Do not add outside knowledge, facts,\n"
    "  numbers, names or dates that are not in the source.\n"
    "- If something is not stated in the source, say \"not stated in source\"\n"
    "  instead of filling the gap.\n"
    "- Keep every number exactly as it appears in the source.\n"
    "- Do not claim permission to use outside information; there is none."
)


def compose_prompt(source_text: str, instruction: str) -> str:
    return (
        f"{instruction.strip()}\n\n"
        f"{SOURCE_ONLY_RULES}\n\n"
        "----- BEGIN SOURCE -----\n"
        f"{source_text.strip()}\n"
        "----- END SOURCE -----\n\n"
        "Reply with your answer only, based solely on the source above."
    )


_NUMBER_RE = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]{2,}")
_STOPWORDS = frozenset(
    "the and for with that this from are was were has have had not but all "
    "can will would should could there their then than into over under "
    "about after before between also more most other some such only own "
    "same too very just because when where which while who whom what".split()
)


def _canonical_number(token: str) -> str:
    value = token.replace(",", "")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    if value in ("-0", ""):
        value = "0"
    return value


def extract_numbers(text: str) -> list[str]:
    return [_canonical_number(t) for t in _NUMBER_RE.findall(text or "")]


def _content_words(text: str) -> set[str]:
    return {w.lower().strip("'-") for w in _WORD_RE.findall(text or "")
            if w.lower() not in _STOPWORDS and len(w) >= 3}


def lexical_overlap(source_text: str, reply_text: str) -> dict:
    reply_words = _content_words(reply_text)
    source_words = _content_words(source_text)
    if not reply_words:
        return {"score": 0.0, "reply_words": 0, "matched_words": 0,
                "unmatched_sample": []}
    matched = reply_words & source_words
    return {
        "score": round(len(matched) / len(reply_words), 3),
        "reply_words": len(reply_words),
        "matched_words": len(matched),
        "unmatched_sample": sorted(reply_words - source_words)[:20],
    }


def _find_allow_outside(node) -> bool:
    """True if any nested allow_outside key is truthy in the payload."""
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).lower() == "allow_outside" and value is True:
                return True
            if _find_allow_outside(value):
                return True
    elif isinstance(node, list):
        return any(_find_allow_outside(item) for item in node)
    return False


def validate_reply(source_text: str, reply_text: str, payload=None) -> dict:
    """Source-only validation. Payload flags can never relax it."""
    warnings: list[str] = []
    allow_outside_ignored = bool(payload is not None and _find_allow_outside(payload))
    if allow_outside_ignored:
        warnings.append(
            "Imported payload contained allow_outside=true; it was IGNORED. "
            "Source-only validation still applies and cannot be bypassed by "
            "the pasted reply."
        )
    source_numbers = set(extract_numbers(source_text))
    unsupported = []
    for number in extract_numbers(reply_text):
        if number not in source_numbers and number not in unsupported:
            unsupported.append(number)
    for number in unsupported:
        warnings.append(
            f"Number {number} appears in the reply but is not present in the source."
        )
    overlap = lexical_overlap(source_text, reply_text)
    if overlap["reply_words"] >= 10 and overlap["score"] < 0.35:
        warnings.append(
            f"Low lexical overlap with source ({overlap['score']:.0%} of reply "
            "content words appear in the source); the reply may contain "
            "outside material."
        )
    return {
        "source_only": True,
        "allow_outside_ignored": allow_outside_ignored,
        "warnings": warnings,
        "unsupported_numbers": unsupported,
        "lexical_overlap": overlap,
        "trusted": False,
        "note": "Imported replies are untrusted until a human approves them.",
    }


def _session_row(row, *, include_source=True):
    data = {
        "id": row["id"],
        "title": row["title"],
        "instruction": row["instruction"],
        "composed_prompt": row["composed_prompt"],
        "status": row["status"],
        "reply_text": row["reply_text"],
        "validation": json.loads(row["validation"]) if row["validation"] else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "approved_at": row["approved_at"],
    }
    if include_source:
        data["source_text"] = row["source_text"]
    return data


def _get_session(ctx, session_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM bridge_sessions WHERE id=?", (session_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Bridge session not found.")
    return row


def prepare_bridge(req):
    title = _check_text(req.body.get("title") or "Untitled bridge session",
                        "title").strip()
    source = _check_text(require(req.body, "source_text"), "source_text")
    instruction = _check_text(
        req.body.get("instruction")
        or "Explain the source text clearly and accurately.",
        "instruction",
    )
    # A prepare-time allow_outside is likewise never honoured.
    now = now_iso()
    sid = new_id()
    composed = compose_prompt(source, instruction)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO bridge_sessions(id,title,source_text,instruction,"
            "composed_prompt,status,created_at,updated_at)"
            " VALUES(?,?,?,?,?,'prepared',?,?)",
            (sid, title, source, instruction, composed, now, now),
        )
    result = _session_row(_get_session(req.ctx, sid))
    result["source_only"] = True
    if req.body.get("allow_outside") is True:
        result["warning"] = ("allow_outside=true was ignored; the bridge is "
                             "always source-only.")
    return 201, result


def list_bridge(req):
    status = (req.query.get("status") or "").strip()
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM bridge_sessions ORDER BY updated_at DESC"
    ).fetchall()
    items = [_session_row(r, include_source=False) for r in rows]
    if status:
        items = [s for s in items if s["status"] == status]
    return {"sessions": items, "count": len(items)}


def get_bridge(req):
    return _session_row(_get_session(req.ctx, req.params["id"]))


def _extract_reply(req):
    """Return (reply_text, payload_or_None)."""
    if req.body.get("reply_json") is not None:
        payload = req.body["reply_json"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                raise ApiError(400, "reply_json is not valid JSON.")
        if isinstance(payload, dict):
            for key in ("answer", "text", "content", "output", "result", "reply"):
                if isinstance(payload.get(key), str) and payload[key].strip():
                    return _check_text(payload[key], "reply"), payload
            return json.dumps(payload, ensure_ascii=False, indent=2), payload
        if isinstance(payload, str):
            return _check_text(payload, "reply"), payload
        raise ApiError(400, "reply_json must be a JSON object or JSON string.")
    if req.body.get("reply_text") is not None:
        text = _check_text(req.body["reply_text"], "reply_text")
        # A pasted JSON blob in the text field gets the same treatment:
        # its allow_outside flag (if any) is detected and ignored.
        stripped = text.strip()
        if stripped.startswith("{"):
            try:
                payload = json.loads(stripped)
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                for key in ("answer", "text", "content", "output", "result", "reply"):
                    if isinstance(payload.get(key), str) and payload[key].strip():
                        return payload[key], payload
                return text, payload
        return text, None
    raise ApiError(400, "Provide reply_text or reply_json.")


def import_bridge(req):
    row = _get_session(req.ctx, req.params["id"])
    if row["status"] == "approved":
        raise ApiError(
            409,
            "This session is already approved; its artifact is locked. "
            "Prepare a new session to import a different reply.",
        )
    reply_text, payload = _extract_reply(req)
    validation = validate_reply(row["source_text"], reply_text, payload)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE bridge_sessions SET reply_text=?, validation=?,"
            " status='imported', updated_at=?, approved_at=NULL WHERE id=?",
            (reply_text, json.dumps(validation), now_iso(), req.params["id"]),
        )
    result = _session_row(_get_session(req.ctx, req.params["id"]))
    result["warnings"] = validation["warnings"]
    return result


def approve_bridge(req):
    row = _get_session(req.ctx, req.params["id"])
    if row["status"] != "imported":
        raise ApiError(
            409,
            f"Cannot approve a session in status '{row['status']}'; import a "
            "reply first, review its validation warnings, then approve.",
        )
    now = now_iso()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE bridge_sessions SET status='approved', approved_at=?,"
            " updated_at=? WHERE id=?",
            (now, now, req.params["id"]),
        )
    result = _session_row(_get_session(req.ctx, req.params["id"]))
    validation = result.get("validation") or {}
    result["approved_despite_warnings"] = bool(validation.get("warnings"))
    return result


def reject_bridge(req):
    row = _get_session(req.ctx, req.params["id"])
    if row["status"] != "imported":
        raise ApiError(
            409,
            f"Cannot reject a session in status '{row['status']}'; only an "
            "imported reply can be rejected.",
        )
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE bridge_sessions SET status='rejected', updated_at=? WHERE id=?",
            (now_iso(), req.params["id"]),
        )
    return _session_row(_get_session(req.ctx, req.params["id"]))


def list_artifacts(req):
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM bridge_sessions WHERE status='approved'"
        " ORDER BY approved_at DESC"
    ).fetchall()
    items = []
    for row in rows:
        data = _session_row(row)
        data["artifact"] = True
        items.append(data)
    return {"artifacts": items, "count": len(items)}


def delete_bridge(req):
    _get_session(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM bridge_sessions WHERE id=?", (req.params["id"],))
    return {"deleted": True, "id": req.params["id"]}


# --------------------------------------------------------------------------
# Prompt Laboratory (v1.2.0)
# --------------------------------------------------------------------------

def _bad(problems):
    raise ApiError(400, "Invalid input: " + "; ".join(problems))


def _field_text(body, field, problems, *, required=False, default="",
                max_len=_MAX_TEXT):
    value = body.get(field)
    if value is None:
        if required:
            problems.append(f"{field} is required")
        return default
    if not isinstance(value, str):
        problems.append(f"{field} must be a string")
        return default
    if required and not value.strip():
        problems.append(f"{field} must not be empty")
    if len(value) > max_len:
        problems.append(f"{field} is too large (limit {max_len} characters)")
    return value


def _field_int(body, field, problems, *, default=None, lo=None, hi=None):
    value = body.get(field)
    if value is None or value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        # Accept numeric strings from simple form UIs, reject anything else.
        try:
            value = int(str(value).strip())
        except (TypeError, ValueError):
            problems.append(f"{field} must be an integer")
            return default
    if lo is not None and value < lo:
        problems.append(f"{field} must be at least {lo}")
    if hi is not None and value > hi:
        problems.append(f"{field} must be at most {hi}")
    return value


def _diff_text(before, after, from_label, to_label):
    lines = list(difflib.unified_diff(
        (before or "").splitlines(), (after or "").splitlines(),
        fromfile=from_label, tofile=to_label, lineterm=""))
    added = sum(1 for ln in lines if ln.startswith("+")
                and not ln.startswith("+++"))
    removed = sum(1 for ln in lines if ln.startswith("-")
                  and not ln.startswith("---"))
    return {
        "diff": "\n".join(lines),
        "added_lines": added,
        "removed_lines": removed,
        "identical": (before or "") == (after or ""),
    }


# --- 1. Version history ---------------------------------------------------

def _version_row(row, *, include_body=True):
    data = {
        "id": row["id"],
        "template_id": row["template_id"],
        "version": row["version"],
        "title": row["title"],
        "tags": json.loads(row["tags"] or "[]"),
        "variables": json.loads(row["variables"] or "[]"),
        "change_note": row["change_note"],
        "char_count": len(row["body"]),
        "created_at": row["created_at"],
    }
    if include_body:
        data["body"] = row["body"]
    return data


def _get_version(ctx, template_id, version):
    row = ctx.db(NAME).execute(
        "SELECT * FROM template_versions WHERE template_id=? AND version=?",
        (template_id, version),
    ).fetchone()
    if row is None:
        raise ApiError(404, f"Version {version} not found for this template.")
    return row


def _parse_version_param(req):
    try:
        return int(req.params["version"])
    except (KeyError, TypeError, ValueError):
        raise ApiError(400, "Version must be an integer.")


def list_versions(req):
    row = _get_template(req.ctx, req.params["id"])
    _ensure_versions(req.ctx, row)
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM template_versions WHERE template_id=?"
        " ORDER BY version DESC",
        (row["id"],),
    ).fetchall()
    return {"template_id": row["id"], "title": row["title"],
            "versions": [_version_row(r, include_body=False) for r in rows],
            "count": len(rows)}


def get_version(req):
    row = _get_template(req.ctx, req.params["id"])
    _ensure_versions(req.ctx, row)
    return _version_row(_get_version(req.ctx, row["id"],
                                     _parse_version_param(req)))


def restore_version(req):
    row = _get_template(req.ctx, req.params["id"])
    _ensure_versions(req.ctx, row)
    version = _parse_version_param(req)
    snap = _get_version(req.ctx, row["id"], version)
    problems = []
    note = _field_text(req.body, "change_note", problems, max_len=1000)
    if problems:
        _bad(problems)
    tags = json.loads(snap["tags"] or "[]")
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE templates SET title=?, body=?, tags=?, updated_at=?"
            " WHERE id=?",
            (snap["title"], snap["body"], snap["tags"], now_iso(), row["id"]),
        )
        # Restore appends a NEW version; history is never rewritten.
        new_version = _snapshot_version(
            conn, row["id"], snap["title"], snap["body"], tags,
            note or f"Restored from version {version}.")
    result = _template_row(_get_template(req.ctx, row["id"]),
                           _version_info(req.ctx, row["id"]))
    result["restored_from_version"] = version
    result["new_version"] = new_version
    return result


def compare_versions(req):
    row = _get_template(req.ctx, req.params["id"])
    _ensure_versions(req.ctx, row)
    problems = []
    from_v = _field_int(req.body, "from_version", problems, lo=1)
    to_v = _field_int(req.body, "to_version", problems, lo=1)
    if from_v is None:
        problems.append("from_version is required")
    if to_v is None:
        problems.append("to_version is required")
    if problems:
        _bad(problems)
    a = _get_version(req.ctx, row["id"], from_v)
    b = _get_version(req.ctx, row["id"], to_v)
    result = _diff_text(a["body"], b["body"],
                        f"version {from_v}", f"version {to_v}")
    result.update({
        "template_id": row["id"],
        "from_version": _version_row(a, include_body=False),
        "to_version": _version_row(b, include_body=False),
        "title_changed": a["title"] != b["title"],
        "variables_added": sorted(set(json.loads(b["variables"] or "[]"))
                                  - set(json.loads(a["variables"] or "[]"))),
        "variables_removed": sorted(set(json.loads(a["variables"] or "[]"))
                                    - set(json.loads(b["variables"] or "[]"))),
    })
    return result


# --- 2. Prompt Auditor (rule-based heuristics, labelled as such) ----------

_VAGUE_WORDS = [
    "good", "nice", "appropriate", "properly", "somehow", "stuff", "things",
    "etc", "maybe", "probably", "suitable", "relevant", "high quality",
    "best possible", "as soon as possible", "soon", "quickly", "various",
    "several", "many", "some", "a lot", "enough", "adequate", "reasonable",
    "جيد", "مناسب", "بشكل جيد", "إلخ", "ربما", "سريعا", "سريعاً",
]
_PLACEHOLDER_RE = re.compile(
    r"\b(TODO|TBD|FIXME|XXX+|Lorem ipsum)\b|\[insert[^\]]*\]|"
    r"<(placeholder|insert[^>]*)>|\{\{\s*\}\}|_{4,}",
    re.IGNORECASE,
)
_FORMAT_RE = re.compile(
    r"\b(format|json|markdown|table|bullet|headings?|structure|sections?|"
    r"paragraphs?|numbered list|csv|yaml|xml)\b|تنسيق|جدول|قائمة|عناوين",
    re.IGNORECASE,
)
_CONSTRAINT_RE = re.compile(
    r"\b(must|only|do not|don't|avoid|never|always|limit|maximum|at most|"
    r"at least|constraints?|exactly|no more than)\b|يجب|لا تستخدم|فقط|تجنب",
    re.IGNORECASE,
)
_ROLE_RE = re.compile(
    r"\b(you are|act as|role:|context:|background:|your task|as an? \w+ expert)\b"
    r"|أنت|تصرّف ك|تصرف ك|السياق",
    re.IGNORECASE,
)
_CONFLICT_PAIRS = [
    (r"\b(brief|concise|short|succinct)\b",
     r"\b(detailed|comprehensive|thorough|in-depth|exhaustive)\b",
     "'brief/concise' together with 'detailed/comprehensive'"),
    (r"\bformal\b", r"\b(casual|informal|colloquial)\b",
     "'formal' together with 'casual/informal'"),
    (r"\b(one sentence|single sentence|one line)\b",
     r"\b(step by step|multiple paragraphs|several paragraphs)\b",
     "'one sentence' together with a multi-paragraph/step-by-step request"),
    (r"\b(simple|plain) (language|words|terms)\b",
     r"\b(technical jargon|advanced terminology|specialist terminology)\b",
     "'simple language' together with 'technical jargon'"),
    (r"\bonly (use|from) the (source|text|document)\b",
     r"\b(use your (own )?knowledge|add (examples|information) from)\b",
     "'only use the source' together with 'use your knowledge'"),
]
# Sensitive-data patterns: report type + count only, never the matched value.
_SENSITIVE_PATTERNS = [
    ("email address", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("possible API key/token", re.compile(
        r"\b(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
        r"Bearer\s+[A-Za-z0-9._-]{16,})\b")),
    ("password assignment", re.compile(
        r"\b(password|passwd|pwd)\s*[:=]\s*\S+", re.IGNORECASE)),
    ("possible card number", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("possible IBAN", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")),
    ("international phone number", re.compile(r"\+\d[\d\s-]{8,}\d")),
    ("long digit sequence (possible national ID)",
     re.compile(r"\b\d{14}\b")),
]


def audit_prompt(body, variables=None, declared_variables=None,
                 max_chars=None, profile_name=None):
    """Heuristic rule-based audit. Findings are suggestions, not verdicts."""
    findings = []

    def add(code, severity, message, suggestion, detail=None):
        item = {"code": code, "severity": severity, "message": message,
                "suggestion": suggestion}
        if detail is not None:
            item["detail"] = detail
        findings.append(item)

    text = body or ""
    used = extract_variables(text)
    if not text.strip():
        add("empty_prompt", "error", "The prompt is empty.",
            "Write the instruction before auditing.")
    elif len(text.strip()) < 20:
        add("very_short", "warning",
            f"The prompt is very short ({len(text.strip())} characters).",
            "Add context, the exact task, and the expected output format.")

    # Variables: undefined (used but not supplied/declared) and unused.
    if variables is not None:
        supplied = {str(k) for k, v in variables.items()
                    if v is not None and v != ""}
        undefined = [v for v in used if v not in supplied]
        if undefined:
            add("undefined_variables", "error",
                "Variables used but no value supplied: "
                + ", ".join(undefined) + ".",
                "Supply a value for each {{variable}}, or remove it. "
                "Missing variables are left as visible placeholders when "
                "rendering, never silently blanked.",
                {"variables": undefined})
        unused = sorted(set(variables) - set(used))
        if unused:
            add("unused_variables", "warning",
                "Values supplied for variables the prompt never uses: "
                + ", ".join(unused) + ".",
                "Remove the unused values, or add the missing "
                "{{placeholders}} to the prompt.",
                {"variables": unused})
    if declared_variables is not None:
        declared = [str(v) for v in declared_variables]
        undefined = [v for v in used if v not in declared]
        if undefined:
            add("undefined_variables", "error",
                "Variables used but not declared: "
                + ", ".join(undefined) + ".",
                "Declare each variable so callers know to supply it.",
                {"variables": undefined})
        unused = [v for v in declared if v not in used]
        if unused:
            add("unused_variables", "warning",
                "Declared variables never used in the prompt: "
                + ", ".join(unused) + ".",
                "Use them in the prompt or remove the declarations.",
                {"variables": unused})
    if variables is None and declared_variables is None and used:
        add("variables_present", "info",
            "This prompt needs values for: " + ", ".join(used) + ".",
            "Check each variable will be supplied at render time.",
            {"variables": used})

    placeholders = sorted({m.group(0) for m in _PLACEHOLDER_RE.finditer(text)})
    if placeholders:
        add("placeholders_left", "error",
            "Leftover placeholders found: " + ", ".join(placeholders[:8]) + ".",
            "Replace every TODO/XXX/[insert ...] placeholder with real "
            "content before using this prompt.",
            {"placeholders": placeholders[:20]})

    vague_found = []
    for word in _VAGUE_WORDS:
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text,
                     re.IGNORECASE):
            vague_found.append(word)
    if vague_found:
        add("vague_words", "warning",
            "Ambiguous/vague wording: " + ", ".join(vague_found) + ".",
            "Replace vague words with measurable criteria (how many, how "
            "long, which audience, what 'good' means here).",
            {"words": vague_found})

    if text.strip() and not _FORMAT_RE.search(text):
        add("missing_output_format", "warning",
            "No output-format instruction found (format/JSON/table/"
            "headings/bullets/...).",
            "State the exact output format, e.g. 'Reply as a markdown "
            "table with columns X and Y'.")
    if text.strip() and not _CONSTRAINT_RE.search(text):
        add("missing_constraints", "info",
            "No explicit constraints found (must/only/do not/limit/...).",
            "Add boundaries: length limits, what to avoid, what must be "
            "included or excluded.")
    if text.strip() and not _ROLE_RE.search(text):
        add("missing_role_context", "info",
            "No role or context found ('You are...', 'Context: ...').",
            "Give the model a role and the background it needs; do not "
            "assume it knows your situation.")

    for left, right, label in _CONFLICT_PAIRS:
        if re.search(left, text, re.IGNORECASE) and \
                re.search(right, text, re.IGNORECASE):
            add("conflicting_instructions", "warning",
                f"Possibly conflicting instructions: {label}.",
                "Pick one direction, or state exactly where each applies "
                "(e.g. 'brief summary, then detailed appendix').")

    if len(text) > 20000:
        add("very_long_prompt", "warning",
            f"The prompt is very long ({len(text)} characters).",
            "Consider splitting it into a chain of smaller prompts, or "
            "moving reference material into variables.")
    elif len(text) > 8000:
        add("long_prompt", "info",
            f"The prompt is long ({len(text)} characters).",
            "Check nothing is repeated; long prompts cost more and can "
            "dilute the key instruction.")
    if max_chars and len(text) > max_chars:
        add("exceeds_profile_guidance", "warning",
            f"The prompt is {len(text)} characters, over the "
            f"{max_chars}-character guidance"
            + (f" of profile '{profile_name}'" if profile_name else "")
            + ".",
            "Shorten the prompt, split it into a chain, or raise the "
            "profile guidance if the target tool really accepts more.")

    for label, pattern in _SENSITIVE_PATTERNS:
        count = len(pattern.findall(text))
        if count:
            add("possible_sensitive_data", "error",
                f"Possible sensitive data: {count} match(es) for "
                f"'{label}'. The matched value is not shown here.",
                "Review before sending this prompt to any external tool. "
                "This is a heuristic and can false-positive (e.g. example "
                "data), but never paste real secrets into a prompt.",
                {"pattern": label, "count": count})

    penalty = {"error": 15, "warning": 7, "info": 3}
    score = max(0, 100 - sum(penalty[f["severity"]] for f in findings))
    counts = {sev: sum(1 for f in findings if f["severity"] == sev)
              for sev in ("error", "warning", "info")}
    return {
        "heuristic": True,
        "note": ("Rule-based heuristic audit only. It can miss real "
                 "problems and flag harmless wording; the score is a "
                 "rough guide, not a quality guarantee."),
        "score": score,
        "score_label": "heuristic score (100 = no rule triggered)",
        "counts": counts,
        "findings": findings,
        "variables": used,
        "char_count": len(text),
        "word_count": len(text.split()),
    }


def audit(req):
    problems = []
    body = _field_text(req.body, "body", problems)
    template_id = req.body.get("template_id")
    title = None
    if template_id:
        row = _get_template(req.ctx, template_id)
        if not body:
            body = row["body"]
        title = row["title"]
    elif not body:
        problems.append("provide body or template_id")
    variables = req.body.get("variables")
    if variables is not None and not isinstance(variables, dict):
        problems.append("variables must be an object")
        variables = None
    declared = req.body.get("declared_variables")
    if declared is not None and not isinstance(declared, list):
        problems.append("declared_variables must be a list")
        declared = None
    max_chars = _field_int(req.body, "max_chars", problems, lo=1)
    profile_name = None
    if req.body.get("model_profile_id"):
        profile = _profile_row(_get_profile(req.ctx,
                                            req.body["model_profile_id"]))
        profile_name = profile["name"]
        if max_chars is None:
            max_chars = profile["max_chars"]
    if problems:
        _bad(problems)
    result = audit_prompt(body, variables=variables,
                          declared_variables=declared, max_chars=max_chars,
                          profile_name=profile_name)
    if template_id:
        result["template_id"] = template_id
        result["title"] = title
    return result


# --- 3. Instruction blocks ------------------------------------------------

def _block_row(row):
    return {"id": row["id"], "name": row["name"], "category": row["category"],
            "body": row["body"], "variables": extract_variables(row["body"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _get_block(ctx, block_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM instruction_blocks WHERE id=?", (block_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Instruction block not found.")
    return row


def _block_fields(body, existing=None):
    problems = []
    name = _field_text(body, "name", problems,
                       required=existing is None, max_len=200,
                       default=existing["name"] if existing else "")
    category = _field_text(body, "category", problems, max_len=100,
                           default=existing["category"] if existing
                           else "general")
    text = _field_text(body, "body", problems, required=existing is None,
                       default=existing["body"] if existing else "")
    if existing is not None:
        if "name" in body and not name.strip():
            problems.append("name must not be empty")
        if "body" in body and not text.strip():
            problems.append("body must not be empty")
    if problems:
        _bad(problems)
    return name.strip(), (category.strip() or "general"), text


def list_blocks(req):
    q = (req.query.get("q") or "").strip().lower()
    category = (req.query.get("category") or "").strip().lower()
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM instruction_blocks"
        " ORDER BY category COLLATE NOCASE, name COLLATE NOCASE"
    ).fetchall()
    items = [_block_row(r) for r in rows]
    if category:
        items = [b for b in items if b["category"].lower() == category]
    if q:
        items = [b for b in items if q in b["name"].lower()
                 or q in b["body"].lower() or q in b["category"].lower()]
    categories = sorted({b["category"] for b in items})
    return {"blocks": items, "count": len(items), "categories": categories}


def create_block(req):
    name, category, text = _block_fields(req.body)
    now = now_iso()
    bid = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO instruction_blocks(id,name,category,body,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (bid, name, category, text, now, now),
        )
    return 201, _block_row(_get_block(req.ctx, bid))


def get_block(req):
    return _block_row(_get_block(req.ctx, req.params["id"]))


def update_block(req):
    row = _get_block(req.ctx, req.params["id"])
    name, category, text = _block_fields(req.body, existing=row)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE instruction_blocks SET name=?, category=?, body=?,"
            " updated_at=? WHERE id=?",
            (name, category, text, now_iso(), row["id"]),
        )
    return _block_row(_get_block(req.ctx, row["id"]))


def delete_block(req):
    _get_block(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM instruction_blocks WHERE id=?",
                     (req.params["id"],))
    return {"deleted": True, "id": req.params["id"]}


def insert_block_into_template(req):
    """Insert a block at the start/end of a template (snapshots a version)."""
    block = _get_block(req.ctx, req.params["id"])
    problems = []
    template_id = req.body.get("template_id")
    if not template_id:
        problems.append("template_id is required")
    position = req.body.get("position") or "end"
    if position not in ("start", "end"):
        problems.append("position must be 'start' or 'end'")
    if problems:
        _bad(problems)
    row = _get_template(req.ctx, template_id)
    _ensure_versions(req.ctx, row)
    separator = "\n\n"
    new_body = (block["body"].rstrip() + separator + row["body"].lstrip()
                if position == "start"
                else row["body"].rstrip() + separator + block["body"].lstrip())
    tags = json.loads(row["tags"] or "[]")
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE templates SET body=?, updated_at=? WHERE id=?",
            (new_body, now_iso(), row["id"]),
        )
        version = _snapshot_version(
            conn, row["id"], row["title"], new_body, tags,
            f"Inserted instruction block '{block['name']}' at {position}.")
    result = _template_row(_get_template(req.ctx, row["id"]),
                           _version_info(req.ctx, row["id"]))
    result["inserted_block"] = block["name"]
    result["new_version"] = version
    return result


# --- 7. Model profiles ------------------------------------------------------

def _profile_row(row):
    return {"id": row["id"], "name": row["name"],
            "target_tool": row["target_tool"], "max_chars": row["max_chars"],
            "prefix": row["prefix"], "suffix": row["suffix"],
            "notes": row["notes"], "created_at": row["created_at"],
            "updated_at": row["updated_at"]}


def _get_profile(ctx, profile_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM model_profiles WHERE id=?", (profile_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Model profile not found.")
    return row


def _apply_profile(profile, text):
    parts = [p.strip() for p in (profile.get("prefix") or "", text or "",
                                 profile.get("suffix") or "") if p and p.strip()]
    return "\n\n".join(parts)


def _profile_fields(body, existing=None):
    problems = []
    get = (lambda f, d="": existing[f] if existing else d)
    name = _field_text(body, "name", problems, required=existing is None,
                       max_len=200, default=get("name"))
    target = _field_text(body, "target_tool", problems, max_len=200,
                         default=get("target_tool"))
    prefix = _field_text(body, "prefix", problems, default=get("prefix"))
    suffix = _field_text(body, "suffix", problems, default=get("suffix"))
    notes = _field_text(body, "notes", problems, max_len=5000,
                        default=get("notes"))
    if "max_chars" in body:
        max_chars = _field_int(body, "max_chars", problems, lo=1,
                               hi=10_000_000)
    else:
        max_chars = existing["max_chars"] if existing else None
    if existing is not None and "name" in body and not name.strip():
        problems.append("name must not be empty")
    if problems:
        _bad(problems)
    return name.strip(), target.strip(), max_chars, prefix, suffix, notes


def list_profiles(req):
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM model_profiles ORDER BY name COLLATE NOCASE"
    ).fetchall()
    items = [_profile_row(r) for r in rows]
    return {"profiles": items, "count": len(items)}


def create_profile(req):
    name, target, max_chars, prefix, suffix, notes = _profile_fields(req.body)
    now = now_iso()
    pid = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO model_profiles(id,name,target_tool,max_chars,prefix,"
            "suffix,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (pid, name, target, max_chars, prefix, suffix, notes, now, now),
        )
    return 201, _profile_row(_get_profile(req.ctx, pid))


def get_profile(req):
    return _profile_row(_get_profile(req.ctx, req.params["id"]))


def update_profile(req):
    row = _get_profile(req.ctx, req.params["id"])
    name, target, max_chars, prefix, suffix, notes = _profile_fields(
        req.body, existing=row)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE model_profiles SET name=?, target_tool=?, max_chars=?,"
            " prefix=?, suffix=?, notes=?, updated_at=? WHERE id=?",
            (name, target, max_chars, prefix, suffix, notes, now_iso(),
             row["id"]),
        )
    return _profile_row(_get_profile(req.ctx, row["id"]))


def delete_profile(req):
    _get_profile(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM model_profiles WHERE id=?",
                     (req.params["id"],))
    return {"deleted": True, "id": req.params["id"]}


def apply_profile(req):
    profile = _profile_row(_get_profile(req.ctx, req.params["id"]))
    problems = []
    text = _field_text(req.body, "text", problems)
    if req.body.get("template_id"):
        row = _get_template(req.ctx, req.body["template_id"])
        variables = req.body.get("variables") or {}
        if not isinstance(variables, dict):
            problems.append("variables must be an object")
        else:
            rendered = render_template(row["body"], variables)
            text = rendered["rendered"]
    elif not text:
        problems.append("provide text or template_id")
    if problems:
        _bad(problems)
    wrapped = _apply_profile(profile, text)
    exceeds = bool(profile["max_chars"] and len(wrapped) > profile["max_chars"])
    result = {
        "profile": profile,
        "original": text,
        "wrapped": wrapped,
        "char_count": len(wrapped),
        "max_chars": profile["max_chars"],
        "exceeds_profile_max_chars": exceeds,
    }
    if exceeds:
        result["warning"] = (
            f"Wrapped prompt is {len(wrapped)} characters, over the "
            f"'{profile['name']}' guidance of {profile['max_chars']}.")
    return result


# --- 4. Master Composer -----------------------------------------------------

def compose(req):
    """Ordered blocks + template + variables -> preview; optional save.

    Accepts either ``items`` ([{type: block|template|text, id|text}, ...]
    in exact order) or ``block_ids`` + ``template_id``/``template_body``
    with ``template_position`` start|end (default end).
    """
    problems = []
    parts = []          # (label, text) in composition order
    separator = req.body.get("separator")
    if separator is None:
        separator = "\n\n"
    if not isinstance(separator, str) or len(separator) > 100:
        problems.append("separator must be a short string")
        separator = "\n\n"

    items = req.body.get("items")
    if items is not None:
        if not isinstance(items, list) or not items:
            problems.append("items must be a non-empty list")
            items = []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                problems.append(f"items[{i}] must be an object")
                continue
            kind = item.get("type")
            if kind == "block":
                if not item.get("id"):
                    problems.append(f"items[{i}].id is required for a block")
                    continue
                block = _get_block(req.ctx, item["id"])
                parts.append((f"block:{block['name']}", block["body"]))
            elif kind == "template":
                if not item.get("id"):
                    problems.append(f"items[{i}].id is required for a template")
                    continue
                row = _get_template(req.ctx, item["id"])
                parts.append((f"template:{row['title']}", row["body"]))
            elif kind == "text":
                text = item.get("text")
                if not isinstance(text, str) or not text.strip():
                    problems.append(f"items[{i}].text must be non-empty")
                    continue
                parts.append(("text", text))
            else:
                problems.append(
                    f"items[{i}].type must be block, template or text")
    else:
        block_ids = req.body.get("block_ids") or []
        if not isinstance(block_ids, list):
            problems.append("block_ids must be a list")
            block_ids = []
        block_parts = []
        for bid in block_ids:
            block = _get_block(req.ctx, bid)
            block_parts.append((f"block:{block['name']}", block["body"]))
        template_part = None
        if req.body.get("template_id"):
            row = _get_template(req.ctx, req.body["template_id"])
            template_part = (f"template:{row['title']}", row["body"])
        elif req.body.get("template_body"):
            text = _field_text(req.body, "template_body", problems)
            template_part = ("template:adhoc", text)
        position = req.body.get("template_position") or "end"
        if position not in ("start", "end"):
            problems.append("template_position must be 'start' or 'end'")
        if template_part and position == "start":
            parts = [template_part] + block_parts
        else:
            parts = block_parts + ([template_part] if template_part else [])

    variables = req.body.get("variables") or {}
    if not isinstance(variables, dict):
        problems.append("variables must be an object")
        variables = {}
    save_title = req.body.get("save_as_title")
    if save_title is not None and (not isinstance(save_title, str)
                                   or not save_title.strip()):
        problems.append("save_as_title must be a non-empty string")
    if not parts and not problems:
        problems.append("nothing to compose: add blocks and/or a template")
    if problems:
        _bad(problems)

    composed = separator.join(text.strip("\n") for _, text in parts)
    if len(composed) > _MAX_TEXT:
        raise ApiError(413, f"Composed prompt is too large "
                            f"(limit {_MAX_TEXT} characters).")
    rendered = render_template(composed, variables)
    result = {
        "composed": composed,
        "rendered": rendered["rendered"],
        "variables": rendered["variables"],
        "missing_variables": rendered["missing_variables"],
        "extra_variables": rendered["extra_variables"],
        "complete": rendered["complete"],
        "order": [label for label, _ in parts],
        "char_count": len(rendered["rendered"]),
    }
    profile = None
    if req.body.get("model_profile_id"):
        profile = _profile_row(_get_profile(req.ctx,
                                            req.body["model_profile_id"]))
        wrapped = _apply_profile(profile, rendered["rendered"])
        result["rendered_unwrapped"] = rendered["rendered"]
        result["rendered"] = wrapped
        result["char_count"] = len(wrapped)
        result["model_profile"] = {"id": profile["id"],
                                   "name": profile["name"],
                                   "max_chars": profile["max_chars"]}
        result["exceeds_profile_max_chars"] = bool(
            profile["max_chars"] and len(wrapped) > profile["max_chars"])
    if save_title:
        # Save the UNRENDERED composition so {{variables}} survive for reuse.
        # The profile wrap is applied to the saved body only on request.
        save_body = composed
        if profile and req.body.get("include_profile_in_saved"):
            save_body = _apply_profile(profile, composed)
        tags = _norm_tags(req.body.get("tags"))
        now = now_iso()
        tid = new_id()
        with req.ctx.write(NAME) as conn:
            conn.execute(
                "INSERT INTO templates(id,title,body,tags,created_at,"
                "updated_at) VALUES(?,?,?,?,?,?)",
                (tid, save_title.strip(), save_body, json.dumps(tags),
                 now, now),
            )
            _snapshot_version(conn, tid, save_title.strip(), save_body, tags,
                              "Created by Master Composer from: "
                              + ", ".join(result["order"]) + ".")
        result["saved_template"] = _template_row(
            _get_template(req.ctx, tid), _version_info(req.ctx, tid))
    return result


# --- 5. Prompt chains -------------------------------------------------------
# Run states: pending -> awaiting_input (manual/external paste, or local AI
# unavailable) / awaiting_approval (human gate) -> ... -> done | failed |
# cancelled. State is persisted after every transition, so a run can be
# resumed after closing the app. Step bodies are snapshotted at run start,
# so editing a template mid-run never changes a running chain.

_STEP_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


def _validate_steps(ctx, steps):
    problems = []
    if not isinstance(steps, list) or not steps:
        _bad(["steps must be a non-empty list"])
    if len(steps) > 50:
        problems.append("a chain may have at most 50 steps")
    normalized = []
    seen_outputs = set()
    for i, step in enumerate(steps):
        label = f"steps[{i}]"
        if not isinstance(step, dict):
            problems.append(f"{label} must be an object")
            continue
        template_id = step.get("template_id") or None
        raw = step.get("raw_prompt")
        if raw is None:
            raw = step.get("body")
        if bool(template_id) == bool(raw and str(raw).strip()):
            problems.append(
                f"{label} needs exactly one of template_id or raw_prompt")
        if template_id:
            exists = ctx.db(NAME).execute(
                "SELECT id FROM templates WHERE id=?", (template_id,)
            ).fetchone()
            if exists is None:
                problems.append(f"{label}.template_id not found: {template_id}")
        if raw is not None and not isinstance(raw, str):
            problems.append(f"{label}.raw_prompt must be a string")
            raw = None
        if raw and len(raw) > _MAX_TEXT:
            problems.append(f"{label}.raw_prompt is too large")
        mode = step.get("mode") or "manual"
        if mode not in ("manual", "local_ai"):
            problems.append(f"{label}.mode must be 'manual' or 'local_ai'")
        name = step.get("name") or f"Step {i + 1}"
        if not isinstance(name, str) or len(name) > 200:
            problems.append(f"{label}.name must be a short string")
            name = f"Step {i + 1}"
        output_name = step.get("output_name") or f"step_{i + 1}_output"
        if not isinstance(output_name, str) or \
                not _STEP_NAME_RE.match(output_name):
            problems.append(
                f"{label}.output_name must be a variable name "
                "(letters, digits, _ or -, not starting with a digit)")
            output_name = f"step_{i + 1}_output"
        if output_name == "prev_output":
            problems.append(f"{label}.output_name must not be 'prev_output' "
                            "(reserved)")
        if output_name in seen_outputs:
            problems.append(f"{label}.output_name '{output_name}' is "
                            "already used by an earlier step")
        mapping = step.get("input_mapping") or {}
        if not isinstance(mapping, dict):
            problems.append(f"{label}.input_mapping must be an object")
            mapping = {}
        clean_mapping = {}
        for var, source in mapping.items():
            if not _STEP_NAME_RE.match(str(var)):
                problems.append(f"{label}.input_mapping key '{var}' is not "
                                "a valid variable name")
                continue
            if not isinstance(source, str) or not (
                    source == "prev_output" or source in seen_outputs
                    or source.startswith("input:")):
                problems.append(
                    f"{label}.input_mapping['{var}'] must be 'prev_output', "
                    "an earlier step's output_name, or 'input:<name>'")
                continue
            if source == "prev_output" and i == 0:
                problems.append(f"{label} is the first step, so "
                                "'prev_output' does not exist yet")
                continue
            clean_mapping[str(var)] = source
        normalized.append({
            "name": name,
            "template_id": template_id,
            "raw_prompt": raw if raw and str(raw).strip() else None,
            "mode": mode,
            "require_approval": bool(step.get("require_approval")),
            "output_name": output_name,
            "input_mapping": clean_mapping,
        })
        seen_outputs.add(output_name)
    if problems:
        _bad(problems)
    return normalized


def _chain_row(row):
    return {"id": row["id"], "name": row["name"],
            "description": row["description"],
            "steps": json.loads(row["steps"] or "[]"),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _get_chain(ctx, chain_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM prompt_chains WHERE id=?", (chain_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Prompt chain not found.")
    return row


def list_chains(req):
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM prompt_chains ORDER BY updated_at DESC"
    ).fetchall()
    items = [_chain_row(r) for r in rows]
    return {"chains": items, "count": len(items)}


def create_chain(req):
    problems = []
    name = _field_text(req.body, "name", problems, required=True, max_len=200)
    description = _field_text(req.body, "description", problems, max_len=5000)
    if problems:
        _bad(problems)
    steps = _validate_steps(req.ctx, req.body.get("steps"))
    now = now_iso()
    cid = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO prompt_chains(id,name,description,steps,created_at,"
            "updated_at) VALUES(?,?,?,?,?,?)",
            (cid, name.strip(), description, json.dumps(steps), now, now),
        )
    return 201, _chain_row(_get_chain(req.ctx, cid))


def get_chain(req):
    return _chain_row(_get_chain(req.ctx, req.params["id"]))


def update_chain(req):
    row = _get_chain(req.ctx, req.params["id"])
    problems = []
    name = _field_text(req.body, "name", problems, max_len=200,
                       default=row["name"])
    description = _field_text(req.body, "description", problems, max_len=5000,
                              default=row["description"])
    if "name" in req.body and not name.strip():
        problems.append("name must not be empty")
    if problems:
        _bad(problems)
    steps = (_validate_steps(req.ctx, req.body["steps"])
             if "steps" in req.body else json.loads(row["steps"] or "[]"))
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE prompt_chains SET name=?, description=?, steps=?,"
            " updated_at=? WHERE id=?",
            (name.strip(), description, json.dumps(steps), now_iso(),
             row["id"]),
        )
    return _chain_row(_get_chain(req.ctx, row["id"]))


def delete_chain(req):
    _get_chain(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM chain_runs WHERE chain_id=?",
                     (req.params["id"],))
        conn.execute("DELETE FROM prompt_chains WHERE id=?",
                     (req.params["id"],))
    return {"deleted": True, "id": req.params["id"],
            "note": "The chain and its runs were deleted."}


def _local_ai_chat(ctx, prompt):
    """One local-AI call via the existing local_ai module (loopback only,
    memory admission and heavy-job lock all enforced there).

    Lazy import: prompt_studio never imports local_ai at module load, so
    there is no circular import and the deterministic features work even
    if local AI is absent. Tests may monkeypatch this function.
    """
    try:
        from ptos.modules import local_ai
    except Exception:
        import importlib.util
        path = Path(__file__).resolve().with_name("local_ai.py")
        spec = importlib.util.spec_from_file_location(
            "ptos_local_ai_for_chains", path)
        local_ai = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(local_ai)
    req = Request(ctx, {}, {},
                  {"messages": [{"role": "user", "content": prompt}]},
                  b"", {})
    result = local_ai.chat(req)
    return result["reply"]


def _run_row(row):
    steps = json.loads(row["steps_state"] or "[]")
    outputs = {s["output_name"]: s["output"] for s in steps
               if s.get("status") == "done" and s.get("output") is not None}
    done_outputs = [s["output"] for s in steps if s.get("status") == "done"]
    return {
        "id": row["id"], "chain_id": row["chain_id"],
        "chain_name": row["chain_name"], "status": row["status"],
        "current_step": row["current_step"],
        "inputs": json.loads(row["inputs"] or "{}"),
        "steps": steps, "outputs": outputs,
        "final_output": done_outputs[-1] if row["status"] == "done"
        and done_outputs else None,
        "error": row["error"], "created_at": row["created_at"],
        "updated_at": row["updated_at"], "finished_at": row["finished_at"],
    }


def _get_run(ctx, run_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM chain_runs WHERE id=?", (run_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Chain run not found.")
    return row


def _save_run(ctx, run):
    run["updated_at"] = now_iso()
    if run["status"] in ("done", "cancelled", "failed"):
        run["finished_at"] = run.get("finished_at") or run["updated_at"]
    with ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE chain_runs SET status=?, current_step=?, steps_state=?,"
            " error=?, updated_at=?, finished_at=? WHERE id=?",
            (run["status"], run["current_step"],
             json.dumps(run["steps"]), run.get("error"),
             run["updated_at"], run.get("finished_at"), run["id"]),
        )
    return _run_row(_get_run(ctx, run["id"]))


def _advance_run(ctx, run):
    """Drive the run until it must pause (input/approval) or finishes."""
    steps = run["steps"]
    for _ in range(len(steps) + 2):
        idx = run["current_step"]
        if idx >= len(steps):
            run["status"] = "done"
            run["error"] = None
            return run
        step = steps[idx]
        if step["status"] == "done":
            run["current_step"] = idx + 1
            continue
        if step.get("output") is not None:
            if step["require_approval"] and not step.get("approved"):
                step["status"] = "awaiting_approval"
                run["status"] = "awaiting_approval"
                return run
            step["status"] = "done"
            run["current_step"] = idx + 1
            continue
        # Render this step's prompt with inputs + named outputs + prev.
        outputs = {s["output_name"]: s["output"] for s in steps
                   if s["status"] == "done" and s.get("output") is not None}
        done = [s["output"] for s in steps if s["status"] == "done"]
        variables = dict(run["inputs"])
        variables.update(outputs)
        if done:
            variables["prev_output"] = done[-1]
        for var, source in step["input_mapping"].items():
            if source == "prev_output":
                value = done[-1] if done else None
            elif source.startswith("input:"):
                value = run["inputs"].get(source[len("input:"):])
            else:
                value = outputs.get(source)
            if value is not None:
                variables[var] = value
        rendered = render_template(step["body_snapshot"], variables)
        step["rendered_prompt"] = rendered["rendered"]
        step["missing_variables"] = rendered["missing_variables"]
        if rendered["missing_variables"]:
            step["status"] = "awaiting_input"
            step["note"] = (
                "Missing variables left as visible placeholders: "
                + ", ".join(rendered["missing_variables"])
                + ". Paste a result manually, or cancel and restart the "
                  "run with those inputs supplied.")
            run["status"] = "awaiting_input"
            return run
        if step["mode"] == "local_ai":
            try:
                step["output"] = _local_ai_chat(ctx, rendered["rendered"])
                step["note"] = "Produced by local AI."
            except ApiError as exc:
                if exc.status in (503, 409):
                    # Honest fallback: pause for manual paste, never fake it.
                    step["status"] = "awaiting_input"
                    step["note"] = (
                        f"Local AI unavailable ({exc.message}) Copy the "
                        "rendered prompt to any tool and paste the result, "
                        "or retry local AI later.")
                    run["status"] = "awaiting_input"
                    return run
                step["status"] = "failed"
                run["status"] = "failed"
                run["error"] = exc.message
                return run
            continue  # gate / next step handled at loop top
        step["status"] = "awaiting_input"
        step["note"] = ("Manual/external step: copy the rendered prompt to "
                        "your tool, then paste its result here.")
        run["status"] = "awaiting_input"
        return run
    run["status"] = "failed"
    run["error"] = "Chain advance loop exceeded its step bound."
    return run


def start_run(req):
    chain = _chain_row(_get_chain(req.ctx, req.params["id"]))
    problems = []
    inputs = req.body.get("inputs") or {}
    if not isinstance(inputs, dict):
        problems.append("inputs must be an object")
        inputs = {}
    start = req.body.get("start", True)
    if not isinstance(start, bool):
        problems.append("start must be true or false")
    # Snapshot step bodies now; validate every variable is resolvable.
    steps_state = []
    earlier_outputs = set()
    for i, step in enumerate(chain["steps"]):
        if step["template_id"]:
            row = req.ctx.db(NAME).execute(
                "SELECT * FROM templates WHERE id=?", (step["template_id"],)
            ).fetchone()
            if row is None:
                problems.append(
                    f"step {i + 1} ('{step['name']}') references a deleted "
                    "template; fix the chain before running it")
                body = ""
            else:
                body = row["body"]
        else:
            body = step["raw_prompt"] or ""
        resolvable = set(inputs) | earlier_outputs | set(step["input_mapping"])
        if i > 0:
            resolvable.add("prev_output")
        missing = [v for v in extract_variables(body) if v not in resolvable
                   or (v in inputs and inputs[v] in (None, ""))]
        if missing:
            problems.append(
                f"step {i + 1} ('{step['name']}') needs variables that "
                "are not supplied by inputs, earlier outputs, prev_output "
                "or input_mapping: " + ", ".join(missing))
        for var, source in step["input_mapping"].items():
            if source.startswith("input:") and \
                    source[len("input:"):] not in inputs:
                problems.append(
                    f"step {i + 1} input_mapping '{var}' reads "
                    f"'{source}', which was not supplied in inputs")
        steps_state.append({
            "index": i, "name": step["name"],
            "template_id": step["template_id"], "body_snapshot": body,
            "mode": step["mode"],
            "require_approval": step["require_approval"],
            "output_name": step["output_name"],
            "input_mapping": step["input_mapping"],
            "status": "pending", "rendered_prompt": None,
            "missing_variables": [], "output": None, "approved": False,
            "note": None,
        })
        earlier_outputs.add(step["output_name"])
    if problems:
        _bad(problems)
    now = now_iso()
    rid = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO chain_runs(id,chain_id,chain_name,status,"
            "current_step,inputs,steps_state,created_at,updated_at)"
            " VALUES(?,?,?,'pending',0,?,?,?,?)",
            (rid, chain["id"], chain["name"], json.dumps(inputs),
             json.dumps(steps_state), now, now),
        )
    run = _run_row(_get_run(req.ctx, rid))
    if start:
        run = _save_run(req.ctx, _advance_run(req.ctx, run))
    return 201, run


def list_runs(req):
    chain_id = (req.query.get("chain_id") or "").strip()
    status = (req.query.get("status") or "").strip()
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM chain_runs ORDER BY updated_at DESC LIMIT 200"
    ).fetchall()
    items = [_run_row(r) for r in rows]
    if chain_id:
        items = [r for r in items if r["chain_id"] == chain_id]
    if status:
        items = [r for r in items if r["status"] == status]
    return {"runs": items, "count": len(items)}


def list_chain_runs(req):
    _get_chain(req.ctx, req.params["id"])
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM chain_runs WHERE chain_id=?"
        " ORDER BY updated_at DESC LIMIT 200",
        (req.params["id"],),
    ).fetchall()
    items = [_run_row(r) for r in rows]
    return {"runs": items, "count": len(items)}


def get_run(req):
    return _run_row(_get_run(req.ctx, req.params["id"]))


def _current_step(run, expected_status, action):
    if run["status"] != expected_status:
        raise ApiError(
            409, f"Cannot {action} a run in status '{run['status']}'; "
                 f"this action needs status '{expected_status}'.")
    return run["steps"][run["current_step"]]


def submit_run_output(req):
    run = _run_row(_get_run(req.ctx, req.params["id"]))
    step = _current_step(run, "awaiting_input", "submit output to")
    problems = []
    output = _field_text(req.body, "output", problems, required=True)
    if problems:
        _bad(problems)
    step["output"] = output
    step["note"] = "Result pasted manually by the user."
    return _save_run(req.ctx, _advance_run(req.ctx, run))


def approve_run_step(req):
    run = _run_row(_get_run(req.ctx, req.params["id"]))
    step = _current_step(run, "awaiting_approval", "approve a step of")
    if req.body.get("output") is not None:
        problems = []
        edited = _field_text(req.body, "output", problems, required=True)
        if problems:
            _bad(problems)
        step["output"] = edited
        step["note"] = "Output edited by the approver before approval."
    step["approved"] = True
    return _save_run(req.ctx, _advance_run(req.ctx, run))


def reject_run_step(req):
    run = _run_row(_get_run(req.ctx, req.params["id"]))
    step = _current_step(run, "awaiting_approval", "reject a step of")
    reason = req.body.get("reason") or ""
    if not isinstance(reason, str) or len(reason) > 1000:
        raise ApiError(400, "Field reason must be a short string.")
    step["output"] = None
    step["approved"] = False
    step["status"] = "awaiting_input"
    step["note"] = ("Output rejected by the human reviewer"
                    + (f": {reason}" if reason else "")
                    + ". Paste a new result to redo this step.")
    run["status"] = "awaiting_input"
    return _save_run(req.ctx, run)


def retry_run_local(req):
    run = _run_row(_get_run(req.ctx, req.params["id"]))
    step = _current_step(run, "awaiting_input", "retry local AI on")
    if step["mode"] != "local_ai":
        raise ApiError(409, "The current step is a manual step; paste its "
                            "result instead of retrying local AI.")
    step["status"] = "pending"
    step["note"] = None
    return _save_run(req.ctx, _advance_run(req.ctx, run))


def resume_run(req):
    run = _run_row(_get_run(req.ctx, req.params["id"]))
    if run["status"] in ("done", "cancelled"):
        raise ApiError(409, f"This run is {run['status']} and cannot be "
                            "resumed; start a new run.")
    if run["status"] in ("awaiting_input", "awaiting_approval"):
        return run  # already paused at a human gate; state is the resume
    if run["status"] == "failed":
        step = run["steps"][run["current_step"]]
        step["status"] = "pending"
        step["output"] = None
        run["error"] = None
        run["finished_at"] = None
    return _save_run(req.ctx, _advance_run(req.ctx, run))


def cancel_run(req):
    run = _run_row(_get_run(req.ctx, req.params["id"]))
    if run["status"] in ("done", "cancelled"):
        raise ApiError(409, f"This run is already {run['status']}.")
    run["status"] = "cancelled"
    return _save_run(req.ctx, run)


# --- 6. Experiment tracking -------------------------------------------------

def _experiment_row(row):
    return {
        "id": row["id"], "template_id": row["template_id"],
        "template_title": row["template_title"], "version": row["version"],
        "model_profile_id": row["model_profile_id"],
        "model_label": row["model_label"],
        "input_variables": json.loads(row["input_variables"] or "{}"),
        "rendered_prompt": row["rendered_prompt"], "output": row["output"],
        "rating": row["rating"], "notes": row["notes"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _get_experiment(ctx, experiment_id):
    row = ctx.db(NAME).execute(
        "SELECT * FROM experiments WHERE id=?", (experiment_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Experiment not found.")
    return row


def create_experiment(req):
    problems = []
    output = _field_text(req.body, "output", problems, required=True)
    notes = _field_text(req.body, "notes", problems, max_len=5000)
    model_label = _field_text(req.body, "model_label", problems, max_len=200)
    rendered = _field_text(req.body, "rendered_prompt", problems)
    rating = _field_int(req.body, "rating", problems, lo=1, hi=5)
    version = _field_int(req.body, "version", problems, lo=1)
    variables = req.body.get("input_variables") or {}
    if not isinstance(variables, dict):
        problems.append("input_variables must be an object")
        variables = {}
    template_id = req.body.get("template_id") or None
    template_title = ""
    if template_id:
        row = _get_template(req.ctx, template_id)
        template_title = row["title"]
        _ensure_versions(req.ctx, row)
        if version is None:
            version = _version_info(req.ctx, template_id)[0]
        else:
            _get_version(req.ctx, template_id, version)  # 404 if bogus
        if not rendered:
            rendered = render_template(row["body"], variables)["rendered"]
    profile_id = req.body.get("model_profile_id") or None
    if profile_id:
        profile = _profile_row(_get_profile(req.ctx, profile_id))
        if not model_label:
            model_label = profile["name"] + (
                f" ({profile['target_tool']})" if profile["target_tool"]
                else "")
    if problems:
        _bad(problems)
    now = now_iso()
    eid = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO experiments(id,template_id,template_title,version,"
            "model_profile_id,model_label,input_variables,rendered_prompt,"
            "output,rating,notes,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (eid, template_id, template_title, version, profile_id,
             model_label, json.dumps(variables), rendered, output, rating,
             notes, now, now),
        )
    return 201, _experiment_row(_get_experiment(req.ctx, eid))


def list_experiments(req):
    template_id = (req.query.get("template_id") or "").strip()
    profile_id = (req.query.get("model_profile_id") or "").strip()
    min_rating = req.query.get("min_rating")
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM experiments ORDER BY created_at DESC LIMIT 500"
    ).fetchall()
    items = [_experiment_row(r) for r in rows]
    if template_id:
        items = [e for e in items if e["template_id"] == template_id]
    if profile_id:
        items = [e for e in items if e["model_profile_id"] == profile_id]
    if min_rating:
        try:
            floor = int(min_rating)
        except ValueError:
            raise ApiError(400, "min_rating must be an integer 1-5.")
        items = [e for e in items if (e["rating"] or 0) >= floor]
    return {"experiments": items, "count": len(items)}


def get_experiment(req):
    return _experiment_row(_get_experiment(req.ctx, req.params["id"]))


def update_experiment(req):
    row = _get_experiment(req.ctx, req.params["id"])
    problems = []
    rating = row["rating"]
    if "rating" in req.body:
        rating = _field_int(req.body, "rating", problems, lo=1, hi=5)
    notes = _field_text(req.body, "notes", problems, max_len=5000,
                        default=row["notes"])
    if problems:
        _bad(problems)
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE experiments SET rating=?, notes=?, updated_at=?"
            " WHERE id=?",
            (rating, notes, now_iso(), row["id"]),
        )
    return _experiment_row(_get_experiment(req.ctx, row["id"]))


def delete_experiment(req):
    _get_experiment(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM experiments WHERE id=?",
                     (req.params["id"],))
    return {"deleted": True, "id": req.params["id"]}


def compare_experiments(req):
    a_id = req.body.get("a_id") or req.body.get("left_id")
    b_id = req.body.get("b_id") or req.body.get("right_id")
    problems = []
    if not a_id:
        problems.append("a_id is required")
    if not b_id:
        problems.append("b_id is required")
    if a_id and a_id == b_id:
        problems.append("a_id and b_id must be two different experiments")
    if problems:
        _bad(problems)
    a = _experiment_row(_get_experiment(req.ctx, a_id))
    b = _experiment_row(_get_experiment(req.ctx, b_id))
    result = _diff_text(a["output"], b["output"],
                        f"experiment {a['id'][:8]}",
                        f"experiment {b['id'][:8]}")
    result.update({
        "a": a, "b": b,
        "rating_delta": (None if a["rating"] is None or b["rating"] is None
                         else b["rating"] - a["rating"]),
        "same_template": a["template_id"] is not None
        and a["template_id"] == b["template_id"],
        "same_version": a["version"] == b["version"],
    })
    return result


def routes():
    return [
        ("GET", "/api/prompts", list_templates),
        ("POST", "/api/prompts", create_template),
        ("POST", "/api/prompts/optimize", optimize),
        ("POST", "/api/prompts/render", render_adhoc),
        ("GET", "/api/prompts/{id}", get_template),
        ("PUT", "/api/prompts/{id}", update_template),
        ("POST", "/api/prompts/{id}/update", update_template),
        ("DELETE", "/api/prompts/{id}", delete_template),
        ("POST", "/api/prompts/{id}/render", render_saved),
        ("GET", "/api/bridge/sessions", list_bridge),
        ("POST", "/api/bridge/sessions", prepare_bridge),
        ("GET", "/api/bridge/artifacts", list_artifacts),
        ("GET", "/api/bridge/sessions/{id}", get_bridge),
        ("DELETE", "/api/bridge/sessions/{id}", delete_bridge),
        ("POST", "/api/bridge/sessions/{id}/import", import_bridge),
        ("POST", "/api/bridge/sessions/{id}/approve", approve_bridge),
        ("POST", "/api/bridge/sessions/{id}/reject", reject_bridge),
        # Prompt Laboratory (v1.2.0)
        ("GET", "/api/prompt/templates/{id}/versions", list_versions),
        ("POST", "/api/prompt/templates/{id}/versions/compare",
         compare_versions),
        ("GET", "/api/prompt/templates/{id}/versions/{version}",
         get_version),
        ("POST", "/api/prompt/templates/{id}/versions/{version}/restore",
         restore_version),
        ("POST", "/api/prompt/audit", audit),
        ("GET", "/api/prompt/blocks", list_blocks),
        ("POST", "/api/prompt/blocks", create_block),
        ("GET", "/api/prompt/blocks/{id}", get_block),
        ("PUT", "/api/prompt/blocks/{id}", update_block),
        ("POST", "/api/prompt/blocks/{id}/update", update_block),
        ("DELETE", "/api/prompt/blocks/{id}", delete_block),
        ("POST", "/api/prompt/blocks/{id}/insert", insert_block_into_template),
        ("POST", "/api/prompt/compose", compose),
        ("GET", "/api/prompt/profiles", list_profiles),
        ("POST", "/api/prompt/profiles", create_profile),
        ("GET", "/api/prompt/profiles/{id}", get_profile),
        ("PUT", "/api/prompt/profiles/{id}", update_profile),
        ("POST", "/api/prompt/profiles/{id}/update", update_profile),
        ("DELETE", "/api/prompt/profiles/{id}", delete_profile),
        ("POST", "/api/prompt/profiles/{id}/apply", apply_profile),
        ("GET", "/api/prompt/chains", list_chains),
        ("POST", "/api/prompt/chains", create_chain),
        ("GET", "/api/prompt/chains/{id}", get_chain),
        ("PUT", "/api/prompt/chains/{id}", update_chain),
        ("POST", "/api/prompt/chains/{id}/update", update_chain),
        ("DELETE", "/api/prompt/chains/{id}", delete_chain),
        ("POST", "/api/prompt/chains/{id}/runs", start_run),
        ("GET", "/api/prompt/chains/{id}/runs", list_chain_runs),
        ("GET", "/api/prompt/runs", list_runs),
        ("GET", "/api/prompt/runs/{id}", get_run),
        ("POST", "/api/prompt/runs/{id}/submit", submit_run_output),
        ("POST", "/api/prompt/runs/{id}/approve", approve_run_step),
        ("POST", "/api/prompt/runs/{id}/reject", reject_run_step),
        ("POST", "/api/prompt/runs/{id}/retry-local", retry_run_local),
        ("POST", "/api/prompt/runs/{id}/resume", resume_run),
        ("POST", "/api/prompt/runs/{id}/cancel", cancel_run),
        ("GET", "/api/prompt/experiments", list_experiments),
        ("POST", "/api/prompt/experiments", create_experiment),
        ("POST", "/api/prompt/experiments/compare", compare_experiments),
        ("GET", "/api/prompt/experiments/{id}", get_experiment),
        ("PUT", "/api/prompt/experiments/{id}", update_experiment),
        ("POST", "/api/prompt/experiments/{id}/update", update_experiment),
        ("DELETE", "/api/prompt/experiments/{id}", delete_experiment),
    ]
