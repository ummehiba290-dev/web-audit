import unittest
from unittest.mock import patch

from safe_http import PublicInternetRedirectHandler, validate_public_http_url


class TestPublicHttpSafety(unittest.TestCase):
    def test_rejects_loopback_and_private_ip(self):
        for url in ("http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/", "http://[::1]/"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_public_http_url(url)

    def test_rejects_unsafe_scheme_credentials_and_ports(self):
        for url in ("file:///etc/passwd", "https://user:pass@example.com/", "https://example.com:8443/", "https://localhost/", "https://router.local/"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_public_http_url(url)

    @patch("safe_http.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))])
    def test_accepts_public_dns_host(self, mocked_dns):
        self.assertEqual(validate_public_http_url("https://example.com/"), "https://example.com/")
        mocked_dns.assert_called_once()


    @patch("safe_http.socket.getaddrinfo", return_value=[
        (2, 1, 6, "", ("93.184.216.34", 443)),
        (2, 1, 6, "", ("10.0.0.8", 443)),
    ])
    def test_rejects_dns_answer_containing_private_address(self, mocked_dns):
        with self.assertRaisesRegex(ValueError, "public IP"):
            validate_public_http_url("https://mixed-dns.example/")
        mocked_dns.assert_called_once()

    def test_rejects_redirect_to_private_destination(self):
        handler = PublicInternetRedirectHandler()
        with self.assertRaises(ValueError):
            handler.redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1/admin")


if __name__ == "__main__":
    unittest.main()
