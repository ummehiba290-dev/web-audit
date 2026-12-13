import unittest
from pathlib import Path

from ai_os import classify_inbound_intent, has_explicit_deal_acceptance, extract_actual_domain, process_inbound_reply


class SalesIntentTests(unittest.TestCase):
    def test_pricing_request_is_not_a_closed_deal(self):
        self.assertEqual(
            classify_inbound_intent("buyer@example.com", "Pricing", "Please share your pricing and scope."),
            "PROPOSAL_REQUEST",
        )
        self.assertFalse(has_explicit_deal_acceptance("Pricing", "Please share your pricing and scope."))

    def test_explicit_acceptance_locks_deal(self):
        self.assertTrue(
            has_explicit_deal_acceptance("Re: Proposal", "We accept your proposal. Please start the project.")
        )

    def test_invoice_request_is_payment_attention_not_acceptance(self):
        self.assertEqual(
            classify_inbound_intent("buyer@example.com", "Next step", "Please send the invoice and payment link."),
            "PAYMENT_INTENT",
        )
        self.assertFalse(has_explicit_deal_acceptance("Next step", "Please send the invoice and payment link."))

    def test_payment_intent_never_fires_red_payment_alert(self):
        result = process_inbound_reply({"email": "buyer@example.com"}, "Please send the invoice and payment link.")
        self.assertEqual(result["intent"], "PAYMENT_INTENT")
        self.assertFalse(result["boss_alerted"])
        self.assertEqual(result["action"], "CRM_NOTIFICATION_ONLY")

    def test_search_redirect_domain_is_extracted(self):
        self.assertEqual(
            extract_actual_domain("https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fcontact"),
            "example.com",
        )
        self.assertEqual(extract_actual_domain("https://www.example.org/contact"), "example.org")
        self.assertEqual(
            extract_actual_domain("https://www.google.com/url?q=https%3A%2F%2Fexample.net%2Fcontact"),
            "example.net",
        )

    def test_opt_out_is_detected(self):
        self.assertEqual(
            classify_inbound_intent("buyer@example.com", "Re:", "Please stop emailing me."),
            "OPT_OUT",
        )


class FrontendSecurityTests(unittest.TestCase):
    def test_audit_portal_renders_measurements_as_text_not_html(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", html)
        self.assertIn("getElementById('scoreSpeed').textContent", html)
        self.assertIn("getElementById('scoreSeo').textContent", html)


if __name__ == "__main__":
    unittest.main()
