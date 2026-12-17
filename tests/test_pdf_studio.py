"""PDF Studio tests. Real PDFs are created with pypdf in setUp; the
whole class skips when pypdf is not importable, while the
missing-pypdf behaviour (status + 503) is tested in both modes by
monkeypatching pdf_studio.FORCE_PYPDF_MISSING."""
import base64
import hashlib
import io
import re
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ptos.core import ApiError, Context, Request  # noqa: E402
from ptos.modules import documents, pdf_studio  # noqa: E402

try:
    import pypdf
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (DecodedStreamObject, DictionaryObject,
                               NameObject)
    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def make_pdf(labels, metadata=None) -> bytes:
    """PDF with one page per label; None label = blank (no-text) page."""
    writer = PdfWriter()
    for label in labels:
        page = writer.add_blank_page(612, 792)
        if label is None:
            continue
        font = DictionaryObject()
        font.update({NameObject("/Type"): NameObject("/Font"),
                     NameObject("/Subtype"): NameObject("/Type1"),
                     NameObject("/BaseFont"): NameObject("/Helvetica")})
        fonts = DictionaryObject()
        fonts[NameObject("/F1")] = writer._add_object(font)
        resources = DictionaryObject()
        resources[NameObject("/Font")] = fonts
        page[NameObject("/Resources")] = resources
        stream = DecodedStreamObject()
        stream.set_data(
            f"BT /F1 24 Tf 50 700 Td ({label}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    if metadata:
        writer.add_metadata(metadata)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def make_png(width=6, height=4, rgb=(200, 30, 30)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


class Client:
    def __init__(self, ctx, module):
        self.ctx = ctx
        self.routes = []
        for method, pattern, handler in module.routes():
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


class PdfStudioBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        pdf_studio.init(self.ctx)
        documents.init(self.ctx)
        self.api = Client(self.ctx, pdf_studio)

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def payload(self, data, filename="doc.pdf", **extra):
        return {"filename": filename, "content_b64": b64(data), **extra}


class MissingPypdfTest(PdfStudioBase):
    """Runs with or without pypdf installed (flag monkeypatched)."""

    def test_status_and_503_when_pypdf_missing(self):
        data = b"%PDF-1.4 fake\n%%EOF\n"
        with mock.patch.object(pdf_studio, "FORCE_PYPDF_MISSING", True):
            _, body = self.api.get("/api/pdf/status")
            self.assertFalse(body["available"])
            self.assertIsNone(body["version"])
            self.assertIn('pip install "personal-tools-os[pdf]"',
                          body["install_hint"])
            for path, payload in [
                ("/api/pdf/info", self.payload(data)),
                ("/api/pdf/compress", self.payload(data)),
                ("/api/pdf/merge", {"files": [self.payload(data),
                                              self.payload(data, "b.pdf")]}),
                ("/api/pdf/batch", {"operation": "compress",
                                    "files": [self.payload(data)]}),
            ]:
                with self.assertRaises(ApiError) as cm:
                    self.api.post(path, payload)
                self.assertEqual(cm.exception.status, 503, path)
                self.assertIn("personal-tools-os[pdf]",
                              cm.exception.message)


@unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
class PdfStudioTest(PdfStudioBase):
    def setUp(self):
        super().setUp()
        self.doc = make_pdf(["Alpha page", "Beta page", "Gamma page"],
                            metadata={"/Title": "Test Doc",
                                      "/Author": "Tester"})
        self.other = make_pdf(["Delta page", "Epsilon page"])

    def output_pages(self, output):
        data = Path(output["path"]).read_bytes()
        reader = PdfReader(io.BytesIO(data))
        return [(p.extract_text() or "") for p in reader.pages]

    def test_status_available(self):
        _, body = self.api.get("/api/pdf/status")
        self.assertTrue(body["available"])
        self.assertEqual(body["version"], pypdf.__version__)
        self.assertIn("merge", body["operations"])
        self.assertFalse(body["originals_modified"])
        self.assertFalse(body["ocr"])

    def test_info_metadata_and_pages(self):
        _, body = self.api.post("/api/pdf/info", self.payload(self.doc))
        self.assertEqual(body["page_count"], 3)
        self.assertFalse(body["encrypted"])
        self.assertEqual(body["metadata"]["Title"], "Test Doc")
        self.assertEqual(body["metadata"]["Author"], "Tester")
        self.assertEqual(len(body["pages"]), 3)
        self.assertAlmostEqual(body["pages"][0]["width_pt"], 612)
        self.assertEqual(body["pages"][0]["rotation"], 0)

    def test_merge(self):
        _, body = self.api.post("/api/pdf/merge", {"files": [
            self.payload(self.doc, "a.pdf"),
            self.payload(self.other, "b.pdf")]})
        self.assertEqual(body["page_count"], 5)
        texts = self.output_pages(body["output"])
        self.assertIn("Alpha", texts[0])
        self.assertIn("Epsilon", texts[4])
        self.assertIn("exports", Path(body["output"]["path"]).parts)
        with self.assertRaises(ApiError) as cm:
            self.api.post("/api/pdf/merge",
                          {"files": [self.payload(self.doc)]})
        self.assertEqual(cm.exception.status, 400)

    def test_split_per_range_and_combined(self):
        _, body = self.api.post("/api/pdf/split",
                                self.payload(self.doc, ranges="1-2,3"))
        self.assertEqual(len(body["outputs"]), 2)
        self.assertEqual([len(self.output_pages(o))
                          for o in body["outputs"]], [2, 1])
        self.assertEqual(body["outputs"][0]["pages"], [1, 2])
        _, body = self.api.post(
            "/api/pdf/split",
            self.payload(self.doc, ranges="3,1", mode="combined"))
        self.assertEqual(len(body["outputs"]), 1)
        texts = self.output_pages(body["outputs"][0])
        self.assertIn("Gamma", texts[0])
        self.assertIn("Alpha", texts[1])

    def test_extract_delete_reorder_rotate(self):
        _, body = self.api.post("/api/pdf/extract-pages",
                                self.payload(self.doc, pages="2-3"))
        self.assertEqual(body["extracted_pages"], [2, 3])
        self.assertIn("Beta", self.output_pages(body["output"])[0])

        _, body = self.api.post("/api/pdf/delete-pages",
                                self.payload(self.doc, pages="2"))
        texts = self.output_pages(body["output"])
        self.assertEqual(len(texts), 2)
        self.assertIn("Gamma", texts[1])
        with self.assertRaises(ApiError) as cm:
            self.api.post("/api/pdf/delete-pages",
                          self.payload(self.doc, pages="1-3"))
        self.assertIn("every page", cm.exception.message)

        _, body = self.api.post("/api/pdf/reorder",
                                self.payload(self.doc, order="3,1,2"))
        texts = self.output_pages(body["output"])
        self.assertIn("Gamma", texts[0])
        self.assertIn("Alpha", texts[1])
        with self.assertRaises(ApiError) as cm:
            self.api.post("/api/pdf/reorder",
                          self.payload(self.doc, order="2,1"))
        self.assertIn("missing page(s): 3", cm.exception.message)

        _, body = self.api.post("/api/pdf/rotate",
                                self.payload(self.doc, pages="2",
                                             angle=90))
        reader = PdfReader(io.BytesIO(
            Path(body["output"]["path"]).read_bytes()))
        rotations = [int(p.get("/Rotate") or 0) for p in reader.pages]
        self.assertEqual(rotations, [0, 90, 0])
        with self.assertRaises(ApiError):
            self.api.post("/api/pdf/rotate",
                          self.payload(self.doc, angle=45))

    def test_extract_text_reports_blank_pages(self):
        doc = make_pdf(["Has text", None])
        _, body = self.api.post("/api/pdf/extract-text",
                                self.payload(doc))
        self.assertEqual(body["pages_without_text"], [2])
        self.assertIn("Has text", body["pages"][0]["text"])
        self.assertFalse(body["pages"][1]["has_text"])
        self.assertIn("OCR is not supported", body["note"])
        saved = Path(body["output"]["path"]).read_text(encoding="utf-8")
        self.assertIn("--- Page 1 ---", saved)

    def test_extract_images_and_honest_empty(self):
        image_pdf = documents.images_to_pdf_bytes(
            [("pic.png", make_png())])
        _, body = self.api.post("/api/pdf/extract-images",
                                self.payload(image_pdf, "pic.pdf"))
        self.assertEqual(body["image_count"], 1)
        self.assertGreater(body["outputs"][0]["size_bytes"], 0)
        self.assertTrue(Path(body["outputs"][0]["path"]).is_file())

        _, body = self.api.post("/api/pdf/extract-images",
                                self.payload(self.doc))
        self.assertEqual(body["image_count"], 0)
        self.assertEqual(body["outputs"], [])
        self.assertIn("No embedded images", body["note"])

    def test_encrypt_decrypt_roundtrip_and_wrong_password(self):
        _, body = self.api.post(
            "/api/pdf/encrypt",
            self.payload(self.doc, password="secret123",
                         owner_password="owner456"))
        self.assertIn(body["algorithm"], ("AES-256", "RC4-128"))
        self.assertNotIn("secret123", str(body))
        self.assertNotIn("owner456", str(body))
        encrypted = Path(body["output"]["path"]).read_bytes()
        reader = PdfReader(io.BytesIO(encrypted))
        self.assertTrue(reader.is_encrypted)

        with self.assertRaises(ApiError) as cm:
            self.api.post("/api/pdf/decrypt",
                          self.payload(encrypted, password="wrong"))
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(ApiError):
            self.api.post("/api/pdf/info", self.payload(encrypted))

        _, body = self.api.post(
            "/api/pdf/decrypt",
            self.payload(encrypted, password="secret123"))
        self.assertTrue(body["was_encrypted"])
        self.assertEqual(len(self.output_pages(body["output"])), 3)

        # Decrypting a plain PDF is an honest no-op copy, not fake success.
        _, body = self.api.post("/api/pdf/decrypt", self.payload(self.doc))
        self.assertFalse(body["was_encrypted"])
        self.assertIn("not encrypted", body["note"])

    def test_compress_reports_sizes_honestly(self):
        _, body = self.api.post("/api/pdf/compress",
                                self.payload(self.doc))
        self.assertEqual(body["size_before"], len(self.doc))
        self.assertEqual(body["size_after"], body["output"]["size_bytes"])
        self.assertEqual(body["saved_bytes"],
                         body["size_before"] - body["size_after"])
        self.assertEqual(body["grew"], body["saved_bytes"] < 0)
        self.assertEqual(len(self.output_pages(body["output"])), 3)

    def test_batch_partial_failure_continues(self):
        corrupt = b"%PDF-1.4 this is not really a pdf at all"
        _, body = self.api.post("/api/pdf/batch", {
            "operation": "compress",
            "files": [self.payload(self.doc, "good1.pdf"),
                      self.payload(corrupt, "bad.pdf"),
                      self.payload(self.other, "good2.pdf")]})
        self.assertEqual(body["summary"],
                         {"total": 3, "succeeded": 2, "failed": 1})
        self.assertTrue(body["results"][0]["ok"])
        self.assertFalse(body["results"][1]["ok"])
        self.assertTrue(body["results"][1]["error"])
        self.assertTrue(body["results"][2]["ok"])
        with self.assertRaises(ApiError):
            self.api.post("/api/pdf/batch", {
                "operation": "encrypt",
                "files": [self.payload(self.doc)]})  # no password
        with self.assertRaises(ApiError):
            self.api.post("/api/pdf/batch", {
                "operation": "merge",
                "files": [self.payload(self.doc)]})

    def test_invalid_page_specs(self):
        cases = [
            ("extract-pages", {"pages": "9"}, "out of range"),
            ("extract-pages", {"pages": "1,1"}, "more than once"),
            ("extract-pages", {"pages": "3-1"}, "backwards"),
            ("extract-pages", {"pages": ""}, "required"),
            ("extract-pages", {"pages": "abc"}, "not a page number"),
            ("extract-pages", {"pages": [1, 7]}, "out of range"),
            ("split", {"ranges": "2,,3"}, "empty entry"),
        ]
        for op, extra, needle in cases:
            with self.assertRaises(ApiError) as cm:
                self.api.post(f"/api/pdf/{op}",
                              self.payload(self.doc, **extra))
            self.assertEqual(cm.exception.status, 400, (op, extra))
            self.assertIn(needle, cm.exception.message, (op, extra))

    def test_input_validation(self):
        with self.assertRaises(ApiError) as cm:
            self.api.post("/api/pdf/info",
                          self.payload(b"not a pdf", "x.pdf"))
        self.assertIn("does not look like a PDF", cm.exception.message)
        with self.assertRaises(ApiError):
            self.api.post("/api/pdf/info",
                          self.payload(self.doc, "x.txt"))
        with mock.patch.object(pdf_studio, "MAX_FILE_BYTES", 10):
            with self.assertRaises(ApiError) as cm:
                self.api.post("/api/pdf/info", self.payload(self.doc))
            self.assertEqual(cm.exception.status, 413)

    def test_originals_untouched(self):
        original = Path(self.tmp.name) / "original.pdf"
        original.write_bytes(self.doc)
        before = hashlib.sha256(original.read_bytes()).hexdigest()
        for path, extra in [("/api/pdf/compress", {}),
                            ("/api/pdf/rotate", {"angle": 180}),
                            ("/api/pdf/delete-pages", {"pages": "1"})]:
            _, body = self.api.post(path, self.payload(self.doc, **extra))
            self.assertNotEqual(Path(body["output"]["path"]), original)
        self.assertEqual(
            hashlib.sha256(original.read_bytes()).hexdigest(), before)


if __name__ == "__main__":
    unittest.main()
