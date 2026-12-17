"""Document Intelligence: import, extract text, dedupe, search, export,
and Document Studio office conversion via LibreOffice headless.

Stdlib only. Text formats are taken as-is (HTML/XML/JSON get light text
extraction); .docx paragraph text is read from word/document.xml via
zipfile + ElementTree; .pdf needs the optional ``pypdf`` extra and fails
honestly (400) when it is absent. No OCR: a document with no extractable
text is stored with an explicit ``warning`` instead of silent empty success.

Original uploaded files are NOT retained (only extracted text is stored),
so office conversion takes an uploaded file (filename + content_b64, the
same pattern as import), or an imported document_id whose stored text is
converted — labelled honestly, since original formatting is gone.

Conversion runs only the detected ``soffice`` binary, as an argument list
(never a shell), with a unique throwaway UserInstallation profile per run
so it never clashes with — and never touches — a LibreOffice the user
already has open.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import uuid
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

# --- Document Studio: LibreOffice conversion -------------------------------
OFFICE_EXTS = {"docx", "doc", "odt", "rtf", "odp", "pptx", "ppt",
               "xlsx", "xls", "ods"}
CONVERT_INPUT_EXTS = sorted(OFFICE_EXTS | {"txt", "md", "csv", "html", "htm"})
CONVERT_FORMATS = ("pdf", "txt")
CONVERT_TIMEOUT_SECONDS = 120
TEXT_PREVIEW_CHARS = 2000
LIBREOFFICE_ABSENT_MESSAGE = (
    "LibreOffice was not found on this computer, so office conversion is "
    "unavailable. Install LibreOffice (libreoffice.org) and try again; "
    "nothing was converted."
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


def pypdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
        return True
    except ImportError:
        return False


def _extract_pdf_detailed(data: bytes) -> tuple[str, int, str | None]:
    """Return (text, page_count, warning).

    Per-page text is joined with ``--- Page N ---`` markers. A PDF whose
    pages yield no text at all (scanned/image-only) returns empty text
    with NO_TEXT_WARNING — markers alone never fake content. No OCR.
    """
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
        if getattr(reader, "is_encrypted", False):
            # Try the empty password (common for "protected" exports);
            # a real password is an honest failure, never a bypass attempt.
            try:
                unlocked = reader.decrypt("")
            except Exception:
                unlocked = 0
            if not unlocked:
                raise ApiError(
                    400,
                    "This PDF is password-protected; its text cannot be "
                    "extracted without the password. Nothing was stored.",
                )
        pages = [(page.extract_text() or "") for page in reader.pages]
    except ApiError:
        raise
    except Exception as exc:  # corrupt PDF: honest failure
        raise ApiError(400, f"Could not read this PDF: {exc}")
    if not any(p.strip() for p in pages):
        return "", len(pages), NO_TEXT_WARNING
    text = "\n\n".join(
        f"--- Page {i} ---\n{page.strip()}" for i, page in enumerate(pages, 1)
    ).strip()
    return text, len(pages), None


def _extract_pdf(data: bytes) -> str:
    return _extract_pdf_detailed(data)[0]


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
    page_count = None
    if ext in BINARY_EXTS:
        if not has_b64:
            raise ApiError(400, f".{ext} files must be sent as content_b64 (base64).")
        data = _decode_b64(body)
        if ext == "docx":
            text = _extract_docx(data)
        else:
            text, page_count, warning = _extract_pdf_detailed(data)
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
    status, out = _store_document(req.ctx, title, filename, ext, text, warning)
    if page_count is not None:
        out["page_count"] = page_count
    return status, out


def _store_document(ctx, title, filename, ext, text, warning):
    """Insert extracted text (deduped by content hash). Returns (status, doc)."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    with ctx.write(NAME) as conn:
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


# --------------------------------------------------------------------------
# Document Studio: LibreOffice headless conversion
# --------------------------------------------------------------------------

def _windows_soffice_candidates() -> list[str]:
    if os.name != "nt":
        return []
    roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
             os.environ.get("LOCALAPPDATA")]
    candidates = []
    for root in roots:
        if root:
            candidates.append(
                str(Path(root) / "LibreOffice" / "program" / "soffice.exe"))
    candidates += [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ]
    return candidates


def detect_soffice() -> str | None:
    """Path to the soffice binary, or None. Tests monkeypatch this."""
    found = shutil.which("soffice")
    if found:
        return found
    for candidate in _windows_soffice_candidates():
        if Path(candidate).is_file():
            return candidate
    return None


def libreoffice_status() -> dict:
    path = detect_soffice()
    return {
        "available": bool(path),
        "path": path,
        "message": (
            f"LibreOffice found at {path}; office conversion is available."
            if path else LIBREOFFICE_ABSENT_MESSAGE
        ),
        "convert_formats": list(CONVERT_FORMATS),
        "input_exts": CONVERT_INPUT_EXTS,
        "pypdf_available": pypdf_available(),
        "originals_retained": False,
    }


def convert_status(req):
    return {"libreoffice": libreoffice_status()}


def _run_soffice(soffice: str, input_path: Path, outdir: Path, fmt: str) -> Path:
    """Run soffice headless; verify a non-empty output before success.

    Argument list only (no shell). A unique UserInstallation profile per
    run means a LibreOffice the user already has open is never reused,
    locked against, or touched.
    """
    profile_dir = outdir / ".lo-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    argv = [
        soffice,
        "-env:UserInstallation=" + profile_dir.as_uri(),
        "--headless",
        "--norestore",
        "--convert-to", fmt,
        "--outdir", str(outdir),
        str(input_path),
    ]
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True,
            timeout=CONVERT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise ApiError(
            504,
            f"LibreOffice conversion timed out after "
            f"{CONVERT_TIMEOUT_SECONDS} seconds and was stopped. "
            "No converted file was produced.",
        )
    except OSError as exc:
        raise ApiError(503, f"Could not start LibreOffice ({soffice}): {exc}")
    output = outdir / f"{input_path.stem}.{fmt}"
    if not output.is_file() or output.stat().st_size == 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = detail[-1][:300] if detail else "no output from LibreOffice"
        raise ApiError(
            502,
            f"LibreOffice did not produce a {fmt} file "
            f"(exit code {proc.returncode}: {tail}). Nothing was converted.",
        )
    return output


def convert_document(req):
    """POST /api/documents/convert

    Body: {format: "pdf"|"txt", import_result?: bool,
           filename + content_b64  (uploaded office file), or
           document_id             (convert its stored extracted text)}
    """
    body = req.body
    fmt = str(body.get("format") or "").strip().lower()
    if fmt not in CONVERT_FORMATS:
        raise ApiError(400, "Convert format must be 'pdf' or 'txt'.")
    import_result = body.get("import_result", False)
    if not isinstance(import_result, bool):
        raise ApiError(400, "import_result must be a boolean.")

    soffice = detect_soffice()
    if not soffice:
        raise ApiError(503, LIBREOFFICE_ABSENT_MESSAGE)

    note = None
    document_id = body.get("document_id")
    if document_id is not None and not isinstance(document_id, str):
        raise ApiError(400, "Field 'document_id' must be a string.")
    document_id = (document_id or "").strip() or None

    if document_id:
        row = _get_row(req.ctx, document_id)
        stem = re.sub(r"[^A-Za-z0-9._-]+", "-",
                      Path(row["filename"]).stem).strip("-") or "document"
        input_name = f"{stem}.txt"
        input_bytes = row["content_text"].encode("utf-8")
        source = {"kind": "document", "document_id": document_id,
                  "filename": row["filename"], "title": row["title"]}
        note = ("Original files are not retained, so this converted the "
                "document's stored extracted text; original formatting "
                "is not included. Upload the office file itself to "
                "convert with full formatting.")
    else:
        filename = str(body.get("filename") or "").strip()
        if not filename:
            raise ApiError(
                400, "Provide filename + content_b64, or a document_id.")
        filename = Path(filename.replace("\\", "/")).name
        ext = Path(filename).suffix.lower().lstrip(".")
        if ext not in CONVERT_INPUT_EXTS:
            raise ApiError(
                400,
                f"Unsupported file type '.{ext or '(none)'}' for conversion. "
                "Supported: " + ", ".join("." + e for e in CONVERT_INPUT_EXTS) + ".",
            )
        if ext == fmt:
            raise ApiError(400, f"File is already .{fmt}; nothing to convert.")
        input_name = filename
        input_bytes = _decode_b64(body)
        source = {"kind": "upload", "filename": filename}
        if ext in ("xlsx", "xls", "ods") and fmt == "txt":
            note = ("Spreadsheet-to-text conversion exports the first "
                    "sheet only (LibreOffice behaviour).")

    unique = uuid.uuid4().hex
    outdir = Path(req.ctx.data_dir) / "exports" / unique
    input_dir = outdir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    input_path = input_dir / input_name
    input_path.write_bytes(input_bytes)

    output = _run_soffice(soffice, input_path, outdir, fmt)
    size = output.stat().st_size

    text_preview = None
    converted_text = None
    page_count = None
    if fmt == "txt":
        # utf-8-sig: LibreOffice txt export may prepend a BOM.
        converted_text = output.read_bytes().decode("utf-8-sig", errors="replace")
        text_preview = converted_text[:TEXT_PREVIEW_CHARS]
    elif pypdf_available():
        try:
            converted_text, page_count, _warn = _extract_pdf_detailed(
                output.read_bytes())
            text_preview = converted_text[:TEXT_PREVIEW_CHARS] or None
        except ApiError:
            converted_text = None  # preview is best-effort; file is verified

    imported = None
    import_note = None
    if import_result:
        if fmt == "txt":
            warning = None if converted_text.strip() else NO_TEXT_WARNING
            _status, imported = _store_document(
                req.ctx, Path(output.name).stem, output.name, "txt",
                converted_text, warning)
        elif converted_text is not None:
            warning = None if converted_text.strip() else NO_TEXT_WARNING
            _status, imported = _store_document(
                req.ctx, Path(output.name).stem, output.name, "pdf",
                converted_text, warning)
            imported["page_count"] = page_count
        else:
            import_note = (
                "Converted PDF was saved, but its text was not imported: "
                "PDF text extraction needs the optional 'pypdf' extra, "
                "which is not installed.")

    return {
        "converted": True,
        "format": fmt,
        "source": source,
        "output": {"filename": output.name, "path": str(output),
                   "size_bytes": size},
        "text_preview": text_preview,
        "page_count": page_count,
        "imported": imported,
        "import_note": import_note,
        "note": note,
        "libreoffice_path": soffice,
    }


def routes():
    return [
        ("GET", "/api/documents", list_documents),
        ("POST", "/api/documents", import_document),
        # Conversion routes precede {id} so "convert" is never read as an id.
        ("GET", "/api/documents/convert/status", convert_status),
        ("POST", "/api/documents/convert", convert_document),
        ("GET", "/api/documents/{id}", get_document),
        ("DELETE", "/api/documents/{id}", delete_document),
        ("GET", "/api/documents/{id}/export", export_document),
    ]
