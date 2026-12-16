import json
import os
import tempfile
import unittest
from unittest.mock import patch

import country_verification as cv


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return json.dumps(self.payload).encode("utf-8")


class TestCountryVerification(unittest.TestCase):
    def setUp(self):
        cv._CACHE.clear()
        cv._LAST_REQUEST_AT = None

    def test_targeted_tld_hints_are_not_claimed_as_verified(self):
        self.assertEqual(cv.country_hint_from_domain("shop.co.uk"), "GB")
        self.assertEqual(cv.country_hint_from_domain("company.com.au"), "AU")
        self.assertEqual(cv.country_hint_from_domain("company.ca"), "CA")
        self.assertEqual(cv.country_hint_from_domain("company.ae"), "AE")
        self.assertEqual(cv.country_hint_from_domain("company.com"), "")

    def test_extracts_public_postal_address_from_jsonld(self):
        page = '''<script type="application/ld+json">
        {"@type":"Organization","address":{"@type":"PostalAddress",
        "streetAddress":"10 Main Road","addressLocality":"London",
        "postalCode":"SW1A 1AA","addressCountry":"United Kingdom"}}
        </script>'''
        address = cv.public_postal_address_from_jsonld(page)
        self.assertIn("10 Main Road", address)
        self.assertIn("London", address)

    @patch.object(cv, "safe_urlopen")
    def test_osm_address_result_sets_verified_country_and_keeps_tld_hint(self, mocked):
        cv._CACHE.clear()
        mocked.return_value = FakeResponse([{"address": {"country_code": "gb", "country": "United Kingdom"}}])
        result = cv.verify_business_country("example.co.uk", "10 Main Road, London, SW1A 1AA")
        self.assertEqual(result["country"], "GB")
        self.assertTrue(result["country_verified"])
        self.assertEqual(result["country_source"], "openstreetmap_nominatim_business_address")
        self.assertEqual(result["country_tld_hint"], "GB")

    @patch.object(cv, "safe_urlopen")
    def test_nominatim_structured_us_business_address_is_verified(self, mocked):
        cv._CACHE.clear()
        mocked.return_value = FakeResponse([{
            "address": {
                "road": "Main Street", "city": "Houston", "state": "Texas",
                "postcode": "77002", "country_code": "us", "country": "United States",
            }
        }])
        result = cv.verify_business_country(
            "independent-dentist.example",
            "1200 Main Street, Houston, Texas 77002, United States",
        )
        self.assertEqual(result["country"], "US")
        self.assertEqual(result["country_name"], "United States")
        self.assertTrue(result["country_verified"])
        self.assertEqual(result["country_source"], "openstreetmap_nominatim_business_address")
        self.assertEqual(result["country_evidence"]["country"], "US")

    @patch.object(cv, "safe_urlopen", side_effect=OSError("offline"))
    @patch.object(cv.time, "sleep")
    def test_osm_failure_retries_but_does_not_promote_tld_hint(self, mocked_sleep, mocked):
        cv._CACHE.clear()
        result = cv.verify_business_country("example.co.uk", "10 Main Road, London, SW1A 1AA")
        self.assertEqual(result["country"], "")
        self.assertFalse(result["country_verified"])
        self.assertTrue(result["country_tld_hint_only"])
        self.assertEqual(mocked.call_count, cv.MAX_LOOKUP_ATTEMPTS)
        self.assertNotIn("10 main road, london, sw1a 1aa", cv._CACHE)


    @patch.object(cv, "safe_urlopen")
    @patch.object(cv.time, "sleep")
    def test_transient_osm_failure_retries_then_caches_structured_verified_evidence(self, mocked_sleep, mocked):
        cv._CACHE.clear()
        mocked.side_effect = [OSError("temporary network issue"),
                              FakeResponse([{"address": {"country_code": "gb", "country": "United Kingdom"}}])]
        result = cv.verify_business_country("example.co.uk", "10 Main Road, London, SW1A 1AA")
        self.assertTrue(result["country_verified"])
        self.assertEqual(result["country_evidence"]["country"], "GB")
        self.assertEqual(result["country_evidence"]["source"], "openstreetmap_nominatim_business_address")
        self.assertEqual(mocked.call_count, 2)
        mocked_sleep.assert_called_once()

    def test_verified_osm_country_code_passes_country_check_but_requires_documented_lia(self):
        from compliance import check_outreach_compliance
        lead = {
            "country": "", "country_code": "GB", "country_verified": True,
            "country_source": "openstreetmap_nominatim_structured_result",
            "subscriber_type": "corporate",
            "legitimate_interests_assessment": {
                "status": "approved", "purpose": "Relevant B2B website audit",
                "necessity": "No less intrusive practical route identified",
                "balancing_test": "Rights, expectations and safeguards reviewed",
                "reviewed_by": "Compliance reviewer",
                "reviewed_at": "2026-12-09T10:00:00Z",
            },
        }
        with patch.dict(os.environ, {
            "OUTREACH_APPROVED_COUNTRIES": "US,GB,CA,AU,AE",
            "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
            "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
            "UK_B2B_LIA_POLICY_APPROVED": "true",
            "UK_B2B_LIA_REVIEWER": "Compliance Owner",
            "UK_B2B_LIA_REVIEWED_AT": "2026-12-10",
        }, clear=False):
            allowed, reason = check_outreach_compliance(lead)
        self.assertTrue(allowed, reason)

    def test_unverified_country_code_is_not_trusted(self):
        from compliance import check_outreach_compliance
        lead = {"country_code": "GB", "country_verified": False,
                "country_source": "openstreetmap_nominatim"}
        allowed, reason = check_outreach_compliance(lead)
        self.assertFalse(allowed)
        self.assertIn("country", reason.lower())

    def test_country_lookup_cache_persists_between_workflow_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_path = os.path.join(directory, "country_cache.json")
            original_path = cv.CACHE_FILE
            try:
                cv.CACHE_FILE = cache_path
                cv._CACHE.clear()
                cv._CACHE["10 main road, london"] = ("GB", "United Kingdom")
                cv._save_persistent_cache()
                cv._CACHE.clear()
                cv._load_persistent_cache()
                self.assertEqual(cv._CACHE["10 main road, london"]["country"], "GB")
                self.assertEqual(cv._CACHE["10 main road, london"]["source"], "openstreetmap_nominatim_business_address")
            finally:
                cv.CACHE_FILE = original_path
                cv._CACHE.clear()


    def test_official_jsonld_us_country_verifies_without_nominatim(self):
        page = '''<script type="application/ld+json">
        {"@type":"LocalBusiness","address":{"@type":"PostalAddress","streetAddress":"1200 Main Street","addressLocality":"Houston","addressRegion":"TX","postalCode":"77002","addressCountry":"US"}}
        </script>'''
        result = cv.verify_us_secondary_evidence("example.com", page)
        self.assertTrue(result["country_verified"])
        self.assertEqual(result["country"], "US")
        self.assertEqual(result["country_source"], "official_site_schema_postal_address")

    def test_official_state_and_zip_verifies_us(self):
        page = "<footer>1200 Main Street, Houston, Texas 77002</footer>"
        result = cv.verify_us_secondary_evidence("example.com", page)
        self.assertTrue(result["country_verified"])
        self.assertEqual(result["country_source"], "official_site_city_state_zip")
        self.assertTrue(result["postal_verified"])
        self.assertEqual(result["country_code"], "us")

    def test_us_phone_alone_does_not_verify_country(self):
        page = "<footer>Call (713) 555-0123</footer>"
        result = cv.verify_us_secondary_evidence("example.com", page)
        self.assertFalse(result["country_verified"])

    def test_target_city_state_must_match_official_site(self):
        page = "<footer>1200 Main Street, Houston, Texas 77002 — Call +1 (713) 555-0123</footer>"
        result = cv.verify_us_secondary_evidence("example.com", page, discovery_context="Houston, Texas dentist")
        self.assertTrue(result["country_verified"])
        self.assertEqual(result["country_source"], "official_site_city_state_zip")

    def test_us_state_zip_abbreviations_verify_across_multiple_states(self):
        samples = [
            ("1200 Main Street, Houston, TX 77002", "official_site_city_state_zip"),
            ("88 Ocean Drive, Miami, FL 33139", "official_site_city_state_zip"),
            ("500 Pine Street, Seattle, WA 98101", "official_site_city_state_zip"),
            ("40 Boylston Street, Boston, MA 02116", "official_site_city_state_zip"),
        ]
        for address, expected_source in samples:
            with self.subTest(address=address):
                result = cv.verify_us_secondary_evidence("example.com", f"<address>{address}</address>")
                self.assertTrue(result["country_verified"])
                self.assertEqual(result["country_source"], expected_source)

    def test_isolated_state_zip_mention_does_not_verify_us(self):
        page = "<p>We serve Texas and have clients in ZIP 77002.</p>"
        result = cv.verify_us_secondary_evidence("example.com", page)
        self.assertFalse(result["country_verified"])

    def test_schema_postal_address_requires_complete_first_party_fields(self):
        page = '''<script type="application/ld+json">
        {"@type":"LocalBusiness","address":{"@type":"PostalAddress",
         "addressLocality":"Houston","addressRegion":"TX","postalCode":"77002",
         "addressCountry":"US"}}
        </script>'''
        result = cv.verify_us_secondary_evidence("example.com", page)
        self.assertFalse(result["country_verified"])


if __name__ == "__main__":
    unittest.main()
