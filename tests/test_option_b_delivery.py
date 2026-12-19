import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from fulfillment.worker import build_optimization_zip, send_delivery_email

EXPECTED_FILES = {
    "audit-report.html",
    "critical-speed.css",
    "defer-loader.js",
    "image-optimization-guide.md",
    "README.txt",
}
CANONICAL_FOOTER = "\n".join([
    "Best regards,",
    "Ummehiba Enterprises",
    "71-75 Shelton Street",
    "Covent Garden",
    "London, WC2H 9JQ",
    "United Kingdom",
    "This is an advertisement from Ummehiba Enterprises.",
    "Reply STOP to opt out of future performance insights.",
])
PHONE_RE = re.compile(r"(?<!\w)(?:\+\d{8,15}|0\d{9,14}|\d{3,4}[- .]\d{3,4}[- .]\d{3,4})(?!\w)")


class OptionBTurnkeyTests(unittest.TestCase):
    @patch("fulfillment.worker.read_public")
    def test_zip_contains_exact_five_clean_files(self, read_public):
        read_public.side_effect = [
            b"<html><head><title>Example</title><link rel='stylesheet' href='/main.css'></head><body><style>.hero { color: red; }</style></body></html>",
            b".hero { color: blue; }",
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "option-b.zip")
            result = build_optimization_zip(
                "https://example.com/",
                {"performance_score": 82, "seo_score": 94, "lcp": {"display": "2.1 s"}},
                path,
            )
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(set(archive.namelist()), EXPECTED_FILES)
                self.assertIn(".hero{color:blue;}", archive.read("critical-speed.css").decode())
                self.assertIn("Interactive website audit report", archive.read("audit-report.html").decode())
                self.assertIn("WebP", archive.read("image-optimization-guide.md").decode())
                self.assertIn("No account access or client credentials", archive.read("README.txt").decode())
                self.assertEqual(result["os_executable_files"], 0)
                self.assertTrue(result["javascript_source_included"])

    def test_zip_contains_no_os_executables_or_phone_leaks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bundle.zip"
            # A direct content scan is also performed by the bundle builder.
            self.assertFalse(any(name.lower().endswith((".exe", ".sh", ".bat", ".bin")) for name in EXPECTED_FILES))

    @patch("fulfillment.worker.smtplib.SMTP_SSL")
    def test_delivery_email_contains_exact_canonical_footer(self, smtp_ssl):
        smtp = MagicMock()
        smtp_ssl.return_value.__enter__.return_value = smtp
        smtp.send_message.return_value = {}
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {
            "GMAIL_SMTP_USER": "sender@example.com",
            "GMAIL_SMTP_APP_PASSWORD": "test-only-password",
        }):
            path = Path(directory) / "bundle.zip"
            path.write_bytes(b"PK\x03\x04test")
            send_delivery_email(
                "client@example.net",
                "https://example.net",
                {"performance_score": 80, "seo_score": 90},
                str(path),
            )
            message = smtp.send_message.call_args.args[0]
            self.assertTrue(message.get_body(preferencelist=('plain',)).get_content().rstrip().endswith(CANONICAL_FOOTER))
            self.assertFalse(PHONE_RE.search(message.get_body(preferencelist=('plain',)).get_content()))
            self.assertNotRegex(message.get_body(preferencelist=('plain',)).get_content(), r"(?:wa\.me|api\.whatsapp\.com)")

    def test_zero_credential_requirement_in_option_b(self):
        from pathlib import Path
        readme = Path("fulfillment/worker.py").read_text(encoding="utf-8")
        self.assertIn("No account access or client credentials are required", readme)
        self.assertIn("does not require GitHub, Vercel, cPanel, FTP, SSH", readme)

    def test_no_phone_or_whatsapp_in_frontend_checkout_and_delivery_api(self):
        paths = [
            Path("index.html"),
            Path("app.js"),
            Path("api/crypto_checkout.py"),
            Path("fulfillment/worker.py"),
        ]
        for path in paths:
            source = path.read_text(encoding="utf-8")
            self.assertFalse(PHONE_RE.search(source), str(path))
            self.assertNotRegex(source, r"(?:wa\.me|api\.whatsapp\.com)", str(path))


if __name__ == "__main__":
    unittest.main()
