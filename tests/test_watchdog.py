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


if __name__ == "__main__":
    unittest.main()
