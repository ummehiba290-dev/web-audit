import os
import unittest
from unittest.mock import patch

from compliance import check_outreach_compliance


ADDRESS_ENV = {
    "BUSINESS_POSTAL_ADDRESS": "Registered business mailbox, City, ZIP",
    "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
}


class TestOutreachCompliance(unittest.TestCase):
    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "GB",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
        "UK_B2B_LIA_POLICY_APPROVED": "true",
        "UK_B2B_LIA_REVIEWER": "Compliance Owner",
        "UK_B2B_LIA_REVIEWED_AT": "2026-12-10",
    }, clear=False)
    def test_verified_osm_country_code_is_accepted(self):
        lead = {
            "country_code": "GB", "country_verified": True,
            "country_source": "openstreetmap_nominatim",
            "subscriber_type": "corporate",
            "legitimate_interests_assessment": {
                "status": "approved", "purpose": "Website performance audit outreach",
                "necessity": "Relevant corporate contact channel",
                "balancing_test": "Documented impact and safeguards reviewed",
                "reviewed_by": "Compliance reviewer",
                "reviewed_at": "2026-12-09T10:00:00Z",
            },
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "GB",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
    }, clear=False)
    def test_bare_country_code_without_osm_verification_is_rejected(self):
        ok, reason = check_outreach_compliance({"country_code": "GB"})
        self.assertFalse(ok)
        self.assertIn("country", reason.lower())


    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United States", **ADDRESS_ENV})
    def test_allows_approved_us_market_with_sender_address(self):
        ok, reason = check_outreach_compliance({"country": "United States", "subscriber_type": "corporate"})
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United States", "BUSINESS_POSTAL_ADDRESS": ""})
    def test_blocks_without_postal_address(self):
        ok, _ = check_outreach_compliance({"country": "United States", "subscriber_type": "corporate"})
        self.assertFalse(ok)

    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "United States",
        "BUSINESS_POSTAL_ADDRESS": "Registered business mailbox, City, ZIP",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "",
    }, clear=False)
    def test_blocks_unverified_postal_address(self):
        ok, reason = check_outreach_compliance({"country": "United States", "subscriber_type": "corporate"})
        self.assertFalse(ok)
        self.assertIn("not been explicitly verified", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "US", **ADDRESS_ENV})
    def test_normalises_country_codes(self):
        ok, reason = check_outreach_compliance({"country": "United States", "subscriber_type": "corporate"})
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United States", **ADDRESS_ENV})
    def test_blocks_unapproved_country(self):
        ok, _ = check_outreach_compliance({"country": "Canada"})
        self.assertFalse(ok)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Canada", **ADDRESS_ENV})
    def test_blocks_canada_without_structured_consent_evidence(self):
        ok, _ = check_outreach_compliance({"country": "Canada", "consent_evidence": "the client said yes"})
        self.assertFalse(ok)

    def consent_lead(self, country):
        return {
            "country": country,
            "consent_evidence": {
                "source": "Inbound enquiry form",
                "method": "Express opt-in",
                "recorded_at": "2026-12-09T10:00:00Z",
            },
        }

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Canada", **ADDRESS_ENV})
    def test_allows_canada_only_with_recorded_consent_evidence(self):
        ok, reason = check_outreach_compliance(self.consent_lead("Canada"))
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Pakistan", **ADDRESS_ENV})
    def test_blocks_unsolicited_pakistan_outreach_without_consent(self):
        ok, _ = check_outreach_compliance({"country": "Pakistan"})
        self.assertFalse(ok)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Pakistan", **ADDRESS_ENV})
    def test_allows_pakistan_only_with_recorded_consent(self):
        ok, reason = check_outreach_compliance(self.consent_lead("Pakistan"))
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Germany", **ADDRESS_ENV})
    def test_germany_requires_recorded_consent(self):
        ok, reason = check_outreach_compliance({"country": "Germany"})
        self.assertFalse(ok)
        self.assertIn("consent evidence", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Australia", **ADDRESS_ENV})
    def test_australia_requires_recorded_consent(self):
        ok, reason = check_outreach_compliance({"country": "Australia"})
        self.assertFalse(ok)
        self.assertIn("consent evidence", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United Arab Emirates", **ADDRESS_ENV})
    def test_uae_requires_recorded_consent(self):
        ok, reason = check_outreach_compliance({"country": "United Arab Emirates"})
        self.assertFalse(ok)
        self.assertIn("consent evidence", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Singapore", **ADDRESS_ENV})
    def test_singapore_requires_recorded_consent(self):
        ok, reason = check_outreach_compliance({"country": "Singapore"})
        self.assertFalse(ok)
        self.assertIn("consent evidence", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "Saudi Arabia", **ADDRESS_ENV})
    def test_saudi_arabia_requires_recorded_consent(self):
        ok, reason = check_outreach_compliance({"country": "Saudi Arabia"})
        self.assertFalse(ok)
        self.assertIn("consent evidence", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "New Zealand", **ADDRESS_ENV})
    def test_new_zealand_requires_recorded_consent(self):
        ok, reason = check_outreach_compliance({"country": "New Zealand"})
        self.assertFalse(ok)
        self.assertIn("consent evidence", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "France", **ADDRESS_ENV})
    def test_france_requires_role_relevant_informed_professional_contact(self):
        ok, reason = check_outreach_compliance({"country": "France", "subscriber_type": "corporate"})
        self.assertFalse(ok)
        self.assertIn("professional role", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "France", **ADDRESS_ENV})
    def test_france_allows_only_documented_role_relevant_b2b_contact(self):
        lead = {
            "country": "France",
            "subscriber_type": "corporate",
            "professional_role_relevance": True,
            "prior_information_provided": True,
            "no_objection_recorded": True,
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United Kingdom", **ADDRESS_ENV})
    def test_blocks_uk_without_corporate_and_lia(self):
        ok, _ = check_outreach_compliance({"country": "United Kingdom"})
        self.assertFalse(ok)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United Kingdom", **ADDRESS_ENV,
                         "UK_B2B_LIA_POLICY_APPROVED": "true",
                         "UK_B2B_LIA_REVIEWER": "Compliance Owner",
                         "UK_B2B_LIA_REVIEWED_AT": "2026-12-10"})
    def test_blocks_uk_boolean_lia_without_documented_assessment(self):
        lead = {"country": "GB", "country_code": "GB", "country_verified": True,
                "country_source": "openstreetmap_nominatim", "subscriber_type": "corporate",
                "legitimate_interest_assessed": True}
        ok, reason = check_outreach_compliance(lead)
        self.assertFalse(ok)
        self.assertIn("documented", reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United Kingdom", **ADDRESS_ENV,
                         "UK_B2B_LIA_POLICY_APPROVED": "true",
                         "UK_B2B_LIA_REVIEWER": "Compliance Owner",
                         "UK_B2B_LIA_REVIEWED_AT": "2026-12-10"})
    def test_allows_uk_corporate_with_documented_lia(self):
        lead = {
            "country_code": "GB", "country_verified": True,
            "country_source": "openstreetmap_nominatim", "subscriber_type": "corporate",
            "legitimate_interests_assessment": {
                "status": "approved", "purpose": "Relevant B2B website audit",
                "necessity": "No less intrusive practical route identified",
                "balancing_test": "Rights and expectations reviewed; opt-out provided",
                "reviewed_by": "Compliance reviewer",
                "reviewed_at": "2026-12-09T10:00:00Z",
            },
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "United Kingdom",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
        "UK_B2B_LIA_POLICY_APPROVED": "true",
        "UK_B2B_LIA_REVIEWER": "Compliance Owner",
        "UK_B2B_LIA_REVIEWED_AT": "2026-12-10T10:00:00Z",
    }, clear=False)
    def test_records_preapproved_campaign_lia_for_role_relevant_uk_corporate(self):
        lead = {
            "country_code": "GB", "country_verified": True,
            "country_source": "openstreetmap_nominatim",
            "subscriber_type": "corporate", "professional_role_relevance": True,
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertTrue(ok, reason)
        self.assertEqual(lead["legitimate_interests_assessment"]["status"], "approved")
        self.assertEqual(lead["legitimate_interests_assessment"]["reviewed_by"], "Compliance Owner")
        self.assertEqual(lead["legitimate_interests_assessment"]["policy_id"], "ummehiba-uk-corporate-b2b-lia-v1")

    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "United Kingdom",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
        "UK_B2B_LIA_POLICY_APPROVED": "true",
        "UK_B2B_LIA_REVIEWER": "Compliance Owner",
        "UK_B2B_LIA_REVIEWED_AT": "2026-12-10T10:00:00Z",
    }, clear=False)
    def test_does_not_auto_approve_uk_lead_without_role_relevance(self):
        lead = {
            "country_code": "GB", "country_verified": True,
            "country_source": "openstreetmap_nominatim", "subscriber_type": "corporate",
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertFalse(ok)
        self.assertNotIn("legitimate_interests_assessment", lead)
        self.assertIn("role-relevance", reason)


    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "GB",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
    }, clear=True)
    def test_uk_lead_hard_blocked_when_lia_attestation_is_unset(self):
        lead = {
            "country_code": "gb", "country_verified": True,
            "country_source": "openstreetmap_nominatim",
            "subscriber_type": "corporate",
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertFalse(ok)
        self.assertEqual(reason, "BLOCKED_MISSING_UK_LIA_ATTESTATION")

    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "GB",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
        "UK_B2B_LIA_POLICY_APPROVED": "false",
        "UK_B2B_LIA_REVIEWER": "Compliance Owner",
        "UK_B2B_LIA_REVIEWED_AT": "2026-12-10",
    }, clear=True)
    def test_uk_lead_hard_blocked_when_lia_policy_is_false(self):
        lead = {
            "country_code": "uk", "country_verified": True,
            "country_source": "openstreetmap_nominatim",
            "subscriber_type": "corporate",
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertFalse(ok)
        self.assertEqual(reason, "BLOCKED_MISSING_UK_LIA_ATTESTATION")

    @patch.dict(os.environ, {
        "OUTREACH_APPROVED_COUNTRIES": "US",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
        "UK_B2B_LIA_POLICY_APPROVED": "false",
        "UK_B2B_LIA_REVIEWER": "",
        "UK_B2B_LIA_REVIEWED_AT": "",
    }, clear=True)
    def test_us_lead_is_not_affected_by_missing_uk_lia_flags(self):
        lead = {
            "country_code": "US", "country_verified": True,
            "country_source": "openstreetmap_nominatim",
            "subscriber_type": "corporate", "postal_verified": True,
            "mx_verified": True,
            "email": "office@example.com",
        }
        ok, reason = check_outreach_compliance(lead)
        self.assertTrue(ok, reason)

    @patch.dict(os.environ, {"OUTREACH_APPROVED_COUNTRIES": "United States", **ADDRESS_ENV})
    def test_rejects_bare_us_code_without_osm_provenance(self):
        ok, reason = check_outreach_compliance({"country_code": "US"})
        self.assertFalse(ok)
        self.assertIn("OpenStreetMap", reason)


    def test_official_site_us_evidence_is_accepted_without_nominatim(self):
        from compliance import _verified_osm_country
        lead = {
            "country": "US", "country_code": "US", "country_verified": True,
            "country_source": "official_site_jsonld_address_country",
        }
        self.assertEqual(_verified_osm_country(lead), "united states")

    def test_overpass_postal_and_mx_evidence_is_accepted(self):
        from compliance import _verified_osm_country
        lead = {
            "country": "US", "country_code": "US", "country_verified": True,
            "postal_verified": True, "mx_verified": True,
            "discovery_source": "openstreetmap_overpass_website_tag",
        }
        self.assertEqual(_verified_osm_country(lead), "united states")

    def test_unverified_us_tld_or_bare_code_remains_blocked(self):
        from compliance import _verified_osm_country
        lead = {"country": "US", "country_code": "US", "country_verified": False, "country_source": "domain_tld_hint"}
        self.assertEqual(_verified_osm_country(lead), "")


if __name__ == "__main__":
    unittest.main()
