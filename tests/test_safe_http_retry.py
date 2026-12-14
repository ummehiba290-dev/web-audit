import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import safe_http


class FakeResponse:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, *args): return b"ok"


class FakeOpener:
    def __init__(self, outcomes): self.outcomes = outcomes
    def open(self, request, timeout=5):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception): raise outcome
        return outcome


class SafeHttpRetryTests(unittest.TestCase):
    @patch("safe_http.validate_public_http_url")
    @patch("safe_http.time.sleep")
    @patch("safe_http.urllib.request.build_opener")
    def test_429_retries_with_retry_after_then_succeeds(self, build, sleep, validate):
        throttled = HTTPError("https://example.com", 429, "Too Many Requests",
                              {"Retry-After": "0"}, io.BytesIO(b""))
        build.side_effect = [FakeOpener([throttled]), FakeOpener([FakeResponse()])]
        response = safe_http.safe_urlopen("https://example.com", timeout=3)
        self.assertEqual(response.read(), b"ok")
        self.assertEqual(build.call_count, 2)
        sleep.assert_called_once_with(0.0)

    @patch("safe_http.validate_public_http_url")
    @patch("safe_http.time.sleep")
    @patch("safe_http.urllib.request.build_opener")
    def test_non_retryable_http_error_is_not_retried(self, build, sleep, validate):
        rejected = HTTPError("https://example.com", 403, "Forbidden", {}, io.BytesIO(b""))
        build.return_value = FakeOpener([rejected])
        with self.assertRaises(HTTPError):
            safe_http.safe_urlopen("https://example.com")
        self.assertEqual(build.call_count, 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
