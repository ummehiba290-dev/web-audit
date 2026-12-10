import json
import os
import unittest
import urllib.parse
from unittest.mock import patch

import platform_hunter


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class TestPlatformHunter(unittest.TestCase):
    def test_canonical_url_allows_only_requested_platform_domain(self):
        self.assertEqual(
            platform_hunter._canonical_platform_url(
                "https://www.upwork.com/jobs/~01abc?utm_source=google#top",
                "upwork.com",
            ),
            "https://www.upwork.com/jobs/~01abc",
        )
        self.assertEqual(
            platform_hunter._canonical_platform_url("https://fake-upwork.com/jobs/1", "upwork.com"),
            "",
        )

    def test_redacts_contact_details_from_public_snippets(self):
        cleaned = platform_hunter._clean_text("Contact owner@example.com or call +1 415 555 0123 for details", 300)
        self.assertNotIn("owner@example.com", cleaned)
        self.assertNotIn("415 555 0123", cleaned)
        self.assertIn("[email redacted]", cleaned)
        self.assertIn("[phone redacted]", cleaned)

    @patch.dict(os.environ, {"SERPAPI_API_KEY": "test-key"})
    @patch("platform_hunter.safe_urlopen")
    def test_discovers_public_platform_signals_only(self, mocked_open):
        mocked_open.return_value = FakeResponse({
            "organic_results": [
                {
                    "link": "https://www.upwork.com/jobs/~01abc?utm_source=search",
                    "title": "Need a business website developer",
                    "snippet": "Looking for a developer to build a website.",
                    "budget": 150.0,
                    "posted_at": "2026-12-08T12:00:00Z",
                    "job_type": "Fixed price",
                },
                {
                    "link": "https://example.com/unrelated",
                    "title": "Unrelated result",
                    "snippet": "Not a platform result.",
                },
                {
                    "link": "https://www.upwork.com/jobs/~01old",
                    "title": "Old website development job",
                    "description": "Stale project.",
                    "posted_at": "2020-01-01T00:00:00Z",
                },
            ]
        })
        results, next_cursor = platform_hunter.discover_platform_opportunities(cursor=0, limit=5)
        self.assertEqual(next_cursor, 1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["platform"], "Upwork")
        self.assertEqual(results[0]["status"], "REVIEW_REQUIRED")
        self.assertEqual(results[0]["budget"], "$150.0 fixed")
        self.assertEqual(results[0]["posted_at"], "2026-12-08T12:00:00Z")
        self.assertEqual(results[0]["job_type"], "Fixed price")
        self.assertNotIn("utm_source", results[0]["url"])
        request_url = mocked_open.call_args.args[0].full_url
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(request_url).query)["engine"], ["upwork_jobs"])
        query_params = urllib.parse.parse_qs(urllib.parse.urlsplit(request_url).query)
        self.assertEqual(query_params["subcategory_id"], ["531770282584862733"])

    @patch.dict(os.environ, {}, clear=True)
    @patch("platform_hunter.safe_urlopen")
    def test_missing_search_key_returns_no_opportunities(self, mocked_open):
        results, next_cursor = platform_hunter.discover_platform_opportunities(cursor=0)
        self.assertEqual(results, [])
        self.assertEqual(next_cursor, 1)
        mocked_open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
