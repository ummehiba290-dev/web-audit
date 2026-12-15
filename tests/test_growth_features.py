import re
import unittest
from pathlib import Path

from strategist import build_prefilled_audit_url


class GrowthFeatureTests(unittest.TestCase):
    def test_prefilled_audit_url_accepts_domain_only(self):
        self.assertEqual(
            build_prefilled_audit_url("Example.com"),
            "https://ummehiba290-dev.github.io/web-audit/?url=example.com",
        )

    def test_prefilled_audit_url_rejects_paths_and_url_tricks(self):
        for value in ("https://example.com/path", "example.com?next=evil", "javascript:alert(1)", "user@example.com"):
            with self.subTest(value=value):
                self.assertEqual(build_prefilled_audit_url(value), "https://ummehiba290-dev.github.io/web-audit/")

    def test_frontend_has_safe_autorun_and_checkout_prefill(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertIn("params.get('url') || params.get('site')", html)
        self.assertIn("const validatedUrl = cleanDomainName(siteParam)", html)
        self.assertIn("document.getElementById('modalDomain').value = validatedUrl", html)
        self.assertIn("runWebsiteAudit(validatedUrl)", html)
        for filename in ("audit-summary.html", "optimized-styles.min.css", "schema-markup.json", "IMPLEMENTATION_GUIDE.md", "verification-checklist.txt"):
            self.assertIn(filename, html)

    def test_frontend_contains_no_phone_or_whatsapp_links_or_numbers(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?i)(?:tel:|wa\\.me|api\\.whatsapp|whats\\s*app)", html))
        self.assertIsNone(re.search(r"(?<!\\d)\\+?\\d[\\d\\s().-]{8,}\\d(?!\\d)", html))

    def test_email_strategy_adds_personalized_audit_link(self):
        from strategist import generate_pitch
        import strategist
        self.assertIn("Run a pre-filled website scan:", Path("strategist.py").read_text(encoding="utf-8"))
        self.assertEqual(build_prefilled_audit_url("example.com"), "https://ummehiba290-dev.github.io/web-audit/?url=example.com")


if __name__ == "__main__":
    unittest.main()
