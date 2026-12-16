import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestConversionUpgradeAssets(unittest.TestCase):
    def test_sitemap_is_valid_and_contains_only_canonical_homepage(self):
        sitemap = ET.parse(ROOT / "sitemap.xml").getroot()
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locations = [node.text for node in sitemap.findall("sm:url/sm:loc", ns)]
        self.assertEqual(locations, ["https://ummehiba290-dev.github.io/web-audit/"])

    def test_robots_allows_crawling_and_declares_sitemap(self):
        robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("User-agent: *", robots)
        self.assertIn("Allow: /", robots)
        self.assertIn("Sitemap: https://ummehiba290-dev.github.io/web-audit/sitemap.xml", robots)
        self.assertNotRegex(robots, r"(?im)^\s*Disallow:\s*/\s*$")

    def test_index_has_indexable_canonical_metadata_and_schema_graph(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertRegex(html, r'<meta\s+name="robots"\s+content="index, follow')
        self.assertIn('<link rel="canonical" href="https://ummehiba290-dev.github.io/web-audit/">', html)
        match = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(match)
        schema = json.loads(match.group(1))
        self.assertEqual(schema.get("@type"), "WebApplication")
        self.assertEqual(schema.get("publisher", {}).get("@type"), "Organization")
        self.assertEqual(schema.get("mainEntity", {}).get("@type"), "Service")

    def test_case_studies_are_clearly_marked_as_illustrative_not_testimonials(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("Illustrative Before &amp; After Scenarios", html)
        self.assertIn("not verified client results", html)
        self.assertIn("Dental clinic", html)
        self.assertIn("Law firm", html)
        self.assertIn("Plumbing company", html)
        self.assertNotRegex(html, r"(?i)whats\s*app|wa\.me|tel:")

    def test_followup_copy_uses_requested_subjects_and_persists_crm_flags(self):
        source = (ROOT / "ai_os.py").read_text(encoding="utf-8")
        self.assertIn("Quick follow-up on your website speed report", source)
        self.assertIn("Closing your website audit ticket", source)
        self.assertIn('lead["follow_up_1_sent"] = True', source)
        self.assertIn('lead["follow_up_2_sent"] = True', source)
        self.assertIn('lead["last_follow_up_date"] = now.isoformat()', source)

    def test_lost_money_prompt_never_invents_revenue_loss(self):
        source = (ROOT / "strategist.py").read_text(encoding="utf-8")
        self.assertIn("missed enquiries", source.lower())
        self.assertIn("loss is not quantified", source.lower())
        self.assertIn("Never invent '$X per day'", source)
        self.assertIn("Business postal address:", source)
        self.assertIn("reply STOP", source)


if __name__ == "__main__":
    unittest.main()
