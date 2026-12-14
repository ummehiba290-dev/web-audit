import os
import json
import urllib.request
import urllib.error
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional, Dict, Any

PORTFOLIO_URL = "https://ummehiba290-dev.github.io/portfolio/"


def _mask_client_email(value: str) -> str:
    email = str(value or "").strip()
    if "@" not in email:
        return "Not available"
    local, domain = email.rsplit("@", 1)
    return (local[:1] or "*") + "***@" + domain[:180]


def notify_boss_payment_intent(client_email: str, amount: str = "Not specified by client",
                               package: str = "To be confirmed", message: str = "",
                               webhook_url: Optional[str] = None) -> bool:
    """Send a private red alert when a prospect reaches the payment-review stage."""
    url = webhook_url or os.getenv("DISCORD_BOSS_WEBHOOK") or os.getenv("DEAL_LOCK_WEBHOOK") or os.getenv("BOSS_DISCORD")
    if not url:
        print("[BOARDROOM ERROR] Discord webhook missing; alert not delivered.")
        return False
    payload = {
        "content": "🚨 UMME HIBA GLOBAL AGENCY ENGINE — HUMAN ACTION REQUIRED",
        "embeds": [{
            "title": "🚨 PAYMENT STAGE / DEAL REVIEW",
            "color": 15158332,
            "fields": [
                {"name": "Client Contact", "value": _mask_client_email(client_email), "inline": True},
                {"name": "Proposed Scope", "value": str(package)[:250], "inline": True},
                {"name": "Amount", "value": str(amount)[:100], "inline": True},
                {"name": "Client Message", "value": "Payment-stage intent detected. Full client message remains in the private Gmail thread and encrypted CRM; it is not copied into Discord.", "inline": False},
                {"name": "Configured Crypto Wallet (internal alert only)", "value": (f"{os.getenv('CRYPTO_ASSET', '').strip()} on {os.getenv('CRYPTO_NETWORK', 'network not configured').strip()}\n{os.getenv('CRYPTO_WALLET_ADDRESS', 'Wallet not configured').strip()}\nVerify the transaction on the correct chain before marking paid." if os.getenv("CRYPTO_WALLET_ADDRESS", "").strip() else "Not configured; do not send funds until the company confirms payment instructions."), "inline": False},
                {"name": "Required Human Action", "value": "Verify accepted scope, written quotation, timeline and payment terms. No invoice or payment request is sent automatically.", "inline": False}
            ],
            "footer": {"text": "UMME HIBA • GLOBAL AGENCY ENGINE"}
        }]
    }
    return _post_discord(url, payload, "PAYMENT ALERT")


def send_cycle_telemetry(metrics: Dict[str, Any], cycle_details: Optional[Dict[str, Any]] = None,
                         webhook_url: Optional[str] = None) -> bool:
    """Send a factual per-run report. Counts are taken from CRM send records."""
    url = webhook_url or os.getenv("DISCORD_BOSS_WEBHOOK") or os.getenv("DEAL_LOCK_WEBHOOK")
    if not url:
        print("[BOARDROOM ERROR] Discord webhook missing; cycle report not delivered.")
        return False

    details = cycle_details or {}
    try:
        local_now = datetime.now(ZoneInfo("Asia/Karachi"))
    except Exception:
        local_now = datetime.now().astimezone()
    date_label = local_now.strftime("%Y-%m-%d %H:%M PKT")
    status = str(metrics.get("agency_status", "UNKNOWN"))
    run_number = os.getenv("GITHUB_RUN_NUMBER", "manual")
    sent = details.get("recent_outreach", [])
    if sent:
        lines = [
            f"• {str(item.get('business_name') or item.get('domain') or 'Business')[:70]} → {str(item.get('email') or '')[:100]}"
            for item in sent[:8]
        ]
        outreach_text = "\n".join(lines)
    else:
        outreach_text = "• Is run mein koi verified live first-contact email send nahi hui."

    total_mails = int(metrics.get("total_mails_sent", 0) or 0)
    run_cold = int(metrics.get("cold_emails_sent_this_cycle", 0) or 0)
    run_replies = int(metrics.get("reply_emails_sent_this_cycle", 0) or 0)
    used = int(details.get("attempts_last_24h", 0) or 0)
    limit = int(details.get("daily_attempt_limit", 6) or 6)
    remaining = max(0, limit - used)
    cycle_limit = int(details.get("first_contact_cycle_limit", 1) or 0)
    platform_items = details.get("platform_opportunities", []) or []
    platform_lines = [
        f"• [{str(item.get('platform', 'Platform'))}] {str(item.get('title', 'Public opportunity'))[:90]}\n  {str(item.get('budget', '') or item.get('job_type', ''))[:50]} | {str(item.get('posted_at', ''))[:40]}\n  {str(item.get('url', ''))[:220]}"
        for item in platform_items[:4]
    ]
    platform_text = "\n".join(platform_lines) if platform_lines else "• No new public platform opportunities found this run."
    fields = [
        {"name": "📅 Date", "value": f"**{date_label}**", "inline": True},
        {"name": "⚙️ Run / Status", "value": f"#{run_number} • {status}", "inline": True},
        {"name": "📧 Email Agent (Closer)", "value": (
            f"• Total Mails Sent (verified CRM): **{total_mails}**\n"
            f"• Is Run Mein: **{run_cold + run_replies}** ({run_cold} fresh outreach + {run_replies} replies)\n"
            f"• Safety cap: **{cycle_limit} first-contact per run**, max **{limit} attempts per rolling 24 hours**\n"
            f"• 24h outreach quota: **{used}/{limit}** attempts; remaining **{remaining}**"
        ), "inline": False},
        {"name": "✉️ Recent Outreach Sent (actual successful sends)", "value": outreach_text[:1024], "inline": False},
        {"name": "🔎 Search Budget", "value": (
            f"• SerpApi account usage: **{int(metrics.get('serpapi_searches_this_month', 0) or 0)}/{int(metrics.get('serpapi_monthly_search_cap', 250) or 250)}**\n"
            f"• Engine safety budget: **{int(metrics.get('serpapi_app_search_cap', 240) or 240)}** searches/month"
        ), "inline": True},
        {"name": "🧭 Public Freelance Platforms (human review only)", "value": (
            f"• New public opportunity signals: **{int(metrics.get('platform_opportunities_discovered_this_cycle', 0) or 0)}**\n"
            f"• Total saved for review: **{int(metrics.get('platform_opportunities_total', 0) or 0)}**\n"
            f"{platform_text}"
        )[:1024], "inline": False},
        {"name": "🔍 Hunter Agent", "value": (
            f"• Unique business domains with a public contact email found and valid MX: **{int(details.get('hunted_total', 0) or 0)}** (mailbox existence is not confirmed)\n"
            f"• Newly found this run: **{int(metrics.get('leads_discovered_this_cycle', 0) or 0)}**\n"
            f"• Pending prospects preserved in encrypted CRM: **{int(metrics.get('pending_prospects_for_review', 0) or 0)}**\n"
            f"• Prospects Ready for Dispatch: **{int(metrics.get('prospects_ready_for_dispatch', 0) or 0)}**\n"
            "• WhatsApp direct pipeline: **Not connected / no verified WhatsApp source**"
        ), "inline": False},
        {"name": "🧠 Strategist", "value": (
            "• Global sector and market search rotates each run; only sourced businesses are counted\n"
            f"• Portfolio: {PORTFOLIO_URL}\n"
            "• No fabricated lead names, email addresses, audit findings or client claims"
        ), "inline": False},
        {"name": "📈 CRM & Deal Desk", "value": (
            f"• Inbound replies: **{int(metrics.get('inbound_replies_this_cycle', 0) or 0)}**\n"
            f"• Deals awaiting human payment review: **{int(metrics.get('payment_action_required', 0) or 0)}**\n"
            f"• Bounces: **{int(metrics.get('bounces_this_cycle', 0) or 0)}**\n"
            "• Invoice/payment requests remain human-approved"
        ), "inline": False}
    ]
    payload = {"embeds": [{
        "title": "UMME HIBA GLOBAL AGENCY ENGINE REPORT",
        "description": "Per-run operational report • verified CRM and execution data only",
        "color": 3447003 if status == "PRODUCTION" else 15844367,
        "fields": fields,
        "footer": {"text": "UMME HIBA • Global Agency Engine | Targets are not reported as completed work"}
    }]}
    return _post_discord(url, payload, "CYCLE REPORT")


def _post_discord(url: str, payload: Dict[str, Any], label: str) -> bool:
    """Try configured Discord webhooks in priority order without exposing URLs."""
    candidates = [
        url,
        os.getenv("DISCORD_BOSS_WEBHOOK", ""),
        os.getenv("DEAL_LOCK_WEBHOOK", ""),
        os.getenv("BOSS_DISCORD", ""),
        os.getenv("BOSS_DISCORD_WEBHOOK", ""),
    ]
    seen = set()
    ordered = []
    for candidate in candidates:
        candidate = str(candidate or "").strip()
        if candidate and candidate not in seen:
            seen.add(candidate)
            ordered.append(candidate)
    if not ordered:
        print(f"[{label} ERROR] No Discord webhook is configured.")
        return False

    last_status = None
    last_error = None
    for index, candidate in enumerate(ordered):
        try:
            req = urllib.request.Request(
                candidate, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "UmmehibaAgency/2.0"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10) as response:
                delivered = response.status in (200, 204)
                print(f"[{label}] Discord HTTP {response.status}")
                if delivered:
                    return True
                last_status = response.status
        except urllib.error.HTTPError as exc:
            last_status = exc.code
            print(f"[{label}] Discord webhook rejected (HTTP {exc.code}); trying configured fallback if available.")
        except Exception as exc:
            last_error = type(exc).__name__
            print(f"[{label}] Discord delivery failed ({last_error}); trying configured fallback if available.")
    if last_status is not None:
        print(f"[{label} ERROR] All configured Discord webhooks failed; last HTTP status {last_status}.")
    else:
        print(f"[{label} ERROR] All configured Discord webhooks failed ({last_error or 'unknown error'}).")
    return False
