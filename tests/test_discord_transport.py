import unittest
from unittest.mock import patch
from discord_transport import post_discord_webhook, USER_AGENT


class FakeResponse:
    status = 204
    def __enter__(self): return self
    def __exit__(self, *args): return False


class DiscordTransportTests(unittest.TestCase):
    @patch("discord_transport.urllib.request.urlopen", return_value=FakeResponse())
    def test_posts_json_with_user_agent_and_content_type(self, mocked):
        status = post_discord_webhook("https://discord.com/api/webhooks/123/token", {"content": "test"})
        self.assertEqual(status, 204)
        request = mocked.call_args.args[0]
        self.assertEqual(request.get_header("User-agent"), USER_AGENT)
        self.assertIn("application/json", request.get_header("Content-type"))
        self.assertEqual(request.method, "POST")

    def test_rejects_non_discord_or_non_https_webhook(self):
        for url in ("http://discord.com/api/webhooks/1/t", "https://evil.example/api/webhooks/1/t"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                post_discord_webhook(url, {"content": "test"})

    def test_rejects_non_webhook_path(self):
        with self.assertRaises(ValueError):
            post_discord_webhook("https://discord.com/channels/1/2", {"content": "test"})


if __name__ == "__main__":
    unittest.main()