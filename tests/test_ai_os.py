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


    def test_full_hunter_ingest_only_cycle_saves_encrypted_ready_crm_without_mail_io(self):
        import contextlib
        import io
        import json
        import os
        import tempfile
        from cryptography.fernet import Fernet
        from unittest.mock import patch

        valid_candidates = [
            {
                "business_name": f"Overpass SMB {i}",
                "domain": f"overpass{i}.example",
                "email": f"contact@overpass{i}.example",
                "candidate_outcome": "VERIFIED_READY",
                "status": "VERIFIED_READY",
                "discovery_source": "openstreetmap_overpass_website_tag",
                "country_code": "us",
                "country_verified": True,
                "postal_verified": True,
                "mx_verified": True,
                "subscriber_type": "corporate",
            }
            for i in range(10)
        ]
        missing_postal = dict(valid_candidates[0], domain="missingpostal.example",
                              email="contact@missingpostal.example", postal_verified=False)
        missing_mx = dict(valid_candidates[1], domain="missingmx.example",
                          email="contact@missingmx.example", mx_verified=False)
        discoveries = valid_candidates + [missing_postal, missing_mx]

        artifact_dir = tempfile.TemporaryDirectory()

        class FakeGuard:
            def __init__(self):
                self.state = {
                    "leads": [], "prospect_pool": [], "suppression_list": [],
                    "outreach_attempts": [], "metrics": {},
                }
                self.cipher = Fernet(Fernet.generate_key())
                self.artifact_path = os.path.join(artifact_dir.name, "agency_memory.enc")

            def load_crm_state(self):
                return self.state

            def save_crm_state(self, _state):
                with open(self.artifact_path, "wb") as artifact:
                    artifact.write(self.cipher.encrypt(json.dumps(_state).encode("utf-8")))
                self.state = _state
                return "agency_memory.enc"

            def export_public_metrics(self, _state):
                return {}

        class FakeCommander:
            audit_mode = False

            def fetch_inbound_replies(self):
                raise AssertionError("Hunter ingestion-only must not access IMAP")

            def dispatch_cold_email(self, *args, **kwargs):
                raise AssertionError("Hunter ingestion-only must never dispatch SMTP")

            def send_email(self, *args, **kwargs):
                raise AssertionError("Hunter ingestion-only must never send replies")

            def verify_connectivity(self):
                raise AssertionError("Hunter ingestion-only must not run Gmail preflight")

        guard = FakeGuard()
        discovery_calls = {"count": 0}

        def fake_discover_with_fallback(primary, fallback, events, label):
            discovery_calls["count"] += 1
            if discovery_calls["count"] == 1:
                # Simulate scraper discovery telemetry attempting to report an
                # intermediate READY count; the CRM finalizer must overwrite it.
                ai_os.LAST_CANDIDATE_FUNNEL.update({
                    "searched": 12, "domains_crawled": 12, "emails_found": 12,
                    "mx_passed": 12, "country_verified": 12, "duplicates": 0,
                    "verified_ready": 99, "outcomes": {},
                })
                return discoveries
            return []

        ramp = {
            "daily_cap": 24, "stage": "test", "quality_ok": True,
            "sent_30d": 0, "bounce_rate": 0, "opt_out_rate": 0,
        }
        output = io.StringIO()
        with (
            patch.object(ai_os, "CryptoGuard", return_value=guard),
            patch.object(ai_os, "EmailCommander", return_value=FakeCommander()),
            patch.object(ai_os, "get_serpapi_account_info", return_value={}),
            patch.object(ai_os, "discover_with_fallback", side_effect=fake_discover_with_fallback),
            patch.object(ai_os, "discover_osm_b2b_leads", return_value=[]),
            patch.object(ai_os, "check_outreach_compliance", return_value=(True, "policy passed")),
            patch.object(ai_os, "audit_website", return_value={"reachable": False}),
            patch.object(ai_os, "refresh_us_prospect_evidence", return_value={}),
            patch.object(ai_os, "evaluate_email_ramp", return_value=ramp),
            patch.object(ai_os, "rolling_attempts_in_last_24h", return_value=0),
            patch.object(ai_os, "reconcile_ghost_bounces", return_value=0),
            patch.object(ai_os, "send_cycle_telemetry"),
            patch.dict("os.environ", {"HUNTER_INGEST_ONLY": "true"}),
            contextlib.redirect_stdout(output),
        ):
            ai_os.run_agency_cycle()

        self.assertTrue(os.path.isfile(guard.artifact_path))
        with open(guard.artifact_path, "rb") as artifact:
            persisted_state = json.loads(guard.cipher.decrypt(artifact.read()).decode("utf-8"))
        persisted_ready = [
            item for item in persisted_state["prospect_pool"]
            if item.get("crm_qualification_status") == "VERIFIED_READY"
        ]
        self.assertEqual(len(persisted_ready), 10)
        crm_pool = guard.state["prospect_pool"]
        ready = [item for item in crm_pool if item.get("crm_qualification_status") == "VERIFIED_READY"]
        held = [item for item in crm_pool if item.get("crm_qualification_status") == "HELD"]
        self.assertEqual(len(ready), 10)
        self.assertTrue(all(item.get("status") == "VERIFIED_READY" for item in ready))
        self.assertEqual(len(held), 2)
        self.assertEqual({item["domain"] for item in held},
                         {"missingpostal.example", "missingmx.example"})
        self.assertEqual(ai_os.LAST_CANDIDATE_FUNNEL["verified_ready"], 10)
        self.assertEqual(sum(item.get("status") == "VERIFIED_READY" for item in crm_pool), 10)
        self.assertIn("real sends: 0", output.getvalue())

        final_line = next(
            line for line in output.getvalue().splitlines()
            if line.startswith("[CRM FINAL STATE SUMMARY] ")
        )
        final_summary = json.loads(final_line.split(" ", 4)[4])
        self.assertEqual(final_summary["newly_qualified_ready"], 10)
        self.assertEqual(final_summary["total_cycle_verified_ready"], 10)
        self.assertEqual(final_summary["total_ready_in_crm"], 10)
        self.assertEqual(ai_os.LAST_CANDIDATE_FUNNEL["verified_ready"],
                         final_summary["total_cycle_verified_ready"])
        # Do not leak global scraper telemetry into the following test modules.
        ai_os.LAST_CANDIDATE_FUNNEL.clear()
        ai_os.LAST_DISCOVERY_HOLD_REASONS.clear()
        artifact_dir.cleanup()


if __name__ == "__main__":
    unittest.main()


class TestHunterIngestOnlyDispatchIsolation(unittest.TestCase):
    def test_hunter_ingest_only_disables_dispatch_even_when_audit_mode_is_false(self):
        from unittest.mock import patch
        commander = type("Commander", (), {"audit_mode": False})()
        with patch.dict("os.environ", {"HUNTER_INGEST_ONLY": "true"}):
            self.assertTrue(ai_os.hunter_ingest_only_enabled())
            self.assertFalse(ai_os.live_dispatch_enabled(commander))

    def test_production_sales_cycle_can_dispatch_when_hunter_flag_is_absent(self):
        from unittest.mock import patch
        commander = type("Commander", (), {"audit_mode": False})()
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(ai_os.hunter_ingest_only_enabled())
            self.assertTrue(ai_os.live_dispatch_enabled(commander))

    def test_audit_mode_never_dispatches(self):
        from unittest.mock import patch
        commander = type("Commander", (), {"audit_mode": True})()
        with patch.dict("os.environ", {"HUNTER_INGEST_ONLY": "false"}):
            self.assertFalse(ai_os.live_dispatch_enabled(commander))


class TestSalesDispatchFastPath(unittest.TestCase):
    def test_explicit_sales_dispatch_only_skips_discovery_even_without_ready_leads(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"SALES_DISPATCH_ONLY": "true", "HUNTER_INGEST_ONLY": "false"}, clear=True):
            self.assertTrue(ai_os.sales_dispatch_only_enabled())
            self.assertTrue(ai_os.should_skip_sales_discovery({"prospect_pool": [], "leads": []}))

    def test_hunter_false_with_verified_ready_crm_skips_discovery(self):
        from unittest.mock import patch
        state = {"prospect_pool": [{
            "status": "VERIFIED_READY",
            "crm_qualification_status": "VERIFIED_READY",
            "outreach_ready": True,
        }], "leads": []}
        with patch.dict("os.environ", {"SALES_DISPATCH_ONLY": "false", "HUNTER_INGEST_ONLY": "false"}, clear=True):
            self.assertTrue(ai_os.crm_has_verified_ready_candidates(state))
            self.assertTrue(ai_os.should_skip_sales_discovery(state))

    def test_hunter_false_without_ready_crm_does_not_smart_skip(self):
        from unittest.mock import patch
        state = {"prospect_pool": [{"status": "HELD", "crm_qualification_status": "HELD"}], "leads": []}
        with patch.dict("os.environ", {"SALES_DISPATCH_ONLY": "false", "HUNTER_INGEST_ONLY": "false"}, clear=True):
            self.assertFalse(ai_os.should_skip_sales_discovery(state))

    def test_hunter_ingest_only_does_not_enable_sales_dispatch_fastpath(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"SALES_DISPATCH_ONLY": "false", "HUNTER_INGEST_ONLY": "true"}, clear=True):
            self.assertFalse(ai_os.should_skip_sales_discovery({"prospect_pool": [], "leads": []}))
