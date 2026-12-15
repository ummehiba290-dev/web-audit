import unittest
from unittest.mock import MagicMock, patch

from commander import EmailCommander, SEND_THROTTLE_SECONDS


class CommanderPacingTests(unittest.TestCase):
    @patch.dict("os.environ", {
        "GMAIL_USER": "ummehiba290@gmail.com",
        "GMAIL_APP_PASSWORD": "test-app-password",
        "BUSINESS_POSTAL_ADDRESS": "Verified Business Address, London",
        "BUSINESS_POSTAL_ADDRESS_VERIFIED": "true",
    }, clear=True)
    @patch("commander.time.sleep")
    @patch("commander.time.monotonic", side_effect=[100.0, 100.0, 220.0])
    @patch("commander.smtplib.SMTP_SSL")
    def test_live_sends_wait_120_seconds_between_successful_dispatches(
        self, smtp_ssl, monotonic, sleep
    ):
        server = MagicMock()
        server.data.return_value = (250, b"accepted")
        server.send_message.side_effect = lambda message: (server.data(), {})[1]
        smtp_ssl.return_value.__enter__.return_value = server
        commander = EmailCommander(audit_mode=False)

        self.assertEqual(SEND_THROTTLE_SECONDS, 120)
        self.assertTrue(commander.dispatch_cold_email(
            "first@example.org", "First subject", "First message"
        ))
        self.assertTrue(commander.dispatch_cold_email(
            "second@example.org", "Second subject", "Second message"
        ))
        sleep.assert_called_once_with(120.0)
        self.assertEqual(smtp_ssl.call_count, 2)


if __name__ == "__main__":
    unittest.main()
