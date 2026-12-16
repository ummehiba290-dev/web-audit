import unittest
from unittest.mock import patch

import scraper
from ai_os import is_dispatch_ready_us_discovery_candidate
from country_verification import verify_us_secondary_evidence


class TestHunterPullRequestSmoke(unittest.TestCase):
    def test_offline_discovery_qualification_smoke(self):
        self.assertTrue(scraper.is_local_smb_result(
            "sample-dental.com", "Sample Dental Clinic", "Independent dentist"
        ))
        self.assertFalse(scraper.is_local_smb_result(
            "technologyadvice.com", "TechnologyAdvice", "Business technology directory"
        ))
        self.assertFalse(scraper.is_local_smb_result(
            "123dentist.com", "123Dentist", "Canadian dental network"
        ))

    def test_first_party_us_country_evidence_is_deterministic(self):
        page = '''<script type="application/ld+json">
        {"@type":"Dentist","address":{"@type":"PostalAddress","streetAddress":"1200 Main Street","addressLocality":"Houston","addressRegion":"TX","postalCode":"77002","addressCountry":"US"}}
        </script>'''
        evidence = verify_us_secondary_evidence(
            "sample-dental.com", page, "", "US independent dentists"
        )
        self.assertTrue(evidence["country_verified"])
        self.assertEqual(evidence["country"], "US")
        self.assertEqual(evidence["country_source"], "official_site_schema_postal_address")

    @patch("ai_os.check_outreach_compliance", return_value=(True, "offline fixture eligible"))
    def test_synthetic_us_smb_leads_reach_verified_ready_without_dispatch(self, _compliance):
        samples = [
            ("Sample Dental Clinic", "sample-dental.example"),
            ("Sample Medical Clinic", "sample-medical.example"),
            ("Sample Roofing", "sample-roofing.example"),
            ("Sample Accounting", "sample-accounting.example"),
            ("Sample HVAC", "sample-hvac.example"),
            ("Sample Law Office", "sample-law.example"),
        ]
        for name, domain in samples:
            candidate = {
                "business_name": name, "domain": domain,
                "email": "office@" + domain,
                "country": "US", "country_code": "US",
                "country_verified": True, "postal_verified": True,
                "email_mx_verified": True, "status": "VERIFIED_READY",
            }
            self.assertTrue(is_dispatch_ready_us_discovery_candidate(candidate))
            print(f"[HUNTER DRY-RUN] {name} | country=US VERIFIED | DNS MX=PASS (fixture) | VERIFIED_READY | NO SEND")


if __name__ == "__main__":
    unittest.main()
