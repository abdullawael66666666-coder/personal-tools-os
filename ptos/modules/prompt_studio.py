"""Prompt Studio: templates, deterministic optimizer, external-AI bridge.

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

import json
import re

from ptos.core import ApiError, new_id, now_iso, require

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


def _template_row(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "body": row["body"],
        "tags": json.loads(row["tags"] or "[]"),
        "variables": extract_variables(row["body"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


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
    items = [_template_row(r) for r in rows]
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
    now = now_iso()
    tid = new_id()
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO templates(id,title,body,tags,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?)",
            (tid, title, body, json.dumps(tags), now, now),
        )
    return 201, _template_row(_get_template(req.ctx, tid))


def get_template(req):
    return _template_row(_get_template(req.ctx, req.params["id"]))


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
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "UPDATE templates SET title=?, body=?, tags=?, updated_at=? WHERE id=?",
            (title, body, json.dumps(tags), now_iso(), req.params["id"]),
        )
    return _template_row(_get_template(req.ctx, req.params["id"]))


def delete_template(req):
    _get_template(req.ctx, req.params["id"])
    with req.ctx.write(NAME) as conn:
        conn.execute("DELETE FROM templates WHERE id=?", (req.params["id"],))
    return {"deleted": True, "id": req.params["id"]}


def render_saved(req):
    row = _get_template(req.ctx, req.params["id"])
    result = render_template(row["body"], req.body.get("variables") or {})
    result["template_id"] = row["id"]
    result["title"] = row["title"]
    return result


def render_adhoc(req):
    body = _check_text(require(req.body, "body"), "body")
    return render_template(body, req.body.get("variables") or {})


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
    ]
