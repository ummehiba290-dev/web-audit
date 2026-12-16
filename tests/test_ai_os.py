"""Regression tests for Overpass-to-CRM discovery qualification."""
import unittest

import ai_os


class TestOverpassCrmEvidenceNormalization(unittest.TestCase):
    def test_overpass_aliases_normalize_and_promote_only_with_all_evidence(self):
        candidate = {
            "business_name": "Houston Dental",
            "domain": "houstondental.example",
            "email": "office@houstondental.example",
            "candidate_outcome": "VERIFIED_READY",
            "status": "VERIFIED_READY",
            "email_mx_verified": True,
            "country_verified": True,
            "country_code": "US",
            "postal_verified": True,
        }
        queue = ai_os.merge_discovered_prospects([], [candidate])
        self.assertEqual(len(queue), 1)
        self.assertTrue(ai_os._is_verified_ready_discovery_candidate(queue[0], set()))
        self.assertIs(queue[0], candidate)
        self.assertIs(candidate["mx_verified"], True)
        self.assertIs(candidate["email_mx_verified"], True)
        self.assertEqual(candidate["country_code"], "us")
        self.assertIs(candidate["postal_verified"], True)

    def test_overpass_three_evidence_fields_promote_without_nominatim_flag(self):
        candidate = {
            "email": "office@houstondental.example",
            "domain": "houstondental.example",
            "candidate_outcome": "VERIFIED_READY",
            "country_code": "us",
            "postal_verified": True,
            "mx_verified": True,
            "discovery_source": "openstreetmap_overpass_website_tag",
        }
        self.assertTrue(ai_os._is_verified_ready_discovery_candidate(candidate, set()))

    def test_missing_any_required_overpass_evidence_keeps_candidate_held(self):
        base = {
            "email": "office@houstondental.example",
            "domain": "houstondental.example",
            "candidate_outcome": "VERIFIED_READY",
            "country_code": "us",
            "postal_verified": True,
            "mx_verified": True,
            "discovery_source": "openstreetmap_overpass_website_tag",
        }
        for field, missing_value in (
            ("postal_verified", False),
            ("country_code", ""),
            ("mx_verified", False),
        ):
            with self.subTest(field=field):
                candidate = dict(base, **{field: missing_value})
                self.assertFalse(ai_os._is_verified_ready_discovery_candidate(candidate, set()))

    def test_missing_postal_or_mx_evidence_never_promotes(self):
        base = {
            "email": "office@houstondental.example",
            "candidate_outcome": "VERIFIED_READY",
            "country_verified": True,
            "country_code": "us",
            "postal_verified": True,
            "email_mx_verified": True,
        }
        no_postal = dict(base, postal_verified=False)
        no_mx = dict(base, email_mx_verified=False, mx_verified=False)
        self.assertFalse(ai_os._is_verified_ready_discovery_candidate(no_postal, set()))
        self.assertFalse(ai_os._is_verified_ready_discovery_candidate(no_mx, set()))


    def test_dispatch_eligibility_requires_postal_mx_and_compliance(self):
        from unittest.mock import patch
        valid = {
            "email": "office@houstondental.example",
            "country_code": "US",
            "country_verified": True,
            "postal_verified": True,
            "email_mx_verified": True,
        }
        with patch.object(ai_os, "check_outreach_compliance", return_value=(True, "ok")):
            self.assertTrue(ai_os.is_dispatch_ready_us_discovery_candidate(valid))
            self.assertTrue(valid["mx_verified"])
            missing_postal = dict(valid, postal_verified=False)
            self.assertFalse(ai_os.is_dispatch_ready_us_discovery_candidate(missing_postal))

    def test_suppressed_email_never_promotes(self):
        candidate = {
            "email": "office@houstondental.example",
            "candidate_outcome": "VERIFIED_READY",
            "country_verified": True,
            "country_code": "us",
            "postal_verified": True,
            "mx_verified": True,
        }
        self.assertFalse(
            ai_os._is_verified_ready_discovery_candidate(
                candidate, {"office@houstondental.example"}
            )
        )


if __name__ == "__main__":
    unittest.main()
