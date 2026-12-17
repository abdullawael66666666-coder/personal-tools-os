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
import struct
import subprocess
import uuid
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape as _xml_escape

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

# --------------------------------------------------------------------------
# Universal Document Studio: conversion matrix + wider conversions
#
# The matrix is generated from the same _conversion_plan() the endpoint
# enforces, so what the UI claims is what the server will actually do.
# LibreOffice only converts within a component family (Writer/Impress/
# Calc): docx->pptx and pptx->docx have no export filter and are listed
# as unavailable rather than attempted and failed. No conversion claims
# 100% fidelity.
# --------------------------------------------------------------------------

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "bmp"}
_WRITER_SRC = {"docx", "doc", "odt", "rtf", "txt", "md", "html", "htm"}
_WRITER_DST = {"pdf", "txt", "docx", "odt", "rtf", "html"}
_IMPRESS_SRC = {"pptx", "ppt", "odp"}
_IMPRESS_DST = {"pdf", "pptx", "odp", "txt"}
_CALC_SRC = {"xlsx", "xls", "ods", "csv"}
_CALC_DST = {"pdf", "xlsx", "ods", "csv", "txt"}
_SOFFICE_FIDELITY = ("Usually close, but fonts, layout and pagination can "
                     "shift; check the result. Never 100% guaranteed.")
PDFTOPPM_ABSENT_MESSAGE = (
    "pdftoppm (Poppler) was not found on this computer, so PDF-to-image "
    "conversion is unavailable. Install Poppler and try again; "
    "nothing was converted.")
MAX_CONVERT_BYTES = 25 * 1024 * 1024
MAX_PDF_IMAGE_PAGES = 100

DOCX_PRESETS = {
    "standard": {
        "label": "Standard", "font": "Calibri", "font_pt": 11,
        "margin_twips": 1440, "line_spacing": 276, "space_after_twips": 160,
        "description": "11 pt Calibri, 2.54 cm margins, 1.15 line spacing.",
    },
    "academic": {
        "label": "Academic", "font": "Times New Roman", "font_pt": 12,
        "margin_twips": 1440, "line_spacing": 360, "space_after_twips": 120,
        "description": "12 pt Times New Roman, 2.54 cm margins, "
                       "1.5 line spacing.",
    },
    "compact": {
        "label": "Compact", "font": "Calibri", "font_pt": 10.5,
        "margin_twips": 720, "line_spacing": 240, "space_after_twips": 80,
        "description": "10.5 pt Calibri, 1.27 cm margins, single spacing "
                       "— fits more per page.",
    },
    "large-print": {
        "label": "Large print", "font": "Arial", "font_pt": 18,
        "margin_twips": 1134, "line_spacing": 384, "space_after_twips": 200,
        "description": "18 pt Arial, 2 cm margins, 1.6 line spacing — "
                       "easier to read.",
    },
}


def detect_pdftoppm() -> str | None:
    """Path to pdftoppm (Poppler), or None. Tests monkeypatch this."""
    return shutil.which("pdftoppm")


def _plan(available, kind, method, fidelity, reason=None, status=400):
    return {"available": available, "kind": kind, "method": method,
            "fidelity": fidelity, "reason": reason,
            "unavailable_status": status}


def _conversion_plan(src: str, dst: str) -> dict:
    """Single source of truth for matrix display AND endpoint enforcement."""
    src = (src or "").lower().lstrip(".")
    dst = (dst or "").lower().lstrip(".")
    if src == "jpeg":
        src = "jpg"
    if dst == "jpeg":
        dst = "jpg"
    if not src or not dst:
        return _plan(False, None, None, None,
                     "Both a source and a target format are required.")
    if src == dst and not (src == "docx"):
        return _plan(False, None, None, None,
                     f"File is already .{dst}; nothing to convert.")
    # Images -> PDF, stdlib (JPEG embedded directly, PNG decoded locally).
    if src in ("jpg", "png") and dst == "pdf":
        return _plan(True, "stdlib-images", "Built-in (no external tool)",
                     "Image pixels are embedded unchanged, one image per "
                     "page. Interlaced or palette PNGs with unusual bit "
                     "depths may be rejected with an explanation.")
    if src == "pdf" and dst in ("png", "jpg"):
        if detect_pdftoppm():
            return _plan(True, "pdftoppm", "pdftoppm (Poppler)",
                         "Pages are rendered as images at the chosen DPI "
                         f"(first {MAX_PDF_IMAGE_PAGES} pages); text is "
                         "no longer selectable.")
        return _plan(False, "pdftoppm", "pdftoppm (Poppler)", None,
                     PDFTOPPM_ABSENT_MESSAGE, status=503)
    if src == "pdf" and dst == "txt":
        if pypdf_available():
            return _plan(True, "pypdf-text", "pypdf text extraction",
                         "Extracted text only, with page markers; layout, "
                         "tables and images are lost. No OCR for scanned "
                         "pages.")
        return _plan(False, "pypdf-text", "pypdf text extraction", None,
                     "PDF text extraction needs the optional 'pypdf' "
                     "extra: pip install \"personal-tools-os[pdf]\".",
                     status=503)
    # Text / docx -> formatted docx via built-in preset generator.
    if dst == "docx" and src in ("txt", "md", "docx"):
        note = ("Plain text is laid out with the chosen formatting preset; "
                "Markdown markup is kept as literal text.")
        if src == "docx":
            note = ("Reformats the document's extracted text with the "
                    "chosen preset; original formatting, images and "
                    "tables are NOT carried over.")
        return _plan(True, "stdlib-docx",
                     "Built-in docx generator (formatting preset)", note)
    # LibreOffice, within one component family only.
    families = ((_WRITER_SRC, _WRITER_DST), (_IMPRESS_SRC, _IMPRESS_DST),
                (_CALC_SRC, _CALC_DST))
    if any(src in s and dst in d for s, d in families):
        if detect_soffice():
            fidelity = _SOFFICE_FIDELITY
            if src in _CALC_SRC and dst == "txt":
                fidelity = ("First sheet only (LibreOffice behaviour). "
                            + _SOFFICE_FIDELITY)
            return _plan(True, "soffice", "LibreOffice (soffice)", fidelity)
        return _plan(False, "soffice", "LibreOffice (soffice)", None,
                     LIBREOFFICE_ABSENT_MESSAGE, status=503)
    if src in IMAGE_EXTS and dst == "pdf":
        if detect_soffice():
            return _plan(True, "soffice", "LibreOffice (soffice)",
                         _SOFFICE_FIDELITY)
        return _plan(False, "soffice", "LibreOffice (soffice)", None,
                     LIBREOFFICE_ABSENT_MESSAGE, status=503)
    return _plan(
        False, None, None, None,
        f"Converting .{src} to .{dst} is not supported: LibreOffice has "
        "no export filter across document families (for example "
        "Word <-> PowerPoint), and no other local tool here does it. "
        "Converting to PDF for sharing usually works instead.")


_MATRIX_PAIRS = [
    ("docx", "pdf"), ("docx", "txt"), ("docx", "odt"), ("docx", "rtf"),
    ("docx", "docx"), ("odt", "docx"), ("odt", "pdf"), ("rtf", "pdf"),
    ("rtf", "docx"), ("txt", "pdf"), ("txt", "docx"), ("md", "pdf"),
    ("md", "docx"), ("html", "pdf"), ("html", "docx"),
    ("pptx", "pdf"), ("pptx", "odp"), ("pptx", "txt"), ("odp", "pptx"),
    ("xlsx", "pdf"), ("xlsx", "csv"), ("xlsx", "ods"), ("xlsx", "txt"),
    ("ods", "xlsx"), ("csv", "xlsx"), ("csv", "pdf"),
    ("jpg", "pdf"), ("png", "pdf"), ("gif", "pdf"),
    ("pdf", "png"), ("pdf", "jpg"), ("pdf", "txt"),
    ("docx", "pptx"), ("pptx", "docx"), ("pdf", "docx"),
    ("docx", "xlsx"), ("xlsx", "docx"),
]


def conversion_matrix() -> dict:
    entries = []
    for src, dst in _MATRIX_PAIRS:
        plan = _conversion_plan(src, dst)
        entries.append({
            "from": src, "to": dst, "available": plan["available"],
            "method": plan["method"], "fidelity": plan["fidelity"],
            "reason": plan["reason"],
        })
    pdftoppm = detect_pdftoppm()
    return {
        "conversions": entries,
        "libreoffice": libreoffice_status(),
        "pdftoppm": {"available": bool(pdftoppm), "path": pdftoppm,
                     "message": (f"pdftoppm found at {pdftoppm}."
                                 if pdftoppm else PDFTOPPM_ABSENT_MESSAGE)},
        "pypdf_available": pypdf_available(),
        "presets": [{"name": name, **preset}
                    for name, preset in DOCX_PRESETS.items()],
        "note": ("Availability reflects tools actually found on this "
                 "computer right now. No conversion is 100% faithful — "
                 "always check the output. Originals are never modified."),
    }


def convert_matrix(req):
    return conversion_matrix()


# --- docx generation with formatting presets (stdlib zip + XML) -----------

def _validate_preset(name) -> str:
    preset = str(name or "standard").strip().lower()
    if preset not in DOCX_PRESETS:
        raise ApiError(400, "Unknown formatting preset "
                            f"'{preset}'. Available: "
                            + ", ".join(sorted(DOCX_PRESETS)) + ".")
    return preset


def generate_docx_bytes(text: str, title: str, preset_name: str) -> bytes:
    preset = DOCX_PRESETS[_validate_preset(preset_name)]
    half_points = int(round(preset["font_pt"] * 2))

    def paragraph(content, size_hp, bold=False):
        runs = ""
        for j, line in enumerate(content.split("\n")):
            if j:
                runs += "<w:r><w:br/></w:r>"
            if line:
                runs += (
                    "<w:r><w:rPr>"
                    f"<w:rFonts w:ascii=\"{preset['font']}\" "
                    f"w:hAnsi=\"{preset['font']}\"/>"
                    + ("<w:b/>" if bold else "")
                    + f"<w:sz w:val=\"{size_hp}\"/></w:rPr>"
                    f"<w:t xml:space=\"preserve\">{_xml_escape(line)}</w:t>"
                    "</w:r>")
        return (
            "<w:p><w:pPr><w:spacing "
            f"w:after=\"{preset['space_after_twips']}\" "
            f"w:line=\"{preset['line_spacing']}\" w:lineRule=\"auto\"/>"
            f"</w:pPr>{runs}</w:p>")

    body = ""
    if title:
        body += paragraph(title, half_points + 8, bold=True)
    for block in re.split(r"\n\s*\n", text.strip()):
        if block.strip():
            body += paragraph(block.strip("\n"), half_points)
    if not body:
        body = paragraph("", half_points)
    margin = preset["margin_twips"]
    document_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<w:document xmlns:w=\"http://schemas.openxmlformats.org/"
        "wordprocessingml/2006/main\"><w:body>"
        + body
        + "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/>"
        f"<w:pgMar w:top=\"{margin}\" w:right=\"{margin}\" "
        f"w:bottom=\"{margin}\" w:left=\"{margin}\"/>"
        "</w:sectPr></w:body></w:document>")
    content_types = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/"
        "content-types\"><Default Extension=\"rels\" ContentType="
        "\"application/vnd.openxmlformats-package.relationships+xml\"/>"
        "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        "<Override PartName=\"/word/document.xml\" ContentType="
        "\"application/vnd.openxmlformats-officedocument."
        "wordprocessingml.document.main+xml\"/></Types>")
    rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/"
        "package/2006/relationships\"><Relationship Id=\"rId1\" Type="
        "\"http://schemas.openxmlformats.org/officeDocument/2006/"
        "relationships/officeDocument\" Target=\"word/document.xml\"/>"
        "</Relationships>")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document_xml)
    return buffer.getvalue()


# --- images -> PDF (stdlib: JPEG embed, PNG decode) ------------------------

def _jpeg_info(data: bytes):
    if not data.startswith(b"\xff\xd8"):
        raise ApiError(400, "File does not look like a JPEG image.")
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            raise ApiError(400, "Corrupt JPEG (bad marker).")
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[pos + 5:pos + 9])
            components = data[pos + 9]
            return width, height, components
        if marker == 0xDA:
            break
        pos += 2 + length
    raise ApiError(400, "Could not read JPEG dimensions (no frame header).")


def _png_decode(data: bytes):
    """Decode a non-interlaced 8/16-bit PNG.

    Returns (width, height, colorspace, raw_samples, alpha_or_None) with
    8-bit samples. Unsupported variants raise an honest 400.
    """
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ApiError(400, "File does not look like a PNG image.")
    pos, idat, palette, trns = 8, bytearray(), None, None
    width = height = bit_depth = color_type = interlace = None
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            (width, height, bit_depth, color_type, _comp, _filt,
             interlace) = struct.unpack(">IIBBBBB", chunk[:13])
        elif kind == b"PLTE":
            palette = chunk
        elif kind == b"tRNS":
            trns = chunk
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
        pos += 12 + length
    if width is None:
        raise ApiError(400, "Corrupt PNG (no IHDR).")
    if interlace:
        raise ApiError(
            400, "Interlaced (Adam7) PNGs are not supported by the "
                 "built-in converter. Re-save it as a non-interlaced PNG "
                 "or JPEG, or convert via LibreOffice if installed.")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None or bit_depth not in (8, 16):
        raise ApiError(
            400, f"PNG color type {color_type} / bit depth {bit_depth} "
                 "is not supported by the built-in converter (8/16-bit "
                 "gray, RGB, palette or RGBA only).")
    if width * height > 60_000_000:
        raise ApiError(413, "Image is too large (60 megapixel limit).")
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error:
        raise ApiError(400, "Corrupt PNG (image data will not decompress).")
    bytes_per_sample = bit_depth // 8
    bpp = channels * bytes_per_sample
    stride = width * bpp
    if len(raw) < height * (stride + 1):
        raise ApiError(400, "Corrupt PNG (truncated image data).")
    rows, prev, offset = [], bytearray(stride), 0
    for _y in range(height):
        ftype = raw[offset]
        line = bytearray(raw[offset + 1:offset + 1 + stride])
        offset += stride + 1
        if ftype == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + (left + prev[i]) // 2) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 0xFF
        elif ftype != 0:
            raise ApiError(400, "Corrupt PNG (unknown row filter).")
        rows.append(bytes(line))
        prev = line
    # Reduce to 8-bit samples (high byte for 16-bit).
    if bytes_per_sample == 2:
        rows = [row[0::2] for row in rows]
    samples = b"".join(rows)
    if color_type == 0:
        return width, height, "DeviceGray", samples, None
    if color_type == 2:
        return width, height, "DeviceRGB", samples, None
    if color_type == 3:
        if not palette:
            raise ApiError(400, "Palette PNG without a palette chunk.")
        rgb = bytearray(width * height * 3)
        alpha = bytearray(width * height) if trns else None
        for i, index in enumerate(samples):
            base = index * 3
            if base + 2 >= len(palette):
                raise ApiError(400, "Corrupt PNG (palette index).")
            rgb[i * 3:i * 3 + 3] = palette[base:base + 3]
            if alpha is not None:
                alpha[i] = trns[index] if index < len(trns) else 255
        return width, height, "DeviceRGB", bytes(rgb), (
            bytes(alpha) if alpha is not None else None)
    # Gray+alpha / RGBA: split the alpha channel into an SMask.
    color_channels = channels - 1
    color = bytearray(width * height * color_channels)
    alpha = bytearray(width * height)
    for i in range(width * height):
        src = i * channels
        color[i * color_channels:(i + 1) * color_channels] = \
            samples[src:src + color_channels]
        alpha[i] = samples[src + color_channels]
    space = "DeviceGray" if color_channels == 1 else "DeviceRGB"
    return width, height, space, bytes(color), bytes(alpha)


def images_to_pdf_bytes(images) -> bytes:
    """images: list of (filename, data). One image per page, stdlib only."""
    if not images:
        raise ApiError(400, "Provide at least one image.")
    objects: list[bytes] = []  # 1-based object bodies

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    page_ids = []
    # Reserve 1 = catalog, 2 = pages; fill in after pages are built.
    add(b"")
    add(b"")
    for filename, data in images:
        ext = Path(filename).suffix.lower().lstrip(".")
        smask_id = None
        if ext in ("jpg", "jpeg"):
            width, height, components = _jpeg_info(data)
            space = {1: "DeviceGray", 3: "DeviceRGB",
                     4: "DeviceCMYK"}.get(components)
            if space is None:
                raise ApiError(400, f"'{filename}': unsupported JPEG "
                                    f"component count {components}.")
            stream, filt = data, "/DCTDecode"
            decode = " /Decode [1 0 1 0 1 0 1 0]" if components == 4 else ""
        elif ext == "png":
            width, height, space, samples, alpha = _png_decode(data)
            stream, filt, decode = zlib.compress(samples), "/FlateDecode", ""
            if alpha is not None:
                alpha_stream = zlib.compress(alpha)
                smask_id = add(
                    f"<< /Type /XObject /Subtype /Image /Width {width} "
                    f"/Height {height} /ColorSpace /DeviceGray "
                    f"/BitsPerComponent 8 /Filter /FlateDecode "
                    f"/Length {len(alpha_stream)} >>\nstream\n".encode()
                    + alpha_stream + b"\nendstream")
        else:
            raise ApiError(400, f"'{filename}': built-in image-to-PDF "
                                "supports .jpg and .png only.")
        smask = f" /SMask {smask_id} 0 R" if smask_id else ""
        image_id = add(
            f"<< /Type /XObject /Subtype /Image /Width {width} "
            f"/Height {height} /ColorSpace /{space} /BitsPerComponent 8 "
            f"/Filter {filt}{decode}{smask} /Length {len(stream)} >>\n"
            "stream\n".encode() + stream + b"\nendstream")
        scale = min(1.0, 1440.0 / max(width, height))
        page_w, page_h = round(width * scale, 2), round(height * scale, 2)
        content = f"q {page_w} 0 0 {page_h} 0 0 cm /Im0 Do Q".encode()
        content_id = add(f"<< /Length {len(content)} >>\nstream\n".encode()
                         + content + b"\nendstream")
        page_id = add(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w} "
            f"{page_h}] /Resources << /XObject << /Im0 {image_id} 0 R >> "
            f">> /Contents {content_id} 0 R >>".encode())
        page_ids.append(page_id)
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)


# --- universal conversion endpoint -----------------------------------------

def _decode_b64_capped(obj, label="file") -> tuple[str, bytes]:
    if not isinstance(obj, dict):
        raise ApiError(400, f"Field '{label}' must be an object with "
                            "filename and content_b64.")
    filename = Path(str(obj.get("filename") or "")
                    .replace("\\", "/")).name
    if not filename:
        raise ApiError(400, f"Missing filename for {label}.")
    raw = obj.get("content_b64")
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError(400, f"Missing content_b64 for '{filename}'.")
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, f"content_b64 for '{filename}' is not valid "
                            "base64.")
    if len(data) > MAX_CONVERT_BYTES:
        raise ApiError(413, f"'{filename}' is too large "
                            f"({MAX_CONVERT_BYTES // (1024 * 1024)} MB limit).")
    if not data:
        raise ApiError(400, f"'{filename}' is empty.")
    return filename, data


def _save_export(ctx, filename: str, data: bytes) -> dict:
    outdir = Path(ctx.data_dir) / "exports" / uuid.uuid4().hex
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / filename
    path.write_bytes(data)
    return {"filename": filename, "name": filename,
            "size_bytes": len(data), "size": len(data), "path": str(path)}


def _stem_of(filename: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-",
                  Path(filename).stem).strip("-.") or "document"


def _convert_via_soffice(ctx, filename, data, dst):
    soffice = detect_soffice()
    if not soffice:
        raise ApiError(503, LIBREOFFICE_ABSENT_MESSAGE)
    outdir = Path(ctx.data_dir) / "exports" / uuid.uuid4().hex
    input_dir = outdir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    input_path = input_dir / filename
    input_path.write_bytes(data)
    output = _run_soffice(soffice, input_path, outdir, dst)
    return {"filename": output.name, "name": output.name,
            "size_bytes": output.stat().st_size,
            "size": output.stat().st_size, "path": str(output)}


def _convert_pdf_to_images(ctx, filename, data, dst, body):
    exe = detect_pdftoppm()
    if not exe:
        raise ApiError(503, PDFTOPPM_ABSENT_MESSAGE)
    dpi = body.get("dpi", 150)
    if isinstance(dpi, bool) or not isinstance(dpi, int) \
            or not 36 <= dpi <= 300:
        raise ApiError(400, "Field 'dpi' must be an integer between "
                            "36 and 300.")
    password = body.get("password")
    if password is not None and not isinstance(password, str):
        raise ApiError(400, "Field 'password' must be a string.")
    outdir = Path(ctx.data_dir) / "exports" / uuid.uuid4().hex
    outdir.mkdir(parents=True, exist_ok=True)
    input_path = outdir / "input.pdf"
    input_path.write_bytes(data)
    prefix = outdir / _stem_of(filename)
    argv = [exe, "-png" if dst == "png" else "-jpeg", "-r", str(dpi),
            "-l", str(MAX_PDF_IMAGE_PAGES)]
    if password:
        argv += ["-upw", password]
    argv += [str(input_path), str(prefix)]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=CONVERT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ApiError(504, "pdftoppm timed out and was stopped; "
                            "no images were produced.")
    except OSError as exc:
        raise ApiError(503, f"Could not start pdftoppm ({exe}): {exc}")
    suffix = ".png" if dst == "png" else ".jpg"
    produced = sorted(p for p in outdir.glob(_stem_of(filename) + "-*")
                      if p.suffix.lower() == suffix and p.stat().st_size > 0)
    if not produced:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = detail[-1][:300] if detail else "no output from pdftoppm"
        raise ApiError(502, f"pdftoppm did not produce any {dst} images "
                            f"(exit code {proc.returncode}: {tail}). "
                            "If the PDF is password-protected, provide "
                            "'password'. Nothing was converted.")
    outputs = [{"filename": p.name, "name": p.name,
                "size_bytes": p.stat().st_size, "size": p.stat().st_size,
                "path": str(p)} for p in produced]
    note = None
    if len(outputs) >= MAX_PDF_IMAGE_PAGES:
        note = (f"Capped at the first {MAX_PDF_IMAGE_PAGES} pages; the "
                "PDF may have more.")
    return outputs, note


def universal_convert(req):
    """POST /api/documents/conversions

    Body: {target_format (or to/format), preset?, dpi?, password?,
           filename + content_b64 | files: [...] (images -> pdf) |
           document_id}
    """
    body = req.body
    dst = str(body.get("target_format") or body.get("to")
              or body.get("format") or "").strip().lower().lstrip(".")
    if not dst:
        raise ApiError(400, "Missing required field: target_format")
    if dst == "jpeg":
        dst = "jpg"
    preset = _validate_preset(body.get("preset")) \
        if body.get("preset") is not None else "standard"
    note = None
    page_count = None

    # Multiple images -> one PDF.
    if isinstance(body.get("files"), list):
        if dst != "pdf":
            raise ApiError(400, "Multiple files can only be combined "
                                "into a PDF (target_format 'pdf').")
        if not body["files"] or len(body["files"]) > 50:
            raise ApiError(400, "Provide between 1 and 50 image files.")
        images = [_decode_b64_capped(item) for item in body["files"]]
        for filename, _data in images:
            ext = Path(filename).suffix.lower().lstrip(".")
            plan = _conversion_plan(ext, "pdf")
            if not plan["available"] or plan["kind"] != "stdlib-images":
                raise ApiError(
                    plan["unavailable_status"],
                    f"'{filename}': " + (plan["reason"] or
                    "built-in image-to-PDF supports .jpg and .png; "
                    "convert other image types one at a time."))
        output = _save_export(req.ctx, "images.pdf",
                              images_to_pdf_bytes(images))
        return {"converted": True, "format": "pdf",
                "source": {"kind": "images",
                           "filenames": [n for n, _ in images]},
                "output": output, "outputs": [output],
                "method": "Built-in (no external tool)",
                "fidelity": _conversion_plan("jpg", "pdf")["fidelity"],
                "note": f"{len(images)} image(s), one per page.",
                "page_count": len(images)}

    document_id = body.get("document_id")
    if document_id is not None and not isinstance(document_id, str):
        raise ApiError(400, "Field 'document_id' must be a string.")
    document_id = (document_id or "").strip() or None
    if document_id:
        row = _get_row(req.ctx, document_id)
        filename = row["filename"]
        text = row["content_text"]
        source = {"kind": "document", "document_id": document_id,
                  "filename": filename, "title": row["title"]}
        note = ("Original files are not retained, so this converted the "
                "document's stored extracted text; original formatting "
                "is not included.")
        if dst == "docx":
            output = _save_export(
                req.ctx, f"{_stem_of(filename)}.docx",
                generate_docx_bytes(text, row["title"], preset))
            return {"converted": True, "format": dst, "source": source,
                    "output": output, "outputs": [output],
                    "method": "Built-in docx generator (formatting preset)",
                    "fidelity": _conversion_plan("txt", "docx")["fidelity"],
                    "preset": preset, "note": note, "page_count": None}
        if dst == "txt":
            output = _save_export(req.ctx, f"{_stem_of(filename)}.txt",
                                  text.encode("utf-8"))
            return {"converted": True, "format": dst, "source": source,
                    "output": output, "outputs": [output],
                    "method": "Stored extracted text",
                    "fidelity": "The stored extracted text, unchanged.",
                    "note": note, "page_count": None}
        if dst == "pdf":
            plan = _conversion_plan("txt", "pdf")
            if not plan["available"]:
                raise ApiError(plan["unavailable_status"], plan["reason"])
            output = _convert_via_soffice(
                req.ctx, f"{_stem_of(filename)}.txt",
                text.encode("utf-8"), "pdf")
            return {"converted": True, "format": dst, "source": source,
                    "output": output, "outputs": [output],
                    "method": plan["method"], "fidelity": plan["fidelity"],
                    "note": note, "page_count": None}
        raise ApiError(400, f"An imported document can be converted to "
                            f"docx, txt or pdf, not .{dst}. Upload the "
                            "original file for other conversions.")

    filename, data = _decode_b64_capped(body)
    src = Path(filename).suffix.lower().lstrip(".")
    plan = _conversion_plan(src, dst)
    if not plan["available"]:
        raise ApiError(plan["unavailable_status"],
                       plan["reason"] or "Conversion unavailable.")
    outputs = []
    if plan["kind"] == "stdlib-images":
        outputs = [_save_export(req.ctx, f"{_stem_of(filename)}.pdf",
                                images_to_pdf_bytes([(filename, data)]))]
        page_count = 1
    elif plan["kind"] == "pdftoppm":
        outputs, note = _convert_pdf_to_images(req.ctx, filename, data,
                                               dst, body)
        page_count = len(outputs)
    elif plan["kind"] == "pypdf-text":
        text, page_count, warning = _extract_pdf_detailed(data)
        outputs = [_save_export(req.ctx, f"{_stem_of(filename)}.txt",
                                text.encode("utf-8"))]
        note = warning
    elif plan["kind"] == "stdlib-docx":
        if src == "docx":
            text = _extract_docx(data)
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                raise ApiError(400, f"'{filename}' is not valid UTF-8 text.")
        outputs = [_save_export(
            req.ctx, f"{_stem_of(filename)}.docx",
            generate_docx_bytes(text, Path(filename).stem, preset))]
    elif plan["kind"] == "soffice":
        outputs = [_convert_via_soffice(req.ctx, filename, data, dst)]
        if src in _CALC_SRC and dst == "txt":
            note = ("Spreadsheet-to-text conversion exports the first "
                    "sheet only (LibreOffice behaviour).")
    else:  # pragma: no cover - plan kinds are exhaustive above
        raise ApiError(400, "Conversion unavailable.")
    return {"converted": True, "format": dst,
            "source": {"kind": "upload", "filename": filename},
            "output": outputs[0] if outputs else None, "outputs": outputs,
            "method": plan["method"], "fidelity": plan["fidelity"],
            "preset": preset if plan["kind"] == "stdlib-docx" else None,
            "note": note, "page_count": page_count}


def routes():
    return [
        ("GET", "/api/documents", list_documents),
        ("POST", "/api/documents", import_document),
        # Conversion routes precede {id} so "convert" is never read as an id.
        ("GET", "/api/documents/convert/status", convert_status),
        ("POST", "/api/documents/convert", convert_document),
        ("GET", "/api/documents/conversions/matrix", convert_matrix),
        ("POST", "/api/documents/conversions", universal_convert),
        ("GET", "/api/documents/{id}", get_document),
        ("DELETE", "/api/documents/{id}", delete_document),
        ("GET", "/api/documents/{id}/export", export_document),
    ]
