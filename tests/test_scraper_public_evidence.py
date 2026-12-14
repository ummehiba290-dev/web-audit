import os
import tempfile
import unittest
from unittest.mock import patch

import scraper


class TestScraperPublicEvidence(unittest.TestCase):
    def test_only_local_smb_categories_are_targeted(self):
        self.assertTrue(scraper.is_local_smb_result("northstardental.co.uk", "Northstar Dental Clinic", "Independent dentist"))
        self.assertTrue(scraper.is_local_smb_result("cityplumbing.com", "City Plumbing", "Local plumbing contractor"))
        self.assertTrue(scraper.is_local_smb_result("localfreight.au", "Local Freight", "Small logistics company"))
        self.assertFalse(scraper.is_local_smb_result("businessinsider.com", "Business Insider", "News and analysis"))
        self.assertFalse(scraper.is_local_smb_result("example.com", "Example Magazine", "Monthly business magazine"))
        self.assertFalse(scraper.is_local_smb_result("yelp.com", "Yelp", "Local business listings"))
        self.assertFalse(scraper.is_local_smb_result("clutch.co", "Clutch", "Agency directory"))

    def test_role_relevance_only_for_functional_business_mailboxes(self):
        for address in ("it@example.co.uk", "webmaster@example.co.uk",
                        "security@example.co.uk", "digital-team@example.co.uk",
                        "ecommerce@example.co.uk"):
            with self.subTest(address=address):
                self.assertTrue(scraper._is_role_relevant_business_mailbox(address))
        for address in ("info@example.co.uk", "hello@example.co.uk",
                        "jane.doe@example.co.uk", "owner@example.co.uk"):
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


if __name__ == "__main__":
    unittest.main()
