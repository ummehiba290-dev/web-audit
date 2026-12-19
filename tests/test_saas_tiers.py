import unittest
from decimal import Decimal
from pathlib import Path

from crypto_checkout import PAYMENT_CURRENCY, package_price


class SaaSTierTests(unittest.TestCase):
    def test_public_tier_prices_are_fixed_and_locked_to_usdtbsc(self):
        self.assertEqual(PAYMENT_CURRENCY, "usdtbsc")
        api_source = Path("api/create-order.mjs").read_text(encoding="utf-8")
        self.assertIn("DIAGNOSTIC_REPORT: 29", api_source)
        self.assertIn("TURNKEY_SPEED_BUNDLE: 99", api_source)
        self.assertIn("ENTERPRISE_MODERNIZATION: 199", api_source)
        self.assertEqual(package_price("DIAGNOSTIC_REPORT"), Decimal("29.00"))
        self.assertEqual(package_price("TURNKEY_SPEED_BUNDLE"), Decimal("99.00"))
        self.assertEqual(package_price("ENTERPRISE_MODERNIZATION"), Decimal("199.00"))

    def test_frontend_exposes_three_tiers_and_recommended_bundle(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertIn('data-package="DIAGNOSTIC_REPORT"', html)
        self.assertIn('data-package="TURNKEY_SPEED_BUNDLE"', html)
        self.assertIn('data-package="ENTERPRISE_MODERNIZATION"', html)
        self.assertIn("RECOMMENDED", html)
        self.assertIn("$29", html)
        self.assertIn("$99", html)
        self.assertIn("$199", html)
        self.assertIn('rel="stylesheet" href="./styles.css"', html)
        self.assertIn("ZERO CREDENTIAL GUARANTEE", html)
        self.assertIn("71-75 Shelton Street", html)
        self.assertIn("London, WC2H 9JQ", html)
        self.assertIn("This is an advertisement from Ummehiba Enterprises.", html)
        self.assertIn("Reply STOP to opt out of future performance insights.", html)

    def test_all_fallback_and_hero_ctas_use_the_three_active_tiers(self):
        html = Path("index.html").read_text(encoding="utf-8")
        self.assertNotIn("Core Fix", html)
        self.assertNotIn("Growth & AI Suite ($499)", html)
        self.assertNotIn("Choose $199 Core Fix", html)
        self.assertNotIn("Explore $499 Modernization", html)
        self.assertIn("Diagnostic Report — $29 USDT", html)
        self.assertIn("Turnkey Speed Bundle — $99 USDT (Recommended)", html)
        self.assertIn("Enterprise Modernization Suite — $199 USDT", html)
        self.assertIn("pricing-packages", html)
        self.assertIn("scrollIntoView({ behavior: 'smooth', block: 'start' })", html)
        self.assertIn("window.openCheckoutModal", html)
        self.assertIn("'DIAGNOSTIC_REPORT'", html)
        self.assertIn("'TURNKEY_SPEED_BUNDLE'", html)
        self.assertIn("'ENTERPRISE_MODERNIZATION'", html)

    def test_enterprise_blueprint_is_embedded_without_adding_a_sixth_file(self):
        worker = Path("fulfillment/worker.py").read_text(encoding="utf-8")
        self.assertIn("ENTERPRISE ARCHITECTURE MODERNIZATION BLUEPRINT", worker)
        self.assertIn('order.get("package_type")', worker)
        self.assertIn('set(files)', worker)

    def test_new_frontend_assets_do_not_contain_contact_channels(self):
        html = Path("index.html").read_text(encoding="utf-8").lower()
        css = Path("styles.css").read_text(encoding="utf-8").lower()
        for content in (html, css):
            self.assertNotIn("wa.me", content)
            self.assertNotIn("api.whatsapp.com", content)
            self.assertNotIn("+923308466519", content)


if __name__ == "__main__":
    unittest.main()
