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


    def test_same_cycle_ten_overpass_candidates_are_ingested_and_counted_from_crm(self):
        from unittest.mock import patch
        candidates = [
            {
                "business_name": f"Overpass SMB {i}",
                "domain": f"overpass{i}.example",
                "email": f"contact@overpass{i}.example",
                "candidate_outcome": "VERIFIED_READY",
                "status": "VERIFIED_READY",
                "discovery_source": "openstreetmap_overpass_website_tag",
                "country_code": "us",
                "postal_verified": True,
                "mx_verified": True,
            }
            for i in range(10)
        ]
        held_missing_postal = dict(candidates[0], domain="missingpostal.example",
                                   email="contact@missingpostal.example", postal_verified=False)
        held_missing_mx = dict(candidates[1], domain="missingmx.example",
                               email="contact@missingmx.example", mx_verified=False)
        crm = {"leads": [], "prospect_pool": []}
        funnel = {"searched": 10, "domains_crawled": 10, "emails_found": 10,
                  "mx_passed": 10, "country_verified": 10, "duplicates": 0,
                  "verified_ready": 0, "outcomes": {}}
        with patch.object(ai_os, "check_outreach_compliance", return_value=(True, "policy passed")):
            pool = ai_os.merge_discovered_prospects([], candidates + [held_missing_postal, held_missing_mx])
            crm["prospect_pool"] = pool
            qualification = ai_os._qualify_discovered_candidates_for_crm(
                pool, candidates + [held_missing_postal, held_missing_mx], [], set()
            )
        self.assertEqual(qualification["newly_qualified_ready"], 10)
        self.assertEqual(qualification["total_cycle_verified_ready"], 10)
        self.assertEqual(sum(x.get("status") == "VERIFIED_READY" for x in pool), 10)
        self.assertEqual(held_missing_postal["status"], "HELD_COMPLIANCE")
        self.assertEqual(held_missing_mx["status"], "HELD_COMPLIANCE")
        qualification["cycle_id"] = "test-cycle"
        final = ai_os._finalize_crm_funnel(funnel, crm, qualification)
        self.assertEqual(funnel["verified_ready"], 10)
        self.assertEqual(final["newly_qualified_ready"], 10)
        self.assertEqual(final["total_cycle_verified_ready"], 10)
        self.assertEqual(final["total_ready_in_crm"], 10)
        self.assertEqual(funnel["verified_ready"], final["total_cycle_verified_ready"])


if __name__ == "__main__":
    unittest.main()
