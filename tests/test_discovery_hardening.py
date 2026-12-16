import json
import os
import unittest
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import scraper
from ai_os import is_dispatch_ready_us_discovery_candidate, CYCLE_SEND_CAP, MAX_SENDS_PER_CYCLE


class Response:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, *args):
        return json.dumps([{
            "name": "Example Roofing LLC", "osm_type": "node", "osm_id": 123,
            "address": {"country_code": "us", "road": "Main Street", "house_number": "1",
                        "city": "Dallas", "state": "Texas", "postcode": "75001"},
            "extratags": {"website": "https://example-roofing.test"},
            "namedetails": {"name": "Example Roofing LLC"},
        }]).encode()


class DiscoveryHardeningTests(unittest.TestCase):
    def test_cycle_send_cap_is_explicitly_two(self):
        self.assertEqual(CYCLE_SEND_CAP, 2)
        self.assertEqual(MAX_SENDS_PER_CYCLE, 2)

    @patch("ai_os.check_outreach_compliance", return_value=(True, "eligible"))
    def test_discovery_readiness_requires_verified_us_and_mx(self, compliance):
        candidate = {
            "country_code": "US", "country_verified": True,
            "postal_verified": True, "email_mx_verified": True, "email": "contact@example.org",
        }
        self.assertTrue(is_dispatch_ready_us_discovery_candidate(candidate))
        candidate["country_code"] = "GB"
        self.assertFalse(is_dispatch_ready_us_discovery_candidate(candidate))
        candidate["country_code"] = "US"
        candidate["email_mx_verified"] = False
        candidate["mx_verified"] = False
        self.assertFalse(is_dispatch_ready_us_discovery_candidate(candidate))

    def test_directory_aggregators_are_permanently_excluded(self):
        for host in ("yelp.com", "www.yelp.com", "clutch.co", "clearlyrated.com",
                     "yellowpages.com", "directory.example"):
            self.assertTrue(scraper._is_excluded_directory_result(host), host)
        self.assertFalse(scraper._is_excluded_directory_result("example-business.com"))

    @patch.dict(os.environ, {"GITHUB_RUN_NUMBER": "0"})
    @patch("scraper.is_valid_email_and_mx", return_value=True)
    @patch("scraper._email_sources_from_site", return_value=[{
        "email": "contact@example-roofing.test",
        "source_url": "https://example-roofing.test/contact",
        "source_type": "public_contact_page",
    }])
    @patch("scraper._country_and_subscriber_type_from_site", return_value=("", "corporate"))
    @patch("scraper.safe_urlopen", return_value=Response())
    def test_nominatim_poi_result_requires_public_site_contact_and_mx(
        self, mocked_open, country, contacts, mx
    ):
        with patch.object(scraper, "_discover_overpass_website_leads", return_value=[]):
            leads = scraper.discover_osm_b2b_leads(limit=1)
        self.assertEqual(len(leads), 1)
        self.assertTrue(leads[0]["email_mx_verified"])
        self.assertEqual(leads[0]["discovery_source"], "openstreetmap_nominatim_search_api")
        request = mocked_open.call_args_list[0].args[0]
        params = parse_qs(urlparse(request.full_url).query)
        self.assertEqual(params["countrycodes"], ["us"])
        self.assertEqual(request.get_header("User-agent").split()[0], "UmmehibaLeadResearch/1.0")

    @patch.dict(os.environ, {"GITHUB_RUN_NUMBER": "0"})
    @patch("scraper.time.sleep")
    @patch("scraper.discover_verified_leads", return_value=[{
        "business_name": "Fallback Dentist", "country_code": "US",
        "country_verified": True, "email_mx_verified": True,
    }])
    @patch("scraper.safe_urlopen")
    def test_nominatim_http_202_rotates_to_first_party_mx_verified_search(
        self, mocked_open, fallback_search, mocked_sleep
    ):
        class ChallengeResponse:
            status = 202
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return b"<html>captcha verify you are human</html>"

        mocked_open.return_value = ChallengeResponse()
        with patch.object(scraper, "_discover_overpass_website_leads", return_value=[]):
            leads = scraper.discover_osm_b2b_leads(limit=1)
        self.assertEqual(leads[0]["business_name"], "Fallback Dentist")
        fallback_search.assert_called_once()
        self.assertFalse(fallback_search.call_args.kwargs["use_serpapi"])
        mocked_sleep.assert_called_once_with(1)


if __name__ == "__main__":
    unittest.main()
