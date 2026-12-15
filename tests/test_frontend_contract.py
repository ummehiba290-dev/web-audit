import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class FrontendContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")

    def test_page_has_prefilled_order_email_and_rate_limit_fallback_actions(self):
        for marker in ('id="auditEmail"', "params.get('url')", "params.get('site')", "showFallbackOrderActions", "Choose $199 Core Fix", "Explore $499 Modernization"):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        self.assertIn("PageSpeed rate limit (HTTP 429)", self.html)
        self.assertIn("No score is invented", self.html)

    def test_browser_does_not_fetch_arbitrary_visitor_target(self):
        self.assertNotIn("fetch(url, { method: 'GET'", self.html)
        self.assertIn("Not measured (safe fallback mode)", self.html)

    def test_no_phone_or_whatsapp_contact_surface(self):
        lowered = self.html.lower()
        for marker in ("wa.me/", "whatsapp", "api.whatsapp", "href=\"tel:", "href='tel:"):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, lowered)

    def test_inline_javascript_parses_with_node_when_available(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not installed; CI runner normally provides it")
        scripts = re.findall(r"<script(?![^>]*\\bsrc=)([^>]*)>([\\s\\S]*?)</script>", self.html, re.I)
        inline = [body for attrs, body in scripts if "application/ld+json" not in attrs.lower() and body.strip()]
        self.assertTrue(inline, "Expected inline JavaScript blocks")
        for index, script in enumerate(inline):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as handle:
                handle.write(script)
                handle.flush()
                result = subprocess.run([node, "--check", handle.name], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


if __name__ == "__main__":
    unittest.main()