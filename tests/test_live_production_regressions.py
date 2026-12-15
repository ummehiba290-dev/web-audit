import unittest
from contextlib import redirect_stdout
from io import StringIO

from ai_os import _log_requalification_summary, process_inbound_replies
from scraper import is_local_smb_result, _is_role_relevant_business_mailbox
from compliance import _commercial_smb_contact_allowed


class LiveProductionRegressionTests(unittest.TestCase):
    def test_agency_workflow_saves_crm_cache_after_cycle_failure(self):
        from pathlib import Path
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "agency.yml").read_text(encoding="utf-8")
        step = workflow.split("- name: Save encrypted CRM state for the next cycle", 1)[1].split("- name:", 1)[0]
        self.assertIn("if: always()", step)

    def test_agency_workflow_saves_crm_cache_after_cycle_failure(self):
        from pathlib import Path
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "agency.yml").read_text(encoding="utf-8")
        step = workflow.split("- name: Save encrypted CRM state for the next cycle", 1)[1].split("- name:", 1)[0]
        self.assertIn("if: always()", step)

    def test_post_send_cycle_summary_json_serialization(self):
        output = StringIO()
        with redirect_stdout(output):
            _log_requalification_summary({"transitioned_to_ready": 1, "excluded_or_suppressed": 2})
        self.assertIn('"transitioned_to_ready": 1', output.getvalue())

    def test_permanent_dsn_suppresses_even_without_persisted_send_record(self):
        class FakeCommander:
            def fetch_inbound_replies(self):
                return [{"uid": "dsn-550", "from": "mailer-daemon@googlemail.com",
                         "subject": "Delivery Status Notification (Failure)",
                         "body": "550 NoSuchUser — Address not found", "is_bounce": True,
                         "hard_bounce": True, "bounced_recipient": "press@roofingcontractors.org"}]
        crm = {"leads": [{"email": "press@roofingcontractors.org", "status": "PENDING"}], "outreach_attempts": []}
        stats = process_inbound_replies(FakeCommander(), crm)
        self.assertEqual(stats["bounces_processed"], 1)
        self.assertIn("press@roofingcontractors.org", crm["suppression_list"])
        self.assertEqual(crm["leads"][0]["status"], "BOUNCED")

    def test_noncommercial_domains_and_nonbuyer_prefixes_are_rejected(self):
        for domain in ("roofingcontractors.org", "city.gov", "college.edu", "base.mil"):
            self.assertFalse(is_local_smb_result(domain, "roofing contractor", "local roofing services"))
            self.assertFalse(_commercial_smb_contact_allowed({"domain": domain, "email": "owner@" + domain})[0])
        prefixes = ("press", "media", "pr", "news", "noreply", "no-reply", "donotreply", "abuse", "postmaster", "webmaster", "privacy", "legal", "dmca", "jobs", "careers", "hr", "billing")
        for prefix in prefixes:
            self.assertFalse(_is_role_relevant_business_mailbox(prefix + "@acme.com"), prefix)
            self.assertFalse(_commercial_smb_contact_allowed({"domain": "acme.com", "email": prefix + "@acme.com"})[0], prefix)


if __name__ == "__main__":
    unittest.main()
