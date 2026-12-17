"""Document Studio tests: LibreOffice conversion (fake soffice), PDF
extraction detail (stub pypdf), and medical document_id source resolution.

Linux-passable, loopback only: no real LibreOffice and no network — the
soffice binary is a small Python script injected by monkeypatching
``documents.detect_soffice``.
"""
import base64
import re
import stat
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ptos.core import ApiError, Context, Request  # noqa: E402
from ptos.modules import documents, medical  # noqa: E402

FAKE_SOFFICE = '''#!{python}
import sys, time
from pathlib import Path

MODE = {mode!r}
args = sys.argv[1:]
if MODE == "sleep":
    time.sleep(10)
    sys.exit(0)
fmt = args[args.index("--convert-to") + 1]
outdir = Path(args[args.index("--outdir") + 1])
src = Path(args[-1])
assert any(a.startswith("-env:UserInstallation=file://") for a in args), args
assert "--headless" in args
if MODE == "nooutput":
    print("fake soffice: pretending to convert")
    sys.exit(0)
out = outdir / (src.stem + "." + fmt)
if fmt == "txt":
    out.write_text("Converted text from " + src.name +
                   ": mitochondria produce ATP.\\n", encoding="utf-8")
else:
    out.write_bytes(b"%PDF-1.4 fake converted pdf bytes\\n%%EOF\\n")
print("convert " + str(src) + " -> " + str(out))
'''


def make_fake_soffice(directory, mode):
    path = Path(directory) / f"fake-soffice-{mode}"
    path.write_text(
        FAKE_SOFFICE.format(python=sys.executable, mode=mode), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


class Client:
    """Route-table mimic over documents + medical handlers."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.routes = []
        for module in (documents, medical):
            for method, pattern, handler in module.routes():
                names = re.findall(r"\{(\w+)\}", pattern)
                regex = re.compile(
                    "^" + re.sub(r"\{\w+\}", r"([^/]+)", pattern) + "$")
                self.routes.append((method, regex, names, handler))

    def call(self, method, path, body=None, query=None):
        for m, regex, names, handler in self.routes:
            if m != method:
                continue
            hit = regex.match(path)
            if hit:
                req = Request(self.ctx, dict(zip(names, hit.groups())),
                              query or {}, body or {}, b"", {})
                result = handler(req)
                if isinstance(result, tuple):
                    return result
                return 200, result
        raise AssertionError(f"no route {method} {path}")

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None):
        return self.call("POST", path, body)


RTF = rb"{\rtf1\ansi Mitochondria produce ATP.}"


class DocumentStudioTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        documents.init(self.ctx)
        medical.init(self.ctx)
        self.api = Client(self.ctx)
        self._patchers = []

    def tearDown(self):
        for patcher in self._patchers:
            patcher.stop()
        self.ctx.close()
        self.tmp.cleanup()

    def patch_soffice(self, path):
        patcher = mock.patch.object(documents, "detect_soffice",
                                    return_value=path)
        patcher.start()
        self._patchers.append(patcher)

    def convert(self, **body):
        return self.api.post("/api/documents/convert", body)

    # -- status / absence ---------------------------------------------------

    def test_status_absent_is_honest_and_convert_503(self):
        self.patch_soffice(None)
        _, body = self.api.get("/api/documents/convert/status")
        status = body["libreoffice"]
        self.assertFalse(status["available"])
        self.assertIsNone(status["path"])
        self.assertIn("LibreOffice was not found", status["message"])
        self.assertEqual(status["convert_formats"], ["pdf", "txt"])
        with self.assertRaises(ApiError) as cm:
            self.convert(format="pdf", filename="a.rtf",
                         content_b64=base64.b64encode(RTF).decode())
        self.assertEqual(cm.exception.status, 503)
        self.assertIn("nothing was converted", cm.exception.message)

    def test_status_available_reports_path(self):
        fake = make_fake_soffice(self.tmp.name, "ok")
        self.patch_soffice(fake)
        _, body = self.api.get("/api/documents/convert/status")
        self.assertTrue(body["libreoffice"]["available"])
        self.assertEqual(body["libreoffice"]["path"], fake)

    # -- conversion success ---------------------------------------------------

    def test_convert_rtf_to_txt_verified_and_imported(self):
        self.patch_soffice(make_fake_soffice(self.tmp.name, "ok"))
        _, body = self.convert(
            format="txt", filename="lecture.rtf", import_result=True,
            content_b64=base64.b64encode(RTF).decode())
        self.assertTrue(body["converted"])
        out = Path(body["output"]["path"])
        self.assertTrue(out.is_file())
        self.assertGreater(out.stat().st_size, 0)
        self.assertEqual(body["output"]["size_bytes"], out.stat().st_size)
        self.assertIn("exports", out.parts)  # under <data_dir>/exports/<unique>
        self.assertIn("mitochondria produce ATP", body["text_preview"])
        # One-click import landed in the library and is searchable.
        self.assertIsNotNone(body["imported"])
        _, listing = self.api.get("/api/documents", query={"q": "mitochondria"})
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["documents"][0]["id"], body["imported"]["id"])

    def test_convert_docx_to_pdf_verified(self):
        self.patch_soffice(make_fake_soffice(self.tmp.name, "ok"))
        _, body = self.convert(
            format="pdf", filename="slides.pptx", import_result=True,
            content_b64=base64.b64encode(b"fake pptx bytes").decode())
        out = Path(body["output"]["path"])
        self.assertTrue(out.is_file())
        self.assertGreater(body["output"]["size_bytes"], 0)
        self.assertEqual(body["output"]["filename"], "slides.pdf")
        if documents.pypdf_available():
            # Fake PDF bytes are unreadable: preview best-effort, no crash.
            self.assertIsNone(body["text_preview"])
        else:
            self.assertIsNone(body["imported"])
            self.assertIn("pypdf", body["import_note"])

    def test_convert_by_document_id_notes_original_not_retained(self):
        self.patch_soffice(make_fake_soffice(self.tmp.name, "ok"))
        _, doc = self.api.post("/api/documents", {
            "filename": "notes.txt",
            "content_text": "The nephron filters blood."})
        _, body = self.convert(format="pdf", document_id=doc["id"])
        self.assertTrue(body["converted"])
        self.assertEqual(body["source"]["kind"], "document")
        self.assertIn("Original files are not retained", body["note"])

    def test_convert_validation(self):
        self.patch_soffice(make_fake_soffice(self.tmp.name, "ok"))
        with self.assertRaises(ApiError) as cm:
            self.convert(format="docx", filename="a.rtf",
                         content_b64=base64.b64encode(RTF).decode())
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(ApiError):
            self.convert(format="pdf", filename="photo.png",
                         content_b64=base64.b64encode(b"x").decode())
        with self.assertRaises(ApiError):
            self.convert(format="txt", filename="a.txt",
                         content_b64=base64.b64encode(b"x").decode())
        with self.assertRaises(ApiError) as cm:
            self.convert(format="pdf", document_id="missing-id")
        self.assertEqual(cm.exception.status, 404)

    # -- conversion failure modes -------------------------------------------

    def test_fake_soffice_no_output_is_honest_failure(self):
        self.patch_soffice(make_fake_soffice(self.tmp.name, "nooutput"))
        with self.assertRaises(ApiError) as cm:
            self.convert(format="txt", filename="lecture.rtf",
                         content_b64=base64.b64encode(RTF).decode())
        self.assertEqual(cm.exception.status, 502)
        self.assertIn("did not produce", cm.exception.message)
        self.assertIn("Nothing was converted", cm.exception.message)

    def test_conversion_timeout_is_honest_and_bounded(self):
        self.patch_soffice(make_fake_soffice(self.tmp.name, "sleep"))
        patcher = mock.patch.object(documents, "CONVERT_TIMEOUT_SECONDS", 1)
        patcher.start()
        self._patchers.append(patcher)
        started = time.monotonic()
        with self.assertRaises(ApiError) as cm:
            self.convert(format="pdf", filename="lecture.rtf",
                         content_b64=base64.b64encode(RTF).decode())
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(cm.exception.status, 504)
        self.assertIn("timed out", cm.exception.message)

    # -- PDF extraction detail (stub pypdf) -----------------------------------

    def _stub_pypdf(self, page_texts, encrypted=False):
        class FakePage:
            def __init__(self, text):
                self._text = text

            def extract_text(self):
                return self._text

        class FakeReader:
            def __init__(self, _stream):
                self.is_encrypted = encrypted
                self.pages = [FakePage(t) for t in page_texts]

            def decrypt(self, _password):
                return 0

        stub = types.ModuleType("pypdf")
        stub.PdfReader = FakeReader
        patcher = mock.patch.dict(sys.modules, {"pypdf": stub})
        patcher.start()
        self._patchers.append(patcher)

    def test_pdf_page_markers_and_count(self):
        self._stub_pypdf(["Alpha page text.", "Beta page text."])
        text, page_count, warning = documents._extract_pdf_detailed(b"%PDF")
        self.assertEqual(page_count, 2)
        self.assertIsNone(warning)
        self.assertIn("--- Page 1 ---", text)
        self.assertIn("--- Page 2 ---", text)
        self.assertIn("Beta page text.", text)
        # Import surfaces the page count.
        _, doc = self.api.post("/api/documents", {
            "filename": "paper.pdf",
            "content_b64": base64.b64encode(b"%PDF fake").decode()})
        self.assertEqual(doc["page_count"], 2)
        self.assertIn("--- Page 1 ---", doc["content_text"])

    def test_pdf_no_text_is_scanned_warning_not_markers(self):
        self._stub_pypdf(["", "  "])
        text, page_count, warning = documents._extract_pdf_detailed(b"%PDF")
        self.assertEqual((text, page_count), ("", 2))
        self.assertIn("No extractable text", warning)
        self.assertIn("OCR is not supported", warning)

    def test_pdf_password_protected_honest(self):
        self._stub_pypdf(["secret"], encrypted=True)
        with self.assertRaises(ApiError) as cm:
            documents._extract_pdf_detailed(b"%PDF")
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("password-protected", cm.exception.message)

    # -- medical document_id sources -------------------------------------------

    def _lecture_with_document_source(self, document_id, title=None):
        _, body = self.api.post("/api/medical/lectures",
                                {"title": "Renal physiology"})
        lec = body["lecture"]
        payload = {"document_id": document_id}
        if title:
            payload["title"] = title
        self.api.post(f"/api/medical/lectures/{lec['id']}/sources", payload)
        return lec

    def test_medical_explain_resolves_document_id_source(self):
        _, doc = self.api.post("/api/documents", {
            "title": "Nephron handout", "filename": "nephron.txt",
            "content_text": "The glomerulus filters plasma into Bowmans "
                            "capsule. The liver produces bile."})
        lec = self._lecture_with_document_source(doc["id"])
        _, body = self.api.post(
            f"/api/medical/lectures/{lec['id']}/explain",
            {"query": "glomerulus filters plasma"})
        self.assertTrue(body["found"])
        self.assertIn("glomerulus", body["extracts"][0]["text"])
        self.assertEqual(body["extracts"][0]["document_id"], doc["id"])
        self.assertEqual(body["citations"],
                         ["Nephron handout (nephron.txt)"])
        self.assertEqual(body["sources_without_text"], 0)
        self.assertEqual(body["unresolved_document_sources"], [])

    def test_medical_explain_missing_document_is_honest_not_silent(self):
        lec = self._lecture_with_document_source("deleted-doc-id")
        _, body = self.api.post(
            f"/api/medical/lectures/{lec['id']}/explain",
            {"query": "glomerulus"})
        self.assertFalse(body["found"])
        self.assertEqual(len(body["unresolved_document_sources"]), 1)
        note = body["unresolved_document_sources"][0]["note"]
        self.assertIn("not found", note)
        self.assertIn("deleted", note)
        self.assertIn(note, body["message"])
        self.assertEqual(body["sources_without_text"], 1)


if __name__ == "__main__":
    unittest.main()
