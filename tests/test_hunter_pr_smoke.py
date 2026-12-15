import unittest

import scraper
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
        {"@type":"Dentist","address":{"@type":"PostalAddress","addressCountry":"US"}}
        </script>'''
        evidence = verify_us_secondary_evidence(
            "sample-dental.com", page, "", "US independent dentists"
        )
        self.assertTrue(evidence["country_verified"])
        self.assertEqual(evidence["country"], "US")
        self.assertEqual(evidence["country_source"], "official_site_jsonld_address_country")


if __name__ == "__main__":
    unittest.main()
