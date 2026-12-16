import unittest
from unittest.mock import patch

import discovery_fallback
import scraper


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


if __name__ == "__main__":
    unittest.main()
