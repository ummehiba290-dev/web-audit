import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import ai_os
from compliance import MANDATORY_FOOTER, CANONICAL_BUSINESS_POSTAL_ADDRESS, append_mandatory_footer
from strategist import generate_pitch


class TestExactMandatoryOutboundFooter(unittest.TestCase):
    def assert_exact_footer(self, body):
        self.assertTrue(body.endswith(MANDATORY_FOOTER))
        self.assertIn("Reply STOP to opt out", body)
        self.assertIn(CANONICAL_BUSINESS_POSTAL_ADDRESS, body)
        self.assertIn("This is an advertisement from Ummehiba Enterprises.", body)

    @patch("strategist.generate_text", return_value=None)
    def test_initial_pitch_ends_with_exact_footer(self, _mocked):
        rendered_pitch = generate_pitch({"business_name": "Example", "domain": "example.com"})["body"]
        self.assert_exact_footer(rendered_pitch)

    def test_footer_replaces_legacy_optout_and_is_idempotent(self):
        legacy = "Hello prospect.\nThis email is a business solicitation/advertisement.\nReply STOP and we will not contact you again."
        rendered = append_mandatory_footer(legacy)
        self.assert_exact_footer(rendered)
        self.assertEqual(append_mandatory_footer(rendered), rendered)

    def test_day_3_and_day_7_followups_end_with_exact_footer(self):
        for step in ("CORE_WEB_VITALS", "FINAL_BREAKUP"):
            with self.subTest(step=step):
                sent = {}
                class FakeCommander:
                    audit_mode = False
                    def send_email(self, recipient, subject, body):
                        sent["body"] = body
                        return True

                lead = {
                    "email": "office@example.com",
                    "domain": "example.com",
                    "business_name": "Example",
                    "status": "PITCHED",
                    "followups": [{
                        "step": step,
                        "due_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
                        "status": "PENDING",
                    }],
                }
                crm = {"leads": [lead], "suppression_list": [], "outreach_attempts": []}
                with (
                    patch.object(ai_os, "check_outreach_compliance", return_value=(True, "ok")),
                    patch.object(ai_os, "evaluate_email_ramp", return_value={"daily_cap": 10}),
                    patch.object(ai_os, "rolling_attempts_in_last_24h", return_value=0),
                ):
                    result = ai_os.dispatch_due_followups(FakeCommander(), crm)
                self.assertEqual(result["sent"], 1)
                self.assert_exact_footer(sent["body"])


if __name__ == "__main__":
    unittest.main()
