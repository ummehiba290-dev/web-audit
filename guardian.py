"""Autonomous, bounded self-healing and escalation for the agency pipelines.

Recovery is intentionally conservative: only transient transport/HTTP failures are
retried. Authentication, permission, compliance, payment and data-integrity failures
are never bypassed. Outbound email dispatch is never blindly retried.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Any

RETRYABLE_HTTP = {429, 500, 502, 503, 504}
RETRYABLE_EXCEPTIONS = (TimeoutError, ConnectionError, OSError, urllib.error.URLError)


def _redact(value: str) -> str:
    text = str(value or "")
    text = re.sub(r"(?i)(api[_-]?key|token|password|secret|authorization)\s*[:=]\s*[^\s,;]+", r"\1=[REDACTED]", text)
    text = re.sub(r"(?i)Bearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", text)
    text = re.sub(r"https?://[^/@\s]+:[^/@\s]+@", "https://[REDACTED]@", text)
    return text[:650]


def _webhooks():
    names = ("DISCORD_BOSS_WEBHOOK", "DEAL_LOCK_WEBHOOK", "BOSS_DISCORD", "BOSS_DISCORD_WEBHOOK")
    return list(dict.fromkeys(os.getenv(name, "").strip() for name in names if os.getenv(name, "").strip()))


def notify_red_alert(component: str, error: BaseException, recommended_action: str = "Inspect service health and credentials; keep the affected pipeline paused until verified.") -> bool:
    """Send a high-priority Discord alert without exposing credentials."""
    detail = _redact(f"{type(error).__name__}: {error}")
    payload = {
        "content": (
            "🚨 **RED ALERT — Ummehiba Self-Healing Guardian**\n"
            f"**Component:** {_redact(component)}\n"
            f"**Error:** {detail}\n"
            f"**Recommended boss action:** {_redact(recommended_action)}\n"
            f"**Run:** {os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/{os.getenv('GITHUB_REPOSITORY', 'ummehiba290-dev/web-audit')}/actions/runs/{os.getenv('GITHUB_RUN_ID', 'manual')}"
        )
    }
    delivered = False
    data = json.dumps(payload).encode("utf-8")
    for url in _webhooks():
        try:
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "Ummehiba-Self-Healing-Guardian/1.0"}, method="POST")
            with urllib.request.urlopen(req, timeout=8) as response:
                delivered = delivered or 200 <= response.status < 300
        except Exception as exc:
            print(f"[GUARDIAN] Discord RED ALERT delivery failed ({type(exc).__name__}); verify webhook configuration.")
    if not delivered:
        print(f"[GUARDIAN RED ALERT NOT DELIVERED] component={component}; error={detail}; action={_redact(recommended_action)}")
    return delivered


def retry_operation(operation: Callable[[], Any], *, component: str, attempts: int = 4,
                    base_delay: float = 1.0, max_delay: float = 8.0,
                    sleep: Callable[[float], None] = time.sleep):
    """Retry transient network failures and HTTP 429/5xx with bounded exponential backoff."""
    attempts = max(1, min(int(attempts), 5))
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except urllib.error.HTTPError as exc:
            retryable = exc.code in RETRYABLE_HTTP
            if not retryable or attempt >= attempts:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            print(f"[GUARDIAN] {component}: HTTP {exc.code}; retry {attempt + 1}/{attempts} in {delay:.1f}s.")
            sleep(delay)
        except RETRYABLE_EXCEPTIONS as exc:
            if attempt >= attempts:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            print(f"[GUARDIAN] {component}: {type(exc).__name__}; retry {attempt + 1}/{attempts} in {delay:.1f}s.")
            sleep(delay)


def deterministic_pitch(lead: dict, audit: dict = None, postal_address: str = "") -> dict:
    """Build a deterministic compliant pitch without calling an external model."""
    lead = lead if isinstance(lead, dict) else {}
    name = " ".join(str(lead.get("business_name") or "your team").split())[:100]
    raw_domain = str(lead.get("domain") or "").strip().lower()
    domain = raw_domain.removeprefix("https://").removeprefix("http://").split("/")[0].split(":")[0]
    if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain):
        domain = "your supplied website"
    audit = audit if isinstance(audit, dict) else {}
    evidence = ""
    if audit.get("reachable"):
        ttfb = audit.get("ttfb_ms")
        ttfb_text = f"{ttfb} ms" if isinstance(ttfb, (int, float)) else "not measured"
        evidence = f"Limited public-page check for {domain}: observed TTFB {ttfb_text}. This is indicative only, not a complete technical audit.\n\n"
    else:
        evidence = f"We identified {domain} as your business website. We have not completed a reliable technical audit and are not assuming a specific issue.\n\n"
    body = (
        f"Hello {name} team,\n\n"
        f"We are Ummehiba Enterprises, a software and automation studio. I am reaching out regarding {domain}. "
        "We build business websites, client portals, custom web platforms, and AI-assisted workflows.\n\n"
        f"{evidence}"
        "If a website or software project is on your roadmap, what outcome would you most like to improve? "
        "We can review the requirements and prepare a written scope and quotation.\n\n"
        "Ummehiba Enterprises | Software & Automation\n"
        "ummehiba290@gmail.com\n"
        "Portfolio: https://ummehiba290-dev.github.io/web-audit/\n"
        "This email is a business solicitation/advertisement.\n"
        + (f"Business postal address: {postal_address.strip()}\n" if postal_address.strip() else "")
        + "If this is not relevant, reply STOP and we will not contact you again."
    )
    return {"subject": f"Website and automation support for {domain}"[:120], "body": body, "tier": "Custom scope-based quotation", "ai_generated": False}


def ensure_compliant_pitch(draft: dict, lead: dict, audit: dict = None, postal_address: str = "") -> dict:
    """Repair malformed/noncompliant drafts using deterministic lead-specific copy."""
    canonical_email = "ummehiba290@gmail.com"
    portfolio = "https://ummehiba290-dev.github.io/web-audit/"
    body = str((draft or {}).get("body") or "")
    subject = str((draft or {}).get("subject") or "")
    domain = str((lead or {}).get("domain") or "").strip().lower().removeprefix("www.")
    identity = subject + "\n" + body
    emails = re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", identity, re.I)
    valid = bool(
        body and domain and domain in body.lower()
        and canonical_email in body
        and portfolio in body
        and "reply stop" in body.lower()
        and "business solicitation/advertisement" in body.lower()
        and (
            not postal_address.strip()
            or (
                postal_address.strip().casefold() in body.casefold()
                and "london" in postal_address.casefold()
            )
        )
        and all(item.lower() == canonical_email for item in emails)
        and not re.search(r"(?i)whats\s*app|wa\.me|api\.whatsapp", body)
        and not re.search(r"(?<!\d)\+?\d[\d\s().-]{7,}\d(?!\d)", body)
        and len(body) <= 1800
    )
    if valid:
        result = dict(draft)
        result["subject"] = subject[:120]
        result["body"] = body
        return result
    print("[GUARDIAN] Strategist draft failed final safety validation; deterministic personalized fallback activated.")
    return deterministic_pitch(lead, audit, postal_address)
