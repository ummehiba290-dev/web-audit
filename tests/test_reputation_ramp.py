import unittest
from datetime import datetime, timezone, timedelta

from reputation_ramp import evaluate_email_ramp, rolling_attempts_in_last_24h, reconcile_ghost_bounces, BASE_DAILY_CAP, MAX_AUTOMATIC_DAILY_CAP


class TestReputationRamp(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)

    def attempts(self, count, status="SENT"):
        stamp = (self.now - timedelta(days=1)).isoformat()
        return [{"attempted_at": stamp, "status": status, "email": f"u{i}@example.org"} for i in range(count)]

    def test_new_sender_has_full_24_daily_cap_without_adverse_evidence(self):
        result = evaluate_email_ramp([], [], self.now)
        self.assertEqual(BASE_DAILY_CAP, 24)
        self.assertEqual(MAX_AUTOMATIC_DAILY_CAP, 24)
        self.assertEqual(result["daily_cap"], 24)
        self.assertEqual(result["stage"], "active_24")
        self.assertFalse(result["circuit_breaker_active"])

    def test_send_volume_does_not_gate_24_daily_cap(self):
        for count in (0, 1, 30, 100, 250, 500):
            self.assertEqual(evaluate_email_ramp(self.attempts(count), [], self.now)["daily_cap"], 24)

    def test_bounce_rate_freezes_at_base_cap(self):
        attempts = self.attempts(30)
        attempts[0].update({
            "status": "BOUNCED", "message_id": "<campaign@ummehiba.com>",
            "sent_at": (self.now - timedelta(days=1)).isoformat(),
            "bounced_at": (self.now - timedelta(hours=23)).isoformat(),
            "bounce_original_message_id": "<campaign@ummehiba.com>",
            "bounce_received_at": (self.now - timedelta(hours=23)).isoformat(),
        })
        result = evaluate_email_ramp(attempts, [], self.now)
        self.assertEqual(result["daily_cap"], 0)
        self.assertTrue(result["circuit_breaker_active"])
        self.assertFalse(result["quality_ok"])

    def test_opt_out_rate_freezes_at_base_cap(self):
        leads = [{"status": "OPTED_OUT", "last_updated": self.now.isoformat()}]
        result = evaluate_email_ramp(self.attempts(30), leads, self.now)
        self.assertEqual(result["daily_cap"], 24)

    def test_unverified_spam_complaint_does_not_pause_sender(self):
        attempts = self.attempts(100)
        attempts[0]["status"] = "SPAM_COMPLAINT"
        result = evaluate_email_ramp(attempts, [], self.now)
        self.assertEqual(result["spam_complaints_30d"], 0)
        self.assertEqual(result["daily_cap"], 24)

    def test_recorded_spam_complaint_above_threshold_pauses_sender(self):
        attempts = self.attempts(500)
        attempts[0].update({
            "status": "SPAM_COMPLAINT",
            "complaint_feedback_id": "provider-feedback-123",
            "complaint_source": "PROVIDER_FEEDBACK_LOOP",
            "complaint_received_at": (self.now - timedelta(hours=1)).isoformat(),
        })
        result = evaluate_email_ramp(attempts, [], self.now)
        self.assertEqual(result["spam_complaints_30d"], 1)
        self.assertEqual(result["daily_cap"], 0)
        self.assertTrue(result["circuit_breaker_active"])

    def test_old_attempts_do_not_unlock_ramp(self):
        attempts = [{"attempted_at": (self.now - timedelta(days=31)).isoformat(), "status": "SENT"} for _ in range(200)]
        self.assertEqual(evaluate_email_ramp(attempts, [], self.now)["daily_cap"], 24)

    def test_legacy_ghost_bounce_is_not_counted_or_allowed_to_freeze_ramp(self):
        attempts = self.attempts(30)
        attempts[0]["status"] = "BOUNCED"
        result = evaluate_email_ramp(attempts, [], self.now)
        self.assertEqual(result["bounced_30d"], 0)
        self.assertTrue(result["quality_ok"])

    def test_reconcile_resets_unverified_ghost_bounces_and_lead_status(self):
        attempts = [{"email": "ghost@example.org", "status": "BOUNCED",
                     "attempted_at": (self.now - timedelta(days=1)).isoformat()}]
        leads = [{"email": "ghost@example.org", "status": "BOUNCED"}]
        reset = reconcile_ghost_bounces(attempts, leads, self.now)
        self.assertEqual(reset, 1)
        self.assertEqual(attempts[0]["status"], "SENT")
        self.assertEqual(leads[0]["status"], "PITCHED")
        self.assertNotIn("bounced_at", attempts[0])

    def test_rolling_24_hour_attempt_count(self):
        attempts = [
            {"attempted_at": (self.now - timedelta(hours=23)).isoformat()},
            {"attempted_at": (self.now - timedelta(hours=25)).isoformat()},
        ]
        self.assertEqual(rolling_attempts_in_last_24h(attempts, self.now), 1)


if __name__ == "__main__":
    unittest.main()
