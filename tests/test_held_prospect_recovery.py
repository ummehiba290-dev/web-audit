import unittest

from ai_os import recover_untouched_held_crm_prospects


class TestHeldProspectRecovery(unittest.TestCase):
    def test_moves_only_untouched_held_records_back_to_queue(self):
        held = {"email": "held@clinic.com", "domain": "clinic.com", "status": "HELD_COMPLIANCE"}
        attempted = {"email": "sent@roofer.com", "domain": "roofer.com", "status": "HELD_COMPLIANCE"}
        pitched = {"email": "pitched@law.com", "domain": "law.com", "status": "HELD", "pitched_at": "2026-12-14T00:00:00Z"}
        suppressed = {"email": "stop@hvac.com", "domain": "hvac.com", "status": "HELD"}
        crm = {
            "leads": [held, attempted, pitched, suppressed],
            "outreach_attempts": [{"email": "sent@roofer.com", "domain": "roofer.com", "status": "ATTEMPTING"}],
            "suppression_list": ["stop@hvac.com"],
        }
        pool, count = recover_untouched_held_crm_prospects(crm, [])
        self.assertEqual(count, 1)
        self.assertEqual(pool, [held])
        self.assertEqual(crm["leads"], [attempted, pitched, suppressed])

    def test_does_not_duplicate_held_records_already_in_pending_queue(self):
        held = {"email": "held@clinic.com", "domain": "clinic.com", "status": "HELD_COMPLIANCE"}
        crm = {"leads": [held], "outreach_attempts": [], "suppression_list": []}
        pool, count = recover_untouched_held_crm_prospects(crm, [dict(held)])
        self.assertEqual(count, 1)
        self.assertEqual(len(pool), 1)


if __name__ == "__main__":
    unittest.main()
