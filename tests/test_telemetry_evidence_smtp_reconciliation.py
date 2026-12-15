import contextlib
import hashlib
import io
import os
import unittest
from unittest.mock import patch

from boardroom import _sales_engine_run_row
from commander import EmailCommander
from compliance import _verified_osm_country, check_outreach_compliance
import scraper


class TestTelemetryAndEvidenceReconciliation(unittest.TestCase):
    def test_ready_count_never_falls_below_sends_and_held_reasons_cover_full_crm(self):
        held = [
            {"status": "HELD_COMPLIANCE", "eligibility_reason": "country evidence missing"},
            {"status": "HELD", "outreach_readiness_reason": "no mx"},
            {"status": "PITCHED"},
        ]
        row = _sales_engine_run_row({}, {
            "discovered_this_run": 3,
            "ready_before_send": 1,
            "emails_sent_count": 2,
            "crm_prospect_snapshot": held,
        })
        self.assertEqual(row["verified_ready_count"], 2)
        self.assertEqual(row["emails_sent_count"], 2)
        self.assertEqual(row["held_count"], 2)
        self.assertEqual(sum(row["hold_reason_counts"].values()), row["held_count"])

    def test_first_party_us_evidence_is_accepted_without_nominatim(self):
        lead = {
            "domain": "independent-dental-clinic.com",
            "country": "US",
            "country_code": "US",
            "country_verified": True,
            "country_source": "official_site_jsonld_address_country",
            "country_evidence": {
                "country": "US", "country_code": "US",
                "country_verified": True,
                "country_source": "official_site_jsonld_address_country",
            },
            "subscriber_type": "corporate",
        }
        self.assertEqual(_verified_osm_country(lead), "united states")
        with patch.dict(os.environ, {
            "OUTREACH_APPROVED_COUNTRIES": "US",
            "BUSINESS_POSTAL_ADDRESS": "71-75 Shelton Street, London, WC2H 9JQ",
            "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
        }):
            self.assertTrue(check_outreach_compliance(lead)[0])

    def test_non_us_network_and_aggregator_remain_blocked(self):
        ca = {
            "domain": "123dentist.com", "country": "US", "country_code": "US",
            "country_verified": True, "country_source": "official_site_jsonld_address_country",
            "country_evidence": {"country": "US", "country_verified": True},
            "subscriber_type": "corporate",
        }
        aggregator = {
            "domain": "technologyadvice.com", "country": "US", "country_code": "US",
            "country_verified": True, "country_source": "official_site_jsonld_address_country",
            "country_evidence": {"country": "US", "country_verified": True},
            "subscriber_type": "corporate",
        }
        self.assertEqual(_verified_osm_country(ca), "")
        self.assertEqual(_verified_osm_country(aggregator), "")
        self.assertFalse(scraper.is_local_smb_result("technologyadvice.com", "TechnologyAdvice", "business technology directory"))
        blocked = {"domain": "123dentist.com", "country_code": "US", "country_verified": True}
        result = scraper.refresh_us_prospect_evidence(blocked)
        self.assertFalse(result["country_verified"])
        self.assertFalse(blocked["country_verified"])

    def test_smtp_acceptance_log_contains_status_and_hash_but_no_recipient(self):
        class FakeSMTP:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def login(self, *args):
                return None
            def data(self, *args):
                return 250, b"2.0.0 accepted"
            def send_message(self, message):
                self.data(message.as_bytes())
                return {}

        commander = EmailCommander(
            user="ummehiba290@gmail.com",
            password="test-app-password",
            audit_mode=False,
        )
        output = io.StringIO()
        with patch("commander.smtplib.SMTP_SSL", return_value=FakeSMTP()), \
             patch("commander.time.sleep"), \
             patch.dict(os.environ, {
                 "BUSINESS_POSTAL_ADDRESS": "71-75 Shelton Street, London, WC2H 9JQ",
                 "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
             }), contextlib.redirect_stdout(output):
            self.assertTrue(commander.dispatch_cold_email(
                "private-recipient@example.com", "Test subject", "Test body"
            ))
        log = output.getvalue()
        self.assertIn("status=250", log)
        self.assertIn("message_id_sha256=", log)
        self.assertNotIn("private-recipient@example.com", log)
        self.assertEqual(commander.last_smtp_status, 250)
        self.assertEqual(len(commander.last_message_id_hash), 16)


if __name__ == "__main__":
    unittest.main()
