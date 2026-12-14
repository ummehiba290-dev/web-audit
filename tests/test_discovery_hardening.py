import json
import os
import unittest
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import scraper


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
        leads = scraper.discover_osm_b2b_leads(limit=1)
        self.assertEqual(len(leads), 1)
        self.assertTrue(leads[0]["email_mx_verified"])
        self.assertEqual(leads[0]["discovery_source"], "openstreetmap_nominatim_search_api")
        request = mocked_open.call_args.args[0]
        params = parse_qs(urlparse(request.full_url).query)
        self.assertEqual(params["countrycodes"], ["us"])
        self.assertEqual(request.get_header("User-agent").split()[0], "UmmehibaLeadResearch/1.0")


if __name__ == "__main__":
    unittest.main()
