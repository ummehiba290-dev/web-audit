import unittest
from pathlib import Path


class FrontendSourceTests(unittest.TestCase):
    def test_domain_validator_uses_single_escaped_regex_tokens(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertIn(r"/[\s\u0000-\u001f\u007f]/", html)
        self.assertIn(r"/^https?:\/\//i", html)
        self.assertIn(r"/\.$/", html)
        self.assertIn(r"\d{1,3}\.", html)
        self.assertNotIn(r"\\s", html)
        self.assertNotIn(r"\\/", html)

    def test_frontend_guard_is_self_contained_and_global_actions_exist(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertNotIn('<script src="./app.js" defer></script>', html)
        self.assertIn("AuditOS frontend anti-freeze guard", html)
        for name in ("openCheckoutModal", "closeCheckoutModal", "runFreeAudit", "submitCheckoutForm"):
            self.assertIn("window." + name, html)
        self.assertIn("runInstantDiagnostic", html)
        self.assertIn("Schema / JSON-LD", html)

    def test_placeholder_turnstile_is_not_loaded_or_required(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertNotIn('data-sitekey="REPLACE_WITH_CLOUDFLARE_TURNSTILE_SITE_KEY"', html)
        self.assertNotIn('<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"', html)
        self.assertIn("turnstileConfigured", html)
        self.assertIn("if (!turnstileConfigured || window.turnstile", html)


if __name__ == "__main__":
    unittest.main()
