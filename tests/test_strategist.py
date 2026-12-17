import json
import unittest
from unittest.mock import patch

from strategist import generate_pitch


class TestGeminiDraftNormalization(unittest.TestCase):
    @patch.dict("os.environ", {"BUSINESS_POSTAL_ADDRESS": "Registered Office, London, SW1A 1AA"})
    @patch("strategist.generate_text")
    def test_accepts_backup_style_fenced_json_and_appends_required_footer(self, mocked):
        mocked.return_value = 'Backup model response:\n```json\n' + json.dumps({
            "subject": "Website support for example.com",
            "body": "Hello Example team, for example.com we offer the $199 Core Speed & Technical SEO Fix and the $499 Growth Suite. Which package interests you?",
            "tier": "$199 Core Speed & Technical SEO Fix / $499 Growth Suite"
        }) + '\n```'
        result = generate_pitch({"business_name": "Example", "domain": "example.com"}, {"reachable": True})
        self.assertTrue(result["ai_generated"])
        self.assertIn("ummehiba290@gmail.com", result["body"])
        self.assertIn("https://ummehiba290-dev.github.io/web-audit/", result["body"])
        self.assertIn("71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, United Kingdom", result["body"])
        self.assertIn("This is an advertisement from Ummehiba Enterprises.", result["body"])
        self.assertIn("Reply STOP to opt out", result["body"])
        from compliance import MANDATORY_FOOTER
        self.assertTrue(result["body"].endswith(MANDATORY_FOOTER))
        self.assertIn("Reply STOP to opt out", result["body"])
        self.assertNotIn("\\n", result["body"])
        self.assertIn("This email is a business solicitation/advertisement.", result["body"])

    @patch("strategist.generate_text", return_value=None)
    def test_deterministic_fallback_always_contains_canonical_email_and_exact_client_domain(self, mocked):
        lead = {"business_name": "Northstar Dental", "domain": "northstardental.co.uk"}
        result = generate_pitch(lead, audit=None)
        self.assertFalse(result["ai_generated"])
        self.assertIn("northstardental.co.uk", result["body"])
        self.assertIn("ummehiba290@gmail.com", result["body"])
        self.assertIn("https://ummehiba290-dev.github.io/web-audit/", result["body"])
        self.assertIn("reply STOP", result["body"])

    @patch.dict("os.environ", {"BUSINESS_POSTAL_ADDRESS": "Registered Office, London, SW1A 1AA"})
    @patch("strategist.generate_text")
    def test_rejects_valid_json_that_is_not_personalized(self, mocked):
        mocked.return_value = json.dumps({
            "subject": "Software services",
            "body": "Hello, we provide software services. Would you like to talk?",
            "tier": "Custom scope"
        })
        result = generate_pitch({"business_name": "Example", "domain": "example.com"}, {"reachable": True})
        self.assertFalse(result["ai_generated"])
        self.assertIn("reply STOP", result["body"])

    @patch("strategist.generate_text")
    def test_rejects_unapproved_brand_domains_and_emails(self, mocked):
        mocked.return_value = json.dumps({
            "subject": "Website question for example.com",
            "body": "Hello Example team, example.com may need a new portal. Visit https://ummehiba.com or contact info@ummehiba.com.",
            "tier": "Custom scope"
        })
        result = generate_pitch({"business_name": "Example", "domain": "example.com"}, {"reachable": True})
        self.assertFalse(result["ai_generated"])
        self.assertNotIn("ummehiba.com", result["body"])
        self.assertNotIn("info@ummehiba.com", result["body"])
        self.assertIn("https://ummehiba290-dev.github.io/web-audit/", result["body"])

    @patch("strategist.generate_text")
    def test_allows_only_canonical_brand_identity_and_lead_domain(self, mocked):
        mocked.return_value = json.dumps({
            "subject": "Website question for example.com",
            "body": "Hello Example team, for example.com we offer the $199 Core Speed & Technical SEO Fix and the $499 Growth Suite. Which package interests you?",
            "tier": "Custom scope"
        })
        result = generate_pitch({"business_name": "Example", "domain": "example.com"}, {"reachable": True})
        self.assertTrue(result["ai_generated"])
        self.assertEqual(result["body"].count("ummehiba290@gmail.com"), 1)
        self.assertEqual(result["body"].count("AuditOS: https://ummehiba290-dev.github.io/web-audit/"), 1)
        self.assertEqual(result["body"].count("Run a pre-filled website scan: https://ummehiba290-dev.github.io/web-audit/?url=example.com"), 1)


class TestOutboundContactSafety(unittest.TestCase):
    def test_blocks_phone_numbers_and_whatsapp_variants(self):
        from strategist import assert_no_phone_or_whatsapp
        for value in (
            "Call +92 300 1234567",
            "Call +1 (415) 555-0123",
            "WhatsApp us",
            "https://wa.me/923001234567",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    assert_no_phone_or_whatsapp(value)

    def test_allows_non_contact_numbers(self):
        from strategist import assert_no_phone_or_whatsapp
        assert_no_phone_or_whatsapp("TTFB was 120 ms; this email is from Ummehiba Enterprises.")


    @patch("strategist.generate_text", return_value=None)
    def test_verified_audit_metrics_are_appended_and_unmeasured_ttfb_is_omitted(self, mocked):
        result = generate_pitch(
            {"business_name": "Example", "domain": "example.com"},
            {"reachable": True, "ttfb_ms": None, "has_mobile_viewport": True,
             "has_json_ld": False, "has_hsts": False},
        )
        self.assertIn("Mobile viewport: present", result["body"])
        self.assertIn("Schema.org JSON-LD: missing", result["body"])
        self.assertIn("HSTS: missing", result["body"])
        self.assertNotIn("Measured TTFB:", result["body"])


if __name__ == "__main__":
    unittest.main()
