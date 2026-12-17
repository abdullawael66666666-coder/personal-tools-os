"""Privacy (Sitr) tests: detection validity, modes, encrypted vault.

Direct handlers with temp dirs, same harness as test_knowledge_data.py.
Sample identifiers are the standard published test values (Visa test card,
Wikipedia IBAN example) and a synthetic Egyptian ID with a valid birth date.
"""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _load_module(name):
    """Import ptos.modules.<name> without executing the registry __init__
    (other streams may not have landed yet)."""
    import importlib
    try:
        return importlib.import_module(f"ptos.modules.{name}")
    except ImportError:
        import ptos
        pkg = types.ModuleType("ptos.modules")
        pkg.__path__ = [str(Path(ptos.__file__).parent / "modules")]
        sys.modules["ptos.modules"] = pkg
        try:
            return importlib.import_module(f"ptos.modules.{name}")
        finally:
            if sys.modules.get("ptos.modules") is pkg:
                del sys.modules["ptos.modules"]


privacy = _load_module("privacy")
from ptos.core import ApiError, Context, Request  # noqa: E402

CARD = "4111 1111 1111 1111"          # Luhn-valid test card
CARD_BAD = "4111 1111 1111 1112"      # Luhn-invalid
IBAN = "GB29 NWBK 6016 1331 9268 19"  # mod-97 valid
IBAN_BAD = "GB28 NWBK 6016 1331 9268 19"
EG_ID = "29001011234567"              # 1990-01-01, valid birth date
EG_ID_BAD = "29013011234567"          # month 13: invalid birth date
EMAIL = "ahmed.patient@example.com"
PHONE = "+20 100 123 4567"
API_KEY = "sk-abcdefghijklmnopqrstuvwxyz0123456789"
JWT = ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0"
       ".signaturepart123")
PASSPHRASE = "correct horse battery staple"


class PrivacyCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = Context(self.tmp.name)
        privacy.init(self.ctx)
        self.handlers = {(m, p): fn for m, p, fn in privacy.routes()}

    def tearDown(self):
        self.ctx.close()
        self.tmp.cleanup()

    def call(self, method, pattern, params=None, query=None, body=None):
        req = Request(self.ctx, params or {}, query or {}, body or {}, b"", {})
        result = self.handlers[(method, pattern)](req)
        if isinstance(result, tuple):
            return result
        return 200, result

    def analyze(self, text, **extra):
        _, res = self.call("POST", "/api/privacy/analyze",
                           body={"text": text, **extra})
        return res

    def sanitize(self, text, mode="pseudonymize", **extra):
        _, res = self.call("POST", "/api/privacy/sanitize",
                           body={"text": text, "mode": mode, **extra})
        return res

    def types_of(self, text, **extra):
        return [f["type"] for f in self.analyze(text, **extra)["findings"]]


class DetectionTest(PrivacyCase):
    def test_valid_card_iban_egyptian_id_detected(self):
        self.assertEqual(self.types_of(f"card {CARD} end"), ["CREDIT_CARD"])
        self.assertEqual(self.types_of(f"iban {IBAN} end"), ["IBAN"])
        self.assertEqual(self.types_of(f"id {EG_ID} end"), ["NATIONAL_ID"])

    def test_invalid_card_iban_egyptian_id_rejected(self):
        self.assertNotIn("CREDIT_CARD", self.types_of(f"card {CARD_BAD} end"))
        self.assertNotIn("IBAN", self.types_of(f"iban {IBAN_BAD} end"))
        self.assertNotIn("NATIONAL_ID", self.types_of(f"id {EG_ID_BAD} end"))

    def test_email_phone_api_key_jwt_detected(self):
        text = f"mail {EMAIL} phone {PHONE} key {API_KEY} jwt {JWT}"
        found = self.types_of(text)
        for expected in ("EMAIL", "PHONE", "API_KEY", "JWT"):
            self.assertIn(expected, found)

    def test_ordinary_numbers_survive(self):
        text = ("Order 12345: 42 items, total 1,250 EGP in 2026, room 101, "
                "ratio 3.14159, date 2026-12-17, page 7 of 300.")
        res = self.analyze(text)
        self.assertEqual(res["total"], 0)
        self.assertEqual(self.sanitize(text, "redact")["sanitized"], text)

    def test_analyze_hides_originals(self):
        text = f"mail {EMAIL} card {CARD} id {EG_ID}"
        res = self.analyze(text)
        blob = json.dumps(res)
        for original in (EMAIL, CARD, EG_ID, "ahmed.patient"):
            self.assertNotIn(original, blob)
        for finding in res["findings"]:
            self.assertIn("preview", finding)
            self.assertIn("confidence", finding)
            self.assertEqual(finding["position"]["start"], finding["start"])
            self.assertNotIn("value", finding)
        self.assertEqual(res["counts"]["EMAIL"], 1)
        self.assertIn("not guaranteed complete", res["warning"])

    def test_custom_terms_and_allowlist(self):
        text = f"Ahmed met Sara; mail {EMAIL} or public@example.org"
        res = self.sanitize(text, "redact", custom_terms=["Ahmed", "Sara"],
                            allowlist=["public@example.org"])
        self.assertNotIn("Ahmed", res["sanitized"])
        self.assertNotIn("Sara", res["sanitized"])
        self.assertNotIn(EMAIL, res["sanitized"])
        self.assertIn("public@example.org", res["sanitized"])
        self.assertEqual(res["counts"]["CUSTOM"], 2)

    def test_category_filter_and_min_confidence(self):
        text = f"Dr. Ahmed Samy, mail {EMAIL}"
        only_contact = self.analyze(text, categories=["contact"])
        self.assertEqual([f["type"] for f in only_contact["findings"]],
                         ["EMAIL"])
        strict = self.analyze(text, min_confidence=0.9)
        self.assertNotIn("PERSON", [f["type"] for f in strict["findings"]])
        loose = self.analyze(text, min_confidence=0.5)
        self.assertIn("PERSON", [f["type"] for f in loose["findings"]])
        # Explicit empty category list means none selected, not "all".
        self.assertEqual(self.analyze(text, categories=[])["total"], 0)

    def test_validation_errors(self):
        for body in ({"text": "x", "mode": "shred"},
                     {"text": "x", "categories": ["nope"]},
                     {"text": "x", "min_confidence": 2},
                     {"mode": "redact"}):
            with self.assertRaises(ApiError) as cm:
                self.call("POST", "/api/privacy/sanitize", body=body)
            self.assertEqual(cm.exception.status, 400, body)


class SanitizeModesTest(PrivacyCase):
    def test_pseudonymize_same_value_same_token_and_restore_by_mappings(self):
        text = f"{EMAIL} wrote; reply to {EMAIL} or other@example.com"
        res = self.sanitize(text)
        self.assertEqual(res["sanitized"].count("[EMAIL_1]"), 2)
        self.assertIn("[EMAIL_2]", res["sanitized"])
        self.assertNotIn(EMAIL, res["sanitized"])
        self.assertIsNone(res["session_id"])
        self.assertIn("NOT stored", res["warning"])  # no passphrase warning
        _, restored = self.call("POST", "/api/privacy/restore", body={
            "text": res["sanitized"], "mappings": res["mappings"]})
        self.assertEqual(restored["restored"], text)
        self.assertEqual(restored["restored_count"], 3)

    def test_redact_mask_hash(self):
        text = f"mail {EMAIL} card {CARD} again {EMAIL}"
        redacted = self.sanitize(text, "redact")["sanitized"]
        self.assertIn("[EMAIL_REDACTED]", redacted)
        self.assertIn("[CREDIT_CARD_REDACTED]", redacted)
        self.assertNotIn(EMAIL, redacted)

        masked = self.sanitize(text, "mask")["sanitized"]
        self.assertNotIn(EMAIL, masked)
        self.assertNotIn("4111", masked)
        self.assertIn("1111", masked)  # last 4 of the card stay visible

        hashed = self.sanitize(text, "hash")["sanitized"]
        self.assertNotIn(EMAIL, hashed)
        tokens = [t for t in hashed.split() if t.startswith("[EMAIL_")]
        self.assertEqual(len(tokens), 2)
        self.assertEqual(tokens[0], tokens[1])  # same value, same hash token


class VaultTest(PrivacyCase):
    def make_session(self):
        text = f"mail {EMAIL} card {CARD} id {EG_ID}"
        res = self.sanitize(text, passphrase=PASSPHRASE,
                            session_name="clinic note")
        self.assertTrue(res["session_id"])
        self.assertNotIn("mappings", res)  # mappings never returned
        self.assertNotIn(EMAIL, json.dumps(res))
        return text, res

    def test_vault_round_trip(self):
        text, res = self.make_session()
        _, restored = self.call("POST", "/api/privacy/restore", body={
            "text": res["sanitized"], "session_id": res["session_id"],
            "passphrase": PASSPHRASE})
        self.assertEqual(restored["restored"], text)
        self.assertEqual(restored["restored_count"], 3)

    def test_wrong_passphrase_is_honest_400(self):
        _, res = self.make_session()
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/privacy/restore", body={
                "text": res["sanitized"], "session_id": res["session_id"],
                "passphrase": "wrong passphrase"})
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("Wrong passphrase", cm.exception.message)

    def test_tampered_vault_fails_authentication(self):
        _, res = self.make_session()
        conn = self.ctx.db("privacy")
        row = conn.execute(
            "SELECT token, original FROM vault_mappings WHERE session_id=? "
            "LIMIT 1", (res["session_id"],)).fetchone()
        blob = bytearray(row["original"])
        blob[-1] ^= 0xFF
        with self.ctx.write("privacy") as write_conn:
            write_conn.execute(
                "UPDATE vault_mappings SET original=? "
                "WHERE session_id=? AND token=?",
                (bytes(blob), res["session_id"], row["token"]))
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/privacy/restore", body={
                "text": res["sanitized"], "session_id": res["session_id"],
                "passphrase": PASSPHRASE})
        self.assertEqual(cm.exception.status, 400)

    def test_plaintext_absent_from_db_file(self):
        self.make_session()
        conn = self.ctx.db("privacy")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db_bytes = b""
        for path in Path(self.tmp.name).glob("privacy.db*"):
            db_bytes += path.read_bytes()
        self.assertTrue(db_bytes)
        for original in (EMAIL, CARD, EG_ID, PASSPHRASE):
            self.assertNotIn(original.encode(), db_bytes)

    def test_sessions_list_metadata_only_and_delete(self):
        _, res = self.make_session()
        _, listing = self.call("GET", "/api/privacy/sessions")
        self.assertEqual(listing["count"], 1)
        session = listing["sessions"][0]
        self.assertEqual(session["id"], res["session_id"])
        self.assertEqual(session["name"], "clinic note")
        self.assertEqual(session["mapping_count"], 3)
        for secret_field in ("salt", "verifier", "original", "mappings"):
            self.assertNotIn(secret_field, session)

        _, deleted = self.call("DELETE", "/api/privacy/sessions/{id}",
                               params={"id": res["session_id"]})
        self.assertTrue(deleted["deleted"])
        _, listing = self.call("GET", "/api/privacy/sessions")
        self.assertEqual(listing["count"], 0)
        with self.assertRaises(ApiError) as cm:
            self.call("POST", "/api/privacy/restore", body={
                "text": res["sanitized"], "session_id": res["session_id"],
                "passphrase": PASSPHRASE})
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(ApiError):
            self.call("DELETE", "/api/privacy/sessions/{id}",
                      params={"id": res["session_id"]})


if __name__ == "__main__":
    unittest.main()
