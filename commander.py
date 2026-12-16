
import os
import smtplib
import imaplib
import email
import hashlib
import html as html_lib
import re
import time
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage

SEND_THROTTLE_SECONDS = 120
from typing import List, Dict, Any, Optional


def _extract_bounced_recipient(msg, body: str = "") -> str:
    """Extract a failed recipient from common DSN headers and MIME parts."""
    candidates = []
    for header in ("X-Failed-Recipients", "Final-Recipient", "Original-Recipient"):
        candidates.extend(msg.get_all(header, []))
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "message/delivery-status":
            payload = part.get_payload()
            for block in payload if isinstance(payload, list) else []:
                for header in ("Final-Recipient", "Original-Recipient", "X-Failed-Recipients"):
                    candidates.extend(block.get_all(header, []))
    candidates.append(body)
    patterns = (
        r"Final-Recipient:\s*rfc822;\s*([^\s;<>]+)",
        r"Original-Recipient:\s*rfc822;\s*([^\s;<>]+)",
        r"rfc822;\s*([^\s;<>]+)",
        r"X-Failed-Recipients:\s*([^\s,;<>]+)",
        r"undelivered to\s+([^\s<>]+@[^\s<>]+)",
    )
    for candidate in candidates:
        value = str(candidate or "")
        for pattern in patterns:
            match = re.search(pattern, value, re.I)
            if match:
                address = email.utils.parseaddr(match.group(1).strip(" <>.,;"))[1].lower()
                if address and "@" in address and "\r" not in address and "\n" not in address:
                    return address
        address = email.utils.parseaddr(value.strip())[1].lower()
        if "@" in address and " " not in address and "\r" not in address and "\n" not in address:
            return address
    return ""


class EmailCommander:
    def __init__(
        self,
        user: Optional[str] = None,
        password: Optional[str] = None,
        audit_mode: Optional[bool] = None
    ):
        self.user = user or os.getenv("GMAIL_USER", "").strip()
        self.password = password or os.getenv("GMAIL_APP_PASSWORD", "")
        self.last_message_id = ""
        self.last_smtp_status = None
        self.last_message_id_hash = ""
        self._last_live_send_at = None

        # Strict Boolean Check: Preserve explicit False
        if audit_mode is not None:
            self.audit_mode = bool(audit_mode)
        else:
            env_val = os.getenv("AUDIT_MODE", "true").lower().strip()
            self.audit_mode = env_val not in ("false", "0", "no", "production", "prod")

    def verify_connectivity(self) -> bool:
        """Verify Gmail SMTP and IMAP authentication without sending a message."""
        # This method performs authentication only; it never sends mail.
        # Run it in audit mode too so a no-send preflight proves real connectivity.
        if not self.user or not self.password:
            print("[EMAIL PREFLIGHT] Gmail credentials missing; live sending blocked.")
            return False
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=12) as smtp:
                smtp.login(self.user, self.password)
            with imaplib.IMAP4_SSL("imap.gmail.com", 993) as imap:
                imap.login(self.user, self.password)
                imap.logout()
            print("[EMAIL PREFLIGHT] Gmail SMTP and IMAP authentication verified.")
            return True
        except Exception as exc:
            print(f"[EMAIL PREFLIGHT] Gmail connection/authentication failed ({type(exc).__name__}); live sending blocked.")
            return False

    @staticmethod
    def _valid_recipient(recipient: str) -> bool:
        if not isinstance(recipient, str) or any(ch in recipient for ch in "\r\n"):
            return False
        address = email.utils.parseaddr(recipient)[1].strip()
        if address != recipient.strip() or address.count("@") != 1:
            return False
        local, domain = address.rsplit("@", 1)
        return bool(local and domain and "." in domain and not domain.startswith(".") and not domain.endswith("."))

    def dispatch_cold_email(
        self,
        recipient: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None
    ) -> bool:
        """Dispatches an outbound email or simulates safely in audit mode."""
        if self.audit_mode:
            print("[AUDIT MODE] Cold email simulated; recipient and subject are redacted.")
            return True

        if not self._valid_recipient(recipient) or not isinstance(subject, str) or any(ch in subject for ch in "\r\n"):
            print("[EMAIL ERROR] Invalid recipient or subject header; message blocked.")
            return False
        if not isinstance(body_text, str) or not body_text.strip():
            print("[EMAIL ERROR] Empty email body; message blocked.")
            return False
        # Normalize legacy escaped line breaks at the final transport boundary.
        body_text = body_text.replace("\\n", "\n")

        if self.user.strip() != "ummehiba290@gmail.com":
            print("[EMAIL ERROR] Non-canonical sender identity; live dispatch blocked.")
            return False

        if not self.user or not self.password:
            print("[EMAIL ERROR] Missing GMAIL credentials for live dispatch.")
            return False

        postal_address = os.getenv("BUSINESS_POSTAL_ADDRESS", "").strip()
        if not postal_address or os.getenv("BUSINESS_POSTAL_ADDRESS_VERIFIED", "").strip().lower() != "true":
            print("[EMAIL ERROR] Verified business mailing address missing; commercial dispatch blocked.")
            return False

        # Normalize any draft/template footer before appending one canonical block.
        footer_markers = (
            "this is an advertisement from ummehiba enterprises.",
            "this is a business solicitation/advertisement.",
            "this email is a business solicitation/advertisement.",
            "business mailing address:",
            "business postal address:",
            "to stop receiving marketing emails",
            "reply stop",
            "if this is not relevant, reply stop",
        )
        clean_lines = [
            line for line in body_text.replace("\\n", "\n").splitlines()
            if not any(marker in line.casefold() for marker in footer_markers)
        ]
        body_text = "\n".join(clean_lines).rstrip()
        canonical_footer = (
            "\n\nThis is an advertisement from Ummehiba Enterprises."
            "\nBusiness mailing address: " + postal_address +
            "\nTo stop receiving marketing emails, reply STOP. We will suppress further outreach."
        )
        body_text = body_text + canonical_footer

        if body_html:
            html_clean = re.sub(
                r"(?is)<p\b[^>]*>.*?(?:business solicitation/advertisement|advertisement from ummehiba enterprises).*?</p>",
                "",
                body_html,
            )
            html_clean = re.sub(
                r"(?is)<hr\s*/?>\s*<p>.*?(?:reply\s+stop|unsubscribe).*?</p>",
                "",
                html_clean,
            )
            html_clean = re.sub(r"(?is)<p>.*?(?:reply\s+stop|unsubscribe).*?</p>", "", html_clean)
            body_html = html_clean.rstrip() + (
                "<hr><p>This is an advertisement from Ummehiba Enterprises.<br>"
                "Business mailing address: " + html_lib.escape(postal_address) + "<br>"
                "To stop receiving marketing emails, reply STOP. We will suppress further outreach.</p>"
            )

        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = f"Ummehiba Enterprises <{self.user}>"
            msg["To"] = recipient
            msg["Message-ID"] = email.utils.make_msgid(domain="gmail.com")
            msg["X-Ummehiba-Campaign"] = "agency-first-contact-v1"
            msg["List-Unsubscribe"] = f"<mailto:{self.user}?subject=STOP>"
            msg.set_content(body_text)
            if body_html:
                msg.add_alternative(body_html, subtype="html")

            # Enforce a minimum 120-second gap between successful live sends
            # made by this commander during the current workflow run.
            if self._last_live_send_at is not None:
                elapsed = time.monotonic() - self._last_live_send_at
                remaining = float(SEND_THROTTLE_SECONDS) - elapsed
                if remaining > 0:
                    print(f"[EMAIL PACING] Waiting {remaining:.1f}s before the next live SMTP send.")
                    time.sleep(remaining)

            smtp_proof = {"status": None}
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
                server.login(self.user, self.password)
                original_data = server.data
                def _capture_smtp_data(*args, **kwargs):
                    result = original_data(*args, **kwargs)
                    if isinstance(result, tuple) and result:
                        smtp_proof["status"] = int(result[0])
                    return result
                server.data = _capture_smtp_data
                refused = server.send_message(msg)
            message_id = str(msg["Message-ID"])
            message_id_hash = hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:16]
            if refused or smtp_proof["status"] != 250:
                print("[SMTP DISPATCH ERROR] SMTP did not confirm acceptance (status unavailable or non-250); recipient details are redacted.")
                return False
            self._last_live_send_at = time.monotonic()
            self.last_message_id = message_id
            self.last_smtp_status = smtp_proof["status"]
            self.last_message_id_hash = message_id_hash
            print(f"[LIVE EMAIL SENT] SMTP accepted message (status=250; message_id_sha256={message_id_hash}); recipient details are redacted.")
            return True
        except Exception as e:
            print(f"[SMTP DISPATCH ERROR] Delivery failed ({type(e).__name__}); recipient and server details are redacted.")
            return False

    def send_email(self, recipient: str, subject: str, body: str) -> bool:
        return self.dispatch_cold_email(recipient, subject, body)

    def fetch_inbound_replies(self, max_fetch: int = 10) -> List[Dict[str, Any]]:
        """Fetch unseen replies and delivery-status notifications using stable IMAP UIDs."""
        if self.audit_mode or not self.user or not self.password:
            print("[AUDIT MODE] IMAP Reply Ingestion Simulated.")
            return []

        replies = []
        try:
            with imaplib.IMAP4_SSL("imap.gmail.com", 993) as imap:
                imap.login(self.user, self.password)
                imap.select("INBOX")
                status, messages = imap.uid("search", None, "UNSEEN")
                if status != "OK" or not messages[0]:
                    return []

                for uid in messages[0].split()[-max_fetch:]:
                    result, data = imap.uid("fetch", uid, "(RFC822)")
                    if result != "OK":
                        continue
                    raw_email = next((part[1] for part in data if isinstance(part, tuple)), None)
                    if not raw_email:
                        continue
                    msg = email.message_from_bytes(raw_email)
                    from_addr = email.utils.parseaddr(msg.get("From"))[1].lower().strip()
                    subject = msg.get("Subject", "")

                    body = ""
                    html_body = ""
                    parts = msg.walk() if msg.is_multipart() else [msg]
                    for part in parts:
                        content_type = part.get_content_type()
                        if content_type not in ("text/plain", "text/html"):
                            continue
                        raw_body = part.get_payload(decode=True) or b""
                        charset = part.get_content_charset() or "utf-8"
                        decoded = raw_body.decode(charset, errors="replace")
                        if content_type == "text/plain" and not body:
                            body = decoded
                        elif content_type == "text/html" and not html_body:
                            html_body = decoded
                    if not body and html_body:
                        body = html_lib.unescape(re.sub(r"<[^>]+>", " ", html_body))
                    body = body.strip()

                    is_bounce = (
                        any(marker in from_addr for marker in ("mailer-daemon", "postmaster", "delivery-status", "mail delivery subsystem"))
                        or "delivery status notification" in subject.casefold()
                        or "undeliver" in subject.casefold()
                    )
                    bounced_recipient = _extract_bounced_recipient(msg, body) if is_bounce else ""
                    permanent_dsn = bool(is_bounce and re.search(
                        r"(?:\b5\d\d\b|\b5\.\d\.\d\b|NoSuchUser|Address not found|user unknown|recipient address rejected)",
                        subject + "\n" + body, re.I,
                    ))
                    original_message_id = ""
                    if is_bounce:
                        original_message_id = str(
                            msg.get("Original-Message-ID")
                            or msg.get("X-Original-Message-ID")
                            or msg.get("In-Reply-To")
                            or ""
                        ).strip()
                        if not original_message_id:
                            references = str(msg.get("References") or "").split()
                            original_message_id = references[-1] if references else ""
                        if not original_message_id:
                            for part in msg.walk() if msg.is_multipart() else [msg]:
                                if part.get_content_type() == "message/rfc822":
                                    payload = part.get_payload()
                                    originals = payload if isinstance(payload, list) else []
                                    if originals and originals[0].get("Message-ID"):
                                        original_message_id = str(originals[0].get("Message-ID")).strip()
                                        break
                    received_at = ""
                    try:
                        received = email.utils.parsedate_to_datetime(msg.get("Date", ""))
                        if received:
                            if received.tzinfo is None:
                                received = received.replace(tzinfo=timezone.utc)
                            received_at = received.astimezone(timezone.utc).isoformat()
                    except (TypeError, ValueError, OverflowError):
                        pass

                    replies.append({
                        "from": from_addr,
                        "subject": subject,
                        "body": body,
                        "uid": uid.decode(),
                        "is_bounce": is_bounce,
                        "hard_bounce": permanent_dsn,
                        "bounced_recipient": bounced_recipient,
                        "original_message_id": original_message_id,
                        "received_at": received_at,
                    })
            return replies
        except Exception as exc:
            print(f"[IMAP INGESTION ERROR] {type(exc).__name__}")
            return []
