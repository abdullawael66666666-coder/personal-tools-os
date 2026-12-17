"""Document Intelligence: import, extract text, dedupe, search, export.

Stdlib only. Text formats are taken as-is (HTML/XML/JSON get light text
extraction); .docx paragraph text is read from word/document.xml via
zipfile + ElementTree; .pdf needs the optional ``pypdf`` extra and fails
honestly (400) when it is absent. No OCR: a document with no extractable
text is stored with an explicit ``warning`` instead of silent empty success.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from ..core import ApiError, new_id, now_iso

NAME = "documents"

TEXT_EXTS = {"txt", "md", "csv", "tsv", "json", "log", "xml", "html", "htm"}
BINARY_EXTS = {"docx", "pdf"}
SUPPORTED = sorted(TEXT_EXTS | BINARY_EXTS)
MAX_TEXT_CHARS = 5_000_000
MAX_BINARY_BYTES = 10 * 1024 * 1024
NO_TEXT_WARNING = (
    "No extractable text was found in this document. It may be scanned or "
    "image-only; OCR is not supported, so only its metadata was stored."
)


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                filename TEXT NOT NULL,
                ext TEXT NOT NULL,
                content_text TEXT NOT NULL,
                word_count INTEGER NOT NULL,
                char_count INTEGER NOT NULL,
                sha256 TEXT NOT NULL UNIQUE,
                warning TEXT,
                created_at TEXT NOT NULL
            )
            """
        )


# --------------------------------------------------------------------------
# Extraction helpers
# --------------------------------------------------------------------------

class _HTMLText(HTMLParser):
    _SKIP = {"script", "style", "noscript"}
    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip_depth and data.strip():
            self.parts.append(data.strip())


def _extract_text_format(ext: str, raw: str) -> tuple[str, str | None]:
    """Return (extracted_text, warning) for a text-format payload."""
    if ext in ("html", "htm"):
        parser = _HTMLText()
        parser.feed(raw)
        lines = [ln.strip() for ln in "\n".join(parser.parts).splitlines()]
        return "\n".join(ln for ln in lines if ln), None
    if ext == "xml":
        try:
            root = ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            return raw, "File is not well-formed XML; stored as raw text."
        text = "\n".join(t.strip() for t in root.itertext() if t and t.strip())
        return text, None
    if ext == "json":
        try:
            parsed = json.loads(raw)
        except ValueError:
            return raw, "File is not valid JSON; stored as raw text."
        return json.dumps(parsed, indent=2, ensure_ascii=False), None
    return raw, None


def _extract_docx(data: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ApiError(400, "File is not a valid .docx (not a zip archive).")
    try:
        xml_bytes = archive.read("word/document.xml")
    except KeyError:
        raise ApiError(400, "File is not a valid .docx (word/document.xml missing).")
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError:
        raise ApiError(400, "File is not a valid .docx (document.xml is malformed).")
    # Namespace-agnostic: match on local names (w:p paragraphs, w:t runs).
    paragraphs: list[str] = []
    for para in root.iter():
        if para.tag.rsplit("}", 1)[-1] != "p":
            continue
        chunks: list[str] = []
        for node in para.iter():
            local = node.tag.rsplit("}", 1)[-1]
            if local == "t" and node.text:
                chunks.append(node.text)
            elif local == "tab":
                chunks.append("\t")
            elif local in ("br", "cr"):
                chunks.append("\n")
        paragraphs.append("".join(chunks))
    return "\n".join(paragraphs).strip("\n")


def _extract_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ApiError(
            400,
            "PDF text extraction needs the optional 'pypdf' extra, which is "
            "not installed. Install it with: pip install \"personal-tools-os[pdf]\" "
            "(or pip install pypdf). No text was extracted and nothing was stored.",
        )
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:  # corrupt/encrypted PDF: honest failure
        raise ApiError(400, f"Could not read this PDF: {exc}")
    return "\n\n".join(pages).strip()


def _decode_b64(body: dict) -> bytes:
    raw = body.get("content_b64")
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError(400, "Missing required field: content_b64")
    # Tolerate a data: URL prefix from browser FileReader.
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, "content_b64 is not valid base64.")
    if len(data) > MAX_BINARY_BYTES:
        raise ApiError(413, "File too large (10 MB limit).")
    return data


# --------------------------------------------------------------------------
# Serialisation / search helpers
# --------------------------------------------------------------------------

def _doc(row, include_text: bool = False, snippet: str | None = None) -> dict:
    out = {
        "id": row["id"],
        "title": row["title"],
        "filename": row["filename"],
        "ext": row["ext"],
        "word_count": row["word_count"],
        "char_count": row["char_count"],
        "sha256": row["sha256"],
        "warning": row["warning"],
        "created_at": row["created_at"],
    }
    if include_text:
        out["content_text"] = row["content_text"]
    if snippet is not None:
        out["snippet"] = snippet
    return out


def _snippet(text: str, query: str, width: int = 160) -> str:
    idx = text.lower().find(query.lower())
    if idx < 0:  # matched title/filename only: show the opening
        head = text[:width].strip()
        return head + ("…" if len(text) > width else "")
    start = max(0, idx - width // 2)
    end = min(len(text), idx + len(query) + width // 2)
    piece = text[start:end].replace("\n", " ").strip()
    return ("…" if start > 0 else "") + piece + ("…" if end < len(text) else "")


def _get_row(ctx, doc_id: str):
    row = ctx.db(NAME).execute(
        "SELECT * FROM documents WHERE id=?", (doc_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "Document not found.")
    return row


# --------------------------------------------------------------------------
# Handlers
# --------------------------------------------------------------------------

def list_documents(req):
    query = (req.query.get("q") or "").strip()
    conn = req.ctx.db(NAME)
    if query:
        like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = conn.execute(
            "SELECT * FROM documents WHERE title LIKE ? ESCAPE '\\' "
            "OR filename LIKE ? ESCAPE '\\' OR content_text LIKE ? ESCAPE '\\' "
            "ORDER BY rowid DESC LIMIT 500",
            (like, like, like),
        ).fetchall()
        docs = [_doc(r, snippet=_snippet(r["content_text"], query)) for r in rows]
    else:
        rows = conn.execute(
            "SELECT * FROM documents ORDER BY rowid DESC LIMIT 500"
        ).fetchall()
        docs = [_doc(r, snippet=_snippet(r["content_text"], "")) for r in rows]
    return {"documents": docs, "count": len(docs), "supported": SUPPORTED}


def import_document(req):
    body = req.body
    filename = str(body.get("filename") or "").strip()
    has_text = isinstance(body.get("content_text"), str)
    has_b64 = isinstance(body.get("content_b64"), str) and bool(body["content_b64"].strip())

    if not filename:
        if has_text and not has_b64:
            filename = "untitled.txt"
        else:
            raise ApiError(400, "Missing required field: filename")
    # Keep only the base name; never trust path segments from the client.
    filename = Path(filename.replace("\\", "/")).name or "untitled.txt"
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in TEXT_EXTS and ext not in BINARY_EXTS:
        raise ApiError(
            400,
            f"Unsupported file type '.{ext or '(none)'}'. Supported types: "
            + ", ".join("." + e for e in SUPPORTED)
            + ".",
        )

    warning = None
    if ext in BINARY_EXTS:
        if not has_b64:
            raise ApiError(400, f".{ext} files must be sent as content_b64 (base64).")
        data = _decode_b64(body)
        text = _extract_docx(data) if ext == "docx" else _extract_pdf(data)
    else:
        if has_text:
            raw = body["content_text"]
        elif has_b64:
            try:
                raw = _decode_b64(body).decode("utf-8")
            except UnicodeDecodeError:
                raise ApiError(400, "File content is not valid UTF-8 text.")
        else:
            raise ApiError(400, "Provide content_text (or content_b64) to import.")
        if len(raw) > MAX_TEXT_CHARS:
            raise ApiError(413, "Document text too large (5,000,000 character limit).")
        text, warning = _extract_text_format(ext, raw)

    if not text.strip():
        warning = warning or NO_TEXT_WARNING
    if len(text) > MAX_TEXT_CHARS:
        raise ApiError(413, "Extracted text too large (5,000,000 character limit).")

    title = str(body.get("title") or "").strip() or Path(filename).stem or "Untitled"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()

    with req.ctx.write(NAME) as conn:
        existing = conn.execute(
            "SELECT * FROM documents WHERE sha256=?", (digest,)
        ).fetchone()
        if existing is not None:
            out = _doc(existing, include_text=True)
            out["duplicate"] = True
            return 200, out
        doc_id = new_id()
        conn.execute(
            "INSERT INTO documents(id,title,filename,ext,content_text,word_count,"
            "char_count,sha256,warning,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                doc_id, title, filename, ext, text,
                len(text.split()), len(text), digest, warning, now_iso(),
            ),
        )
        row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    out = _doc(row, include_text=True)
    out["duplicate"] = False
    return 201, out


def get_document(req):
    return _doc(_get_row(req.ctx, req.params["id"]), include_text=True)


def delete_document(req):
    doc_id = req.params["id"]
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "Document not found.")
    return {"deleted": True, "id": doc_id}


def export_document(req):
    row = _get_row(req.ctx, req.params["id"])
    fmt = (req.query.get("format") or "txt").strip().lower()
    if fmt not in ("txt", "md"):
        raise ApiError(400, "Export format must be 'txt' or 'md'.")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(row["filename"]).stem).strip("-") or "document"
    if fmt == "md":
        content = f"# {row['title']}\n\n{row['content_text']}\n"
    else:
        content = row["content_text"]
    return {"filename": f"{stem}.{fmt}", "content": content, "format": fmt}


def routes():
    return [
        ("GET", "/api/documents", list_documents),
        ("POST", "/api/documents", import_document),
        ("GET", "/api/documents/{id}", get_document),
        ("DELETE", "/api/documents/{id}", delete_document),
        ("GET", "/api/documents/{id}/export", export_document),
    ]
