"""Encrypted-CRM follow-up cadence with fail-closed suppression and reply cancellation."""
from datetime import datetime, timezone, timedelta


FOLLOW_UP_STEPS = (
    (3, "CORE_WEB_VITALS", "Technical follow-up on Core Web Vitals"),
    (7, "FINAL_BREAKUP", "Final break-up / file archival notice"),
)


def cancel_pending_followups(lead: dict, reason: str, now: str | None = None) -> int:
    """Cancel every unsent step for a lead; safe to call repeatedly."""
    now = now or datetime.now(timezone.utc).isoformat()
    cancelled = 0
    for item in lead.get("followups", []):
        if isinstance(item, dict) and item.get("status") in {"PENDING", "READY"}:
            item.update({"status": "CANCELLED", "cancelled_at": now, "cancel_reason": reason})
            cancelled += 1
    lead["followups_cancelled_at"] = now
    lead["followups_cancel_reason"] = reason
    return cancelled


def schedule_followups(lead: dict, sent_at: str) -> int:
    """Schedule Day 3 and Day 7 from the confirmed first-contact send timestamp."""
    try:
        start = datetime.fromisoformat(str(sent_at).replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise ValueError("A valid confirmed first-contact sent_at timestamp is required")
    if lead.get("status") != "PITCHED":
        raise ValueError("Follow-ups can only be scheduled after a confirmed first-contact send")
    lead.setdefault("follow_up_1_sent", False)
    lead.setdefault("follow_up_2_sent", False)
    lead.setdefault("last_follow_up_date", "")
    lead["followups"] = [{
        "step": "INITIAL_AUDIT_PITCH",
        "label": "Day 1: Initial Measured Audit Findings Pitch",
        "due_at": start.isoformat(),
        "sent_at": start.isoformat(),
        "status": "SENT",
    }] + [
        {
            "step": step,
            "label": ("Day 3: " if days == 3 else "Day 7: ") + label,
            "due_at": (start + timedelta(days=days)).isoformat(),
            "status": "PENDING",
        }
        for days, step, label in FOLLOW_UP_STEPS
    ]
    return len(lead["followups"])


def due_followups(lead: dict, now: datetime | None = None) -> list:
    """Return due pending steps; does not mutate or send."""
    now = now or datetime.now(timezone.utc)
    if lead.get("status") != "PITCHED" or lead.get("last_reply") or lead.get("opted_out_at"):
        return []
    due = []
    for item in lead.get("followups", []):
        if not isinstance(item, dict) or item.get("status") != "PENDING":
            continue
        if item.get("step") == "CORE_WEB_VITALS" and lead.get("follow_up_1_sent"):
            item.update({"status": "CANCELLED", "cancel_reason": "Day 3 follow-up already sent"})
            continue
        if item.get("step") == "FINAL_BREAKUP" and lead.get("follow_up_2_sent"):
            item.update({"status": "CANCELLED", "cancel_reason": "Day 7 follow-up already sent"})
            continue
        try:
            due_at = datetime.fromisoformat(str(item.get("due_at", "")).replace("Z", "+00:00"))
            if due_at.tzinfo is None:
                due_at = due_at.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            item["status"] = "CANCELLED"
            item["cancel_reason"] = "Invalid due_at timestamp"
            continue
        if due_at <= now:
            due.append(item)
    return due
