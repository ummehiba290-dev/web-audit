import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import audit_hunter

class GlobalAuditSafetyTests(unittest.TestCase):
    def test_canonical_brand_lock(self):
        self.assertTrue(audit_hunter.brand_lock_ok())
        self.assertEqual(audit_hunter.OFFICIAL_EMAIL, "ummehiba290@gmail.com")
        self.assertEqual(audit_hunter.AUDIT_PORTAL_URL, "https://ummehiba290-dev.github.io/web-audit/")

    def test_phone_and_whatsapp_are_blocked(self):
        for value in ("Call +92 300 1234567", "https://wa.me/923001234567", "WhatsApp us"):
            with self.assertRaises(ValueError): audit_hunter.assert_no_phone_or_whatsapp(value)

    def test_safe_text_passes(self):
        audit_hunter.assert_no_phone_or_whatsapp("Contact us by official email.")

    def test_global_domain_normalization(self):
        self.assertEqual(audit_hunter.normalize_domain("https://www.example.co.uk/path"), "example.co.uk")
        self.assertEqual(audit_hunter.normalize_domain("example.com.au"), "example.com.au")
        self.assertEqual(audit_hunter.normalize_domain("example.pk"), "example.pk")

    def test_invalid_target_rejected(self):
        self.assertEqual(audit_hunter.normalize_domain(""), "")
        for value in ("javascript:alert(1)", "localhost", "not a domain"):
            with self.assertRaises(ValueError): audit_hunter.normalize_domain(value)

    def test_schema_detection(self):
        self.assertTrue(audit_hunter.detect_schema('<script type="application/ld+json">{}</script>')["detected"])
        self.assertFalse(audit_hunter.detect_schema("<html><body>plain</body></html>")["detected"])

    def test_real_response_headers_feed_diagnostics(self):
        with patch.object(audit_hunter, "_assert_public_host"), patch.object(audit_hunter, "safe_urlopen") as mocked:
            class Response:
                headers = {"Strict-Transport-Security": "max-age=31536000"}
                def __enter__(self): return self
                def __exit__(self, *args): return False
                def read(self, size): return b'<script type="application/ld+json">{}</script>'
            mocked.return_value = Response()
            result = audit_hunter.audit_domain("example.com")
        self.assertIsNotNone(result["ttfb_ms"])
        self.assertEqual(result["hsts"], "present")
        self.assertTrue(result["schema"]["detected"])

    def test_outreach_and_replies_are_off(self):
        self.assertFalse(audit_hunter.OUTREACH_ENABLED)
        self.assertFalse(audit_hunter.AUTO_REPLY_ENABLED)
        self.assertFalse(hasattr(audit_hunter, "dispatch_email"))

    def test_deduplication(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path.cwd()
            try:
                os.chdir(tmp)
                Path("audited_history.json").write_text('[{"domain":"example.com"}]', encoding="utf-8")
                with patch.object(audit_hunter, "audit_domain") as audit:
                    audit_hunter.run(["example.com"])
                audit.assert_not_called()
            finally: os.chdir(old)

if __name__ == "__main__": unittest.main()
