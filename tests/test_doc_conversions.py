"""Universal Document Studio tests: conversion-matrix honesty,
built-in image->PDF, docx formatting presets, PDF->images/text, and
LibreOffice conversions (skipped when soffice is absent)."""
import base64
import io
import re
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ptos.core import ApiError, Context, Request  # noqa: E402
from ptos.modules import documents  # noqa: E402

try:
    from pypdf import PdfReader
    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False

HAS_SOFFICE = bool(documents.detect_soffice())
HAS_PDFTOPPM = bool(documents.detect_pdftoppm())

# Tiny real JPEG (generated locally with pdftoppm from a red square).
JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQEAJAAkAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAAEAAQDASIA"
    "AhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA"
    "AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3"
    "ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
    "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEA"
    "AwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx"
    "BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElK"
    "U1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3"
    "uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDkKKKK"
    "8U/TD//Z"
)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def make_png(width=6, height=4, rgb=(30, 120, 200), alpha=None,
             interlace=0) -> bytes:
    if alpha is None:
        raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
        color_type = 2
    else:
        raw = b"".join(
            b"\x00" + bytes(rgb + (alpha,)) * width for _ in range(height))
        color_type = 6

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8,
                                         color_type, 0, 0, interlace))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


class Client:
    def __init__(self, ctx):
        self.ctx = ctx
        self.routes = []
        for method, pattern, handler in documents.routes():
            names = re.findall(r"\{(\w+)\}", pattern)
            regex = re.compile(
                "^" + re.sub(r"\{\w+\}", r"([^/]+)", pattern) + "$")
            self.routes.append((method, regex, names, handler))

    def call(self, method, path, body=None):
        for m, regex, names, handler in self.routes:
            if m != method:
                continue
            hit = regex.match(path)
            if hit:
                req = Request(self.ctx, dict(zip(names, hit.groups())),
                              {}, body or {}, b"", {})
                result = handler(req)
                return result if isinstance(result, tuple) else (200, result)
        raise AssertionError(f"no route {method} {path}")

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, body=None):
        return self.call("POST", path, body)


class ConversionBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        documents.init(self.ctx)
        self.api = Client(self.ctx)

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def convert(self, **body):
        return self.api.post("/api/documents/conversions", body)

    def matrix_entry(self, matrix, src, dst):
        for entry in matrix["conversions"]:
            if entry["from"] == src and entry["to"] == dst:
                return entry
        self.fail(f"matrix has no {src}->{dst} entry")


class MatrixHonestyTest(ConversionBase):
    def test_matrix_reflects_missing_tools(self):
        with mock.patch.object(documents, "detect_soffice",
                               return_value=None), \
                mock.patch.object(documents, "detect_pdftoppm",
                                  return_value=None), \
                mock.patch.object(documents, "pypdf_available",
                                  return_value=False):
            _, matrix = self.api.get("/api/documents/conversions/matrix")
            self.assertFalse(matrix["libreoffice"]["available"])
            self.assertFalse(matrix["pdftoppm"]["available"])
            self.assertFalse(matrix["pypdf_available"])
            docx_pdf = self.matrix_entry(matrix, "docx", "pdf")
            self.assertFalse(docx_pdf["available"])
            self.assertIn("LibreOffice was not found", docx_pdf["reason"])
            pdf_png = self.matrix_entry(matrix, "pdf", "png")
            self.assertFalse(pdf_png["available"])
            self.assertIn("pdftoppm", pdf_png["reason"])
            pdf_txt = self.matrix_entry(matrix, "pdf", "txt")
            self.assertFalse(pdf_txt["available"])
            self.assertIn("pypdf", pdf_txt["reason"])
            # Built-in conversions stay available without any tool.
            self.assertTrue(self.matrix_entry(matrix, "jpg", "pdf")
                            ["available"])
            self.assertTrue(self.matrix_entry(matrix, "png", "pdf")
                            ["available"])
            self.assertTrue(self.matrix_entry(matrix, "txt", "docx")
                            ["available"])
            # Endpoint enforcement matches the matrix claim.
            with self.assertRaises(ApiError) as cm:
                self.convert(target_format="pdf", filename="a.docx",
                             content_b64=b64(b"fake"))
            self.assertEqual(cm.exception.status, 503)
            with self.assertRaises(ApiError) as cm:
                self.convert(target_format="png", filename="a.pdf",
                             content_b64=b64(b"%PDF-1.4 fake"))
            self.assertEqual(cm.exception.status, 503)

    def test_cross_family_never_claimed_even_with_soffice(self):
        with mock.patch.object(documents, "detect_soffice",
                               return_value="/usr/bin/soffice"):
            matrix = documents.conversion_matrix()
            for src, dst in [("docx", "pptx"), ("pptx", "docx"),
                             ("pdf", "docx"), ("docx", "xlsx")]:
                entry = self.matrix_entry(matrix, src, dst)
                self.assertFalse(entry["available"], (src, dst))
                self.assertIn("not supported", entry["reason"])
            self.assertTrue(self.matrix_entry(matrix, "docx", "pdf")
                            ["available"])
            self.assertTrue(self.matrix_entry(matrix, "pptx", "odp")
                            ["available"])
            self.assertTrue(self.matrix_entry(matrix, "xlsx", "csv")
                            ["available"])
            with self.assertRaises(ApiError) as cm:
                self.convert(target_format="pptx", filename="a.docx",
                             content_b64=b64(b"fake"))
            self.assertEqual(cm.exception.status, 400)

    def test_no_hundred_percent_fidelity_claims(self):
        matrix = documents.conversion_matrix()
        self.assertIn("No conversion is 100% faithful", matrix["note"])
        for entry in matrix["conversions"]:
            fidelity = entry["fidelity"] or ""
            self.assertNotIn("100% faithful", fidelity)
            self.assertNotIn("perfect", fidelity.lower())
        self.assertEqual(
            {p["name"] for p in matrix["presets"]},
            {"standard", "academic", "compact", "large-print"})


class ImageToPdfTest(ConversionBase):
    def test_jpeg_to_pdf_stdlib(self):
        _, body = self.convert(target_format="pdf", filename="photo.jpg",
                               content_b64=JPEG_B64)
        data = Path(body["output"]["path"]).read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertIn(b"/DCTDecode", data)
        if HAS_PYPDF:
            reader = PdfReader(io.BytesIO(data))
            self.assertEqual(len(reader.pages), 1)
            self.assertEqual(len(list(reader.pages[0].images)), 1)

    def test_png_and_multiple_images_to_pdf(self):
        _, body = self.convert(target_format="pdf", filename="a.png",
                               content_b64=b64(make_png()))
        self.assertTrue(Path(body["output"]["path"]).read_bytes()
                        .startswith(b"%PDF-"))
        # RGBA PNG keeps an alpha SMask.
        _, body = self.convert(
            target_format="pdf", filename="alpha.png",
            content_b64=b64(make_png(alpha=128)))
        self.assertIn(b"/SMask",
                      Path(body["output"]["path"]).read_bytes())
        # Multiple images -> one PDF, one page each.
        _, body = self.convert(target_format="pdf", files=[
            {"filename": "a.png", "content_b64": b64(make_png())},
            {"filename": "b.jpg", "content_b64": JPEG_B64},
            {"filename": "c.png",
             "content_b64": b64(make_png(rgb=(0, 200, 0)))}])
        self.assertEqual(body["page_count"], 3)
        if HAS_PYPDF:
            reader = PdfReader(io.BytesIO(
                Path(body["output"]["path"]).read_bytes()))
            self.assertEqual(len(reader.pages), 3)
        with self.assertRaises(ApiError):
            self.convert(target_format="txt", files=[
                {"filename": "a.png", "content_b64": b64(make_png())}])

    def test_interlaced_png_honest_rejection(self):
        with self.assertRaises(ApiError) as cm:
            self.convert(target_format="pdf", filename="a.png",
                         content_b64=b64(make_png(interlace=1)))
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("Interlaced", cm.exception.message)


class DocxPresetTest(ConversionBase):
    def document_xml(self, data: bytes) -> str:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.read("word/document.xml").decode("utf-8")

    def test_presets_change_font_margins_spacing(self):
        text = "First paragraph.\n\nSecond paragraph."
        academic = documents.generate_docx_bytes(text, "Notes", "academic")
        large = documents.generate_docx_bytes(text, "Notes", "large-print")
        compact = documents.generate_docx_bytes(text, "Notes", "compact")
        # Half-points: academic 12pt -> 24, large-print 18pt -> 36,
        # compact 10.5pt -> 21.
        self.assertIn('w:sz w:val="24"', self.document_xml(academic))
        self.assertIn('w:sz w:val="36"', self.document_xml(large))
        self.assertIn('w:sz w:val="21"', self.document_xml(compact))
        self.assertIn('w:top="1440"', self.document_xml(academic))
        self.assertIn('w:top="720"', self.document_xml(compact))
        self.assertIn('w:line="360"', self.document_xml(academic))
        for data in (academic, large, compact):
            extracted = documents._extract_docx(data)
            self.assertIn("First paragraph.", extracted)
            self.assertIn("Second paragraph.", extracted)
        with self.assertRaises(ApiError) as cm:
            documents.generate_docx_bytes(text, "Notes", "fancy")
        self.assertIn("Unknown formatting preset", cm.exception.message)

    def test_preset_via_endpoint_and_document_id(self):
        _, body = self.convert(
            target_format="docx", preset="academic", filename="notes.txt",
            content_b64=b64("Mitochondria produce ATP.".encode()))
        self.assertEqual(body["preset"], "academic")
        data = Path(body["output"]["path"]).read_bytes()
        self.assertIn("Mitochondria", documents._extract_docx(data))

        _, doc = self.api.post("/api/documents", {
            "filename": "lecture.txt",
            "content_text": "The nephron filters blood."})
        _, body = self.convert(target_format="docx",
                               preset="large-print",
                               document_id=doc["id"])
        self.assertEqual(body["preset"], "large-print")
        self.assertIn("not retained", body["note"])
        data = Path(body["output"]["path"]).read_bytes()
        self.assertIn('w:sz w:val="36"', self.document_xml(data))
        self.assertIn("nephron", documents._extract_docx(data))

    def test_docx_reformat_preset_notes_formatting_loss(self):
        original = documents.generate_docx_bytes(
            "Original body text.", "Title", "standard")
        _, body = self.convert(target_format="docx", preset="compact",
                               filename="paper.docx",
                               content_b64=b64(original))
        self.assertIn("NOT carried over", body["fidelity"])
        data = Path(body["output"]["path"]).read_bytes()
        self.assertIn("Original body text.",
                      documents._extract_docx(data))


class PdfConversionTest(ConversionBase):
    def image_pdf(self):
        return documents.images_to_pdf_bytes([("a.png", make_png())])

    @unittest.skipUnless(HAS_PDFTOPPM, "pdftoppm not installed")
    def test_pdf_to_png_via_pdftoppm(self):
        _, body = self.convert(target_format="png", filename="a.pdf",
                               content_b64=b64(self.image_pdf()), dpi=72)
        self.assertEqual(len(body["outputs"]), 1)
        data = Path(body["outputs"][0]["path"]).read_bytes()
        self.assertTrue(data.startswith(b"\x89PNG"))
        with self.assertRaises(ApiError):
            self.convert(target_format="png", filename="a.pdf",
                         content_b64=b64(self.image_pdf()), dpi=9999)

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_pdf_to_txt_via_pypdf(self):
        # Image-only PDF: honest no-text note, empty text file.
        _, body = self.convert(target_format="txt", filename="a.pdf",
                               content_b64=b64(self.image_pdf()))
        self.assertEqual(body["page_count"], 1)
        self.assertIn("No extractable text", body["note"])

    def test_validation(self):
        with self.assertRaises(ApiError):
            self.convert(filename="a.txt", content_b64=b64(b"x"))
        with self.assertRaises(ApiError) as cm:
            self.convert(target_format="txt", filename="a.txt",
                         content_b64=b64(b"x"))
        self.assertIn("already .txt", cm.exception.message)


@unittest.skipUnless(HAS_SOFFICE, "LibreOffice not installed")
class LibreOfficeConversionTest(ConversionBase):
    def test_rtf_to_docx_and_docx_to_odt(self):
        _, body = self.convert(
            target_format="docx", filename="lecture.rtf",
            content_b64=b64(rb"{\rtf1\ansi Mitochondria produce ATP.}"))
        data = Path(body["output"]["path"]).read_bytes()
        self.assertIn("Mitochondria", documents._extract_docx(data))

        generated = documents.generate_docx_bytes(
            "Hello from a generated docx.", "Greeting", "standard")
        _, body = self.convert(target_format="odt", filename="g.docx",
                               content_b64=b64(generated))
        self.assertTrue(Path(body["output"]["path"]).is_file())
        self.assertGreater(body["output"]["size_bytes"], 0)

    def test_txt_to_pdf_via_soffice(self):
        _, body = self.convert(
            target_format="pdf", filename="notes.txt",
            content_b64=b64(b"Plain text to PDF."))
        data = Path(body["output"]["path"]).read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
