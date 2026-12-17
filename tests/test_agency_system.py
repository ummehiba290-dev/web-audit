import os
import json
import io
import urllib.error
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
from cryptography.fernet import Fernet

from crypto_guard import CryptoGuard
from scraper import verify_lead_email, is_valid_email_and_mx, extract_actual_domain, discover_verified_leads, is_business_email_for_domain, _country_and_subscriber_type_from_site
from ai_os import _is_country_verification_failure, archive_unqualified_lead, queue_has_eligible_compliant_candidate, classify_inbound_intent, has_explicit_deal_acceptance, process_inbound_reply, process_inbound_replies, IntentResult, merge_discovered_prospects, remove_prospect_from_pool
from strategist import generate_pitch, generate_deal_closer_reply
from commander import EmailCommander, _extract_bounced_recipient
from researcher import audit_website
from boardroom import notify_boss_payment_intent, send_cycle_telemetry, write_sales_engine_run


class TestUmmehibaAgencySystem(unittest.TestCase):
    """Core Functional Verification Suite (6 Tests)"""

    def setUp(self):
        self.guard = CryptoGuard(key=Fernet.generate_key())

    @patch.dict(os.environ, {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key"}, clear=True)
    @patch("boardroom.urllib.request.urlopen")
    def test_sales_telemetry_writes_are_disabled_without_explicit_production_opt_in(self, mocked_urlopen):
        self.assertFalse(write_sales_engine_run({}, {}))
        mocked_urlopen.assert_not_called()

    @patch.dict(os.environ, {"SALES_ENGINE_TELEMETRY_ENABLED": "false", "SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key"}, clear=True)
    @patch("boardroom.urllib.request.urlopen")
    def test_sales_telemetry_explicit_false_never_writes(self, mocked_urlopen):
        self.assertFalse(write_sales_engine_run({"total_leads_analyzed": 99}, {}))
        mocked_urlopen.assert_not_called()

    @patch.dict(os.environ, {"SALES_ENGINE_TELEMETRY_ENABLED": "true", "SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key", "GITHUB_RUN_ID": "test-run", "GITHUB_RUN_ATTEMPT": "1"}, clear=True)
    @patch("boardroom.urllib.request.urlopen")
    def test_sales_telemetry_persists_only_after_explicit_opt_in(self, mocked_urlopen):
        class FakeResponse:
            status = 204
            def __enter__(self): return self
            def __exit__(self, *args): return False
        mocked_urlopen.return_value = FakeResponse()
        self.assertTrue(write_sales_engine_run({"total_leads_analyzed": 3}, {"discovered_this_run": 3}))
        request = mocked_urlopen.call_args.args[0]
        self.assertIn("/sales_engine_runs?", request.full_url)
        self.assertEqual(json.loads(request.data)["run_id"], "test-run-1")
    @patch.dict(os.environ, {}, clear=True)
    @patch("strategist.generate_text")
    def test_client_email_is_not_sent_to_gemini_by_default(self, mocked_generate):
        result = generate_deal_closer_reply(
            "We need a website and client portal. What do you recommend?",
            {"business_name": "Example Business", "domain": "example.com"},
            "GENERAL_INQUIRY",
        )
        mocked_generate.assert_not_called()
        self.assertIn("AuditOS:", result["reply_body"])
        self.assertEqual(result["action"], "ANSWER_INQUIRY")

    @patch.dict(os.environ, {"GEMINI_CLIENT_DATA_ALLOWED": "true"})
    @patch("strategist.generate_text", return_value=json.dumps({
        "subject": "Re: Your enquiry",
        "body": "Hello from Ummehiba Enterprises. Legacy URL: https://legacy.example/agency/",
        "tier": "Discovery",
    }))
    def test_client_email_ai_processing_requires_explicit_opt_in(self, mocked_generate):
        result = generate_deal_closer_reply(
            "We need a website and client portal. What do you recommend?",
            {"business_name": "Example Business", "domain": "example.com"},
            "GENERAL_INQUIRY",
        )
        mocked_generate.assert_called_once()
        self.assertIn('"tier":"string"', mocked_generate.call_args.kwargs["system_prompt"])
        self.assertIn("Ummehiba", result["reply_body"])

    @patch.dict(os.environ, {"BUSINESS_POSTAL_ADDRESS": "Registered Office, City, ZIP"})
    @patch("strategist.generate_text")
    def test_postal_address_is_appended_locally_not_sent_to_gemini(self, mocked_generate):
        mocked_generate.return_value = json.dumps({
            "subject": "A quick website question",
            "body": "Hello Example Business team, for example.com we offer the $199 Core Speed & Technical SEO Fix and the $499 Growth Suite. "
                    "Which package is more relevant to your website priorities?",
            "tier": "Custom scope-based quotation",
        })
        result = generate_pitch(
            {"business_name": "Example Business", "domain": "example.com"},
            {"reachable": True, "ttfb_ms": 900, "mobile_viewport": True},
        )
        prompt = mocked_generate.call_args.args[0]
        self.assertNotIn("Registered Office, City, ZIP", prompt)
        self.assertIn("71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, United Kingdom", result["body"])
        self.assertIn('"tier":"string"', mocked_generate.call_args.kwargs["system_prompt"])
        self.assertTrue(result["ai_generated"])

    @patch.dict(os.environ, {"BUSINESS_POSTAL_ADDRESS": "Registered Office, City, ZIP"})
    @patch("strategist.generate_text")
    def test_ai_pitch_requires_explicit_reply_stop_opt_out(self, mocked_generate):
        mocked_generate.return_value = json.dumps({
            "subject": "A quick question",
            "body": "Hello, Ummehiba Enterprises can help. Please stop by our website. "
                    "Legacy agency URL: https://legacy.example/agency/ "
                    "Contact ummehiba290@gmail.com. This is a business solicitation/advertisement. "
                    "Business postal address: Registered Office, City, ZIP",
        })
        # Expected negative validation: keep rejection diagnostics out of CI logs.
        with redirect_stdout(StringIO()):
            result = generate_pitch(
                {"business_name": "Example Business", "domain": "example.com"},
                {"reachable": True, "ttfb_ms": 900, "mobile_viewport": True},
            )
        self.assertFalse(result["ai_generated"])
        self.assertIn("Reply STOP to opt out", result["body"])

    def test_crypto_guard_roundtrip(self):
        sample_data = {
            "leads": [{"email": "director@solardrive.com", "status": "PITCHED", "tier": "$549"}],
            "metrics": {"total_pitched": 1, "revenue": 0}
        }
        encrypted = self.guard.encrypt_crm_data(sample_data)
        self.assertIsInstance(encrypted, bytes)
        self.assertNotEqual(encrypted, json.dumps(sample_data).encode())

        decrypted = self.guard.decrypt_crm_data(encrypted)
        self.assertEqual(decrypted, sample_data)

    def test_lead_scraper_and_mx_validation(self):
        self.assertTrue(verify_lead_email("contact@gmail.com", check_mx=False))
        self.assertFalse(verify_lead_email("invalid-email-format", check_mx=False))
        self.assertFalse(verify_lead_email("no_at_sign.com", check_mx=False))
        self.assertFalse(verify_lead_email("@missinguser.com", check_mx=False))
        self.assertFalse(verify_lead_email("info@dentons.com", check_mx=False))

    def test_domain_extraction_from_duckduckgo_redirects(self):
        url1 = "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.solarsolutions.com.au%2Fabout&rut=123"
        self.assertEqual(extract_actual_domain(url1), "solarsolutions.com.au")

        url2 = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fbrightdentistry.co.uk%2Fcontact"
        self.assertEqual(extract_actual_domain(url2), "brightdentistry.co.uk")

        url3 = "https://techflow.io/services"
        self.assertEqual(extract_actual_domain(url3), "techflow.io")

        url4 = "solarsolutions.com.au"
        self.assertEqual(extract_actual_domain(url4), "solarsolutions.com.au")

    def test_audit_discoveries_are_preserved_and_deduplicated_in_pending_queue(self):
        fresh = [
            {"email": "sales@alpha.example", "domain": "alpha.example", "country": "United States"},
            {"email": "sales@alpha.example", "domain": "alpha.example", "country": "United States"},
            {"email": "owner@already-sent.example", "domain": "already-sent.example"},
            {"email": "stop@opted-out.example", "domain": "opted-out.example"},
        ]
        queue = merge_discovered_prospects(
            [], fresh,
            existing_emails={"owner@already-sent.example"},
            suppressed={"stop@opted-out.example"},
        )
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["email"], "sales@alpha.example")

        # A later audit cycle with no fresh search must retain the same prospect.
        retained = merge_discovered_prospects(queue, [])
        self.assertEqual(retained, queue)

        # Only a confirmed successful send should remove it from the pending queue.
        remaining = remove_prospect_from_pool(retained, "sales@alpha.example", "alpha.example")
        self.assertEqual(remaining, [])

    def test_any_compliance_failure_is_archived_and_removed_immediately(self):
        lead = {"email": "contact@example.org", "domain": "example.org", "status": "PENDING"}
        crm = {"archived_unqualified": []}
        queue = [lead, {"email": "next@example.org", "domain": "next.example.org"}]
        remaining = archive_unqualified_lead(lead, queue, crm, "UK LIA not approved")
        self.assertEqual(lead["status"], "ARCHIVED_UNQUALIFIED")
        self.assertEqual(len(crm["archived_unqualified"]), 1)
        self.assertEqual([x["email"] for x in remaining], ["next@example.org"])
        archive_unqualified_lead(lead, remaining, crm, "repeat")
        self.assertEqual(len(crm["archived_unqualified"]), 1)

    def test_country_verification_failure_classifier_is_narrow(self):
        self.assertTrue(_is_country_verification_failure("business country lacks verified OpenStreetMap/Nominatim evidence"))
        self.assertTrue(_is_country_verification_failure("business country could not be verified"))
        self.assertFalse(_is_country_verification_failure("recipient country is not on the operator-approved compliance allowlist"))
        self.assertFalse(_is_country_verification_failure("UK recipient is not verified as a corporate subscriber"))

    @patch("ai_os.check_outreach_compliance", return_value=(True, "market is allowlisted"))
    def test_queue_eligibility_ignores_archived_and_detects_compliant(self, mocked_check):
        queue = [{"status": "ARCHIVED_UNQUALIFIED"}, {"status": "PENDING", "email": "fresh@example.org", "domain": "fresh.example.org"}]
        self.assertTrue(queue_has_eligible_compliant_candidate(queue))
        self.assertEqual(mocked_check.call_count, 1)

    @patch("ai_os.check_outreach_compliance", return_value=(True, "market is allowlisted"))
    def test_attempted_or_suppressed_candidates_do_not_block_fresh_discovery(self, mocked_check):
        queue = [{"status": "PENDING", "email": "stale@example.org", "domain": "stale.example.org"}]
        self.assertFalse(queue_has_eligible_compliant_candidate(
            queue,
            attempted_emails={"stale@example.org"},
            attempted_domains={"stale.example.org"},
        ))
        self.assertFalse(queue_has_eligible_compliant_candidate(queue, suppressed={"stale@example.org"}))
        mocked_check.assert_not_called()

    def test_inbound_intent_classification(self):
        res1 = classify_inbound_intent("Please unsubscribe us and remove from your list immediately. STOP.")
        self.assertEqual(res1, "OPT_OUT")
        self.assertEqual(res1, "UNSUBSCRIBE")

        res2 = classify_inbound_intent("We want to move forward with the $549 Growth Package. Please send the bank wire / Stripe invoice.")
        self.assertEqual(res2, "PAYMENT_INTENT")
        self.assertEqual(res2, "PAYMENT_INTENT")

        res3 = classify_inbound_intent("How does your speed optimization work and what tech stack do you use?")
        self.assertEqual(res3, "GENERAL_INQUIRY")
        self.assertEqual(res3, "INQUIRY")

        self.assertEqual(classify_inbound_intent("STOP"), "OPT_OUT")
        self.assertEqual(classify_inbound_intent("unsubscribe."), "OPT_OUT")
        res4 = classify_inbound_intent("We are not interested at this moment, please do not follow up.")
        self.assertEqual(res4, "OPT_OUT")
        self.assertEqual(res4, "DO_NOT_CONTACT")

    def test_subject_only_stop_reply_is_suppressed(self):
        class FakeCommander:
            def fetch_inbound_replies(self):
                return [{
                    "from": "buyer@example.org",
                    "subject": "STOP",
                    "body": "",
                    "uid": "subject-stop-1",
                    "is_bounce": False,
                }]
            def send_email(self, *args, **kwargs):
                raise AssertionError("An opt-out must never trigger an automatic reply.")

        crm = {"leads": [{"email": "buyer@example.org", "status": "PITCHED"}]}
        stats = process_inbound_replies(FakeCommander(), crm)
        self.assertEqual(stats["replies_processed"], 1)
        self.assertEqual(crm["leads"][0]["status"], "OPTED_OUT")
        self.assertIn("buyer@example.org", crm["suppression_list"])

    def test_deal_acceptance_detection(self):
        # Genuine Payment Intent Cases
        self.assertTrue(has_explicit_deal_acceptance("We want to move forward with the $549 Growth Package. Please send the bank wire / Stripe invoice."))
        self.assertTrue(has_explicit_deal_acceptance("Send over the invoice for $349, let's start today."))
        self.assertTrue(has_explicit_deal_acceptance("I am ready to move forward. Where do we pay?"))
        self.assertTrue(has_explicit_deal_acceptance("We are ready to pay the agreed quote."))
        self.assertFalse(has_explicit_deal_acceptance("Please send payment details or invoice to proceed."))

        # General Inquiries (Must NOT evaluate to deal acceptance)
        self.assertFalse(has_explicit_deal_acceptance("What is included in the $349 Starter package?"))
        self.assertFalse(has_explicit_deal_acceptance("How much does your $549 AI suite cost per month?"))
        self.assertFalse(has_explicit_deal_acceptance("Can you do $200 instead of $349?"))
        self.assertFalse(has_explicit_deal_acceptance("What is your pricing structure?"))
        self.assertFalse(has_explicit_deal_acceptance("Tell me more about your agency."))

    def test_bounce_requires_recent_matching_campaign_message_id(self):
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        sent = (now - timedelta(hours=2)).isoformat()
        received = (now - timedelta(hours=1)).isoformat()
        class FakeCommander:
            def fetch_inbound_replies(self):
                return [{
                    "from": "mailer-daemon@example.net",
                    "subject": "Delivery Status Notification",
                    "body": "Final-Recipient: rfc822; contact@sample.org",
                    "uid": "991",
                    "is_bounce": True,
                    "bounced_recipient": "contact@sample.org",
                    "original_message_id": "<campaign-1@ummehiba.com>",
                    "received_at": received,
                }, {
                    "from": "mailer-daemon@example.net",
                    "subject": "Delivery Status Notification",
                    "body": "Final-Recipient: rfc822; stale@old-domain.org",
                    "uid": "992",
                    "is_bounce": True,
                    "bounced_recipient": "stale@old-domain.org",
                    "original_message_id": "<legacy@old-daemon.net>",
                    "received_at": received,
                }]
        crm = {
            "leads": [{"email": "contact@sample.org", "status": "PITCHED"}],
            "outreach_attempts": [{
                "email": "contact@sample.org", "status": "SENT",
                "message_id": "<campaign-1@ummehiba.com>", "sent_at": sent,
            }],
        }
        stats = process_inbound_replies(FakeCommander(), crm)
        self.assertEqual(stats["bounces_processed"], 1)
        self.assertEqual(crm["leads"][0]["status"], "BOUNCED")
        self.assertEqual(crm["outreach_attempts"][0]["bounce_original_message_id"], "<campaign-1@ummehiba.com>")
        self.assertTrue(crm["outreach_attempts"][0]["bounce_received_at"])
        self.assertIn("contact@sample.org", crm["suppression_list"])
        self.assertNotIn("stale@old-domain.org", crm["suppression_list"])

    def test_old_bounce_is_ignored_even_when_message_id_matches(self):
        from datetime import datetime, timezone, timedelta
        old_sent = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
        class FakeCommander:
            def fetch_inbound_replies(self):
                return [{
                    "from": "mailer-daemon@example.net", "subject": "Undelivered",
                    "body": "", "uid": "old-1", "is_bounce": True,
                    "bounced_recipient": "old@example.org",
                    "original_message_id": "<old@ummehiba.com>",
                }]
        crm = {"leads": [], "outreach_attempts": [{
            "email": "old@example.org", "status": "SENT",
            "message_id": "<old@ummehiba.com>", "sent_at": old_sent,
        }]}
        stats = process_inbound_replies(FakeCommander(), crm)
        self.assertEqual(stats["bounces_processed"], 0)
        self.assertNotIn("old@example.org", crm.get("suppression_list", []))

    def test_dsn_bounce_recipient_extraction_from_header(self):
        from email.message import EmailMessage
        message = EmailMessage()
        message["X-Failed-Recipients"] = "contact@example.org"
        self.assertEqual(_extract_bounced_recipient(message), "contact@example.org")
        dsn = EmailMessage()
        dsn["Final-Recipient"] = "rfc822; failed@example.net"
        self.assertEqual(_extract_bounced_recipient(dsn), "failed@example.net")

    def test_invoice_only_alert_does_not_lock_deal(self):
        lead = {"email": "buyer@example.org", "status": "PITCHED"}
        result = process_inbound_reply(lead, "Please send the invoice and payment link.")
        self.assertEqual(result["new_status"], "PAYMENT_QUERY_REQUIRES_HUMAN")
        self.assertFalse(result["deal_accepted"])
        self.assertFalse(result["boss_alerted"])
        self.assertEqual(result["action"], "CRM_NOTIFICATION_ONLY")

    def test_explicit_acceptance_locks_deal_before_payment(self):
        lead = {"email": "buyer@example.org", "status": "PITCHED"}
        result = process_inbound_reply(lead, "We accept your proposal. Please send the invoice.")
        self.assertEqual(result["new_status"], "DEAL_ACCEPTED_AWAITING_PAYMENT")
        self.assertTrue(result["deal_accepted"])
        self.assertFalse(result["boss_alerted"])

    def test_zero_phone_sharing_enforcement(self):
        lead = {"business_name": "Apex Dental", "email": "dr@apexdental.com", "domain": "apexdental.com"}
        audit = {"ttfb_ms": 1200, "has_mobile_viewport": False, "performance_score": 45}

        pitch = generate_pitch(lead, audit)
        pitch_str = str(pitch)
        self.assertNotIn("+923308466519", pitch_str)
        self.assertNotIn("923308466519", pitch_str)
        self.assertNotIn("03308466519", pitch_str)
        self.assertNotIn("wa.me", pitch_str.lower())
        self.assertNotIn("whatsapp", pitch_str.lower())

        closer = generate_deal_closer_reply("What is your price?", lead, "GENERAL_INQUIRY")
        closer_str = str(closer)
        self.assertNotIn("+923308466519", closer_str)
        self.assertNotIn("923308466519", closer_str)
        self.assertNotIn("whatsapp", closer_str.lower())


class TestUmmehibaEnterpriseEngine(unittest.TestCase):
    """Enterprise Systems & Infrastructure Verification Suite (11 Tests)"""

    def test_email_commander_rejects_header_injection_and_bad_recipients(self):
        cmd = EmailCommander(audit_mode=False, user="sender@example.com", password="test")
        self.assertFalse(cmd.dispatch_cold_email("victim@example.com\r\nBcc: bad@example.com", "Hello", "Body"))
        self.assertFalse(cmd.dispatch_cold_email("victim@example.com", "Hello\r\nBcc: bad@example.com", "Body"))
        self.assertFalse(cmd.dispatch_cold_email("not-an-email", "Hello", "Body"))
        self.assertFalse(cmd.dispatch_cold_email("victim@example.com", "Hello", ""))

    @patch("commander.imaplib.IMAP4_SSL")
    @patch("commander.smtplib.SMTP_SSL")
    def test_gmail_connectivity_preflight_checks_smtp_and_imap(self, mocked_smtp, mocked_imap):
        cmd = EmailCommander(audit_mode=False, user="sender@example.com", password="test")
        self.assertTrue(cmd.verify_connectivity())
        mocked_smtp.assert_called_once()
        mocked_imap.assert_called_once()

    @patch("commander.imaplib.IMAP4_SSL", side_effect=OSError("connection failed"))
    @patch("commander.smtplib.SMTP_SSL")
    def test_gmail_connectivity_preflight_fails_closed(self, mocked_smtp, mocked_imap):
        cmd = EmailCommander(audit_mode=False, user="sender@example.com", password="test")
        self.assertFalse(cmd.verify_connectivity())

    def test_email_commander_audit_mode_safety(self):
        cmd = EmailCommander(audit_mode=True)
        self.assertTrue(cmd.audit_mode)
        res = cmd.dispatch_cold_email(
            recipient="test@example.com",
            subject="Audit & Performance Strategy",
            body_text="Here is the breakdown.",
            body_html="<p>Here is the breakdown.</p>"
        )
        self.assertTrue(res)

    def test_email_commander_audit_mode_toggle(self):
        cmd_audit = EmailCommander(audit_mode=True)
        self.assertTrue(cmd_audit.audit_mode)

        cmd_prod = EmailCommander(audit_mode=False)
        self.assertFalse(cmd_prod.audit_mode)

    def test_pricing_integrity_defense(self):
        lead = {"business_name": "Tech Corp", "email": "ceo@techcorp.com", "domain": "techcorp.com"}
        discount_inquiry = "Can you give us a discount and do the $549 package for $250?"
        reply = generate_deal_closer_reply(discount_inquiry, lead, "GENERAL_INQUIRY")

        reply_body = reply.get("reply_body", "") if isinstance(reply, dict) else str(reply)
        self.assertIn("scope", reply_body.lower())
        self.assertIn("quotation", reply_body.lower())
        self.assertNotIn("$549", reply_body)
        self.assertFalse(reply.get("is_payment_intent", False))

    def test_public_metrics_zero_pii(self):
        guard = CryptoGuard(key=Fernet.generate_key())
        raw_crm = {
            "leads": [
                {"email": "confidential_ceo@megacorp.com", "domain": "megacorp.com", "status": "PITCHED", "tier": "$549"},
                {"email": "secret_owner@apexclinic.co.uk", "domain": "apexclinic.co.uk", "status": "REPLIED", "tier": "$349"}
            ],
            "metrics": {"total_leads_analyzed": 142, "proposals_sent": 89, "deals_locked": 4, "active_pipeline_value": 3290, "pending_prospects_for_review": 12, "total_mails_sent": 7}
        }
        test_file = "test_public_metrics.json"
        metrics = guard.export_public_metrics(raw_crm, output_path=test_file)

        self.assertIn("total_leads_analyzed", metrics)
        self.assertIn("proposals_sent", metrics)
        self.assertIn("deals_locked", metrics)
        self.assertIn("active_pipeline_value", metrics)
        self.assertEqual(metrics["pending_prospects_for_review"], 12)
        self.assertEqual(metrics["total_mails_sent"], 7)

        metrics_str = json.dumps(metrics)
        self.assertNotIn("confidential_ceo@megacorp.com", metrics_str)
        self.assertNotIn("secret_owner@apexclinic.co.uk", metrics_str)
        self.assertNotIn("megacorp.com", metrics_str)

        if os.path.exists(test_file):
            os.remove(test_file)

    def test_scraper_dns_mx_check(self):
        self.assertTrue(is_valid_email_and_mx("test@gmail.com", check_dns=False))
        self.assertFalse(is_valid_email_and_mx("not_an_email", check_dns=False))
        self.assertFalse(is_valid_email_and_mx("partner@dentons.com", check_dns=False))

    @patch("scraper._fetch_text", return_value='<script type="application/ld+json">{"@type":"Corporation","address":{"@type":"PostalAddress","addressCountry":"United States"}}</script>')
    def test_extracts_country_and_corporate_type_from_schema_org(self, mocked_fetch):
        country, subscriber_type = _country_and_subscriber_type_from_site("https://example.com")
        self.assertEqual(country, "United States")
        self.assertEqual(subscriber_type, "corporate")

    def test_business_email_filter_rejects_free_and_mismatched_domains(self):
        self.assertTrue(is_business_email_for_domain("hello@acme.com", "acme.com"))
        self.assertTrue(is_business_email_for_domain("sales@mail.acme.com", "acme.com"))
        self.assertFalse(is_business_email_for_domain("owner@gmail.com", "acme.com"))
        self.assertFalse(is_business_email_for_domain("person@yahoo.com", "acme.com"))
        self.assertFalse(is_business_email_for_domain("contact@other.com", "acme.com"))

    def test_researcher_invalid_domain_has_no_fabricated_measurements(self):
        for value in ("", None, "not a domain", "https://", "bad domain.example"):
            with self.subTest(value=value):
                result = audit_website(value)
                self.assertFalse(result["reachable"])
                self.assertIsNone(result["ttfb_ms"])
                self.assertIsNone(result["performance_score"])
                self.assertIn("Invalid domain", result["audit_summary"])

    def test_researcher_real_diagnostics(self):
        res = audit_website("example.com")
        self.assertIsInstance(res, dict)
        self.assertIn("domain", res)
        self.assertIn("ttfb_ms", res)
        self.assertIn("has_mobile_viewport", res)
        self.assertIn("has_json_ld", res)
        self.assertIn("has_hsts", res)
        self.assertIn("performance_score", res)

    @patch.dict(os.environ, {"DEAL_LOCK_WEBHOOK": "https://discord.com/api/webhooks/2/fallbacktoken"}, clear=False)
    @patch("boardroom.urllib.request.urlopen")
    def test_discord_webhook_falls_back_after_forbidden_primary(self, mocked_urlopen):
        forbidden = urllib.error.HTTPError("https://discord.com/api/webhooks/1/primarytoken", 403, "forbidden", {}, io.BytesIO(b""))
        class FakeResponse:
            status = 204
            def __enter__(self):
                return self
            def __exit__(self, exc_type, exc, tb):
                return False
        mocked_urlopen.side_effect = [forbidden, FakeResponse()]
        from boardroom import send_cycle_telemetry
        self.assertTrue(send_cycle_telemetry({"agency_status": "AUDIT_ONLY"}, webhook_url="https://discord.com/api/webhooks/1/primarytoken"))
        self.assertEqual(mocked_urlopen.call_count, 2)

    @patch("boardroom._post_discord", return_value=True)
    def test_payment_alert_redacts_client_email_and_message(self, mocked_post):
        self.assertTrue(notify_boss_payment_intent(
            client_email="private.client@growthfirm.com",
            amount="$1500",
            package="Website and portal",
            message="Please use my personal phone +1 415 555 0123 and bank details ...",
            webhook_url="https://discord.example/webhook",
        ))
        payload = mocked_post.call_args.args[1]
        serialized = json.dumps(payload)
        self.assertIn("p***@growthfirm.com", serialized)
        self.assertNotIn("private.client@growthfirm.com", serialized)
        self.assertNotIn("+1 415 555 0123", serialized)
        self.assertNotIn("bank details", serialized)

    def test_boardroom_discord_red_alert_requires_real_webhook(self):
        res = notify_boss_payment_intent(
            client_email="client@growthfirm.com",
            amount="Not specified by client",
            package="Scope to be confirmed",
            message="Ready to pay, send invoice.",
            webhook_url=None
        )
        self.assertFalse(res)

    def test_intent_result_polymorphic_comparison(self):
        intent_pay = IntentResult("PAYMENT_INTENT")
        self.assertEqual(intent_pay, "PAYMENT_INTENT")
        self.assertNotEqual(intent_pay, "DEAL_ACCEPTANCE")
        self.assertEqual(intent_pay, "payment_intent")
        self.assertNotEqual(intent_pay, "deal_acceptance")

        intent_opt = IntentResult("OPT_OUT")
        self.assertEqual(intent_opt, "OPT_OUT")
        self.assertEqual(intent_opt, "UNSUBSCRIBE")
        self.assertEqual(intent_opt, "opt_out")

        intent_inq = IntentResult("GENERAL_INQUIRY")
        self.assertEqual(intent_inq, "GENERAL_INQUIRY")
        self.assertEqual(intent_inq, "INQUIRY")
        self.assertEqual(intent_inq, "INTERESTED")

    def test_ai_os_process_inbound_reply(self):
        lead = {"email": "prospect@solartech.com", "business_name": "SolarTech", "status": "PITCHED"}
        reply_msg = "We want to move forward with the $549 package. Please send the payment link."

        action_result = process_inbound_reply(lead, reply_msg)
        self.assertIsInstance(action_result, dict)
        self.assertEqual(action_result.get("intent"), "PAYMENT_INTENT")
        self.assertEqual(action_result.get("new_status"), "DEAL_ACCEPTED_AWAITING_PAYMENT")
        self.assertFalse(action_result.get("boss_alerted", True))
        self.assertEqual(action_result.get("action"), "CRM_NOTIFICATION_ONLY")

    @patch("scraper.duckduckgo_search_payload", return_value={"organic_results": []})
    def test_discover_verified_leads(self, mocked_fallback):
        leads = discover_verified_leads(query="dental clinics UK", limit=2, use_serpapi=False)
        mocked_fallback.assert_called()
        self.assertIsInstance(leads, list)
        for lead in leads:
            self.assertIn("email", lead)
            self.assertIn("domain", lead)
            self.assertIn("business_name", lead)

    def test_state_persistence_file_creation(self):
        guard = CryptoGuard(key=Fernet.generate_key())
        test_file = "test_agency_memory.enc"
        sample_state = {"leads": [], "metrics": {"deals_locked": 0}}

        saved_path = guard.save_crm_state(sample_state, filepath=test_file)
        self.assertTrue(os.path.exists(test_file))

        loaded_state = guard.load_crm_state(filepath=test_file)
        self.assertEqual(loaded_state, sample_state)

        if os.path.exists(test_file):
            os.remove(test_file)

    @patch("boardroom._post_discord", return_value=True)
    @patch("boardroom._audit_os_supabase_metrics", return_value={
        "connected": True, "paid_199": 2, "paid_499": 1,
        "production_paid_count": 3, "production_paid_amount": "897.00",
        "sandbox_order_count": 4, "sandbox_order_amount": "796.00",
        "waiting_order_count": 1, "waiting_order_amount": "199.00",
        "verified_webhooks": 3, "zip_deliveries": 2,
    })
    def test_cycle_telemetry_reports_auditos_metrics_from_verified_sources(self, mocked_supabase, mocked_post):
        send_cycle_telemetry(
            {"agency_status": "PRODUCTION", "total_leads_analyzed": 12},
            {"hunted_total": 12, "us_prospects_ready_for_dispatch": 2,
             "audit_os_pitches_dispatched": 1,
             "recent_outreach": [{"business_name": "Example", "domain": "example.com"}]},
            webhook_url="https://discord.example/webhook",
        )
        payload = mocked_post.call_args.args[1]
        embed = payload["embeds"][0]
        self.assertEqual(embed["title"], "⚡ UMMEHIBA AUDITOS™ — SaaS & Fulfillment Engine Report")
        fields = {item["name"]: str(item["value"]) for item in embed["fields"]}
        self.assertIn("12", fields["🔎 Discovered SMBs & Valid-MX Domains"])
        self.assertEqual(fields["🇺🇸 Prospects Ready for Dispatch (US Targets)"], "2")
        self.assertIn("Verified CRM dispatches: **1**", fields["📨 Real Dispatched Cold Pitches ($199/$499 Turnkey Offers)"])
        self.assertIn("Verified Production Paid Orders: **3** • **$897.00**", fields["💳 Verified Production Payments (Sandbox Excluded)"])
        self.assertIn("Sandbox Test Orders: **4** • **$796.00**", fields["💳 Verified Production Payments (Sandbox Excluded)"])
        self.assertIn("Waiting Orders: **1** • **$199.00**", fields["💳 Verified Production Payments (Sandbox Excluded)"])
        self.assertIn("Verified FINISHED payment webhook events: **3**", fields["💳 Verified Production Payments (Sandbox Excluded)"])
        self.assertEqual(fields["📦 Turnkey ZIP Deliveries Dispatched (Gmail SMTP)"], "2")
        mocked_supabase.assert_called_once()

    @patch("boardroom._audit_os_supabase_metrics", return_value={"connected": False})
    @patch("boardroom._post_discord", return_value=True)
    def test_cycle_telemetry_shows_not_connected_instead_of_invented_saas_counts(self, mocked_post, mocked_supabase):
        send_cycle_telemetry({"agency_status": "AUDIT_ONLY"}, {}, webhook_url="https://discord.example/webhook")
        fields = {item["name"]: str(item["value"]) for item in mocked_post.call_args.args[1]["embeds"][0]["fields"]}
        self.assertIn("Not connected", fields["💳 Verified Production Payments (Sandbox Excluded)"])
        self.assertEqual(fields["📦 Turnkey ZIP Deliveries Dispatched (Gmail SMTP)"], "Not connected")

    def test_email_commander_blocks_noncanonical_sender_identity(self):
        cmd = EmailCommander(audit_mode=False, user="info@ummehiba.com", password="test")
        with patch("commander.smtplib.SMTP_SSL") as mocked_smtp:
            self.assertFalse(cmd.dispatch_cold_email("client@example.com", "Hello", "Body"))
            mocked_smtp.assert_not_called()

    @patch.dict(os.environ, {"BUSINESS_POSTAL_ADDRESS": "Verified Business Address", "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true"}, clear=False)
    def test_live_email_enforces_can_spam_address_and_stop_footer(self):
        cmd = EmailCommander(audit_mode=False, user="ummehiba290@gmail.com", password="test")
        with patch("commander.smtplib.SMTP_SSL") as mocked_smtp:
            smtp = mocked_smtp.return_value.__enter__.return_value
            smtp.data.return_value = (250, b"2.0.0 accepted")
            smtp.send_message.side_effect = lambda message: (smtp.data(message.as_bytes()) and {})
            self.assertTrue(cmd.dispatch_cold_email("client@example.com", "Hello", "Relevant business audit"))
            sent = smtp.send_message.call_args.args[0]
            body = sent.get_content()
            self.assertIn("This is an advertisement from Ummehiba Enterprises.", body)
            self.assertIn("Business mailing address: Verified Business Address", body)
            self.assertIn("reply STOP", body)
            self.assertIn("List-Unsubscribe", sent)

    @patch.dict(os.environ, {"BUSINESS_POSTAL_ADDRESS": "", "BUSINESS_POSTAL_ADDRESS_VERIFIED": "false"}, clear=False)
    def test_live_email_blocks_without_verified_mailing_address(self):
        cmd = EmailCommander(audit_mode=False, user="ummehiba290@gmail.com", password="test")
        with patch("commander.smtplib.SMTP_SSL") as mocked_smtp:
            self.assertFalse(cmd.dispatch_cold_email("client@example.com", "Hello", "Body"))
            mocked_smtp.assert_not_called()



class TestCryptoPaymentAlert(unittest.TestCase):
    @patch("boardroom._post_discord", return_value=True)
    @patch.dict(os.environ, {
        "CRYPTO_WALLET_ADDRESS": "0x1234567890abcdef",
        "CRYPTO_NETWORK": "BNB Smart Chain (BEP-20)",
        "CRYPTO_ASSET": "USDT",
        "DISCORD_BOSS_WEBHOOK": "https://discord.example/webhook",
    }, clear=False)
    def test_payment_alert_includes_public_wallet_only_in_private_discord_payload(self, mocked_post):
        self.assertTrue(notify_boss_payment_intent("client@example.com", "$500", "Web platform"))
        payload = mocked_post.call_args.args[1]
        fields = payload["embeds"][0]["fields"]
        wallet_field = next(item for item in fields if item["name"] == "Configured Crypto Wallet (internal alert only)")
        self.assertIn("0x1234567890abcdef", wallet_field["value"])
        self.assertIn("BNB Smart Chain (BEP-20)", wallet_field["value"])
        self.assertIn("Verify the transaction", wallet_field["value"])
        self.assertNotIn("private key", wallet_field["value"].lower())

    @patch("boardroom._post_discord", return_value=True)
    @patch.dict(os.environ, {"CRYPTO_WALLET_ADDRESS": "", "DISCORD_BOSS_WEBHOOK": "https://discord.example/webhook"}, clear=False)
    def test_payment_alert_never_invents_wallet_when_unconfigured(self, mocked_post):
        self.assertTrue(notify_boss_payment_intent("client@example.com"))
        payload = mocked_post.call_args.args[1]
        fields = payload["embeds"][0]["fields"]
        wallet_field = next(item for item in fields if item["name"] == "Configured Crypto Wallet (internal alert only)")
        self.assertIn("Not configured", wallet_field["value"])


class TestAgencyParityFixes(unittest.TestCase):
    @patch.dict(os.environ, {
        "BUSINESS_POSTAL_ADDRESS": "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, UK",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
    }, clear=False)
    def test_live_footer_is_idempotent_and_message_id_uses_gmail(self):
        cmd = EmailCommander(audit_mode=False, user="ummehiba290@gmail.com", password="test")
        address = os.environ["BUSINESS_POSTAL_ADDRESS"]
        draft = (
            "Relevant business audit.\\n\\n"
            "This is a business solicitation/advertisement.\\n"
            "Business postal address: " + address + "\\n"
            "If this is not relevant, reply STOP and we will not contact you again."
        )
        with patch("commander.smtplib.SMTP_SSL") as mocked_smtp:
            smtp = mocked_smtp.return_value.__enter__.return_value
            smtp.data.return_value = (250, b"2.0.0 accepted")
            smtp.send_message.side_effect = lambda message: (smtp.data(message.as_bytes()) and {})
            self.assertTrue(cmd.dispatch_cold_email("client@example.com", "Hello", draft))
            sent = smtp.send_message.call_args.args[0]
        body = sent.get_content()
        self.assertEqual(body.count("This is an advertisement from Ummehiba Enterprises."), 1)
        self.assertEqual(body.count(address), 1)
        self.assertEqual(body.lower().count("reply stop"), 1)
        self.assertTrue(sent["Message-ID"].endswith("@gmail.com>"))

    @patch.dict(os.environ, {
        "BUSINESS_POSTAL_ADDRESS": "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, UK",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
    }, clear=False)
    def test_live_sends_are_spaced_by_120_seconds(self):
        cmd = EmailCommander(audit_mode=False, user="ummehiba290@gmail.com", password="test")
        with patch("commander.smtplib.SMTP_SSL") as mocked_smtp, patch("commander.time.monotonic", side_effect=[100.0, 150.0, 270.0]), patch("commander.time.sleep") as mocked_sleep:
            smtp = mocked_smtp.return_value.__enter__.return_value
            smtp.data.return_value = (250, b"2.0.0 accepted")
            smtp.send_message.side_effect = lambda message: (smtp.data(message.as_bytes()) and {})
            self.assertTrue(cmd.dispatch_cold_email("one@example.com", "One", "First"))
            self.assertTrue(cmd.dispatch_cold_email("two@example.com", "Two", "Second"))
        mocked_sleep.assert_called_once_with(70.0)
        self.assertEqual(smtp.send_message.call_count, 2)

    def test_sender_identity_requires_exact_canonical_address(self):
        cmd = EmailCommander(audit_mode=False, user="UMMEHIBA290@gmail.com", password="test")
        with patch("commander.smtplib.SMTP_SSL") as mocked_smtp:
            self.assertFalse(cmd.dispatch_cold_email("client@example.com", "Hello", "Body"))
            mocked_smtp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
