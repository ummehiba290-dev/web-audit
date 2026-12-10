import unittest
from datetime import datetime, timezone, timedelta

from reputation_ramp import evaluate_email_ramp, rolling_attempts_in_last_24h, reconcile_ghost_bounces


class TestReputationRamp(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)

    def attempts(self, count, status="SENT"):
        stamp = (self.now - timedelta(days=1)).isoformat()
        return [{"attempted_at": stamp, "status": status, "email": f"u{i}@example.org"} for i in range(count)]

    def test_new_sender_starts_at_six_during_reputation_warmup(self):
        result = evaluate_email_ramp([], [], self.now)
        self.assertEqual(result["daily_cap"], 6)
        self.assertEqual(result["stage"], "warmup_6")
        self.assertEqual(result["automatic_ceiling"], 36)

    def test_quality_and_volume_unlock_tiers(self):
        self.assertEqual(evaluate_email_ramp(self.attempts(30), [], self.now)["daily_cap"], 10)
        self.assertEqual(evaluate_email_ramp(self.attempts(75), [], self.now)["daily_cap"], 10)
        self.assertEqual(evaluate_email_ramp(self.attempts(100), [], self.now)["daily_cap"], 15)
        self.assertEqual(evaluate_email_ramp(self.attempts(250), [], self.now)["daily_cap"], 24)
        self.assertEqual(evaluate_email_ramp(self.attempts(500), [], self.now)["daily_cap"], 36)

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
        self.assertEqual(result["daily_cap"], 6)
        self.assertFalse(result["quality_ok"])

    def test_opt_out_rate_freezes_at_base_cap(self):
        leads = [{"status": "OPTED_OUT", "last_updated": self.now.isoformat()}]
        result = evaluate_email_ramp(self.attempts(30), leads, self.now)
        self.assertEqual(result["daily_cap"], 6)

    def test_old_attempts_do_not_unlock_ramp(self):
        attempts = [{"attempted_at": (self.now - timedelta(days=31)).isoformat(), "status": "SENT"} for _ in range(200)]
        self.assertEqual(evaluate_email_ramp(attempts, [], self.now)["daily_cap"], 6)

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
