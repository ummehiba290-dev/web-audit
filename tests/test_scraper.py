import unittest
from unittest.mock import patch

import discovery_fallback
import scraper
import ai_os


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.body.encode("utf-8")


class TestScraperResilience(unittest.TestCase):
    # Regression coverage for challenge rotation and strict lead qualification.
    @patch.object(discovery_fallback, "safe_urlopen")
    def test_http_202_challenge_is_not_parsed_as_search_results(self, mocked):
        mocked.return_value = FakeResponse(202, "<html>captcha verify you are human</html>")
        results = discovery_fallback._fetch(
            "ddg-html", "https://html.duckduckgo.com/html/?q=dentist", 5
        )
        self.assertEqual(results, [])

    @patch.object(discovery_fallback.time, "sleep")
    @patch.object(discovery_fallback, "_fetch")
    def test_empty_or_challenge_provider_rotates_with_bounded_backoff(self, mocked_fetch, mocked_sleep):
        mocked_fetch.side_effect = [[], [], [{"link": "https://example.com", "title": "Local dentist"}]]
        result = discovery_fallback.duckduckgo_search_payload("dentist Houston TX")
        self.assertEqual(result["provider"], "bing")
        self.assertEqual(len(result["organic_results"]), 1)
        self.assertEqual([call.args[0] for call in mocked_sleep.call_args_list], [1, 2])

    def test_free_mailbox_never_qualifies_as_business_domain_contact(self):
        self.assertFalse(scraper.is_business_email_for_domain("clinic@gmail.com", "clinic.example"))
        self.assertTrue(scraper.is_business_email_for_domain("office@clinic.example", "www.clinic.example"))

    @patch.object(scraper, "is_valid_email_and_mx", return_value=False)
    def test_mx_failure_blocks_email_verification(self, mocked_mx):
        self.assertFalse(scraper.verify_lead_email("office@clinic.example", check_mx=True))
        mocked_mx.assert_called_once_with("office@clinic.example", check_dns=True)

    @patch.object(scraper, "_email_sources_from_site", return_value=[
        {"email": "office@houstondental.example", "source_url": "https://houstondental.example/contact",
         "source_type": "public_contact_page"}
    ])
    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "verify_business_country", return_value={
        "country": "US", "country_name": "United States", "country_verified": True,
        "country_source": "openstreetmap_nominatim_business_address",
        "country_tld_hint": "", "country_tld_hint_only": False,
    })
    @patch.object(scraper, "_public_postal_address_from_site", return_value="1200 Main St, Houston, TX 77002, US")
    @patch.object(scraper, "_country_and_subscriber_type_from_site", return_value=("US", "corporate"))
    @patch.object(scraper, "duckduckgo_search_payload")
    def test_verified_us_candidate_is_reported_and_returned_as_verified_ready(
        self, search, _site_type, _address, _country, _mx, _emails
    ):
        search.return_value = {"organic_results": [{
            "link": "https://houstondental.example", "title": "Houston Dental Clinic",
            "snippet": "Independent dentist",
        }]}
        results = scraper.discover_verified_leads(
            query="dentist Houston TX", limit=5, use_serpapi=False
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "VERIFIED_READY")
        self.assertEqual(results[0]["candidate_outcome"], "VERIFIED_READY")
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["verified_ready"], 1)
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["outcomes"]["VERIFIED_READY"], 1)
        queue = ai_os.merge_discovered_prospects([], results)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["status"], "VERIFIED_READY")
        known_domains = set()
        newly_discovered = [
            item["domain"] for item in queue
            if item["domain"] not in known_domains
        ]
        self.assertEqual(len(newly_discovered), 1)


if __name__ == "__main__":
    unittest.main()
