"""Manual delivery check: sends one test email to the configured sender and one Discord test alert."""
import os
import sys

from commander import EmailCommander
from boardroom import _post_discord


def main() -> int:
    sender = os.getenv("GMAIL_USER", "").strip()
    password = os.getenv("GMAIL_APP_PASSWORD", "")
    if not sender or not password:
        print("[DELIVERY TEST BLOCKED] Gmail sender credentials are not configured.")
        return 1

    commander = EmailCommander(user=sender, password=password, audit_mode=False)
    email_ok = commander.dispatch_cold_email(
        sender,
        "Ummehiba delivery test (manual)",
        "This is a manual system-delivery test for Ummehiba Enterprises. "
        "It was sent to the configured sender mailbox only. No client data is included.",
    )
    print("[DELIVERY TEST] Gmail SMTP self-test: " + ("accepted" if email_ok else "failed"))

    payload = {
        "embeds": [{
            "title": "Ummehiba delivery test",
            "description": "Manual test alert. Discord notification delivery is being checked. No client data is included.",
            "footer": {"text": "Ummehiba Enterprises • Manual delivery test"},
        }]
    }
    discord_ok = _post_discord("", payload, "MANUAL DELIVERY TEST")
    print("[DELIVERY TEST] Discord webhook: " + ("accepted" if discord_ok else "failed"))

    if email_ok and discord_ok:
        print("[DELIVERY TEST RESULT] Both providers accepted the manual test messages.")
        return 0
    print("[DELIVERY TEST RESULT] One or more delivery checks failed; production must remain disabled.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
