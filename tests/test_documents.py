"""Document Intelligence tests: direct handlers, temp data dir, no registry."""
import base64
import io
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _load_module(name):
    """Import ptos.modules.<name> without executing the registry __init__
    (other streams may not have landed yet)."""
    try:
        import importlib
        return importlib.import_module(f"ptos.modules.{name}")
    except ImportError:
        import ptos
        pkg = types.ModuleType("ptos.modules")
        pkg.__path__ = [str(Path(ptos.__file__).parent / "modules")]
        sys.modules["ptos.modules"] = pkg
        try:
            import importlib
            return importlib.import_module(f"ptos.modules.{name}")
        finally:
            # Leave the real registry importable for other test files.
            if sys.modules.get("ptos.modules") is pkg:
                del sys.modules["ptos.modules"]


documents = _load_module("documents")
from ptos.core import ApiError, Context, Request  # noqa: E402


def make_docx(paragraphs):
    body = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
        zf.writestr("[Content_Types].xml", "<Types/>")
    return buf.getvalue()


class DocumentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        documents.init(self.ctx)
        self.handlers = {(m, p): fn for m, p, fn in documents.routes()}

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def call(self, method, pattern, params=None, query=None, body=None):
        req = Request(self.ctx, params or {}, query or {}, body or {}, b"", {})
        result = self.handlers[(method, pattern)](req)
        if isinstance(result, tuple):
            return result
        return 200, result

    def import_doc(self, **body):
        return self.call("POST", "/api/documents", body=body)

    # -- import / extraction ------------------------------------------------
    def test_import_text_counts_and_get(self):
        status, doc = self.import_doc(
            title="Notes", filename="notes.txt",
            content_text="alpha beta gamma\ndelta",
        )
        self.assertEqual(status, 201)
        self.assertFalse(doc["duplicate"])
        self.assertEqual(doc["word_count"], 4)
        self.assertEqual(doc["char_count"], len("alpha beta gamma\ndelta"))
        self.assertIsNone(doc["warning"])
        status, fetched = self.call("GET", "/api/documents/{id}", params={"id": doc["id"]})
        self.assertEqual(status, 200)
        self.assertEqual(fetched["content_text"], "alpha beta gamma\ndelta")

    def test_docx_extraction(self):
        data = make_docx(["First paragraph here.", "Second one follows."])
        status, doc = self.import_doc(
            filename="lecture.docx",
            content_b64=base64.b64encode(data).decode(),
        )
        self.assertEqual(status, 201)
        self.assertEqual(doc["content_text"], "First paragraph here.\nSecond one follows.")
        self.assertEqual(doc["title"], "lecture")
        self.assertIsNone(doc["warning"])

    def test_docx_no_text_warns_not_silent(self):
        data = make_docx([])
        status, doc = self.import_doc(
            filename="scanned.docx",
            content_b64=base64.b64encode(data).decode(),
        )
        self.assertEqual(status, 201)
        self.assertEqual(doc["content_text"], "")
        self.assertIsNotNone(doc["warning"])
        self.assertIn("No extractable text", doc["warning"])
        self.assertIn("OCR is not supported", doc["warning"])

    def test_docx_invalid_zip_400(self):
        with self.assertRaises(ApiError) as cm:
            self.import_doc(
                filename="fake.docx",
                content_b64=base64.b64encode(b"not a zip").decode(),
            )
        self.assertEqual(cm.exception.status, 400)

    def test_pdf_without_pypdf_honest_400(self):
        try:
            import pypdf  # noqa: F401
            self.skipTest("pypdf installed; absent-extra path not applicable")
        except ImportError:
            pass
        with self.assertRaises(ApiError) as cm:
            self.import_doc(
                filename="paper.pdf",
                content_b64=base64.b64encode(b"%PDF-1.4 fake").decode(),
            )
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("pypdf", cm.exception.message)
        # Nothing was stored.
        _, listing = self.call("GET", "/api/documents")
        self.assertEqual(listing["count"], 0)

    def test_html_and_json_extraction(self):
        _, doc = self.import_doc(
            filename="page.html",
            content_text="<html><head><style>x{}</style></head>"
                         "<body><h1>Title</h1><p>Hello <b>world</b></p>"
                         "<script>alert(1)</script></body></html>",
        )
        self.assertIn("Title", doc["content_text"])
        self.assertIn("Hello", doc["content_text"])
        self.assertNotIn("alert", doc["content_text"])
        self.assertNotIn("<p>", doc["content_text"])

        _, doc = self.import_doc(filename="data.json", content_text='{"a": 1}')
        self.assertIn('"a": 1', doc["content_text"])
        _, doc = self.import_doc(filename="bad.json", content_text="{oops")
        self.assertIsNotNone(doc["warning"])

    # -- dedupe / unsupported ----------------------------------------------
    def test_dedupe_same_content(self):
        _, first = self.import_doc(filename="a.txt", content_text="same text body")
        status, second = self.import_doc(
            title="Different title", filename="b.md", content_text="same text body"
        )
        self.assertEqual(status, 200)
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["id"], first["id"])
        _, listing = self.call("GET", "/api/documents")
        self.assertEqual(listing["count"], 1)

    def test_unsupported_type_400_lists_supported(self):
        with self.assertRaises(ApiError) as cm:
            self.import_doc(filename="photo.png", content_text="...")
        self.assertEqual(cm.exception.status, 400)
        self.assertIn(".docx", cm.exception.message)
        self.assertIn(".txt", cm.exception.message)

    def test_missing_content_400(self):
        with self.assertRaises(ApiError) as cm:
            self.import_doc(filename="a.txt")
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(ApiError):
            self.import_doc(filename="a.docx", content_text="text not b64")

    # -- search / export / delete ------------------------------------------
    def test_search_with_snippet_and_escaping(self):
        self.import_doc(filename="a.txt", content_text="The mitochondria is the powerhouse.")
        self.import_doc(filename="b.txt", content_text="Ribosomes make proteins. 100% sure.")
        _, res = self.call("GET", "/api/documents", query={"q": "mitochondria"})
        self.assertEqual(res["count"], 1)
        self.assertIn("mitochondria", res["documents"][0]["snippet"])
        # LIKE wildcards in the query are literal, not patterns.
        _, res = self.call("GET", "/api/documents", query={"q": "100%"})
        self.assertEqual(res["count"], 1)
        _, res = self.call("GET", "/api/documents", query={"q": "%"})
        self.assertEqual(res["count"], 1)  # only the doc containing a literal %
        _, res = self.call("GET", "/api/documents", query={"q": "nonexistent"})
        self.assertEqual(res["count"], 0)

    def test_export_txt_and_md(self):
        _, doc = self.import_doc(title="My Doc", filename="my doc.txt",
                                 content_text="body text")
        _, out = self.call("GET", "/api/documents/{id}/export",
                           params={"id": doc["id"]}, query={"format": "txt"})
        self.assertEqual(out["filename"], "my-doc.txt")
        self.assertEqual(out["content"], "body text")
        _, out = self.call("GET", "/api/documents/{id}/export",
                           params={"id": doc["id"]}, query={"format": "md"})
        self.assertEqual(out["filename"], "my-doc.md")
        self.assertTrue(out["content"].startswith("# My Doc"))
        self.assertIn("body text", out["content"])
        with self.assertRaises(ApiError) as cm:
            self.call("GET", "/api/documents/{id}/export",
                      params={"id": doc["id"]}, query={"format": "docx"})
        self.assertEqual(cm.exception.status, 400)

    def test_delete_and_404(self):
        _, doc = self.import_doc(filename="a.txt", content_text="to delete")
        status, out = self.call("DELETE", "/api/documents/{id}", params={"id": doc["id"]})
        self.assertEqual(status, 200)
        self.assertTrue(out["deleted"])
        with self.assertRaises(ApiError) as cm:
            self.call("GET", "/api/documents/{id}", params={"id": doc["id"]})
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(ApiError):
            self.call("DELETE", "/api/documents/{id}", params={"id": doc["id"]})

    def test_persistence_across_contexts(self):
        _, doc = self.import_doc(filename="a.txt", content_text="durable words")
        self.ctx.close()
        self.ctx = Context(self.tmp.name)
        documents.init(self.ctx)  # idempotent
        _, fetched = self.call("GET", "/api/documents/{id}", params={"id": doc["id"]})
        self.assertEqual(fetched["content_text"], "durable words")


if __name__ == "__main__":
    unittest.main()
