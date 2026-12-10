import json
import os
import unittest
from unittest.mock import patch

from scraper import get_serpapi_account_info


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class TestSerpApiAccountInfo(unittest.TestCase):
    @patch.dict(os.environ, {"SERPAPI_API_KEY": "private-test-key"})
    @patch("scraper.safe_urlopen")
    def test_reads_quota_without_returning_sensitive_account_fields(self, mocked_open):
        mocked_open.return_value = FakeResponse({
            "plan_name": "Free Plan",
            "searches_per_month": 250,
            "this_month_usage": 17,
            "plan_searches_left": 233,
            "account_email": "private@example.com",
            "api_key": "private-test-key",
        })
        info = get_serpapi_account_info()
        self.assertEqual(info["plan_name"], "Free Plan")
        self.assertEqual(info["searches_per_month"], 250)
        self.assertEqual(info["this_month_usage"], 17)
        self.assertEqual(info["plan_searches_left"], 233)
        self.assertNotIn("account_email", info)
        self.assertNotIn("api_key", info)

    @patch.dict(os.environ, {}, clear=True)
    @patch("scraper.safe_urlopen")
    def test_missing_key_does_not_make_request(self, mocked_open):
        self.assertEqual(get_serpapi_account_info(), {})
        mocked_open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
