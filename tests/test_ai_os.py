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
