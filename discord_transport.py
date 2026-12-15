"""Shared Discord webhook transport for AuditOS alerts."""
import json
import urllib.parse
import urllib.request

USER_AGENT = "Ummehiba-AuditOS/1.0 (+https://ummehiba290-dev.github.io/web-audit/)"
_ALLOWED_HOSTS = {"discord.com", "discordapp.com"}


def post_discord_webhook(url, payload, timeout=10):
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in _ALLOWED_HOSTS:
        raise ValueError("Discord webhook must use HTTPS on an official Discord host")
    if not parsed.path.startswith("/api/webhooks/") or parsed.query or parsed.fragment:
        raise ValueError("Discord webhook URL path is invalid")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > 1_000_000:
        raise ValueError("Discord webhook payload exceeds the safe size limit")
    request = urllib.request.Request(str(url).strip(), data=data, headers={
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = int(response.status)
        if not 200 <= status < 300:
            raise RuntimeError("Discord webhook returned HTTP " + str(status))
        return status
