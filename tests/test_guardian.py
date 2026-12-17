import json
import os
import unittest
import urllib.error
from unittest.mock import patch

from guardian import deterministic_pitch, ensure_compliant_pitch, retry_operation, notify_red_alert


class GuardianTests(unittest.TestCase):
    def test_deterministic_pitch_contains_client_domain_and_required_identity(self):
        lead = {"business_name": "Northstar Dental", "domain": "northstardental.co.uk"}
        draft = deterministic_pitch(lead)
        self.assertIn("Northstar Dental", draft["body"])
        self.assertIn("northstardental.co.uk", draft["body"])
        self.assertIn("ummehiba290@gmail.com", draft["body"])
        self.assertIn("https://ummehiba290-dev.github.io/web-audit/", draft["body"])
        self.assertIn("Reply STOP to opt out", draft["body"])
        self.assertIn("This is an advertisement from Ummehiba Enterprises.", draft["body"])

    def test_noncompliant_ai_draft_is_replaced_with_deterministic_fallback(self):
        lead = {"business_name": "Example", "domain": "example.com"}
        bad = {"subject": "Hello", "body": "Contact info@ummehiba.com", "tier": "Custom"}
        repaired = ensure_compliant_pitch(bad, lead)
        self.assertFalse(repaired["ai_generated"])
        self.assertIn("example.com", repaired["body"])
        self.assertIn("ummehiba290@gmail.com", repaired["body"])
        self.assertNotIn("info@ummehiba.com", repaired["body"])

    def test_compliant_draft_is_preserved(self):
        lead = {"business_name": "Example", "domain": "example.com"}
        draft = deterministic_pitch(lead)
        draft["ai_generated"] = True
        checked = ensure_compliant_pitch(draft, lead)
        self.assertTrue(checked["ai_generated"])

    def test_retry_operation_uses_exponential_backoff_for_429_and_5xx(self):
        attempts = []
        delays = []
        def operation():
            attempts.append(1)
            if len(attempts) < 4:
                raise urllib.error.HTTPError("https://api.example", 429, "rate limited", {}, None)
            return "recovered"
        result = retry_operation(operation, component="test.api", attempts=4, sleep=delays.append)
        self.assertEqual(result, "recovered")
        self.assertEqual(len(attempts), 4)
        self.assertEqual(delays, [1.0, 2.0, 4.0])

    def test_authentication_failure_is_not_retried(self):
        attempts = []
        def operation():
            attempts.append(1)
            raise urllib.error.HTTPError("https://api.example", 401, "unauthorized", {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            retry_operation(operation, component="test.auth", sleep=lambda _: None)
        self.assertEqual(len(attempts), 1)

    @patch.dict(os.environ, {}, clear=True)
    def test_red_alert_without_webhook_fails_closed_and_returns_false(self):
        self.assertFalse(notify_red_alert("test.component", RuntimeError("service unavailable")))


if __name__ == "__main__":
    unittest.main()
