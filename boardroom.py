import os
import json
import re
import uuid
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from supabase_url import normalize_supabase_base
from discord_transport import post_discord_webhook
from typing import Optional, Dict, Any

AUDITOS_URL = "https://ummehiba290-dev.github.io/web-audit/"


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
        "content": "🚨 UMMEHIBA AUDITOS™ — HUMAN ACTION REQUIRED",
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
            "footer": {"text": "UMMEHIBA AUDITOS™ • HUMAN PAYMENT REVIEW"}
        }]
    }
    return _post_discord(url, payload, "PAYMENT ALERT")


def _supabase_count(table: str, filters: Dict[str, str]) -> Optional[int]:
    """Return an exact count from Supabase; None means the source is unavailable."""
    # Normalize both project-root and legacy /rest/v1 URLs before appending
    # the Data API route. This prevents /rest/v1/rest/v1/... 404s.
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        return None
    try:
        from urllib.parse import urlencode
        params = {"select": "order_id" if table == "client_orders" else "id"}
        params.update(filters)
        url = f"{base}/rest/v1/{table}?{urlencode(params)}"
        request = urllib.request.Request(
            url, headers={
                "apikey": key, "Authorization": "Bearer " + key,
                "Accept": "application/json", "Prefer": "count=exact",
                "Range": "0-0",
            }, method="GET",
        )
        with urllib.request.urlopen(request, timeout=12) as response:
            content_range = response.headers.get("Content-Range", "")
            if "/" not in content_range:
                return None
            total = content_range.rsplit("/", 1)[1]
            return int(total) if total.isdigit() else None
    except Exception as exc:
        # Order-count telemetry is optional: network, permission, malformed URL,
        # and provider errors must never abort the sales cycle or Discord report.
        print(f"[AUDITOS TELEMETRY] Supabase {table} count unavailable; reporting as unknown ({type(exc).__name__}).")
        return None


def _supabase_order_totals(filters: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """Read a bounded exact order set and sum its USD amounts; unknown on truncation/errors."""
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        return None
    try:
        params = {"select": "order_id,amount_usd", "limit": "1000"}
        params.update(filters)
        url = f"{base}/rest/v1/client_orders?{urllib.parse.urlencode(params)}"
        request = urllib.request.Request(url, headers={
            "apikey": key, "Authorization": "Bearer " + key,
            "Accept": "application/json", "Prefer": "count=exact", "Range": "0-999",
        }, method="GET")
        with urllib.request.urlopen(request, timeout=12) as response:
            content_range = response.headers.get("Content-Range", "")
            rows = json.loads(response.read(500000).decode("utf-8"))
        if not isinstance(rows, list) or "/" not in content_range:
            return None
        total_text = content_range.rsplit("/", 1)[1]
        if not total_text.isdigit() or int(total_text) != len(rows):
            return None
        amount = sum((Decimal(str(row.get("amount_usd", "0"))) for row in rows), Decimal("0"))
        if not amount.is_finite():
            return None
        return {"count": len(rows), "amount_usd": amount.quantize(Decimal("0.01"))}
    except Exception as exc:
        print(f"[AUDITOS TELEMETRY] Supabase order totals unavailable; reporting as unknown ({type(exc).__name__}).")
        return None


def _audit_os_supabase_metrics() -> Dict[str, Any]:
    """Separate provider-verified production revenue, sandbox fixtures and waiting orders."""
    production_filter = {
        "payment_status": "eq.PAID",
        "payment_verified_at": "not.is.null",
        "provider_payment_id": "not.is.null",
        "txid": "not.is.null",
        "order_id": "not.like.SANDBOX-%",
    }
    sandbox_filter = {"order_id": "like.SANDBOX-%"}
    waiting_filter = {
        "payment_status": "eq.WAITING",
        "order_id": "not.like.SANDBOX-%",
    }
    production = _supabase_order_totals(production_filter)
    sandbox = _supabase_order_totals(sandbox_filter)
    waiting = _supabase_order_totals(waiting_filter)
    paid_199 = _supabase_count("client_orders", {
        **production_filter, "package_type": "eq.CORE_AUDIT_FIX", "amount_usd": "eq.199.00",
    })
    paid_499 = _supabase_count("client_orders", {
        **production_filter, "package_type": "eq.GROWTH_SUITE", "amount_usd": "eq.499.00",
    })
    webhooks = _supabase_count("client_order_payment_events", {\n        "event_status": "eq.FINISHED", "order_id": "not.like.SANDBOX-%",\n    })
    delivered = _supabase_count("client_orders", {
        **production_filter, "delivery_status": "eq.DELIVERED",
        "delivery_message_id": "not.is.null",
    })
    if any(value is None for value in (production, sandbox, waiting, paid_199, paid_499, webhooks, delivered)):
        return {"connected": False}
    return {
        "connected": True,
        "production_paid_count": production["count"],
        "production_paid_amount": str(production["amount_usd"]),
        "sandbox_order_count": sandbox["count"],
        "sandbox_order_amount": str(sandbox["amount_usd"]),
        "waiting_order_count": waiting["count"],
        "waiting_order_amount": str(waiting["amount_usd"]),
        "paid_199": paid_199, "paid_499": paid_499,
        "verified_webhooks": webhooks, "zip_deliveries": delivered,
    }


def _hold_reason_counts(value) -> dict:
    result = {}
    if isinstance(value, dict):
        for key, count in value.items():
            label = re.sub(r"[^a-z0-9_]+", "_", str(key).casefold()).strip("_")[:64]
            try:
                number = max(0, int(count))
            except (TypeError, ValueError):
                continue
            if label and number:
                result[label] = result.get(label, 0) + number
    return result


def _sales_engine_run_row(metrics: Dict[str, Any], details: Dict[str, Any]) -> dict:
    discovered = max(0, int(details.get("discovered_this_run", details.get("hunted_total", metrics.get("total_leads_analyzed", 0))) or 0))
    sent = max(0, int(details.get("emails_sent_count", details.get("audit_os_pitches_dispatched", 0)) or 0))
    ready = max(
        sent,
        max(0, int(details.get("ready_before_send", details.get("prospects_ready_for_dispatch", metrics.get("prospects_ready_for_dispatch", 0))) or 0)),
    )
    mx_verified = max(0, int(details.get("mx_verified_count", 0) or 0))
    mx_failed = max(0, int(details.get("mx_failed_count", max(0, discovered - mx_verified)) or 0))
    crm_records = details.get("crm_prospect_snapshot")
    has_crm_snapshot = isinstance(crm_records, list)
    held_records = [
        item for item in crm_records
        if isinstance(item, dict) and str(item.get("status", "")).upper() in {"HELD", "LEAD_HELD", "HELD_COMPLIANCE"}
    ] if has_crm_snapshot else []
    held = len(held_records) if has_crm_snapshot else max(0, int(details.get("held_count", max(0, int(details.get("prospects_reviewed_this_cycle", 0) or 0) - ready)) or 0))
    reason_counts = {}
    for item in held_records:
        reason = str(item.get("eligibility_reason") or item.get("outreach_readiness_reason") or "held_reason_unclassified")
        reason = re.sub(r"[^a-z0-9_]+", "_", reason.casefold()).strip("_")[:64] or "held_reason_unclassified"
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    transition_summary = details.get("requalification_transition_summary", {})
    if isinstance(transition_summary, dict):
        safe_summary = {
            key: max(0, int(transition_summary.get(key, 0) or 0))
            for key in ("previously_held_total", "transitioned_to_ready", "remained_held", "excluded_or_suppressed")
        }
        print("[CRM REQUALIFICATION SUMMARY] " + json.dumps(safe_summary, sort_keys=True))
    run_id = str(os.getenv("GITHUB_RUN_ID") or ("manual-" + uuid.uuid4().hex))
    attempt = str(os.getenv("GITHUB_RUN_ATTEMPT", "1"))
    return {
        "run_id": (run_id + "-" + attempt)[:128],
        "discovered_count": discovered,
        "verified_ready_count": ready,
        "held_count": held,
        "mx_verified_count": mx_verified,
        "mx_failed_count": mx_failed,
        "emails_sent_count": sent,
        "bounces_count": max(0, int(details.get("bounces_count", 0) or 0)),
        "hold_reason_counts": reason_counts if has_crm_snapshot else _hold_reason_counts(details.get("hold_reason_counts", details.get("compliance_skip_reasons", {})),),
    }


def write_sales_engine_run(metrics: Dict[str, Any], details: Optional[Dict[str, Any]] = None) -> bool:
    # Persist only from an explicitly enabled production sales-cycle step.
    # CI, unit tests, Hunter smoke, and audit-only diagnostics must never create rows.
    if os.getenv("SALES_ENGINE_TELEMETRY_ENABLED", "").strip().lower() != "true":
        print("[SALES TELEMETRY] Persistence disabled outside the explicitly enabled production cycle.")
        return False
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        print("[SALES TELEMETRY] Supabase credentials unavailable; aggregate run not persisted.")
        return False
    row = _sales_engine_run_row(metrics or {}, details or {})
    url = base + "/rest/v1/sales_engine_runs?on_conflict=run_id"
    request = urllib.request.Request(url, data=json.dumps(row).encode("utf-8"), headers={
        "apikey": key, "Authorization": "Bearer " + key,
        "Content-Type": "application/json", "Accept": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status not in (200, 201, 204):
                raise RuntimeError("unexpected telemetry insert status")
        print("[SALES TELEMETRY] Aggregate-only run persisted to sales_engine_runs.")
        return True
    except Exception as exc:
        print(f"[SALES TELEMETRY] Persist failed ({type(exc).__name__}); metrics remain unverified.")
        return False


def read_sales_engine_runs_7d() -> dict:
    base = normalize_supabase_base(os.getenv("SUPABASE_URL", ""))
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        return {"connected": False}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    query = urllib.parse.urlencode({
        "select": "run_id,created_at,discovered_count,verified_ready_count,held_count,mx_verified_count,mx_failed_count,emails_sent_count,bounces_count,hold_reason_counts",
        "created_at": "gte." + cutoff, "order": "created_at.desc", "limit": "200",
    })
    request = urllib.request.Request(base + "/rest/v1/sales_engine_runs?" + query, headers={
        "apikey": key, "Authorization": "Bearer " + key, "Accept": "application/json",
    }, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            rows = json.loads(response.read(500000).decode("utf-8"))
        totals = {key: 0 for key in ("discovered_count", "verified_ready_count", "held_count", "mx_verified_count", "mx_failed_count", "emails_sent_count", "bounces_count")}
        reasons = {}
        for row in rows if isinstance(rows, list) else []:
            for key in totals:
                totals[key] += max(0, int(row.get(key, 0) or 0))
            for reason, count in _hold_reason_counts(row.get("hold_reason_counts", {})).items():
                reasons[reason] = reasons.get(reason, 0) + count
        return {"connected": True, "runs": len(rows), "totals": totals, "hold_reason_counts": reasons}
    except Exception as exc:
        print(f"[SALES TELEMETRY] Seven-day read failed ({type(exc).__name__}).")
        return {"connected": False}



def send_cycle_telemetry(metrics: Dict[str, Any], cycle_details: Optional[Dict[str, Any]] = None,
                         webhook_url: Optional[str] = None) -> bool:
    """Send the AuditOS SaaS report using verified CRM and canonical Supabase records."""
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

    def count(value):
        return str(max(0, int(value or 0))) if isinstance(value, (int, float)) else "0"

    supabase = _audit_os_supabase_metrics()
    telemetry_saved = write_sales_engine_run(metrics, details)
    sales_runs_7d = read_sales_engine_runs_7d()
    connected = supabase.get("connected") is True
    paid_199 = str(supabase.get("paid_199", 0)) if connected else "Not connected"
    paid_499 = str(supabase.get("paid_499", 0)) if connected else "Not connected"
    webhooks = str(supabase.get("verified_webhooks", 0)) if connected else "Not connected"
    deliveries = str(supabase.get("zip_deliveries", 0)) if connected else "Not connected"
    production_paid = str(supabase.get("production_paid_count", 0)) if connected else "Not connected"
    production_amount = str(supabase.get("production_paid_amount", "0.00")) if connected else "Not connected"
    sandbox_count = str(supabase.get("sandbox_order_count", 0)) if connected else "Not connected"
    sandbox_amount = str(supabase.get("sandbox_order_amount", "0.00")) if connected else "Not connected"
    waiting_count = str(supabase.get("waiting_order_count", 0)) if connected else "Not connected"
    waiting_amount = str(supabase.get("waiting_order_amount", "0.00")) if connected else "Not connected"

    ready_us = count(details.get("us_prospects_ready_for_dispatch", 0))
    mx_domains = count(details.get("hunted_total", 0))
    discovered = count(metrics.get("total_leads_analyzed", details.get("hunted_total", 0)))
    dispatched = count(details.get("audit_os_pitches_dispatched", 0))
    recent = details.get("recent_outreach", []) or []
    recent_lines = [
        f"• {str(item.get('business_name') or item.get('domain') or 'Business')[:70]} — {str(item.get('domain') or '')[:100]}"
        for item in recent[:5]
    ]
    outreach_text = "\n".join(recent_lines) if recent_lines else "• No verified AuditOS package pitch dispatched this run."

    fields = [
        {"name": "📅 Date", "value": f"**{date_label}**", "inline": True},
        {"name": "⚙️ Run / Status", "value": f"**#{run_number} • {status}**", "inline": True},
        {"name": "🔎 Discovered SMBs & Valid-MX Domains", "value": (
            f"Discovered SMB domains: **{discovered}**\nValid-MX domains: **{mx_domains}** "
            "(MX confirms domain mail routing, not mailbox existence)."
        ), "inline": False},
        {"name": "🇺🇸 Prospects Ready for Dispatch (US Targets)", "value": ready_us, "inline": True},
        {"name": "📨 Real Dispatched Cold Pitches ($199/$499 Turnkey Offers)", "value": (
            f"Verified CRM dispatches: **{dispatched}**\n{outreach_text}"
        )[:1024], "inline": False},
        {"name": "💳 Verified Production Payments (Sandbox Excluded)", "value": (
            f"Verified Production Paid Orders: **{production_paid}** • **${production_amount}**\n"
            f"Sandbox Test Orders: **{sandbox_count}** • **${sandbox_amount}**\n"
            f"Waiting Orders: **{waiting_count}** • **${waiting_amount}**\n"
            f"Verified FINISHED payment webhook events: **{webhooks}**"
        ), "inline": False},
        {"name": "📦 Turnkey ZIP Deliveries Dispatched (Gmail SMTP)", "value": deliveries, "inline": True},
        {"name": "🔌 SaaS Data Source", "value": (
            "Supabase connected; exact counts read from client_orders and client_order_payment_events."
            if connected else
            "Not connected or query unavailable. Payment and delivery counts are not measurable in this run."
        ), "inline": False},
        {"name": "🛡️ Compliance & Reporting", "value": (
            "US-target readiness is counted only from CRM records marked READY_FOR_DISPATCH with all Guardian gates passed. "
            "Cold pitches count only after a successful SMTP send is recorded. Payment and delivery counts require canonical Supabase records."
        ), "inline": False},
        {"name": "📈 Seven-day Sales Engine Telemetry", "value": ("Runs: **" + str(sales_runs_7d.get("runs", 0)) + "** • Emails sent: **" + str(sales_runs_7d.get("totals", {}).get("emails_sent_count", 0)) + "** • Discovered: **" + str(sales_runs_7d.get("totals", {}).get("discovered_count", 0)) + "**" if sales_runs_7d.get("connected") else "Not connected; seven-day metrics unavailable.") + (" • current run persisted" if telemetry_saved else " • current run not persisted"), "inline": False},
        {"name": "🌐 AuditOS", "value": "https://ummehiba290-dev.github.io/web-audit/", "inline": False},
    ]
    payload = {"embeds": [{
        "title": "⚡ UMMEHIBA AUDITOS™ — SaaS & Fulfillment Engine Report",
        "description": "Per-run AuditOS telemetry • verified CRM and canonical Supabase data only",
        "color": 3447003 if status == "PRODUCTION" else 15844367,
        "fields": fields,
        "footer": {"text": "UMMEHIBA AUDITOS™ | Missing sources are reported as Not connected, never estimated."}
    }]}
    return _post_discord(url, payload, "AUDITOS CYCLE REPORT")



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
            status = post_discord_webhook(candidate, payload, timeout=10)
            print(f"[{label}] Discord HTTP {status}")
            if 200 <= status < 300:
                return True
            last_status = status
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
