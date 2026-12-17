"""Privacy (Sitr): offline sensitive-data detection and sanitization.

Adapted from our own Sitr Privacy Vault (detectors / engine / vault).
Design rules carried over:

* A finding must earn its confidence. Structured identifiers are validated
  (Luhn for cards, mod-97 for IBAN, birth-date sanity for Egyptian national
  IDs) so ordinary numbers survive. Heuristic findings (titled names,
  context-labelled values) carry lower confidence for human review.
* Detection is never guaranteed complete — every response says so.
* Analyze never echoes originals: only a masked preview, type, confidence
  and position.
* Pseudonymize mappings are stored only as encrypted vault sessions in
  ``ctx.db("privacy")`` (PBKDF2-HMAC-SHA256 + HMAC counter-mode stream,
  encrypt-then-MAC, stdlib only). Originals are never stored plaintext.
  Without a passphrase the mappings are returned to the client instead,
  with an explicit warning, and nothing is stored.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass

from ..core import ApiError, new_id, now_iso

NAME = "privacy"

MODES = ("pseudonymize", "redact", "mask", "hash")
MAX_TEXT_CHARS = 1_000_000
MAX_TERMS = 200
MAX_TERM_CHARS = 200
MAX_FINDINGS_RETURNED = 5_000
WARNING = (
    "Detection is not guaranteed complete — review the result before "
    "sharing it anywhere."
)

CATEGORIES = {
    "EMAIL": "contact", "PHONE": "contact", "URL": "contact",
    "CREDIT_CARD": "financial", "IBAN": "financial", "BANK_ACCOUNT": "financial",
    "NATIONAL_ID": "identity", "PASSPORT": "identity", "SSN": "identity",
    "DATE_OF_BIRTH": "identity", "PERSON": "identity", "MEDICAL_ID": "identity",
    "API_KEY": "secret", "JWT": "secret", "PASSWORD": "secret",
    "PRIVATE_KEY": "secret",
    "IP_ADDRESS": "network", "MAC_ADDRESS": "network",
    "COORDINATES": "location", "ADDRESS": "location",
    "CUSTOM": "custom",
}
KNOWN_CATEGORIES = sorted(set(CATEGORIES.values()))


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vault_sessions (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                salt BLOB NOT NULL,
                verifier BLOB NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vault_mappings (
                session_id TEXT NOT NULL
                    REFERENCES vault_sessions(id) ON DELETE CASCADE,
                token TEXT NOT NULL,
                type TEXT NOT NULL,
                original BLOB NOT NULL,
                PRIMARY KEY (session_id, token)
            )
            """
        )


# --------------------------------------------------------------------------
# Detectors (adapted from sitr/detectors.py)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    type: str
    start: int
    end: int
    confidence: float
    value: str

    @property
    def category(self) -> str:
        return CATEGORIES.get(self.type, "custom")

    def public(self) -> dict:
        """Masked view only — the original value is never included."""
        return {
            "type": self.type,
            "category": self.category,
            "preview": _preview(self.value),
            "confidence": self.confidence,
            "start": self.start,
            "end": self.end,
            "position": {"start": self.start, "end": self.end},
        }


def _preview(value: str) -> str:
    v = value.strip()
    if len(v) <= 4:
        return "•" * len(v)
    return v[:2] + "•" * min(8, len(v) - 4) + v[-2:]


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        n = int(ch)
        if alt:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
        alt = not alt
    return total % 10 == 0


def _iban_ok(value: str) -> bool:
    s = re.sub(r"\s+", "", value).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", s):
        return False
    rearranged = s[4:] + s[:4]
    numeric = "".join(str(int(c, 36)) for c in rearranged)
    return int(numeric) % 97 == 1


def _egyptian_id_ok(digits: str) -> bool:
    if len(digits) != 14 or digits[0] not in "23":
        return False
    century = 1900 if digits[0] == "2" else 2000
    year = century + int(digits[1:3])
    month, day = int(digits[3:5]), int(digits[5:7])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return False
    if month in (4, 6, 9, 11) and day > 30:
        return False
    if month == 2 and day > (
        29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28
    ):
        return False
    return True


def _card_ok(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 13 <= len(digits) <= 19 and _luhn(digits)


def _phone_ok(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 10 <= len(digits) <= 15 and (
        value.strip().startswith("+") or digits.startswith(("0", "1"))
    )


# (type, regex, confidence, validator-or-None, group)
_PATTERNS = [
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), 1.0, None, 0),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), 0.98, None, 0),
    ("API_KEY", re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,})\b"), 0.98, None, 0),
    ("PASSWORD", re.compile(r"(?i)\b(?:password|passwd|pwd|كلمة\s*السر|الباسورد)\s*[:=]\s*(\S+)"), 0.95, None, 1),
    ("API_KEY", re.compile(r"(?i)\b(?:api[_-]?key|access[_-]?token|secret|token)\s*[:=]\s*([A-Za-z0-9_\-\.]{12,})"), 0.9, None, 1),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), 0.99, None, 0),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?\b"), 0.99, _iban_ok, 0),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b"), 0.97, _card_ok, 0),
    ("NATIONAL_ID", re.compile(r"\b[23]\d{13}\b"), 0.95, _egyptian_id_ok, 0),
    ("SSN", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"), 0.9, None, 0),
    ("PASSPORT", re.compile(r"(?i)\b(?:passport|جواز\s*السفر)\s*(?:no\.?|number|#|:)?\s*([A-Z0-9]{6,12})\b"), 0.85, None, 1),
    ("MEDICAL_ID", re.compile(r"(?i)\b(?:mrn|medical\s*record|patient\s*id|رقم\s*الملف|كود\s*المريض)\s*(?:no\.?|#|:)?\s*([A-Za-z0-9\-]{4,20})\b"), 0.85, None, 1),
    ("BANK_ACCOUNT", re.compile(r"(?i)\b(?:account|acct|حساب)\s*(?:no\.?|number|#|:)?\s*(\d[\d -]{7,24}\d)\b"), 0.8, None, 1),
    ("DATE_OF_BIRTH", re.compile(r"(?i)\b(?:date\s*of\s*birth|dob|born|تاريخ\s*الميلاد|مواليد)\s*[:\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})\b"), 0.85, None, 1),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?\d{1,3}[ -]?)?(?:\(?\d{2,4}\)?[ -]?){2,4}\d{3,4}(?!\d)"), 0.75, _phone_ok, 0),
    ("URL", re.compile(r"https?://[^\s<>\"']+"), 0.9, None, 0),
    ("IP_ADDRESS", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), 0.9, None, 0),
    ("MAC_ADDRESS", re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"), 0.9, None, 0),
    ("COORDINATES", re.compile(r"(?<!\d)-?\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}(?!\d)"), 0.8, None, 0),
    ("PERSON", re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b"), 0.65, None, 1),
    ("PERSON", re.compile(r"(?:السيد|السيدة|الأستاذ|الأستاذة|الدكتور|الدكتورة)\s+([\u0600-\u06FF]{2,}(?:\s+[\u0600-\u06FF]{2,}){0,2})"), 0.65, None, 1),
]


def detect(text, custom_terms=(), allowlist=(), min_confidence=0.5,
           categories=None):
    if not text:
        return []
    allowed = {a.strip().casefold() for a in allowlist if a and a.strip()}
    # None = all categories; an explicit empty list = none selected.
    wanted = set(categories) if categories is not None else None
    raw = []
    for ftype, pattern, conf, validator, group in _PATTERNS:
        if conf < min_confidence:
            continue
        if wanted is not None and CATEGORIES.get(ftype, "custom") not in wanted:
            continue
        for m in pattern.finditer(text):
            value = m.group(group)
            start, end = m.start(group), m.end(group)
            # Card/phone patterns can swallow one trailing separator.
            while value and value[-1] in " -" and not value[-1].isdigit():
                value, end = value[:-1], end - 1
            if not value or value.strip().casefold() in allowed:
                continue
            if validator is not None and not validator(value):
                continue
            raw.append(Finding(ftype, start, end, conf, value))
    if wanted is None or "custom" in wanted:
        for term in custom_terms:
            term = (term or "").strip()
            if len(term) < 2 or term.casefold() in allowed:
                continue
            for m in re.finditer(re.escape(term), text, flags=re.IGNORECASE):
                raw.append(Finding("CUSTOM", m.start(), m.end(), 1.0, m.group(0)))
    return _resolve_overlaps(raw)


def _resolve_overlaps(findings):
    """Longest span first, then highest confidence; keep non-overlapping.

    Longest-first matters for privacy: a short custom term inside a larger
    structured value (e.g. a name inside an email address) must not win and
    fragment it, leaving the remainder exposed."""
    ordered = sorted(
        findings, key=lambda f: (-(f.end - f.start), -f.confidence, f.start)
    )
    kept, occupied = [], []
    for f in ordered:
        if any(f.start < e and s < f.end for s, e in occupied):
            continue
        kept.append(f)
        occupied.append((f.start, f.end))
    return sorted(kept, key=lambda f: f.start)


def _counts(findings) -> dict:
    out = {}
    for f in findings:
        out[f.type] = out.get(f.type, 0) + 1
    return out


# --------------------------------------------------------------------------
# Sanitize / restore engine (adapted from sitr/engine.py)
# --------------------------------------------------------------------------

def _mask(value: str) -> str:
    v = value.strip()
    if len(v) <= 4:
        return "•" * len(v)
    return "•" * (len(v) - 4) + v[-4:]


def _sanitize_text(text, mode, findings):
    """Return (sanitized, mappings). Hash uses a fresh random key per call,
    so the same value hashes identically within one request but cannot be
    linked across requests. Pseudonym tokens already present verbatim in
    the input are skipped so restore cannot rewrite pre-existing text."""
    key = secrets.token_bytes(32)
    mappings, token_by_value, counters = {}, {}, {}
    pieces, cursor = [], 0
    for f in findings:
        pieces.append(text[cursor:f.start])
        if mode == "redact":
            pieces.append(f"[{f.type}_REDACTED]")
        elif mode == "mask":
            pieces.append(_mask(f.value))
        elif mode == "hash":
            digest = hmac.new(
                key, f.value.encode("utf-8"), hashlib.sha256
            ).hexdigest()[:12]
            pieces.append(f"[{f.type}_{digest}]")
        else:  # pseudonymize: stable within the session, reversible
            ident = (f.type, f.value.casefold())
            if ident not in token_by_value:
                while True:
                    counters[f.type] = counters.get(f.type, 0) + 1
                    token = f"[{f.type}_{counters[f.type]}]"
                    if token not in text and token not in mappings:
                        break
                token_by_value[ident] = token
                mappings[token] = f.value
            pieces.append(token_by_value[ident])
        cursor = f.end
    pieces.append(text[cursor:])
    return "".join(pieces), mappings


_TOKEN_RE = re.compile(r"\[[A-Z_]+_\d+\]")


def _restore_text(text, mappings):
    replaced = 0

    def sub(m):
        nonlocal replaced
        if m.group(0) in mappings:
            replaced += 1
            return mappings[m.group(0)]
        return m.group(0)

    return _TOKEN_RE.sub(sub, text), replaced


# --------------------------------------------------------------------------
# Encrypted vault (adapted from sitr/vault.py, per-session salt)
# --------------------------------------------------------------------------

_ITERATIONS = 600_000
_VERIFIER = b"ptos-privacy-vault-verifier-v1"


def _derive(passphrase: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256", passphrase.encode("utf-8"), salt, _ITERATIONS, dklen=64
    )


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(
            key, nonce + counter.to_bytes(8, "big"), hashlib.sha256
        ).digest()
        counter += 1
    return bytes(out[:length])


def _encrypt(key: bytes, plaintext: bytes, context: bytes) -> bytes:
    """Encrypt-then-MAC; the MAC also binds the record context (session +
    token) so blobs cannot be swapped between mappings undetected."""
    nonce = secrets.token_bytes(16)
    stream = _keystream(key[:32], nonce, len(plaintext))
    cipher = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(key[32:], context + nonce + cipher, hashlib.sha256).digest()
    return nonce + tag + cipher


def _decrypt(key: bytes, blob: bytes, context: bytes) -> bytes:
    if len(blob) < 48:
        raise ApiError(400, "Corrupt vault record; it cannot be restored.")
    nonce, tag, cipher = blob[:16], blob[16:48], blob[48:]
    expected = hmac.new(
        key[32:], context + nonce + cipher, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(tag, expected):
        raise ApiError(
            400, "Wrong passphrase or tampered vault record; "
            "nothing was restored."
        )
    stream = _keystream(key[:32], nonce, len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, stream))


def _store_session(ctx, name, passphrase, mappings, type_by_token) -> str:
    session_id = new_id()
    salt = secrets.token_bytes(16)
    key = _derive(passphrase, salt)
    with ctx.write(NAME) as conn:
        conn.execute(
            "INSERT INTO vault_sessions(id,name,created_at,salt,verifier) "
            "VALUES(?,?,?,?,?)",
            (session_id, name, now_iso(), salt,
             _encrypt(key, _VERIFIER, b"verifier:" + session_id.encode())),
        )
        for token, original in mappings.items():
            conn.execute(
                "INSERT INTO vault_mappings(session_id,token,type,original) "
                "VALUES(?,?,?,?)",
                (session_id, token, type_by_token.get(token, "CUSTOM"),
                 _encrypt(key, original.encode("utf-8"),
                          f"{session_id}:{token}".encode())),
            )
    return session_id


def _load_mappings(ctx, session_id, passphrase) -> dict:
    row = ctx.db(NAME).execute(
        "SELECT * FROM vault_sessions WHERE id=?", (session_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Vault session not found.")
    key = _derive(passphrase, bytes(row["salt"]))
    verifier = _decrypt(
        key, bytes(row["verifier"]), b"verifier:" + session_id.encode()
    )
    if verifier != _VERIFIER:
        raise ApiError(400, "Wrong passphrase; nothing was restored.")
    rows = ctx.db(NAME).execute(
        "SELECT token, original FROM vault_mappings WHERE session_id=?",
        (session_id,),
    ).fetchall()
    return {
        r["token"]: _decrypt(
            key, bytes(r["original"]), f"{session_id}:{r['token']}".encode()
        ).decode("utf-8")
        for r in rows
    }


# --------------------------------------------------------------------------
# Request validation helpers
# --------------------------------------------------------------------------

def _body(req) -> dict:
    if not isinstance(req.body, dict):
        raise ApiError(400, "Request body must be a JSON object.")
    return req.body


def _text(body) -> str:
    text = body.get("text")
    if text is None:
        raise ApiError(400, "Missing required field: text")
    if not isinstance(text, str):
        raise ApiError(400, "Field 'text' must be a string.")
    if len(text) > MAX_TEXT_CHARS:
        raise ApiError(
            413, f"Text too large ({MAX_TEXT_CHARS:,} character limit)."
        )
    return text


def _str_list(body, field) -> list:
    value = body.get(field)
    if value is None:
        return []
    if isinstance(value, str):  # accept newline/comma separated too
        value = re.split(r"[\n,]+", value)
    if not isinstance(value, list) or not all(
        isinstance(v, str) for v in value
    ):
        raise ApiError(400, f"Field '{field}' must be a list of strings.")
    cleaned = [v.strip() for v in value if v.strip()]
    if len(cleaned) > MAX_TERMS:
        raise ApiError(400, f"Too many entries in '{field}' (max {MAX_TERMS}).")
    if any(len(v) > MAX_TERM_CHARS for v in cleaned):
        raise ApiError(
            400, f"Entries in '{field}' are limited to {MAX_TERM_CHARS} characters."
        )
    return cleaned


def _categories(body):
    value = body.get("categories")
    if value is None:
        return None
    if not isinstance(value, list) or not all(
        isinstance(v, str) for v in value
    ):
        raise ApiError(400, "Field 'categories' must be a list of strings.")
    cleaned = [v.strip().lower() for v in value if v.strip()]
    unknown = [c for c in cleaned if c not in KNOWN_CATEGORIES]
    if unknown:
        raise ApiError(
            400,
            f"Unknown categories: {', '.join(unknown)}. "
            f"Known: {', '.join(KNOWN_CATEGORIES)}.",
        )
    return cleaned


def _min_confidence(body) -> float:
    value = body.get("min_confidence", 0.5)
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ApiError(400, "min_confidence must be a number between 0 and 1.")
    if not 0.0 <= value <= 1.0:
        raise ApiError(400, "min_confidence must be between 0 and 1.")
    return value


def _passphrase(body):
    value = body.get("passphrase")
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ApiError(400, "Field 'passphrase' must be a string.")
    return value


def _detect_from(body, text):
    return detect(
        text,
        custom_terms=_str_list(body, "custom_terms"),
        allowlist=_str_list(body, "allowlist"),
        min_confidence=_min_confidence(body),
        categories=_categories(body),
    )


def _findings_payload(findings) -> dict:
    shown = findings[:MAX_FINDINGS_RETURNED]
    return {
        "findings": [f.public() for f in shown],
        "findings_truncated": len(findings) > len(shown),
        "counts": _counts(findings),
        "total": len(findings),
        "warning": WARNING,
    }


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------

def analyze(req):
    body = _body(req)
    text = _text(body)
    return _findings_payload(_detect_from(body, text))


def sanitize(req):
    body = _body(req)
    text = _text(body)
    mode = str(body.get("mode") or "pseudonymize").strip().lower()
    if mode not in MODES:
        raise ApiError(
            400, f"Unknown mode: {mode}. Expected one of: {', '.join(MODES)}."
        )
    findings = _detect_from(body, text)
    sanitized, mappings = _sanitize_text(text, mode, findings)
    out = _findings_payload(findings)
    out.update({"sanitized": sanitized, "mode": mode, "session_id": None})

    if mode != "pseudonymize":
        out["mappings"] = {}
        if _passphrase(body):
            out["note"] = (
                "Passphrase ignored: only pseudonymize mode stores a "
                "reversible vault session."
            )
        return out

    passphrase = _passphrase(body)
    if passphrase is None:
        out["mappings"] = mappings
        out["warning"] = (
            WARNING + " No passphrase was given, so the mappings are "
            "returned to you and NOT stored: keep them somewhere safe — "
            "anyone holding them can restore the originals, and without "
            "them restoration is impossible."
        )
        return out

    name = str(body.get("session_name") or "").strip()[:120] or "Untitled session"
    type_by_token = {}
    for f in findings:  # token prefix is the type, e.g. [EMAIL_1]
        for token in mappings:
            if token.startswith(f"[{f.type}_"):
                type_by_token[token] = f.type
    out["session_id"] = _store_session(
        req.ctx, name, passphrase, mappings, type_by_token
    )
    out["session_name"] = name
    out["mapping_count"] = len(mappings)
    # Mappings deliberately omitted: they exist only encrypted in the vault.
    out["note"] = (
        "Mappings stored encrypted in a vault session; restore needs the "
        "session id and this passphrase. If you lose the passphrase, the "
        "originals cannot be recovered."
    )
    return out


def restore(req):
    body = _body(req)
    text = _text(body)
    session_id = body.get("session_id")
    mappings = body.get("mappings")
    if session_id:
        if not isinstance(session_id, str):
            raise ApiError(400, "Field 'session_id' must be a string.")
        passphrase = _passphrase(body)
        if passphrase is None:
            raise ApiError(
                400, "A passphrase is required to restore from a vault session."
            )
        mappings = _load_mappings(req.ctx, session_id.strip(), passphrase)
    elif mappings is not None:
        if isinstance(mappings, str):  # accept pasted JSON from the UI
            try:
                mappings = json.loads(mappings)
            except ValueError:
                raise ApiError(400, "Field 'mappings' is not valid JSON.")
        if not isinstance(mappings, dict) or not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in mappings.items()
        ):
            raise ApiError(
                400, "Field 'mappings' must be an object of token -> original."
            )
        session_id = None
    else:
        raise ApiError(
            400,
            "Provide either session_id + passphrase, or the mappings object "
            "returned by sanitize.",
        )
    restored, replaced = _restore_text(text, mappings)
    return {
        "restored": restored,
        "restored_count": replaced,
        "session_id": session_id,
        "warning": WARNING,
    }


def list_sessions(req):
    rows = req.ctx.db(NAME).execute(
        """
        SELECT s.id, s.name, s.created_at, COUNT(m.token) AS mapping_count
        FROM vault_sessions s
        LEFT JOIN vault_mappings m ON m.session_id = s.id
        GROUP BY s.id ORDER BY s.created_at DESC, s.rowid DESC
        """
    ).fetchall()
    sessions = [
        {
            "id": r["id"],
            "name": r["name"],
            "created_at": r["created_at"],
            "mapping_count": r["mapping_count"],
        }
        for r in rows
    ]
    return {"sessions": sessions, "count": len(sessions)}


def delete_session(req):
    session_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        conn.execute(
            "DELETE FROM vault_mappings WHERE session_id=?", (session_id,)
        )
        cur = conn.execute(
            "DELETE FROM vault_sessions WHERE id=?", (session_id,)
        )
        if cur.rowcount == 0:
            raise ApiError(404, "Vault session not found.")
    return {"deleted": True, "id": session_id}


def routes():
    return [
        ("POST", "/api/privacy/analyze", analyze),
        ("POST", "/api/privacy/sanitize", sanitize),
        ("POST", "/api/privacy/restore", restore),
        ("GET", "/api/privacy/sessions", list_sessions),
        ("DELETE", "/api/privacy/sessions/{id}", delete_session),
    ]
