import unittest
from datetime import datetime, timezone, timedelta

from followup_manager import schedule_followups, due_followups, cancel_pending_followups


class TestEncryptedCrmFollowups(unittest.TestCase):
    def test_schedule_day_three_and_day_seven_only_after_confirmed_send(self):
        lead = {"status": "PITCHED"}
        start = datetime(2026, 12, 15, tzinfo=timezone.utc)
        self.assertEqual(schedule_followups(lead, start.isoformat()), 3)
        self.assertEqual([x["step"] for x in lead["followups"]], ["INITIAL_AUDIT_PITCH", "CORE_WEB_VITALS", "FINAL_BREAKUP"])
        self.assertEqual(lead["followups"][0]["status"], "SENT")
        self.assertEqual(lead["followups"][1]["due_at"], (start + timedelta(days=3)).isoformat())
        self.assertEqual(lead["followups"][2]["due_at"], (start + timedelta(days=7)).isoformat())
        self.assertFalse(lead["follow_up_1_sent"])
        self.assertFalse(lead["follow_up_2_sent"])
        self.assertEqual(lead["last_follow_up_date"], "")

    def test_rejects_schedule_before_confirmed_pitch(self):
        with self.assertRaises(ValueError):
            schedule_followups({"status": "READY_FOR_DISPATCH"}, datetime.now(timezone.utc).isoformat())

    def test_reply_cancels_all_pending_and_is_idempotent(self):
        lead = {"followups": [{"status": "PENDING"}, {"status": "SENT"}, {"status": "READY"}]}
        self.assertEqual(cancel_pending_followups(lead, "PROSPECT_REPLIED"), 2)
        self.assertEqual([x["status"] for x in lead["followups"]], ["CANCELLED", "SENT", "CANCELLED"])
        self.assertEqual(cancel_pending_followups(lead, "PROSPECT_REPLIED"), 0)

    def test_due_steps_only_for_pitched_unreplied_lead(self):
        now = datetime(2026, 12, 20, tzinfo=timezone.utc)
        lead = {"status": "PITCHED", "followups": [
            {"step": "CORE_WEB_VITALS", "due_at": (now - timedelta(seconds=1)).isoformat(), "status": "PENDING"},
            {"step": "FINAL_BREAKUP", "due_at": (now + timedelta(days=1)).isoformat(), "status": "PENDING"},
        ]}
        self.assertEqual(len(due_followups(lead, now)), 1)
        lead["last_reply"] = "Thanks"
        self.assertEqual(due_followups(lead, now), [])

    def test_due_followup_flags_prevent_duplicate_sends(self):
        now = datetime(2026, 12, 20, tzinfo=timezone.utc)
        lead = {"status": "PITCHED", "follow_up_1_sent": True, "follow_up_2_sent": False,
                "followups": [
                    {"step": "CORE_WEB_VITALS", "due_at": (now - timedelta(days=1)).isoformat(), "status": "PENDING"},
                    {"step": "FINAL_BREAKUP", "due_at": (now - timedelta(seconds=1)).isoformat(), "status": "PENDING"},
                ]}
        due = due_followups(lead, now)
        self.assertEqual([item["step"] for item in due], ["FINAL_BREAKUP"])
        self.assertEqual(lead["followups"][0]["status"], "CANCELLED")

    def test_opted_out_lead_never_has_due_followups(self):
        now = datetime(2026, 12, 20, tzinfo=timezone.utc)
        lead = {"status": "OPTED_OUT", "followups": [
            {"step": "CORE_WEB_VITALS", "due_at": (now - timedelta(days=1)).isoformat(), "status": "PENDING"}]}
        self.assertEqual(due_followups(lead, now), [])

if __name__ == "__main__":
    unittest.main()
