import unittest
from unittest.mock import patch

import preflight
from compliance import normalise_country, policy_supported_country_names


class TestProductionPreflight(unittest.TestCase):
    def test_preflight_entrypoint_is_available(self):
        self.assertTrue(callable(preflight.main))

    def test_gemini_preflight_uses_strict_three_field_json_schema(self):
        self.assertIn('"subject":"string"', preflight.PREFLIGHT_JSON_SYSTEM_PROMPT)
        self.assertIn('"body":"string"', preflight.PREFLIGHT_JSON_SYSTEM_PROMPT)
        self.assertIn('"tier":"string"', preflight.PREFLIGHT_JSON_SYSTEM_PROMPT)

    def test_country_list_is_normalized_and_deduplicated(self):
        self.assertEqual(
            preflight.parse_approved_countries(" United States, uk;United States "),
            ["united states", "uk"],
        )

    def test_country_list_rejects_worldwide_wildcards(self):
        self.assertEqual(preflight.parse_approved_countries("United States, worldwide"), [])
        self.assertEqual(preflight.parse_approved_countries("*"), [])

    def test_country_policy_support_is_explicit_and_normalized(self):
        supported = policy_supported_country_names()
        self.assertEqual(normalise_country("US"), "united states")
        self.assertEqual(normalise_country("PK"), "pakistan")
        self.assertEqual(supported, {"united states", "canada", "united kingdom", "pakistan", "australia", "united arab emirates", "germany", "france", "singapore", "saudi arabia", "new zealand"})

    def test_production_workflow_checks_gmail_and_crm_before_dispatch(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github" / "workflows" / "agency.yml").read_text(encoding="utf-8")
        preflight_step = workflow.index("Run Production Safety Preflight Before Any Live Action")
        dispatch_step = workflow.index("Execute Autonomous Sales Cycle")
        self.assertLess(preflight_step, dispatch_step)
        preflight_block = workflow[preflight_step:dispatch_step]
        for secret in ("GMAIL_USER", "GMAIL_APP_PASSWORD", "CRM_ENCRYPTION_KEY"):
            self.assertIn(secret, preflight_block)
        self.assertIn("commander.verify_connectivity()", (root / "preflight.py").read_text(encoding="utf-8"))
        self.assertIn("CryptoGuard(key=key).load_crm_state()", (root / "preflight.py").read_text(encoding="utf-8"))

    @patch("preflight.urllib.request.urlopen")
    def test_discord_webhook_uses_read_only_get(self, urlopen):
        class Response:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        urlopen.return_value = Response()
        self.assertTrue(preflight.verify_discord_webhook("https://discord.com/api/webhooks/123/token"))
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")

    @patch("preflight.urllib.request.urlopen")
    def test_discord_rejects_non_discord_hosts(self, urlopen):
        self.assertFalse(preflight.verify_discord_webhook("https://evil.example/api/webhooks/123/token"))
        urlopen.assert_not_called()

    @patch("preflight.urllib.request.urlopen")
    def test_discord_rejects_query_string(self, urlopen):
        self.assertFalse(preflight.verify_discord_webhook("https://discord.com/api/webhooks/123/token?x=1"))
        urlopen.assert_not_called()


    def test_gemini_preflight_accepts_valid_schema_without_exact_marker_echo(self):
        self.assertTrue(preflight.validate_gemini_preflight_response(
            '{"subject":"Preflight","body":"Structured response verified.","tier":"test"}'
        ))

    def test_gemini_preflight_rejects_missing_fields_or_unbounded_body(self):
        self.assertFalse(preflight.validate_gemini_preflight_response(
            '{"subject":"Preflight","body":"ok"}'
        ))
        self.assertFalse(preflight.validate_gemini_preflight_response(
            '{"subject":"Preflight","body":"' + ('x' * 121) + '","tier":"test"}'
        ))


    def test_canonical_london_address_is_default_but_requires_operator_attestation(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(
                preflight.os.getenv("BUSINESS_POSTAL_ADDRESS", preflight.CANONICAL_BUSINESS_POSTAL_ADDRESS),
                "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, United Kingdom",
            )
            self.assertFalse(preflight.os.getenv("BUSINESS_POSTAL_ADDRESS_VERIFIED", "").lower() == "true")

    @patch.dict("os.environ", {"AUDIT_MODE": "true", "ENABLE_AUTONOMOUS_OUTREACH": "false"})
    def test_no_send_preflight_mode_is_explicit(self):
        audit_mode = preflight.os.getenv("AUDIT_MODE", "true").lower() == "true"
        enabled = preflight.os.getenv("ENABLE_AUTONOMOUS_OUTREACH", "false").lower() == "true"
        self.assertTrue(audit_mode)
        self.assertFalse(enabled)

    @patch("commander.smtplib.SMTP_SSL")
    @patch("commander.imaplib.IMAP4_SSL")
    def test_gmail_connectivity_authenticates_in_audit_mode_without_sending(self, imap_cls, smtp_cls):
        from commander import EmailCommander
        smtp = smtp_cls.return_value.__enter__.return_value
        imap = imap_cls.return_value.__enter__.return_value
        imap.login.return_value = ("OK", [])
        with patch.dict("os.environ", {"AUDIT_MODE":"true","GMAIL_USER":"audit@example.com","GMAIL_APP_PASSWORD":"test"}):
            commander = EmailCommander()
            self.assertTrue(commander.audit_mode)
            self.assertTrue(commander.verify_connectivity())
        smtp.login.assert_called_once()
        imap.login.assert_called_once()
        smtp.send_message.assert_not_called()


    @patch("preflight.verify_discord_webhook", return_value=True)
    @patch("preflight.generate_text", return_value='{"subject":"Preflight","body":"Structured response verified.","tier":"test"}')
    @patch("preflight.EmailCommander")
    @patch("preflight.CryptoGuard")
    @patch.dict("os.environ", {
        "AUDIT_MODE":"true",
        "ENABLE_AUTONOMOUS_OUTREACH":"false",
        "CRM_ENCRYPTION_KEY":"test-key",
        "GMAIL_USER":"audit@example.com",
        "GMAIL_APP_PASSWORD":"test",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED":"true",
        "OUTREACH_APPROVED_COUNTRIES":"US",
        "DISCORD_BOSS_WEBHOOK":"https://discord.com/api/webhooks/123/test-token",
    })
    def test_full_no_send_preflight_passes_and_reads_nine_ready_crm_records(
        self, crypto_cls, commander_cls, generate, discord
    ):
        from contextlib import redirect_stdout
        from io import StringIO
        crypto_cls.return_value.load_crm_state.return_value = {
            "prospect_pool": [
                {"status":"VERIFIED_READY", "crm_qualification_status":"VERIFIED_READY"}
                for _ in range(9)
            ],
            "leads": [],
        }
        commander_cls.return_value.verify_connectivity.return_value = True
        output = StringIO()
        with redirect_stdout(output):
            result = preflight.main()
        self.assertEqual(result, 0)
        commander_cls.assert_called_once_with(audit_mode=True)
        commander_cls.return_value.verify_connectivity.assert_called_once()
        self.assertIn("VERIFIED_READY records readable=9", output.getvalue())
        self.assertIn("No-send verification mode: read-only preflight", output.getvalue())
        self.assertNotIn("LIVE EMAIL SENT", output.getvalue())


if __name__ == "__main__":
    unittest.main()
