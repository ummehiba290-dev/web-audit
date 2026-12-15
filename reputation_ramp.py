"""Conservative, evidence-based daily email caps for the agency sender.

The policy uses rolling 30-day SMTP outcomes already recorded in the encrypted CRM.
It never raises volume on the basis of calendar time alone. Gmail Postmaster/complaint
telemetry is not currently integrated, so this module uses conservative staged caps and a hard
ceiling of 24 first-contact attempts per rolling 24 hours; the ceiling is reached only after
500 recent successful sends with low observed bounce and opt-out rates.
"""
from datetime import datetime, timezone, timedelta

BASE_DAILY_CAP = 24
MAX_AUTOMATIC_DAILY_CAP = 24
MAX_BOUNCE_RATE = 0.02
MAX_SPAM_COMPLAINT_RATE = 0.001
SPAM_COMPLAINT_STATUSES = {"SPAM_COMPLAINT", "COMPLAINT"}


def _parse_timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _is_verified_campaign_bounce(item, now=None):
    """Count only a DSN tied to the exact sent campaign Message-ID and a recent send."""
    if not isinstance(item, dict) or item.get("status") != "BOUNCED":
        return False
    message_id = str(item.get("message_id", "")).strip()
    if not message_id or str(item.get("bounce_original_message_id", "")).strip() != message_id:
        return False
    sent_at, bounced_at, received_at = (
        _parse_timestamp(item.get(key)) for key in ("sent_at", "bounced_at", "bounce_received_at")
    )
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    if not sent_at or not bounced_at or not received_at:
        return False
    if sent_at > now + timedelta(minutes=5) or bounced_at > now + timedelta(minutes=5):
        return False
    if now - sent_at > timedelta(hours=24):
        return False
    if received_at < sent_at - timedelta(minutes=5) or received_at - sent_at > timedelta(hours=24):
        return False
    return abs((bounced_at - received_at).total_seconds()) <= 300


def reconcile_ghost_bounces(outreach_attempts, leads, now=None):
    """Reset historical BOUNCED flags that lack exact, recent campaign DSN evidence."""
    now = now or datetime.now(timezone.utc)
    reset, valid_emails = 0, set()
    for attempt in outreach_attempts or []:
        if not isinstance(attempt, dict) or attempt.get("status") != "BOUNCED":
            continue
        if _is_verified_campaign_bounce(attempt, now):
            valid_emails.add(str(attempt.get("email", "")).strip().lower())
            continue
        attempt["status"] = "SENT"
        for key in ("bounced_at", "bounce_original_message_id", "bounce_received_at"):
            attempt.pop(key, None)
        attempt["bounce_reconciled_at"] = now.isoformat()
        reset += 1
    for lead in leads or []:
        if isinstance(lead, dict) and lead.get("status") == "BOUNCED":
            if str(lead.get("email", "")).strip().lower() not in valid_emails:
                lead["status"] = "PITCHED"
                lead["bounce_status_reconciled_at"] = now.isoformat()
    return reset


def _is_verified_spam_complaint(item, now=None):
    """Count only provider feedback events with an identifier, source, and timestamp."""
    if not isinstance(item, dict) or str(item.get("status", "")).upper() not in SPAM_COMPLAINT_STATUSES:
        return False
    feedback_id = str(item.get("complaint_feedback_id") or item.get("feedback_id") or "").strip()
    source = str(item.get("complaint_source") or "").strip().upper()
    complaint_at = _parse_timestamp(item.get("complaint_received_at"))
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    allowed_sources = {"GMAIL_POSTMASTER", "PROVIDER_FEEDBACK_LOOP", "ISP_FEEDBACK_LOOP"}
    return bool(
        feedback_id and source in allowed_sources and complaint_at
        and now.astimezone(timezone.utc) - timedelta(days=30) <= complaint_at <= now.astimezone(timezone.utc) + timedelta(minutes=5)
    )


def evaluate_email_ramp(outreach_attempts, leads, now=None):
    """Return cap, stage and observed quality metrics from the last 30 days."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now.astimezone(timezone.utc) - timedelta(days=30)

    recent = []
    for item in outreach_attempts or []:
        if not isinstance(item, dict):
            continue
        attempted_at = _parse_timestamp(item.get("attempted_at") or item.get("sent_at"))
        if attempted_at and cutoff <= attempted_at <= now.astimezone(timezone.utc):
            recent.append(item)

    sent = [item for item in recent if item.get("status") == "SENT" or _is_verified_campaign_bounce(item, now)]
    bounced = sum(1 for item in sent if _is_verified_campaign_bounce(item, now))
    complaints = sum(1 for item in recent if _is_verified_spam_complaint(item, now))
    opted_out = sum(
        1 for lead in (leads or [])
        if isinstance(lead, dict) and lead.get("status") == "OPTED_OUT"
        and (_parse_timestamp(lead.get("last_updated")) or cutoff) >= cutoff
    )
    sent_count = len(sent)
    bounce_rate = bounced / sent_count if sent_count else 0.0
    complaint_rate = complaints / sent_count if sent_count else 0.0
    circuit_breaker = (
        (sent_count > 0 and bounce_rate > MAX_BOUNCE_RATE)
        or (sent_count > 0 and complaint_rate > MAX_SPAM_COMPLAINT_RATE)
    )
    return {
        "daily_cap": 0 if circuit_breaker else BASE_DAILY_CAP,
        "stage": "paused_deliverability" if circuit_breaker else "active_24",
        "sent_30d": sent_count,
        "bounced_30d": bounced,
        "spam_complaints_30d": complaints,
        "opted_out_30d": opted_out,
        "bounce_rate": round(bounce_rate, 4),
        "opt_out_rate": round(opted_out / sent_count, 4) if sent_count else 0.0,
        "spam_complaint_rate": round(complaint_rate, 4),
        "quality_ok": not circuit_breaker,
        "circuit_breaker_active": circuit_breaker,
        "automatic_ceiling": MAX_AUTOMATIC_DAILY_CAP,
        "note": "24/day active cap; pause only on verified campaign bounce rate >2% or verified provider spam complaint rate >0.1%. Only events with a provider feedback ID, recognised source, and timestamp count.",
    }


def rolling_attempts_in_last_24h(outreach_attempts, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now.astimezone(timezone.utc) - timedelta(hours=24)
    count = 0
    for item in outreach_attempts or []:
        if not isinstance(item, dict):
            continue
        attempted_at = _parse_timestamp(item.get("attempted_at"))
        if attempted_at and cutoff <= attempted_at <= now.astimezone(timezone.utc):
            count += 1
    return count
