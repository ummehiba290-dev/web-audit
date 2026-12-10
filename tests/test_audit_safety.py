import unittest
from unittest.mock import patch

import audit_hunter


class AuditSafetyTests(unittest.TestCase):
    def test_missing_public_email_is_not_guessed(self):
        with patch.object(audit_hunter, 'fetch_url_content', return_value=''):
            self.assertEqual(audit_hunter.crawl_website_for_email('example.com'), '')

    def test_email_extraction_is_deterministic(self):
        html = 'Contact: zeta@example.com or alpha@example.com'
        with patch.object(audit_hunter, 'fetch_url_content', return_value=html):
            self.assertEqual(audit_hunter.crawl_website_for_email('example.com'), 'alpha@example.com')

    def test_outbound_first_contact_is_disabled(self):
        self.assertFalse(audit_hunter.ENABLE_AUDIT_OUTREACH)


if __name__ == '__main__':
    unittest.main()
