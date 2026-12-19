import unittest
from unittest.mock import patch
import watchdog


class WatchdogTests(unittest.TestCase):
    def test_zero_sends_with_discovered_leads_is_critical(self):
        state = {"discovered_domains": ["a.com"], "outreach_attempts": [], "prospect_pool": []}
        with self.assertRaisesRegex(RuntimeError, "zero successful email sends"):
            watchdog._rolling_send_health(state)

    def test_recent_send_prevents_zero_send_alert(self):
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).isoformat()
        state = {"discovered_domains": ["a.com"], "outreach_attempts": [{"status": "SENT", "sent_at": stamp}], "prospect_pool": []}
        self.assertIn("sends_24h=1", watchdog._rolling_send_health(state))

    def test_no_leads_does_not_raise_zero_send_alert(self):
        state = {"discovered_domains": [], "outreach_attempts": [], "prospect_pool": []}
        self.assertIn("sends_24h=0", watchdog._rolling_send_health(state))

    @patch("watchdog.urllib.request.urlopen")
    def test_discord_alert_includes_everyone_and_allowed_mentions(self, mocked):
        class Response:
            status = 204
            def __enter__(self): return self
            def __exit__(self, *args): return False
        mocked.return_value = Response()
        with patch.dict("os.environ", {"DISCORD_BOSS_WEBHOOK": "https://discord.com/api/webhooks/fake/token"}):
            self.assertTrue(watchdog._notify("frontend", "HTTP 500"))
        payload = mocked.call_args.args[0].data.decode()
        self.assertIn("@everyone", payload)
        self.assertIn('"everyone"', payload)
        request = mocked.call_args.args[0]
        self.assertTrue(request.get_header("User-agent"))
        self.assertIn("application/json", request.get_header("Content-type"))

    @patch("watchdog._recent_sales_engine_sends_24h", return_value=2)
    def test_supabase_recent_send_prevents_false_zero_send_alert(self, _mocked):
        state = {"discovered_domains": ["a.com"], "outreach_attempts": [], "prospect_pool": []}
        result = watchdog._rolling_send_health(state)
        self.assertIn("sends_24h=2", result)
        self.assertIn("Supabase=2", result)


    @patch("watchdog.urllib.request.urlopen")
    def test_checkout_check_runs_options_and_both_safe_preflights(self, mocked):
        import json
        from contextlib import redirect_stdout
        from io import StringIO

        class Response:
            def __init__(self, status, payload=b"", headers=None):
                self.status = status
                self._payload = payload
                self.headers = headers or {}
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, _limit=-1): return self._payload

        origin = "https://ummehiba290-dev.github.io"
        def preflight(amount):
            return json.dumps({
                "success": True, "mode": "SAFE_PREFLIGHT", "chargeable": False,
                "order_created": False, "nowpayments_called": False,
                "package": {"valid": True, "amount_usd": amount},
                "readiness": {"live_checkout_enabled": True, "fulfillment_worker_ready": True},
            }).encode()
        mocked.side_effect = [
            Response(200, headers={"Access-Control-Allow-Origin": origin,
                                   "Access-Control-Allow-Methods": "POST, OPTIONS"}),
            Response(200, preflight(29), {"Access-Control-Allow-Origin": origin}),
            Response(200, preflight(99), {"Access-Control-Allow-Origin": origin}),
            Response(200, preflight(199), {"Access-Control-Allow-Origin": origin}),
        ]
        output = StringIO()
        with patch.dict("os.environ", {
            "AUDITOS_CHECKOUT_API": "https://web-audit-pi.vercel.app/api/create-order",
            "AUDITOS_SITE_ORIGIN": origin,
        }), redirect_stdout(output):
            result = watchdog._check_checkout()
        self.assertIn("DIAGNOSTIC_REPORT=$29 HTTP 200 SAFE_PREFLIGHT", result)
        self.assertIn("TURNKEY_SPEED_BUNDLE=$99 HTTP 200 SAFE_PREFLIGHT", result)
        self.assertIn("ENTERPRISE_MODERNIZATION=$199 HTTP 200 SAFE_PREFLIGHT", result)
        self.assertEqual(mocked.call_count, 4)
        options_req = mocked.call_args_list[0].args[0]
        self.assertEqual(options_req.get_method(), "OPTIONS")
        for call, expected in zip(mocked.call_args_list[1:], ("DIAGNOSTIC_REPORT", "TURNKEY_SPEED_BUNDLE", "ENTERPRISE_MODERNIZATION")):
            request = call.args[0]
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(json.loads(request.data), {"action": "preflight", "package": expected})
        self.assertIn("POST package=DIAGNOSTIC_REPORT HTTP 200", output.getvalue())
        self.assertIn("POST package=TURNKEY_SPEED_BUNDLE HTTP 200", output.getvalue())
        self.assertIn("POST package=ENTERPRISE_MODERNIZATION HTTP 200", output.getvalue())

    @patch("watchdog.urllib.request.urlopen")
    def test_checkout_check_rejects_chargeable_preflight_response(self, mocked):
        import json
        class Response:
            status = 200
            headers = {"Access-Control-Allow-Origin": "https://ummehiba290-dev.github.io",
                       "Access-Control-Allow-Methods": "POST, OPTIONS"}
            def __init__(self, payload=b""): self.payload = payload
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, _limit=-1): return self.payload
        mocked.side_effect = [
            Response(),
            Response(json.dumps({
                "success": True, "chargeable": True, "order_created": False,
                "nowpayments_called": False, "package": {"valid": True, "amount_usd": 29},
            }).encode()),
            Response(json.dumps({
                "success": True, "chargeable": False, "order_created": False,
                "nowpayments_called": False, "package": {"valid": True, "amount_usd": 99},
            }).encode()),
            Response(json.dumps({
                "success": True, "chargeable": False, "order_created": False,
                "nowpayments_called": False, "package": {"valid": True, "amount_usd": 199},
            }).encode()),
        ]
        with patch.dict("os.environ", {
            "AUDITOS_CHECKOUT_API": "https://web-audit-pi.vercel.app/api/create-order",
            "AUDITOS_SITE_ORIGIN": "https://ummehiba290-dev.github.io",
        }), self.assertRaisesRegex(RuntimeError, "POST package=DIAGNOSTIC_REPORT preflight invalid"):
            watchdog._check_checkout()


    @patch("watchdog.urllib.request.urlopen")
    def test_checkout_check_still_posts_both_packages_when_options_cors_is_invalid(self, mocked):
        import json
        from contextlib import redirect_stdout
        from io import StringIO

        class Response:
            status = 200
            def __init__(self, payload=b"", headers=None):
                self.payload = payload
                self.headers = headers or {}
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, _limit=-1): return self.payload

        mocked.side_effect = [
            Response(headers={"Access-Control-Allow-Origin": "*",
                              "Access-Control-Allow-Methods": "POST, OPTIONS"}),
            Response(json.dumps({"success": True, "chargeable": False, "order_created": False,
                "nowpayments_called": False, "package": {"valid": True, "amount_usd": 29}})
                .encode(), {"Access-Control-Allow-Origin": "https://ummehiba290-dev.github.io"}),
            Response(json.dumps({"success": True, "chargeable": False, "order_created": False,
                "nowpayments_called": False, "package": {"valid": True, "amount_usd": 99}})
                .encode(), {"Access-Control-Allow-Origin": "https://ummehiba290-dev.github.io"}),
            Response(json.dumps({"success": True, "chargeable": False, "order_created": False,
                "nowpayments_called": False, "package": {"valid": True, "amount_usd": 199}})
                .encode(), {"Access-Control-Allow-Origin": "https://ummehiba290-dev.github.io"}),
        ]
        output = StringIO()
        with patch.dict("os.environ", {
            "AUDITOS_CHECKOUT_API": "https://web-audit-pi.vercel.app/api/create-order",
            "AUDITOS_SITE_ORIGIN": "https://ummehiba290-dev.github.io",
        }), redirect_stdout(output), self.assertRaisesRegex(RuntimeError, "OPTIONS CORS invalid"):
            watchdog._check_checkout()
        self.assertEqual(mocked.call_count, 4)
        self.assertIn("POST package=DIAGNOSTIC_REPORT HTTP 200", output.getvalue())
        self.assertIn("POST package=TURNKEY_SPEED_BUNDLE HTTP 200", output.getvalue())
        self.assertIn("POST package=ENTERPRISE_MODERNIZATION HTTP 200", output.getvalue())


if __name__ == "__main__":
    unittest.main()
