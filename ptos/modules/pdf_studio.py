"""PDF Studio: merge/split/edit/extract/encrypt/compress PDFs locally.

Uses the optional ``pypdf`` extra (``pip install "personal-tools-os[pdf]"``).
Without it every operation fails honestly with 503 and the install
instruction — nothing is faked. Files arrive as filename + content_b64
(the same pattern as documents import), originals are never modified,
and every output is a new file under ``<data_dir>/exports/<unique>/``.
No OCR: pages with no extractable text are reported as such.
Passwords are used in-memory only: never stored, logged or echoed.
"""
from __future__ import annotations

import base64
import binascii
import io
import re
import uuid
from pathlib import Path

from ..core import ApiError

NAME = "pdf_studio"

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_FILES = 20          # merge / batch cap (low-RAM workstation)
MAX_IMAGES = 200
INSTALL_HINT = (
    "PDF Studio needs the optional 'pypdf' extra, which is not installed. "
    "Install it with: pip install \"personal-tools-os[pdf]\" "
    "(or pip install pypdf), then restart the app. Nothing was processed."
)
OPERATIONS = [
    "info", "merge", "split", "extract_pages", "delete_pages", "reorder",
    "rotate", "extract_text", "extract_images", "encrypt", "decrypt",
    "compress", "batch",
]
BATCH_OPERATIONS = ["info", "extract_text", "rotate", "encrypt", "decrypt",
                    "compress"]

# Tests monkeypatch this to simulate a missing pypdf install.
FORCE_PYPDF_MISSING = False


def init(ctx):
    (Path(ctx.data_dir) / "exports").mkdir(parents=True, exist_ok=True)


def _pypdf():
    """Return the pypdf module or raise 503 with the install hint."""
    if FORCE_PYPDF_MISSING:
        raise ApiError(503, INSTALL_HINT)
    try:
        import pypdf
    except ImportError:
        raise ApiError(503, INSTALL_HINT)
    return pypdf


def pypdf_status() -> dict:
    try:
        module = _pypdf()
    except ApiError:
        return {"available": False, "version": None, "message": INSTALL_HINT}
    return {
        "available": True,
        "version": getattr(module, "__version__", "unknown"),
        "message": f"pypdf {getattr(module, '__version__', '')} is available.",
    }


def status(req):
    info = pypdf_status()
    return {
        "pypdf": info,
        "available": info["available"],
        "version": info["version"],
        "operations": OPERATIONS,
        "batch_operations": BATCH_OPERATIONS,
        "max_file_bytes": MAX_FILE_BYTES,
        "max_files": MAX_FILES,
        "install_hint": INSTALL_HINT,
        "originals_modified": False,
        "ocr": False,
        "note": ("Outputs are new files under exports/; originals are never "
                 "modified. No OCR: scanned pages report no text."),
    }


# --------------------------------------------------------------------------
# Input helpers
# --------------------------------------------------------------------------

def _body(req) -> dict:
    if not isinstance(req.body, dict):
        raise ApiError(400, "Request body must be a JSON object.")
    return req.body


def _decode_file(obj, label="file") -> tuple[str, bytes]:
    if not isinstance(obj, dict):
        raise ApiError(400, f"Field '{label}' must be an object with "
                            "filename and content_b64.")
    filename = Path(str(obj.get("filename") or "").replace("\\", "/")).name
    if not filename:
        raise ApiError(400, f"Missing filename for {label}.")
    if Path(filename).suffix.lower() != ".pdf":
        raise ApiError(400, f"'{filename}' is not a .pdf file.")
    raw = obj.get("content_b64")
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError(400, f"Missing content_b64 for '{filename}'.")
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, f"content_b64 for '{filename}' is not valid base64.")
    if len(data) > MAX_FILE_BYTES:
        raise ApiError(
            413, f"'{filename}' is too large "
                 f"({len(data):,} bytes; {MAX_FILE_BYTES // (1024 * 1024)} MB limit).")
    if not data:
        raise ApiError(400, f"'{filename}' is empty.")
    if b"%PDF-" not in data[:1024]:
        raise ApiError(400, f"'{filename}' does not look like a PDF "
                            "(no %PDF- header).")
    return filename, data


def _single(body) -> tuple[str, bytes]:
    """Accept {filename, content_b64} or {file: {...}}."""
    if isinstance(body.get("file"), dict):
        return _decode_file(body["file"])
    return _decode_file(body)


def _file_list(body, minimum=1) -> list[dict]:
    files = body.get("files")
    if not isinstance(files, list) or len(files) < minimum:
        raise ApiError(400, f"Provide 'files' as a list of at least "
                            f"{minimum} file(s) with filename + content_b64.")
    if len(files) > MAX_FILES:
        raise ApiError(400, f"Too many files ({len(files)}; max {MAX_FILES}).")
    return files


def _password(body, field="password", required=False):
    value = body.get(field)
    if value is None or value == "":
        if required:
            raise ApiError(400, f"Missing required field: {field}")
        return None
    if not isinstance(value, str):
        raise ApiError(400, f"Field '{field}' must be a string.")
    return value


def _reader(data: bytes, filename: str, password=None):
    pypdf = _pypdf()
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise ApiError(400, f"Could not read '{filename}' as a PDF: {exc}")
    encrypted = bool(getattr(reader, "is_encrypted", False))
    if encrypted:
        try:
            result = reader.decrypt(password or "")
        except Exception:
            result = 0
        if not int(result or 0):
            raise ApiError(
                400,
                f"'{filename}' is password-protected and the "
                + ("supplied password did not unlock it."
                   if password else
                   "no password was supplied. Provide 'password'."))
    return reader, encrypted


def _page_count(reader, filename) -> int:
    try:
        count = len(reader.pages)
    except Exception as exc:
        raise ApiError(400, f"Could not read pages of '{filename}': {exc}")
    if count == 0:
        raise ApiError(400, f"'{filename}' has no pages.")
    return count


# --------------------------------------------------------------------------
# Page-spec parsing (1-based, strict, problems listed)
# --------------------------------------------------------------------------

def _parse_spec_parts(spec, page_count, field="pages"):
    """Return list of (label, [0-based indices]) per comma-separated part."""
    if isinstance(spec, (list, tuple)):
        if not spec:
            raise ApiError(400, f"Field '{field}' is empty; give page numbers "
                                f"between 1 and {page_count}.")
        problems, parts = [], []
        for item in spec:
            if isinstance(item, bool) or not isinstance(item, int):
                problems.append(f"'{item}' is not a page number")
            elif not 1 <= item <= page_count:
                problems.append(f"page {item} is out of range "
                                f"(document has {page_count} page(s))")
            else:
                parts.append((str(item), [item - 1]))
        if problems:
            raise ApiError(400, f"Invalid {field}: " + "; ".join(problems) + ".")
        return parts
    if not isinstance(spec, str) or not spec.strip():
        raise ApiError(400, f"Field '{field}' is required: page numbers like "
                            f"\"1-3,5\" (document has {page_count} page(s)).")
    problems, parts = [], []
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            problems.append("empty entry between commas")
            continue
        match = re.fullmatch(r"(\d+)\s*(?:-\s*(\d+))?", chunk)
        if not match:
            problems.append(f"'{chunk}' is not a page number or range")
            continue
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else start
        if start > end:
            problems.append(f"range '{chunk}' goes backwards")
            continue
        bad = [n for n in (start, end) if not 1 <= n <= page_count]
        if bad:
            problems.append(
                f"'{chunk}' is out of range (document has "
                f"{page_count} page(s))")
            continue
        parts.append((chunk.replace(" ", ""),
                      list(range(start - 1, end))))
    if problems:
        raise ApiError(400, f"Invalid {field}: " + "; ".join(problems) + ".")
    if not parts:
        raise ApiError(400, f"Field '{field}' selected no pages.")
    return parts


def parse_pages(spec, page_count, field="pages", allow_duplicates=False):
    """Flat 0-based index list from a spec like "1-3,5" or [1, 3]."""
    indices = [i for _label, part in _parse_spec_parts(spec, page_count, field)
               for i in part]
    if not allow_duplicates:
        seen, dupes = set(), []
        for i in indices:
            if i in seen and i + 1 not in dupes:
                dupes.append(i + 1)
            seen.add(i)
        if dupes:
            raise ApiError(
                400, f"Invalid {field}: page(s) "
                     + ", ".join(str(d) for d in dupes)
                     + " listed more than once.")
    return indices


# --------------------------------------------------------------------------
# Output helpers
# --------------------------------------------------------------------------

def _stem(filename: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(filename).stem).strip("-.")
    return stem or "document"


def _save(ctx, filename: str, data: bytes) -> dict:
    outdir = Path(ctx.data_dir) / "exports" / uuid.uuid4().hex
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / filename
    path.write_bytes(data)
    return {"filename": filename, "name": filename,
            "size_bytes": len(data), "size": len(data), "path": str(path)}


def _writer_bytes(writer) -> bytes:
    buffer = io.BytesIO()
    writer.write(buffer)
    data = buffer.getvalue()
    if not data:
        raise ApiError(500, "PDF writer produced an empty file; "
                            "nothing was saved.")
    return data


def _pages_writer(reader, indices):
    pypdf = _pypdf()
    writer = pypdf.PdfWriter()
    for i in indices:
        writer.add_page(reader.pages[i])
    return writer


def _result(operation, filename, outputs, **details):
    return {"operation": operation, "source": {"filename": filename},
            "outputs": outputs,
            "output": outputs[0] if outputs else None, **details}


# --------------------------------------------------------------------------
# Operations (shared by single handlers and batch)
# --------------------------------------------------------------------------

def _op_info(ctx, filename, data, options):
    reader, encrypted = _reader(data, filename, options.get("password"))
    count = _page_count(reader, filename)
    metadata = {}
    try:
        raw_meta = reader.metadata
        if raw_meta:
            metadata = {str(k).lstrip("/"): str(v)
                        for k, v in dict(raw_meta).items() if v is not None}
    except Exception:
        metadata = {}
    pages = []
    for i, page in enumerate(reader.pages, 1):
        try:
            box = page.mediabox
            width, height = float(box.width), float(box.height)
        except Exception:
            width = height = None
        pages.append({"page": i, "width_pt": width, "height_pt": height,
                      "rotation": int(page.get("/Rotate") or 0)})
    return {"operation": "info", "source": {"filename": filename},
            "page_count": count, "encrypted": encrypted,
            "metadata": metadata, "pages": pages,
            "size_bytes": len(data), "outputs": [], "output": None}


def _op_extract_text(ctx, filename, data, options):
    reader, _enc = _reader(data, filename, options.get("password"))
    count = _page_count(reader, filename)
    spec = options.get("pages")
    indices = (parse_pages(spec, count) if spec not in (None, "", "all")
               else list(range(count)))
    pages, without_text = [], []
    for i in indices:
        try:
            text = reader.pages[i].extract_text() or ""
        except Exception as exc:
            text = ""
            pages.append({"page": i + 1, "text": "", "has_text": False,
                          "char_count": 0, "error": str(exc)})
            without_text.append(i + 1)
            continue
        has = bool(text.strip())
        if not has:
            without_text.append(i + 1)
        pages.append({"page": i + 1, "text": text, "has_text": has,
                      "char_count": len(text)})
    combined = "\n\n".join(
        f"--- Page {p['page']} ---\n{p['text'].strip()}" for p in pages)
    output = _save(ctx, f"{_stem(filename)}-text.txt",
                   combined.encode("utf-8"))
    note = None
    if without_text:
        note = ("Page(s) " + ", ".join(str(n) for n in without_text) +
                " have no extractable text (scanned/image-only?). "
                "OCR is not supported, so no text was invented for them.")
    return _result("extract_text", filename, [output], page_count=count,
                   pages=pages, pages_without_text=without_text, note=note)


def _op_rotate(ctx, filename, data, options):
    angle = options.get("angle", options.get("degrees", 90))
    if isinstance(angle, bool) or not isinstance(angle, int):
        raise ApiError(400, "Field 'angle' must be one of 90, 180, 270.")
    angle %= 360
    if angle not in (90, 180, 270):
        raise ApiError(400, "Field 'angle' must be one of 90, 180, 270.")
    reader, _enc = _reader(data, filename, options.get("password"))
    count = _page_count(reader, filename)
    spec = options.get("pages")
    indices = (parse_pages(spec, count) if spec not in (None, "", "all")
               else list(range(count)))
    writer = _pages_writer(reader, range(count))
    for i in indices:
        writer.pages[i].rotate(angle)
    output = _save(ctx, f"{_stem(filename)}-rotated.pdf",
                   _writer_bytes(writer))
    return _result("rotate", filename, [output], page_count=count,
                   angle=angle, rotated_pages=[i + 1 for i in indices])


def _op_encrypt(ctx, filename, data, options):
    user_pw = options.get("password")
    if not user_pw:
        raise ApiError(400, "Missing required field: password "
                            "(the user/open password for the output).")
    owner_pw = options.get("owner_password") or user_pw
    reader, was_encrypted = _reader(
        data, filename, options.get("current_password"))
    count = _page_count(reader, filename)
    writer = _pages_writer(reader, range(count))
    algorithm, note = "AES-256", None
    try:
        writer.encrypt(user_pw, owner_pw, algorithm="AES-256")
    except Exception:
        # AES needs the optional 'cryptography' package; fall back honestly.
        writer = _pages_writer(reader, range(count))
        writer.encrypt(user_pw, owner_pw)
        algorithm = "RC4-128"
        note = ("AES-256 needs the optional 'cryptography' package, which "
                "is not installed, so RC4-128 was used instead. RC4 is "
                "weaker: treat this as a lock against casual opening, "
                "not strong protection.")
    output = _save(ctx, f"{_stem(filename)}-encrypted.pdf",
                   _writer_bytes(writer))
    return _result("encrypt", filename, [output], page_count=count,
                   algorithm=algorithm, was_encrypted=was_encrypted,
                   note=note)


def _op_decrypt(ctx, filename, data, options):
    reader, encrypted = _reader(data, filename, options.get("password"))
    count = _page_count(reader, filename)
    writer = _pages_writer(reader, range(count))
    output = _save(ctx, f"{_stem(filename)}-decrypted.pdf",
                   _writer_bytes(writer))
    note = (None if encrypted else
            "This PDF was not encrypted; the output is an unencrypted copy.")
    return _result("decrypt", filename, [output], page_count=count,
                   was_encrypted=encrypted, note=note)


def _op_compress(ctx, filename, data, options):
    pypdf = _pypdf()
    reader, _enc = _reader(data, filename, options.get("password"))
    count = _page_count(reader, filename)
    try:
        writer = pypdf.PdfWriter(clone_from=reader)
    except Exception:
        writer = _pages_writer(reader, range(count))
    for page in writer.pages:
        try:
            page.compress_content_streams()
        except Exception:
            pass  # a page that will not compress is kept as-is, size says so
    try:
        writer.compress_identical_objects(remove_identicals=True,
                                          remove_orphans=True)
    except Exception:
        pass
    out_data = _writer_bytes(writer)
    output = _save(ctx, f"{_stem(filename)}-compressed.pdf", out_data)
    before, after = len(data), len(out_data)
    saved = before - after
    note = None
    if saved < 0:
        note = ("The compressed file is LARGER than the original "
                f"({after:,} vs {before:,} bytes) — this PDF was probably "
                "already compressed. Keep the original.")
    elif saved == 0:
        note = "Size unchanged; this PDF was probably already compressed."
    return _result(
        "compress", filename, [output], page_count=count,
        size_before=before, size_after=after, saved_bytes=saved,
        saved_percent=round(100.0 * saved / before, 1) if before else 0.0,
        grew=saved < 0, note=note)


_BATCH_OPS = {
    "info": _op_info, "extract_text": _op_extract_text,
    "rotate": _op_rotate, "encrypt": _op_encrypt,
    "decrypt": _op_decrypt, "compress": _op_compress,
}


# --------------------------------------------------------------------------
# Handlers
# --------------------------------------------------------------------------

def info(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    return _op_info(req.ctx, filename, data,
                    {"password": _password(body)})


def merge(req):
    _pypdf()
    body = _body(req)
    files = _file_list(body, minimum=2)
    pypdf = _pypdf()
    writer = pypdf.PdfWriter()
    sources, total_pages = [], 0
    for item in files:
        filename, data = _decode_file(item)
        password = item.get("password") if isinstance(item, dict) else None
        if password is not None and not isinstance(password, str):
            raise ApiError(400, f"Password for '{filename}' must be a string.")
        reader, _enc = _reader(data, filename, password)
        count = _page_count(reader, filename)
        for page in reader.pages:
            writer.add_page(page)
        total_pages += count
        sources.append({"filename": filename, "page_count": count,
                        "size_bytes": len(data)})
    out_name = str(body.get("output_name") or "merged.pdf")
    out_name = Path(out_name.replace("\\", "/")).name
    if Path(out_name).suffix.lower() != ".pdf":
        out_name = _stem(out_name) + ".pdf"
    output = _save(req.ctx, out_name, _writer_bytes(writer))
    return {"operation": "merge", "sources": sources,
            "page_count": total_pages, "outputs": [output],
            "output": output}


def split(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    reader, _enc = _reader(data, filename, _password(body))
    count = _page_count(reader, filename)
    parts = _parse_spec_parts(body.get("ranges", body.get("pages")),
                              count, field="ranges")
    mode = str(body.get("mode") or "per_range").strip().lower()
    if mode not in ("per_range", "combined"):
        raise ApiError(400, "Field 'mode' must be 'per_range' or 'combined'.")
    outputs = []
    if mode == "combined":
        indices = [i for _label, part in parts for i in part]
        if len(set(indices)) != len(indices):
            raise ApiError(400, "Invalid ranges: pages listed more than "
                                "once cannot be combined into one file.")
        writer = _pages_writer(reader, indices)
        out = _save(req.ctx, f"{_stem(filename)}-selected.pdf",
                    _writer_bytes(writer))
        out["pages"] = [i + 1 for i in indices]
        outputs.append(out)
    else:
        for label, indices in parts:
            writer = _pages_writer(reader, indices)
            out = _save(req.ctx,
                        f"{_stem(filename)}-pages-{label}.pdf",
                        _writer_bytes(writer))
            out["pages"] = [i + 1 for i in indices]
            out["range"] = label
            outputs.append(out)
    return _result("split", filename, outputs, page_count=count, mode=mode)


def extract_pages(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    reader, _enc = _reader(data, filename, _password(body))
    count = _page_count(reader, filename)
    indices = parse_pages(body.get("pages"), count)
    writer = _pages_writer(reader, indices)
    output = _save(req.ctx, f"{_stem(filename)}-extracted.pdf",
                   _writer_bytes(writer))
    return _result("extract_pages", filename, [output], page_count=count,
                   extracted_pages=[i + 1 for i in indices])


def delete_pages(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    reader, _enc = _reader(data, filename, _password(body))
    count = _page_count(reader, filename)
    doomed = parse_pages(body.get("pages"), count)
    keep = [i for i in range(count) if i not in set(doomed)]
    if not keep:
        raise ApiError(400, "Cannot delete every page; at least one page "
                            "must remain.")
    writer = _pages_writer(reader, keep)
    output = _save(req.ctx, f"{_stem(filename)}-trimmed.pdf",
                   _writer_bytes(writer))
    return _result("delete_pages", filename, [output], page_count=count,
                   deleted_pages=[i + 1 for i in doomed],
                   remaining_pages=[i + 1 for i in keep])


def reorder(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    reader, _enc = _reader(data, filename, _password(body))
    count = _page_count(reader, filename)
    order = parse_pages(body.get("order", body.get("pages")), count,
                        field="order")
    if sorted(order) != list(range(count)):
        missing = [i + 1 for i in range(count) if i not in set(order)]
        raise ApiError(
            400, "Invalid order: it must list every page exactly once; "
                 "missing page(s): "
                 + ", ".join(str(m) for m in missing) + ".")
    writer = _pages_writer(reader, order)
    output = _save(req.ctx, f"{_stem(filename)}-reordered.pdf",
                   _writer_bytes(writer))
    return _result("reorder", filename, [output], page_count=count,
                   order=[i + 1 for i in order])


def rotate(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    return _op_rotate(req.ctx, filename, data, {
        "angle": body.get("angle", body.get("degrees", 90)),
        "pages": body.get("pages"),
        "password": _password(body)})


def extract_text(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    return _op_extract_text(req.ctx, filename, data, {
        "pages": body.get("pages"), "password": _password(body)})


def extract_images(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    reader, _enc = _reader(data, filename, _password(body))
    count = _page_count(reader, filename)
    spec = body.get("pages")
    indices = (parse_pages(spec, count) if spec not in (None, "", "all")
               else list(range(count)))
    outputs, errors, truncated = [], [], False
    for i in indices:
        try:
            images = list(reader.pages[i].images)
        except Exception as exc:
            errors.append({"page": i + 1, "error": str(exc)})
            continue
        for image in images:
            if len(outputs) >= MAX_IMAGES:
                truncated = True
                break
            try:
                img_data = image.data
                img_name = Path(str(getattr(image, "name", "") or "")
                                .replace("\\", "/")).name
                if not img_name or "." not in img_name:
                    img_name = f"image-{len(outputs) + 1}.bin"
                out = _save(req.ctx,
                            f"{_stem(filename)}-p{i + 1}-{img_name}",
                            img_data)
                out["page"] = i + 1
                outputs.append(out)
            except Exception as exc:
                errors.append({"page": i + 1, "error": str(exc)})
        if truncated:
            break
    note = None
    if not outputs and not errors:
        note = ("No embedded images were found in the selected page(s). "
                "Vector drawings and text are not images; nothing was "
                "extracted.")
    if truncated:
        note = (f"Stopped at the {MAX_IMAGES}-image limit; more images "
                "may exist in this PDF.")
    return _result("extract_images", filename, outputs, page_count=count,
                   image_count=len(outputs), errors=errors,
                   truncated=truncated, note=note)


def encrypt(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    return _op_encrypt(req.ctx, filename, data, {
        "password": _password(body, required=True),
        "owner_password": _password(body, "owner_password"),
        "current_password": _password(body, "current_password")})


def decrypt(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    return _op_decrypt(req.ctx, filename, data,
                       {"password": _password(body)})


def compress(req):
    _pypdf()
    body = _body(req)
    filename, data = _single(body)
    return _op_compress(req.ctx, filename, data,
                        {"password": _password(body)})


def batch(req):
    _pypdf()
    body = _body(req)
    operation = str(body.get("operation") or "").strip().lower()
    if operation not in BATCH_OPERATIONS:
        raise ApiError(
            400, f"Batch operation must be one of: "
                 f"{', '.join(BATCH_OPERATIONS)}.")
    files = _file_list(body, minimum=1)
    options = body.get("options") or {}
    if not isinstance(options, dict):
        raise ApiError(400, "Field 'options' must be an object.")
    # Top-level option fields are also accepted for convenience.
    for key in ("pages", "angle", "password", "owner_password",
                "current_password"):
        if key in body and key not in options:
            options[key] = body[key]
    if operation == "encrypt" and not options.get("password"):
        raise ApiError(400, "Missing required field: password "
                            "(applied to every file in the batch).")
    results = []
    for item in files:
        name = (Path(str(item.get("filename") or "?")
                     .replace("\\", "/")).name
                if isinstance(item, dict) else "?")
        try:
            filename, data = _decode_file(item)
            item_options = dict(options)
            if isinstance(item, dict) and item.get("password"):
                # Per-file password = that file's current/open password,
                # except encrypt where options.password is the new one.
                if operation != "encrypt":
                    item_options["password"] = item["password"]
                else:
                    item_options.setdefault("current_password",
                                            item["password"])
            result = _BATCH_OPS[operation](req.ctx, filename, data,
                                           item_options)
            results.append({"filename": filename, "ok": True,
                            "result": result,
                            "outputs": result.get("outputs", []),
                            "error": None})
        except ApiError as exc:
            results.append({"filename": name, "ok": False, "result": None,
                            "outputs": [], "error": exc.message,
                            "status": exc.status})
        except Exception as exc:  # keep going; report, never hide
            results.append({"filename": name, "ok": False, "result": None,
                            "outputs": [], "error": f"Unexpected error: {exc}"})
    succeeded = sum(1 for r in results if r["ok"])
    return {
        "operation": "batch", "batch_operation": operation,
        "results": results,
        "summary": {"total": len(results), "succeeded": succeeded,
                    "failed": len(results) - succeeded},
        "note": ("Each file was processed independently; failures did not "
                 "stop the batch and originals were not modified."),
    }


def routes():
    return [
        ("GET", "/api/pdf/status", status),
        ("POST", "/api/pdf/info", info),
        ("POST", "/api/pdf/merge", merge),
        ("POST", "/api/pdf/split", split),
        ("POST", "/api/pdf/extract-pages", extract_pages),
        ("POST", "/api/pdf/delete-pages", delete_pages),
        ("POST", "/api/pdf/reorder", reorder),
        ("POST", "/api/pdf/rotate", rotate),
        ("POST", "/api/pdf/extract-text", extract_text),
        ("POST", "/api/pdf/extract-images", extract_images),
        ("POST", "/api/pdf/encrypt", encrypt),
        ("POST", "/api/pdf/decrypt", decrypt),
        ("POST", "/api/pdf/compress", compress),
        ("POST", "/api/pdf/batch", batch),
    ]
