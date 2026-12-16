import os
import tempfile
import unittest
from unittest.mock import patch

import scraper


class TestScraperPublicEvidence(unittest.TestCase):
    def setUp(self):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()

    def test_only_local_smb_categories_are_targeted(self):
        self.assertFalse(scraper.is_local_smb_result("northstardental.co.uk", "Northstar Dental Clinic", "Independent dentist"))
        self.assertTrue(scraper.is_local_smb_result("cityplumbing.com", "City Plumbing", "Local plumbing contractor"))
        self.assertFalse(scraper.is_local_smb_result("localfreight.au", "Local Freight", "Small logistics company"))
        self.assertFalse(scraper.is_local_smb_result("businessinsider.com", "Business Insider", "News and analysis"))
        self.assertFalse(scraper.is_local_smb_result("example.com", "Example Magazine", "Monthly business magazine"))
        self.assertFalse(scraper.is_local_smb_result("yelp.com", "Yelp", "Local business listings"))
        self.assertFalse(scraper.is_local_smb_result("clutch.co", "Clutch", "Agency directory"))

    def test_role_relevance_only_for_functional_business_mailboxes(self):
        for address in ("it@example.co.uk", "security@example.co.uk",
                        "digital-team@example.co.uk",
                        "ecommerce@example.co.uk"):
            with self.subTest(address=address):
                self.assertTrue(scraper._is_role_relevant_business_mailbox(address))
        for address in ("info@example.co.uk", "hello@example.co.uk",
                        "jane.doe@example.co.uk", "owner@example.co.uk", "webmaster@example.co.uk"):
            with self.subTest(address=address):
                self.assertFalse(scraper._is_role_relevant_business_mailbox(address))


    @patch.object(scraper, "_fetch_text")
    def test_marks_contact_page_email_as_public_contact_evidence(self, fetch):
        def response(url, timeout=5):
            if url.endswith("/contact"):
                return "<p>Contact us: sales@example.co.uk</p>"
            return "<p>Welcome</p>"
        fetch.side_effect = response
        sources = scraper._email_sources_from_site("https://example.co.uk")
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["email"], "sales@example.co.uk")
        self.assertEqual(sources[0]["source_type"], "public_contact_page")
        self.assertTrue(sources[0]["source_url"].endswith("/contact"))

    @patch.object(scraper, "_fetch_text")
    def test_homepage_email_is_not_mislabeled_as_contact_page_evidence(self, fetch):
        def response(url, timeout=5):
            if url.rstrip("/") == "https://testbusiness.com":
                return "<p>hello@testbusiness.com</p>"
            return ""
        fetch.side_effect = response
        sources = scraper._email_sources_from_site("https://testbusiness.com")
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["source_type"], "public_website")


    def test_accepts_contact_mailbox_on_same_registrable_domain(self):
        self.assertTrue(scraper.is_business_email_for_domain("contact@example.co.uk", "www.shop.example.co.uk"))
        self.assertTrue(scraper.is_business_email_for_domain("sales@support.example.com", "www.example.com"))
        self.assertFalse(scraper.is_business_email_for_domain("sales@unrelated-example.com", "www.example.com"))

    @patch.object(scraper, "_fetch_text")
    def test_extracts_mailto_and_jsonld_email_from_contact_pages(self, fetch):
        def response(url, timeout=5):
            if url.endswith("/contact"):
                return """<a href="mailto:contact@acmehealth.com">Email</a>
                <script type="application/ld+json">{"@type":"Organization","email":"sales@acmehealth.com"}</script>"""
            return ""
        fetch.side_effect = response
        sources = scraper._email_sources_from_site("https://acmehealth.com")
        self.assertEqual({item["email"] for item in sources}, {"contact@acmehealth.com", "sales@acmehealth.com"})
        self.assertTrue(all(item["source_type"] == "public_contact_page" for item in sources))



    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "verify_business_country", return_value={
        "country": "", "country_name": "", "country_verified": False,
        "country_source": "", "country_tld_hint": "", "country_tld_hint_only": False,
    })
    @patch.object(scraper, "_fetch_text")
    def test_refresh_held_us_dentist_with_jsonld_and_custom_mx_email(self, fetch, _osm, _mx):
        fetch.return_value = '''<title>Acme Dental Clinic</title>
        <script type="application/ld+json">
        {"@type":"Dentist","address":{"@type":"PostalAddress","streetAddress":"1200 Main Street","addressLocality":"Houston","addressRegion":"TX","postalCode":"77002","addressCountry":"US"}}
        </script>'''
        lead = {
            "domain": "acmedental.com",
            "email": "office@acmedental.com",
            "email_source_url": "https://acmedental.com/contact",
            "source_url": "https://acmedental.com",
            "business_name": "Acme Dental Clinic",
            "status": "HELD_COMPLIANCE",
        }
        result = scraper.refresh_us_prospect_evidence(lead)
        self.assertTrue(result["country_verified"])
        self.assertTrue(result["mx_verified"])
        self.assertTrue(result["subscriber_verified"])
        self.assertEqual(lead["country_code"], "US")
        self.assertEqual(lead["subscriber_type"], "corporate")

    @patch.object(scraper, "is_valid_email_and_mx", return_value=False)
    @patch.object(scraper, "verify_business_country", return_value={
        "country": "", "country_name": "", "country_verified": False,
        "country_source": "", "country_tld_hint": "", "country_tld_hint_only": False,
    })
    @patch.object(scraper, "_fetch_text")
    def test_refresh_does_not_promote_gmail_or_missing_mx(self, fetch, _osm, _mx):
        fetch.return_value = '''<title>Acme Dental Clinic</title>
        <script type="application/ld+json">{"@type":"Dentist","address":{"addressCountry":"US"}}</script>'''
        lead = {
            "domain": "acmedental.com", "email": "office@gmail.com",
            "email_source_url": "https://acmedental.com/contact",
            "source_url": "https://acmedental.com", "business_name": "Acme Dental Clinic",
        }
        result = scraper.refresh_us_prospect_evidence(lead)
        self.assertFalse(result["subscriber_verified"])
        self.assertNotEqual(lead.get("subscriber_type"), "corporate")


if __name__ == "__main__":
    unittest.main()
