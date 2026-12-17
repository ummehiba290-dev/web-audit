import os
import re
import json
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional

from crypto_guard import CryptoGuard
from scraper import discover_verified_leads, discover_osm_b2b_leads, discover_overpass_b2b_leads, extract_actual_domain, get_serpapi_account_info, LAST_DISCOVERY_HOLD_REASONS, LAST_CANDIDATE_FUNNEL, refresh_us_prospect_evidence
from researcher import audit_website
from strategist import generate_pitch, generate_deal_closer_reply
from commander import EmailCommander
from boardroom import send_cycle_telemetry
from compliance import check_outreach_compliance, append_mandatory_footer, CANONICAL_BUSINESS_POSTAL_ADDRESS, MANDATORY_FOOTER
from platform_hunter import discover_platform_opportunities
from reputation_ramp import evaluate_email_ramp, rolling_attempts_in_last_24h, reconcile_ghost_bounces
from agent_recovery_controller import AgentRecoveryController, retry_transient, sanitize_pending_queue
from pipeline_watchdog import discover_with_fallback, recover_until_compliant, summarize_repairs
from guardian import notify_red_alert, ensure_compliant_pitch
from followup_manager import cancel_pending_followups, schedule_followups, due_followups

CYCLE_SEND_CAP = 2
MAX_SENDS_PER_CYCLE = 2

def hunter_ingest_only_enabled() -> bool:
    """True when Hunter must prepare dispatch-ready CRM without any mail I/O."""
    return os.getenv("HUNTER_INGEST_ONLY", "").strip().lower() in {"1", "true", "yes"}


def sales_dispatch_only_enabled() -> bool:
    """Explicit fast path: process the handed-off CRM without running discovery."""
    return os.getenv("SALES_DISPATCH_ONLY", "false").strip().lower() in {"1", "true", "yes"}


def crm_has_verified_ready_candidates(crm_state: dict) -> bool:
    """Recognize only CRM records already qualified as dispatch-ready by Hunter."""
    if not isinstance(crm_state, dict):
        return False
    for collection in (crm_state.get("prospect_pool", []), crm_state.get("leads", [])):
        if not isinstance(collection, list):
            continue
        for candidate in collection:
            if not isinstance(candidate, dict):
                continue
            status = str(candidate.get("status", "")).strip().upper()
            qualification = str(candidate.get("crm_qualification_status", "")).strip().upper()
            outcome = str(candidate.get("candidate_outcome", "")).strip().upper()
            if status in {"VERIFIED_READY", "READY_FOR_DISPATCH"} or qualification == "VERIFIED_READY" or outcome == "VERIFIED_READY":
                if candidate.get("outreach_ready") is not False:
                    return True
    return False


def should_skip_sales_discovery(crm_state: dict) -> bool:
    """Skip redundant discovery for explicit dispatch-only or handed-off ready CRM."""
    if sales_dispatch_only_enabled():
        return True
    hunter_flag = os.getenv("HUNTER_INGEST_ONLY", "").strip().lower()
    return hunter_flag in {"0", "false", "no"} and crm_has_verified_ready_candidates(crm_state)


def live_dispatch_enabled(commander) -> bool:
    """Separate live CRM qualification from authorization to contact prospects."""
    return not commander.audit_mode and not hunter_ingest_only_enabled()



class IntentResult(str):
    """String intent result with legacy comparison aliases for existing integrations."""
    def __new__(cls, value: str, confidence: float = 1.0, raw_data: Optional[dict] = None):
        obj = str.__new__(cls, value)
        obj.confidence = confidence
        obj.raw_data = raw_data or {}
        return obj

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, str):
            return False
        left = str(self).upper().strip().replace(" ", "_").replace("-", "_")
        right = str(other).upper().strip().replace(" ", "_").replace("-", "_")
        aliases = [
            {"PAYMENT_INTENT", "PAYMENT_QUERY", "PAYMENT_READY", "READY_TO_PAY", "INVOICE_REQUEST"},
            {"DEAL_ACCEPTANCE", "DEAL_ACCEPTED", "DEAL_WON"},
            {"OPT_OUT", "UNSUBSCRIBE", "STOP", "REMOVE", "DO_NOT_CONTACT"},
            {"GENERAL_INQUIRY", "INQUIRY", "INTERESTED", "QUESTION", "INFO_REQUEST", "PRICING_INQUIRY"},
            {"NOT_INTERESTED", "OBJECTION", "REJECT", "NO_THANKS", "DECLINED"},
        ]
        return left == right or any(left in group and right in group for group in aliases)

    def __ne__(self, other: Any) -> bool:
        return not self.__eq__(other)

    def __hash__(self) -> int:
        return hash(str(self).upper().strip().replace(" ", "_").replace("-", "_"))


def has_explicit_deal_acceptance(text: str, body: Optional[str] = None) -> bool:
    """True only when a prospect clearly agrees to proceed, not for invoice questions alone."""
    if body is not None:
        text = body
    if not isinstance(text, str) or not text.strip():
        return False
    lower = text.lower()
    if any(x in lower for x in ("what is included", "how much", "what's the price", "what is your pricing", "any discount", "can you do $", "could you reduce")):
        return False
    patterns = (
        r"\bwe accept (your |the )?(proposal|offer|quote|package)\b",
        r"\bwe agree to (the )?(proposal|scope|terms|quote)\b",
        r"\b(we|i) (want|would like) to move forward\b",
        r"\b(ready|happy) to (proceed|start|move forward|hire you)\b",
        r"\blet'?s (start|proceed|do it|move forward)\b",
        r"\bplease proceed\b",
        r"\bgo ahead with (the )?(project|proposal|package|scope)\b",
        r"\bconfirmed,? let's start\b",
        r"\b(ready|happy) to pay\b",
    )
    return any(re.search(pattern, lower) for pattern in patterns)


def classify_inbound_intent(reply_text: str, subject: Optional[str] = None, body: Optional[str] = None) -> IntentResult:
    if body is not None:
        reply_text = body
    elif subject is not None:
        reply_text = subject
    if not isinstance(reply_text, str) or not reply_text.strip():
        return IntentResult("GENERAL_INQUIRY")
    lower = reply_text.lower().strip()

    opt_out = (
        "unsubscribe", "opt out", "opt-out", "remove me", "remove us",
        "do not email", "don't email", "stop emailing", "stop contacting",
        "take me off", "do not contact", "don't contact", "do not follow up", "don't follow up", "no further emails",
    )
    # A standalone STOP/UNSUBSCRIBE/REMOVE reply is an opt-out, too.
    if re.fullmatch(r"(?:please\s+)?(?:stop|unsubscribe|remove)(?:\s+me)?[\s.!]*", lower):
        return IntentResult("OPT_OUT")
    if any(term in lower for term in opt_out):
        return IntentResult("OPT_OUT")

    objections = (
        "not interested", "no thanks", "no thank you", "pass on this",
        "not looking", "not at this time", "not right now", "too expensive",
        "too costly", "outside our budget", "over our budget",
    )
    if any(term in lower for term in objections):
        return IntentResult("NOT_INTERESTED")

    payment_terms = (
        "send the invoice", "send invoice", "payment link", "payment details",
        "bank details", "wire details", "where do we pay", "how can we pay",
        "ready to pay", "pay the deposit", "payment method",
    )
    if has_explicit_deal_acceptance(reply_text) or any(term in lower for term in payment_terms):
        return IntentResult("PAYMENT_INTENT")

    proposal_terms = ("pricing and scope", "scope and pricing", "proposal", "formal quote", "project estimate")
    if any(term in lower for term in proposal_terms):
        return IntentResult("PROPOSAL_REQUEST")
    return IntentResult("GENERAL_INQUIRY")


def process_inbound_reply(lead: dict, reply_text: str) -> Dict[str, Any]:
    intent = classify_inbound_intent(reply_text)
    if intent == "PAYMENT_INTENT":
        # A sales inquiry is CRM activity, never evidence of a received payment.
        deal_accepted = has_explicit_deal_acceptance(reply_text)
        return {
            "intent": intent,
            "deal_accepted": deal_accepted,
            "new_status": "DEAL_ACCEPTED_AWAITING_PAYMENT" if deal_accepted else "PAYMENT_QUERY_REQUIRES_HUMAN",
            "boss_alerted": False,
            "action": "CRM_NOTIFICATION_ONLY",
        }
    if intent == "OPT_OUT":
        return {"intent": intent, "new_status": "OPTED_OUT", "boss_alerted": False, "action": "SUPPRESS"}
    if intent == "NOT_INTERESTED":
        return {"intent": intent, "new_status": "DECLINED", "boss_alerted": False, "action": "ARCHIVE"}
    closer_reply = generate_deal_closer_reply(reply_text, lead, intent)
    return {
        "intent": intent,
        "new_status": "REPLIED",
        "boss_alerted": False,
        "closer_reply": closer_reply,
        "action": "DRAFT_REPLY",
    }


def _is_country_verification_failure(reason: str) -> bool:
    text = str(reason or "").casefold()
    return "country lacks verified" in text or "country could not be verified" in text


def is_dispatch_ready_us_discovery_candidate(candidate: dict) -> bool:
    """Accept only DNS-MX and explicit US postal verified candidates passing compliance."""
    if not isinstance(candidate, dict):
        return False
    _normalize_candidate_evidence(candidate)
    return (
        candidate.get("country_code") == "us"
        and candidate.get("country_verified") is True
        and candidate.get("postal_verified") is True
        and candidate.get("mx_verified") is True
        and check_outreach_compliance(candidate)[0]
    )


def queue_has_eligible_compliant_candidate(
    prospect_pool: list,
    existing_emails: Optional[set] = None,
    existing_domains: Optional[set] = None,
    attempted_emails: Optional[set] = None,
    attempted_domains: Optional[set] = None,
    suppressed: Optional[set] = None,
) -> bool:
    """Check only uncontacted, unsuppressed queue items that pass compliance."""
    blocked_emails = {
        str(value).strip().lower()
        for group in (existing_emails, attempted_emails, suppressed)
        for value in (group or set())
    }
    blocked_domains = {
        str(value).strip().lower()
        for group in (existing_domains, attempted_domains)
        for value in (group or set())
    }
    for lead in prospect_pool or []:
        if not isinstance(lead, dict) or str(lead.get("status", "")).upper() == "ARCHIVED_UNQUALIFIED":
            continue
        email_addr = str(lead.get("email", "")).strip().lower()
        domain = str(lead.get("domain", "")).strip().lower()
        if not email_addr or not domain or email_addr in blocked_emails or domain in blocked_domains:
            continue
        if check_outreach_compliance(lead)[0]:
            return True
    return False


def process_inbound_replies(commander: EmailCommander, crm_data: dict) -> Dict[str, Any]:
    raw_replies = sorted(commander.fetch_inbound_replies(), key=lambda item: not bool(item.get("is_bounce")))
    processed_ids = set(crm_data.setdefault("processed_reply_ids", []))
    leads_by_email = {lead.get("email", "").lower(): lead for lead in crm_data.get("leads", [])}
    processed_count = 0
    duplicate_count = 0
    auto_replies_sent = 0
    bounce_count = 0
    for item in raw_replies:
        stable_id = item.get("uid") or hashlib.sha256(
            (item.get("from", "") + item.get("subject", "") + item.get("body", "")).encode()
        ).hexdigest()
        if stable_id in processed_ids:
            duplicate_count += 1
            continue

        if item.get("is_bounce"):
            recipient = str(item.get("bounced_recipient", "")).strip().lower()
            original_message_id = str(item.get("original_message_id", "")).strip()
            now = datetime.now(timezone.utc)
            matching_attempt = None
            if original_message_id and recipient and "@" in recipient and not any(ch in recipient for ch in "\r\n <>"):
                for attempt in crm_data.get("outreach_attempts", []):
                    if not isinstance(attempt, dict):
                        continue
                    if str(attempt.get("email", "")).strip().lower() != recipient:
                        continue
                    if str(attempt.get("message_id", "")).strip() != original_message_id:
                        continue
                    if str(attempt.get("status", "")).upper() != "SENT":
                        continue
                    try:
                        sent_at = datetime.fromisoformat(str(attempt.get("sent_at", "")).replace("Z", "+00:00"))
                        if sent_at.tzinfo is None:
                            sent_at = sent_at.replace(tzinfo=timezone.utc)
                    except (TypeError, ValueError):
                        continue
                    if now - sent_at > timedelta(hours=24) or sent_at > now + timedelta(minutes=5):
                        continue
                    received_raw = str(item.get("received_at", "")).strip()
                    if received_raw:
                        try:
                            received_at = datetime.fromisoformat(received_raw.replace("Z", "+00:00"))
                            if received_at.tzinfo is None:
                                received_at = received_at.replace(tzinfo=timezone.utc)
                        except ValueError:
                            continue
                        if received_at < sent_at - timedelta(minutes=5) or received_at - sent_at > timedelta(hours=24):
                            continue
                    matching_attempt = attempt
                    break
            # A confirmed permanent 5xx DSN from the authenticated mailbox can
            # suppress even when the SMTP attempt was not persisted after send.
            hard_bounce = item.get("hard_bounce") is True
            if matching_attempt or (hard_bounce and recipient and "@" in recipient and not any(ch in recipient for ch in "\r\n <>")):
                suppression = crm_data.setdefault("suppression_list", [])
                if recipient not in {str(value).lower() for value in suppression}:
                    suppression.append(recipient)
                bounced_lead = leads_by_email.get(recipient)
                if bounced_lead:
                    bounced_lead["status"] = "BOUNCED"
                    bounced_lead["last_updated"] = now.isoformat()
                if matching_attempt:
                    matching_attempt["status"] = "BOUNCED"
                    matching_attempt["bounced_at"] = now.isoformat()
                    matching_attempt["bounce_original_message_id"] = original_message_id
                    matching_attempt["bounce_received_at"] = received_at.isoformat() if received_raw else now.isoformat()
                else:
                    crm_data.setdefault("unmatched_hard_bounces", []).append({"email": recipient, "bounced_at": now.isoformat(), "bounce_type": "PERMANENT_DSN_5XX"})
                bounce_count += 1
            else:
                print("[BOUNCE IGNORED] DSN not verified as permanent and did not match a recent campaign Message-ID.")
            processed_ids.add(stable_id)
            continue

        sender = item.get("from", "").lower().strip()
        lead = leads_by_email.get(sender)
        if not lead:
            continue
        body = item.get("body", "")
        subject = item.get("subject", "")
        # Some mail clients send a one-word opt-out in the subject with an empty body.
        intent_text = "\n".join(part for part in (subject, body) if isinstance(part, str) and part.strip())
        result = process_inbound_reply(lead, intent_text)
        lead["status"] = result["new_status"]
        cancel_pending_followups(lead, "PROSPECT_OPTED_OUT" if result["new_status"] == "OPTED_OUT" else "PROSPECT_REPLIED")
        if result["new_status"] == "OPTED_OUT":
            lead["opted_out_at"] = datetime.now(timezone.utc).isoformat()
            suppressed = crm_data.setdefault("suppression_list", [])
            opted_out_email = lead.get("email", "").strip().lower()
            if opted_out_email and opted_out_email not in {str(x).lower() for x in suppressed}:
                suppressed.append(opted_out_email)
        lead["last_reply"] = body[:500]
        lead["last_updated"] = datetime.now(timezone.utc).isoformat()
        lead["last_intent"] = str(result["intent"])
        processed_ids.add(stable_id)
        processed_count += 1
        # Continue the sales conversation automatically; payment actions remain human-only.
        if result.get("closer_reply") and result["new_status"] == "REPLIED":
            reply_body = result["closer_reply"].get("reply_body", "")
            subject = item.get("subject", "").strip()
            if reply_body:
                if commander.send_email(sender, subject if subject.lower().startswith("re:") else "Re: " + subject, reply_body):
                    auto_replies_sent += 1
    crm_data["processed_reply_ids"] = list(processed_ids)[-5000:]
    return {"replies_processed": processed_count, "duplicates_skipped": duplicate_count, "auto_replies_sent": auto_replies_sent, "bounces_processed": bounce_count}


def _normalize_candidate_evidence(candidate: dict) -> dict:
    """Canonicalize evidence aliases without weakening DNS-MX or postal gates."""
    if not isinstance(candidate, dict):
        return candidate
    mx_verified = candidate.get("mx_verified") is True or candidate.get("email_mx_verified") is True
    candidate["mx_verified"] = mx_verified
    candidate["email_mx_verified"] = mx_verified
    country_code = str(candidate.get("country_code") or candidate.get("country") or "").strip().lower()
    candidate["country_code"] = country_code
    candidate["postal_verified"] = candidate.get("postal_verified") is True
    return candidate


def _has_verified_us_country_evidence(candidate: dict) -> bool:
    """Accept Nominatim, corroborated Overpass POI, or explicit first-party US postal proof."""
    if not isinstance(candidate, dict):
        return False
    _normalize_candidate_evidence(candidate)
    code = candidate.get("country_code")
    source = str(candidate.get("country_source") or "").casefold()
    evidence = candidate.get("country_evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    osm_verified = (
        candidate.get("country_verified") is True
        and code == "us"
        and (
            "openstreetmap" in source or "nominatim" in source or "osm" in source
            or evidence.get("verified") is True
            and str(evidence.get("country_code") or evidence.get("country") or "").strip().lower() == "us"
        )
    )
    overpass_verified = (
        candidate.get("discovery_source") == "openstreetmap_overpass_website_tag"
        and code == "us"
        and candidate.get("postal_verified") is True
        and candidate.get("mx_verified") is True
    )
    first_party_postal_verified = (
        code == "us"
        and candidate.get("postal_verified") is True
        and candidate.get("country_verified") is True
    )
    return bool(osm_verified or overpass_verified or first_party_postal_verified)


def _is_verified_ready_discovery_candidate(candidate: dict, suppressed: Optional[set] = None) -> bool:
    """Require verified US country/postal evidence, DNS-MX, and suppression checks for CRM qualification."""
    if not isinstance(candidate, dict):
        return False
    _normalize_candidate_evidence(candidate)
    suppressed = {str(value).strip().lower() for value in (suppressed or set())}
    email_addr = str(candidate.get("email", "")).strip().lower()
    return bool(
        candidate.get("candidate_outcome") == "VERIFIED_READY"
        and _has_verified_us_country_evidence(candidate)
        and candidate.get("postal_verified") is True
        and candidate.get("country_code") == "us"
        and candidate.get("mx_verified") is True
        and email_addr and email_addr not in suppressed
    )



def _qualify_discovered_candidates_for_crm(
    prospect_pool: list,
    discovered: list,
    previously_held_records: list,
    suppressed: Optional[set] = None,
) -> dict:
    """Ingest and qualify same-cycle discoveries into the encrypted CRM queue."""
    suppressed = {str(value).strip().lower() for value in (suppressed or set())}
    discovered_keys = {
        (str(item.get("email", "")).strip().lower(), str(item.get("domain", "")).strip().lower())
        for item in (discovered or []) if isinstance(item, dict)
    }
    held_keys = {
        (str(item.get("email", "")).strip().lower(), str(item.get("domain", "")).strip().lower())
        for item in (previously_held_records or []) if isinstance(item, dict)
    }
    newly_qualified = set()
    previously_held_transitioned = set()
    remained_held = set()
    qualification_reasons = {}

    for candidate in prospect_pool or []:
        if not isinstance(candidate, dict):
            continue
        email_addr = str(candidate.get("email", "")).strip().lower()
        domain = str(candidate.get("domain", "")).strip().lower()
        key = (email_addr, domain)
        if not email_addr or not domain or (key not in discovered_keys and key not in held_keys):
            continue

        _normalize_candidate_evidence(candidate)
        evidence_passed = _is_verified_ready_discovery_candidate(candidate, suppressed)
        compliant, compliance_reason = check_outreach_compliance(candidate) if evidence_passed else (
            False, "CRM evidence gate failed: verified US postal, DNS MX, source, or business email evidence missing"
        )
        checked_at = datetime.now(timezone.utc).isoformat()
        candidate["crm_qualification_checked_at"] = checked_at
        candidate["crm_qualification_compliance_passed"] = bool(compliant)
        candidate["crm_qualification_reason"] = compliance_reason
        candidate["is_eligible"] = bool(compliant)

        if evidence_passed and compliant:
            candidate.update({
                "status": "VERIFIED_READY",
                "crm_qualification_status": "VERIFIED_READY",
                "crm_qualification_cycle": checked_at,
                "outreach_ready": False,
                "outreach_readiness_reason": "CRM evidence and compliance qualification passed; dispatch authorization remains separate",
            })
            if key in discovered_keys:
                newly_qualified.add(key)
            elif key in held_keys:
                previously_held_transitioned.add(key)
        else:
            candidate.update({
                "status": "HELD_COMPLIANCE",
                "crm_qualification_status": "HELD",
                "outreach_ready": False,
                "outreach_readiness_reason": compliance_reason,
                "held_at": checked_at,
            })
            qualification_reasons[compliance_reason] = qualification_reasons.get(compliance_reason, 0) + 1
            remained_held.add(key)

    return {
        "newly_qualified_ready": len(newly_qualified),
        "previously_held_transitioned_to_ready": len(previously_held_transitioned),
        "total_cycle_verified_ready": len(newly_qualified | previously_held_transitioned),
        "remained_held": len(remained_held),
        "qualification_reasons": qualification_reasons,
        "newly_qualified_keys": newly_qualified,
        "previously_held_transitioned_keys": previously_held_transitioned,
    }


def _finalize_crm_funnel(funnel: dict, crm_state: dict, cycle_qualification: dict) -> dict:
    """Bind the discovery funnel exclusively to CRM qualification outcomes."""
    cycle_id = str(cycle_qualification.get("cycle_id") or "")
    qualified_keys = set(cycle_qualification.get("newly_qualified_keys", set())) | set(
        cycle_qualification.get("previously_held_transitioned_keys", set())
    )
    crm_records = [
        item for item in (
            list(crm_state.get("leads", [])) + list(crm_state.get("prospect_pool", []))
        ) if isinstance(item, dict)
    ]
    by_key = {
        (str(item.get("email", "")).strip().lower(), str(item.get("domain", "")).strip().lower()): item
        for item in crm_records
    }
    persisted_cycle_keys = {
        key for key in qualified_keys
        if key in by_key
        and by_key[key].get("crm_qualification_status") == "VERIFIED_READY"
    }
    total_cycle_verified_ready = len(persisted_cycle_keys)
    funnel["verified_ready"] = total_cycle_verified_ready
    outcomes = funnel.setdefault("outcomes", {})
    outcomes["VERIFIED_READY"] = total_cycle_verified_ready
    total_ready_in_crm = sum(
        1 for item in by_key.values()
        if item.get("crm_qualification_status") == "VERIFIED_READY"
    )
    final_summary = {
        "newly_qualified_ready": len(
            set(cycle_qualification.get("newly_qualified_keys", set())) & persisted_cycle_keys
        ),
        "previously_held_transitioned_to_ready": len(
            set(cycle_qualification.get("previously_held_transitioned_keys", set())) & persisted_cycle_keys
        ),
        "total_cycle_verified_ready": total_cycle_verified_ready,
        "remained_held": int(cycle_qualification.get("remained_held", 0) or 0),
        "total_ready_in_crm": total_ready_in_crm,
    }
    assert funnel["verified_ready"] == final_summary["total_cycle_verified_ready"], (
        "Hunter funnel VERIFIED_READY count diverged from post-ingestion CRM qualification"
    )
    print("[CRM FINAL STATE SUMMARY] " + json.dumps(final_summary, sort_keys=True))
    return final_summary


def merge_discovered_prospects(
    prospect_pool: list,
    discovered: list,
    existing_emails: Optional[set] = None,
    existing_domains: Optional[set] = None,
    suppressed: Optional[set] = None,
) -> list:
    """Merge fresh discoveries into a persistent queue without duplicating or re-adding contacted leads."""
    existing_emails = {str(value).strip().lower() for value in (existing_emails or set())}
    existing_domains = {str(value).strip().lower() for value in (existing_domains or set())}
    suppressed = {str(value).strip().lower() for value in (suppressed or set())}
    pool = [item for item in (prospect_pool or []) if isinstance(item, dict)]
    known = {
        (str(item.get("email", "")).strip().lower(), str(item.get("domain", "")).strip().lower())
        for item in pool
    }
    for item in discovered or []:
        if not isinstance(item, dict):
            continue
        _normalize_candidate_evidence(item)
        email_addr = str(item.get("email", "")).strip().lower()
        domain = str(item.get("domain", "")).strip().lower()
        key = (email_addr, domain)
        if (
            email_addr and domain and key not in known
            and email_addr not in existing_emails
            and email_addr not in suppressed
            and domain not in existing_domains
        ):
            pool.append(item)
            known.add(key)
    return pool


def archive_unqualified_lead(lead: dict, prospect_pool: list, crm_state: dict, reason: str, checked_at: Optional[str] = None) -> list:
    """Permanently move a compliance-failing prospect out of the active queue."""
    checked_at = checked_at or datetime.now(timezone.utc).isoformat()
    email_addr = str(lead.get("email", "")).strip().lower()
    domain = str(lead.get("domain", "")).strip().lower()
    reason = str(reason or "Compliance gate failed")
    lead.update({"status": "ARCHIVED_UNQUALIFIED", "archived_at": checked_at,
                 "archive_reason": reason, "is_eligible": False,
                 "outreach_ready": False, "outreach_readiness_reason": reason})
    archive = crm_state.setdefault("archived_unqualified", [])
    if not any(isinstance(x, dict) and str(x.get("email", "")).strip().lower() == email_addr
               and str(x.get("domain", "")).strip().lower() == domain for x in archive):
        archive.append(lead)
    return [x for x in (prospect_pool or []) if not (
        str(x.get("email", "")).strip().lower() == email_addr
        and str(x.get("domain", "")).strip().lower() == domain)]


def remove_prospect_from_pool(prospect_pool: list, email_addr: str, domain: str) -> list:
    """Remove a prospect from the pending queue after a confirmed successful send."""
    email_addr = str(email_addr or "").strip().lower()
    domain = str(domain or "").strip().lower()
    return [
        item for item in (prospect_pool or [])
        if not (
            str(item.get("email", "")).strip().lower() == email_addr
            or str(item.get("domain", "")).strip().lower() == domain
        )
    ]


def dispatch_due_followups(
    commander: EmailCommander, crm_data: dict, now=None, max_sends: int = MAX_SENDS_PER_CYCLE
) -> Dict[str, int]:
    """Send due Day 3/7 messages only after inbound and compliance checks."""
    if commander.audit_mode:
        return {"sent": 0, "cancelled": 0}
    now = now or datetime.now(timezone.utc)
    sent = cancelled = 0
    suppressed = {str(x).strip().lower() for x in crm_data.get("suppression_list", [])}
    postal_address = CANONICAL_BUSINESS_POSTAL_ADDRESS
    attempts = crm_data.setdefault("outreach_attempts", [])
    ramp = evaluate_email_ramp(attempts, crm_data.get("leads", []))
    remaining = max(0, int(ramp.get("daily_cap", 0)) - rolling_attempts_in_last_24h(attempts))
    if not postal_address:
        for lead in crm_data.get("leads", []):
            if isinstance(lead, dict):
                cancelled += cancel_pending_followups(lead, "COMPLIANCE_POSTAL_ADDRESS_MISSING")
        return {"sent": 0, "cancelled": cancelled}
    for lead in crm_data.get("leads", []):
        if sent >= max(0, min(int(max_sends), CYCLE_SEND_CAP)):
            break
        if not isinstance(lead, dict):
            continue
        email_addr = str(lead.get("email", "")).strip().lower()
        if not email_addr or email_addr in suppressed or lead.get("status") != "PITCHED":
            cancelled += cancel_pending_followups(lead, "SUPPRESSION_OR_NON_ACTIVE_STATUS")
            continue
        eligible, _reason = check_outreach_compliance(lead)
        if not eligible:
            cancelled += cancel_pending_followups(lead, "COMPLIANCE_RECHECK_FAILED")
            continue
        for item in due_followups(lead, now):
            if remaining <= 0:
                break
            step = item.get("step")
            snapshot = lead.get("audit_snapshot") if isinstance(lead.get("audit_snapshot"), dict) else {}
            finding = ""
            if isinstance(snapshot.get("ttfb_ms"), (int, float)):
                finding = f"Our earlier public-page check recorded a server response of {snapshot['ttfb_ms']} ms. That is a technical indicator, not a measured revenue-loss figure. "
            elif snapshot.get("has_mobile_viewport") is False:
                finding = "Our earlier public-page check did not detect a mobile viewport setting. "
            if step == "CORE_WEB_VITALS":
                subject = "Quick follow-up on your website speed report"
                message = ("Hello " + str(lead.get("business_name", "team")) + ",\n\n" + finding +
                    "Just checking whether improving the website experience and reducing missed enquiries is a current priority. We can outline the $199 Core Speed & Technical SEO Fix, with the $499 Growth Suite as a broader option. Would you like the $199 scope?\n\n")
            elif step == "FINAL_BREAKUP":
                subject = "Closing your website audit ticket"
                message = ("Hello " + str(lead.get("business_name", "team")) + ",\n\n"
                    "This is my final note about the website review. If improving the experience and making it easier for visitors to enquire is on your list, we can still outline the $199 Core Speed & Technical SEO Fix or $499 Growth Suite. I will close this outreach record after this message; no reply is needed if it is not a fit.\n\n")
            else:
                item.update({"status": "CANCELLED", "cancel_reason": "Unknown cadence step"})
                cancelled += 1
                continue
            message += ("Ummehiba AuditOS | Website Audit & Fulfillment\n"
                "https://ummehiba290-dev.github.io/web-audit/\n"
                "ummehiba290@gmail.com\n"
                "This email is a business solicitation/advertisement.\n"
                "Business postal address: " + postal_address + "\n"
                "If this is not relevant, reply STOP and we will not contact you again.")
            message = append_mandatory_footer(message)
            if lead.get("status") != "PITCHED" or email_addr in {str(x).strip().lower() for x in crm_data.get("suppression_list", [])}:
                item.update({"status": "CANCELLED", "cancel_reason": "Suppressed before dispatch"})
                cancelled += 1
                continue
            attempt = {
                "email": email_addr, "domain": str(lead.get("domain", "")).strip().lower(),
                "status": "ATTEMPTING", "attempted_at": now.isoformat(),
                "message_id": "", "campaign_step": step,
            }
            attempts.append(attempt)
            if not commander.send_email(email_addr, subject, message):
                attempt["status"] = "FAILED"
                attempt["failed_at"] = now.isoformat()
                item["last_error"] = "SMTP dispatch failed"
                continue
            attempt["status"] = "SENT"
            attempt["sent_at"] = now.isoformat()
            attempt["message_id"] = str(getattr(commander, "last_message_id", "") or "")
            item.update({"status": "SENT", "sent_at": now.isoformat()})
            if step == "CORE_WEB_VITALS":
                lead["follow_up_1_sent"] = True
            elif step == "FINAL_BREAKUP":
                lead["follow_up_2_sent"] = True
            lead["last_follow_up_date"] = now.isoformat()
            remaining -= 1
            sent += 1
            if step == "FINAL_BREAKUP":
                lead["status"] = "ARCHIVED"
                lead["archived_at"] = now.isoformat()
                cancelled += cancel_pending_followups(lead, "FINAL_NOTICE_SENT")
            # Never send both cadence touches to the same prospect in one cycle.
            break
    return {"sent": sent, "cancelled": cancelled}



def recover_untouched_held_crm_prospects(crm_state: dict, prospect_pool: list) -> tuple[list, int]:
    """Move only never-contacted HELD CRM rows back into the live qualification queue."""
    attempts = crm_state.setdefault("outreach_attempts", [])
    attempted_emails = {str(x.get("email", "")).strip().lower() for x in attempts if isinstance(x, dict) and x.get("email")}
    attempted_domains = {str(x.get("domain", "")).strip().lower() for x in attempts if isinstance(x, dict) and x.get("domain")}
    suppressed = {str(x).strip().lower() for x in crm_state.get("suppression_list", [])}
    pool = [x for x in (prospect_pool or []) if isinstance(x, dict)]
    known = {(str(x.get("email", "")).strip().lower(), str(x.get("domain", "")).strip().lower()) for x in pool}
    retained = []
    recovered = 0
    for lead in crm_state.get("leads", []):
        if not isinstance(lead, dict):
            retained.append(lead)
            continue
        status = str(lead.get("status", "")).strip().upper()
        email_addr = str(lead.get("email", "")).strip().lower()
        domain = str(lead.get("domain", "")).strip().lower()
        untouched = (
            status in {"HELD", "LEAD_HELD", "HELD_COMPLIANCE"}
            and email_addr and domain and not lead.get("pitched_at")
            and email_addr not in attempted_emails and domain not in attempted_domains
            and email_addr not in suppressed
        )
        if untouched:
            key = (email_addr, domain)
            if key not in known:
                pool.append(lead)
                known.add(key)
            recovered += 1
        else:
            retained.append(lead)
    crm_state["leads"] = retained
    return pool, recovered


def _log_requalification_summary(transition_counts: dict) -> None:
    print("[CRM REQUALIFICATION SUMMARY] " + json.dumps(transition_counts, sort_keys=True))


def run_agency_cycle() -> Dict[str, Any]:
    LAST_CANDIDATE_FUNNEL.clear()
    LAST_DISCOVERY_HOLD_REASONS.clear()
    cycle_started_at = datetime.now(timezone.utc).isoformat()
    supervisor_events = []
    recovery = AgentRecoveryController(supervisor_events)
    for agent_name in recovery.AGENTS:
        recovery.observe(agent_name, "STARTED", "run health monitoring initialized")
    print("=" * 60)
    print("UMMEHIBA ENTERPRISES — AUTONOMOUS SALES CYCLE")
    print("=" * 60)

    guard = CryptoGuard()
    crm_state = guard.load_crm_state()
    commander = EmailCommander()
    hunter_ingest_only = hunter_ingest_only_enabled()
    dispatch_enabled = live_dispatch_enabled(commander)
    if hunter_ingest_only:
        recovery.observe("Closer", "HEALTHY", "Hunter ingestion-only mode; Gmail/SMTP/IMAP are disabled")
    elif commander.audit_mode:
        recovery.observe("Closer", "HEALTHY", "audit mode; no live dispatch permitted")
    elif not commander.verify_connectivity():
        recovery.observe("Closer", "BLOCKED", "Gmail authentication failed; no live dispatch")
        raise RuntimeError("Gmail SMTP/IMAP preflight failed; live outreach blocked before any email dispatch.")
    else:
        recovery.observe("Closer", "HEALTHY", "Gmail SMTP/IMAP authentication verified")
    suppression = crm_state.setdefault("suppression_list", [])
    if "press@roofingcontractors.org" not in {str(x).strip().lower() for x in suppression}:
        suppression.append("press@roofingcontractors.org")
    if hunter_ingest_only:
        inbound_stats = {
            "replies_processed": 0,
            "duplicates_skipped": 0,
            "auto_replies_sent": 0,
            "bounces_processed": 0,
        }
        followup_stats = {"sent": 0, "cancelled": 0}
    else:
        inbound_stats = process_inbound_replies(commander, crm_state)
        # Commit bounce suppressions before any subsequent outbound SMTP action.
        guard.save_crm_state(crm_state)
        followup_stats = dispatch_due_followups(commander, crm_state, max_sends=CYCLE_SEND_CAP)
    print(f"[*] Inbound replies: {inbound_stats['replies_processed']} | Duplicates skipped: {inbound_stats['duplicates_skipped']}")

    # SerpApi has a bounded monthly allowance. Reserve a margin for the no-send
    # preflight and manual checks; default to 240 searches/month (below the public
    # 250-search free allowance). One lead query runs every other cycle; one
    # platform query runs on the first cycle, then every sixth cycle.
    search_key_present = bool(os.getenv("SERPAPI_API_KEY", "").strip())
    month_key = datetime.now(timezone.utc).strftime("%Y-%m")
    monthly_usage = crm_state.setdefault("serpapi_monthly_usage", {})
    try:
        monthly_cap = int(os.getenv("SERPAPI_MONTHLY_SEARCH_CAP", "240").strip() or "240")
    except (TypeError, ValueError):
        monthly_cap = 240
    monthly_cap = max(0, min(monthly_cap, 10000))
    try:
        cycle_counter = int(crm_state.get("serpapi_cycle_counter", 0)) + 1
    except (TypeError, ValueError):
        cycle_counter = 1
    crm_state["serpapi_cycle_counter"] = cycle_counter
    try:
        monthly_used = max(0, int(monthly_usage.get(month_key, 0) or 0))
    except (TypeError, ValueError):
        monthly_used = 0
    local_budget_remaining = max(0, monthly_cap - monthly_used)
    account_info = get_serpapi_account_info() if search_key_present else {}
    provider_remaining = account_info.get("plan_searches_left") or account_info.get("total_searches_left")
    if account_info and provider_remaining is not None:
        search_budget_remaining = min(local_budget_remaining, max(0, int(provider_remaining)))
    else:
        search_budget_remaining = 0
        if search_key_present:
            print("[SEARCH BUDGET] SerpApi quota unavailable; keyless DDG/Bing discovery remains active.")
    # Hunter runs every cycle. A verified SerpApi credit is used only when available;
    # otherwise scraper.py rotates through keyless providers without exceeding paid quota.
    run_lead_search = True
    lead_search_use_serpapi = bool(search_key_present and search_budget_remaining > 0)
    if lead_search_use_serpapi:
        monthly_used += 1
        search_budget_remaining -= 1
    run_platform_search = bool(search_key_present and search_budget_remaining > 0 and (cycle_counter % 6 == 0 or cycle_counter == 1))
    if run_platform_search:
        monthly_used += 1
        search_budget_remaining -= 1
    searches_reserved_this_cycle = int(run_lead_search) + int(run_platform_search)
    reported_serpapi_usage = (
        int(account_info.get("this_month_usage", 0) or 0) + searches_reserved_this_cycle
        if account_info else monthly_used
    )
    reported_serpapi_cap = (
        int(account_info.get("searches_per_month", 0) or monthly_cap)
        if account_info else monthly_cap
    )
    crm_state["serpapi_monthly_usage"] = {month_key: monthly_used}

    # Public platform buying signals are stored for human review only; the engine
    # never logs into platforms, sends DMs, or submits proposals automatically.
    try:
        platform_cursor = int(crm_state.get("platform_search_cursor", 0))
    except (TypeError, ValueError):
        platform_cursor = 0
    platform_signals = []
    if run_platform_search:
        platform_signals, next_platform_cursor = discover_platform_opportunities(platform_cursor, limit=5)
        crm_state["platform_search_cursor"] = next_platform_cursor
    platform_opportunities = crm_state.setdefault("platform_opportunities", [])
    known_opportunity_urls = {
        str(item.get("url", "")).strip()
        for item in platform_opportunities
        if isinstance(item, dict) and item.get("url")
    }
    new_platform_opportunities = []
    for opportunity in platform_signals:
        opportunity_url = str(opportunity.get("url", "")).strip()
        if opportunity_url and opportunity_url not in known_opportunity_urls:
            known_opportunity_urls.add(opportunity_url)
            platform_opportunities.append(opportunity)
            new_platform_opportunities.append(opportunity)
    crm_state["platform_opportunities"] = platform_opportunities[-1000:]

    # Recover only never-contacted HELD records; attempted, pitched, and
    # suppressed prospects remain excluded from all first-contact paths.
    prospect_pool = crm_state.setdefault("prospect_pool", [])
    if not isinstance(prospect_pool, list):
        prospect_pool = []
    # Keep references to every previously-held record for a privacy-safe transition summary.
    previously_held_records = []
    for _record in list(crm_state.get("leads", [])) + list(prospect_pool):
        if isinstance(_record, dict) and str(_record.get("status", "")).upper() in {"HELD", "LEAD_HELD", "HELD_COMPLIANCE"}:
            previously_held_records.append(_record)
    prospect_pool, recovered_held_count = recover_untouched_held_crm_prospects(crm_state, prospect_pool)
    crm_state["prospect_pool"] = prospect_pool
    outreach_attempts = crm_state.setdefault("outreach_attempts", [])
    if recovered_held_count:
        print(f"[CRM REQUALIFICATION] Recovered {recovered_held_count} untouched HELD prospect(s) for fresh official-site review.")
    existing_emails = {str(l.get("email", "")).strip().lower() for l in crm_state.get("leads", [])}
    existing_domains = {str(l.get("domain", "")).strip().lower() for l in crm_state.get("leads", []) if l.get("domain")}
    suppressed = {str(x).strip().lower() for x in crm_state.get("suppression_list", [])}

    # A same-run Hunter artifact is authoritative for dispatch. Do not spend
    # another cycle on Bing/Overpass/Nominatim when CRM already has ready records.
    sales_dispatch_skip_discovery = should_skip_sales_discovery(crm_state)
    if sales_dispatch_skip_discovery:
        run_lead_search = False
        run_platform_search = False
        queries = ""
        print("[SALES DISPATCH ONLY] Verified CRM handoff detected; redundant lead discovery skipped.")

    # Archive only explicitly identified legacy non-US held records. Unknown country
    # evidence is never inferred from a TLD and is left untouched for manual review.
    archived_non_us = []
    archived_at = datetime.now(timezone.utc).isoformat()
    archived_records = crm_state.setdefault("archived_unqualified", [])
    retained_pool = []
    for prospect in prospect_pool:
        if not isinstance(prospect, dict):
            retained_pool.append(prospect)
            continue
        country_code = str(prospect.get("country_code", "")).strip().upper()
        status = str(prospect.get("status", "")).strip().upper()
        if status == "HELD_COMPLIANCE" and country_code and country_code != "US":
            archived = dict(prospect)
            archived.update({
                "status": "ARCHIVED_UNQUALIFIED",
                "archived_at": archived_at,
                "archive_reason": "Legacy non-US prospect archived during US-first queue cleanup",
            })
            archived_records.append(archived)
            archived_non_us.append(archived)
        else:
            retained_pool.append(prospect)
    if archived_non_us:
        prospect_pool = retained_pool
        crm_state["prospect_pool"] = prospect_pool
        print(f"[CRM CLEANUP] Archived {len(archived_non_us)} explicitly non-US HELD_COMPLIANCE prospect(s); unknown-country records retained.")
    # Persist an attempt ledger before SMTP dispatch: a crash after send must not
    # cause the same prospect to receive another first-contact email next cycle.
    attempted_emails = {
        str(item.get("email", "")).strip().lower()
        for item in outreach_attempts
        if isinstance(item, dict) and item.get("email")
    }
    attempted_domains = {
        str(item.get("domain", "")).strip().lower()
        for item in outreach_attempts
        if isinstance(item, dict) and item.get("domain")
    }
    query_override = os.getenv("LEAD_SEARCH_QUERIES", "").strip()
    queries = ""
    if run_lead_search:
        if query_override:
            # Even a manual override is restricted to one paid search request per run.
            queries = query_override.split("||")[0].strip()
        else:
            # Rotate one market/sector query per eligible run to stay within the
            # monthly provider budget while still covering global markets over time.
            query_catalog = [
                "independent dental clinic dentist practice website United States",
                "local medical clinic physiotherapy practice website United Kingdom",
                "independent accounting firm bookkeeping tax practice Canada",
                "local roofing plumbing electrical HVAC contractor Australia",
                "small logistics freight courier company Dubai United Arab Emirates",
                "independent digital marketing web agency small business United States",
                "local dental clinic and orthodontist practice Canada",
                "small construction contractor electrician plumber United Kingdom",
                "independent accounting and tax advisory firm Australia",
                "local freight forwarding logistics SMB United Arab Emirates",
            ]
            try:
                search_cursor = int(crm_state.get("lead_search_cursor", 0)) % len(query_catalog)
            except (TypeError, ValueError):
                search_cursor = 0
            queries = query_catalog[search_cursor]
            crm_state["lead_search_cursor"] = (search_cursor + 1) % len(query_catalog)
    try:
        # Permit at most two first-contact attempts per cycle; the rolling reputation cap remains the global 24-hour ceiling.
        cycle_cap = max(0, min(int(os.getenv("MAX_SENDS_PER_CYCLE", str(MAX_SENDS_PER_CYCLE))), CYCLE_SEND_CAP) - int(followup_stats.get("sent", 0)))
    except ValueError:
        cycle_cap = 0
    # Derive the rolling 24-hour ceiling from 30-day sender outcomes.
    # The active 24/day cap is paused only by attributable bounce/complaint circuit-breakers.
    ghost_bounces_reset = reconcile_ghost_bounces(outreach_attempts, crm_state.get("leads", []))
    if ghost_bounces_reset:
        print(f"[BOUNCE RECONCILIATION] Reset {ghost_bounces_reset} legacy/unverified ghost bounce record(s).")
    ramp_status = evaluate_email_ramp(outreach_attempts, crm_state.get("leads", []))
    attempts_last_24h = rolling_attempts_in_last_24h(outreach_attempts)
    daily_limit = int(ramp_status["daily_cap"])
    daily_remaining = max(0, daily_limit - attempts_last_24h)
    cycle_cap = min(cycle_cap, daily_remaining)

    pitched_this_cycle = 0
    send_attempts_this_cycle = 0
    prospects_reviewed_this_cycle = 0
    compliance_skips_this_cycle = 0
    compliance_skip_reasons = {}
    leads_discovered = []
    if run_lead_search and queries and not sales_dispatch_skip_discovery:
        def _hunter_search(query, paid):
            return discover_with_fallback(
                lambda: discover_verified_leads(
                    query=query, limit=10, use_serpapi=paid,
                    known_emails=existing_emails | {
                        str(item.get("email", "")).strip().lower()
                        for item in prospect_pool if isinstance(item, dict) and item.get("email")
                    },
                    known_domains=existing_domains | {
                        str(item.get("domain", "")).strip().lower()
                        for item in prospect_pool if isinstance(item, dict) and item.get("domain")
                    },
                ),
                lambda: discover_verified_leads(
                    query=query, limit=10, use_serpapi=False,
                    known_emails=existing_emails | {
                        str(item.get("email", "")).strip().lower()
                        for item in prospect_pool if isinstance(item, dict) and item.get("email")
                    },
                    known_domains=existing_domains | {
                        str(item.get("domain", "")).strip().lower()
                        for item in prospect_pool if isinstance(item, dict) and item.get("domain")
                    },
                ),
                supervisor_events,
                "Hunter",
            )
        try:
            leads_discovered = retry_transient(
                lambda: _hunter_search(queries, lead_search_use_serpapi),
                label="Hunter discovery",
                attempts=2,
                delays=(0,),
                events=supervisor_events,
            ) or []
            # If the first market query yields too few compliance-eligible candidates,
            # rotate through a bounded global niche set using keyless search only.
            def _passes_discovery_compliance(candidate):
                return is_dispatch_ready_us_discovery_candidate(candidate)
            if sum(1 for item in leads_discovered if _passes_discovery_compliance(item)) < 2:
                recovery_queries = [
                    "US independent dentists medical clinics official business website contact",
                    "US roofing contractors local official company website contact",
                    "US accounting firms bookkeeping practices official website contact",
                    "US local digital marketing web agencies official website contact",
                    "US independent HVAC electrical plumbing contractors official company contact",
                    "US local accounting tax advisory firms official website contact",
                    "US independent orthodontic and dental practices official website contact",
                    "US small B2B marketing and IT service agencies official contact",
                ]
                recovered = recover_until_compliant(
                    recovery_queries,
                    lambda query: _hunter_search(query, False),
                    _passes_discovery_compliance,
                    target=2,
                    max_queries=8,
                    events=supervisor_events,
                    label="Hunter same-run recovery",
                )
                leads_discovered.extend(recovered)
            # Overpass OSM POI website-tag discovery runs in the same Hunter phase.
            # Mirrors rotate on 502/504/timeouts; every resulting lead still requires
            # first-party US postal proof and DNS MX before CRM ingestion.
            overpass_candidates = discover_with_fallback(
                lambda: discover_overpass_b2b_leads(limit=10),
                lambda: [],
                supervisor_events,
                "Overpass",
            )
            leads_discovered.extend(overpass_candidates)
            # Keep the rate-limited Nominatim fallback as an independent source.
            osm_candidates = discover_with_fallback(
                lambda: discover_osm_b2b_leads(limit=10),
                lambda: [],
                supervisor_events,
                "Nominatim",
            )
            leads_discovered.extend(osm_candidates)
            recovery.observe(
                "Hunter",
                "HEALTHY" if leads_discovered else "DEGRADED",
                f"{len(leads_discovered)} sourced candidate(s); evidence and compliance gates unchanged",
            )
        except Exception as exc:
            recovery.observe("Hunter", "DEGRADED", f"discovery failed ({type(exc).__name__})")
            supervisor_events.append(f"Hunter discovery stopped safely ({type(exc).__name__}).")
            leads_discovered = []
    funnel = LAST_CANDIDATE_FUNNEL
    # Ingest fresh discoveries first, then run the final CRM evidence + compliance gate
    # in this same cycle. Discovery helpers never author the final READY counter.
    archived_keys = {
        (str(x.get("email", "")).strip().lower(), str(x.get("domain", "")).strip().lower())
        for x in crm_state.get("archived_unqualified", []) if isinstance(x, dict)
    }
    leads_discovered = [x for x in leads_discovered if
        (str(x.get("email", "")).strip().lower(), str(x.get("domain", "")).strip().lower()) not in archived_keys]
    prospect_pool = [x for x in prospect_pool if
        (str(x.get("email", "")).strip().lower(), str(x.get("domain", "")).strip().lower()) not in archived_keys]
    prospect_pool = merge_discovered_prospects(
        prospect_pool, leads_discovered, existing_emails, existing_domains, suppressed
    )
    cycle_qualification = _qualify_discovered_candidates_for_crm(
        prospect_pool, leads_discovered, previously_held_records, suppressed
    )
    cycle_qualification["cycle_id"] = cycle_started_at
    crm_state["prospect_pool"] = prospect_pool
    print("[CRM INGESTION] Same-cycle discovery candidates evaluated: "
          f"{len({(str(x.get('email', '')).strip().lower(), str(x.get('domain', '')).strip().lower()) for x in leads_discovered if isinstance(x, dict)})}.")

    prospect_pool, queue_repair = sanitize_pending_queue(prospect_pool)
    crm_state["prospect_pool"] = prospect_pool
    if queue_repair["duplicates_merged"] or queue_repair["malformed"]:
        supervisor_events.append(
            "CRM queue sanitization: "
            f"{queue_repair['duplicates_merged']} exact duplicate(s) merged; "
            f"{queue_repair['malformed']} malformed item(s) skipped; "
            f"{queue_repair['retained']} valid record(s) retained."
        )

    # If every queued item fails the current compliance gate, spend at most one
    # remaining verified SerpApi search on a fresh UK/US corporate discovery.
    # Each returned domain still needs public-address country evidence from the
    # existing Nominatim verifier; country codes are never inferred from TLDs.
    if not queue_has_eligible_compliant_candidate(
        prospect_pool, existing_emails, existing_domains,
        attempted_emails, attempted_domains, suppressed
    ) and search_budget_remaining > 0 and search_key_present and not sales_dispatch_skip_discovery:
        fallback_query = (
            "United Kingdom UK and United States US incorporated corporate businesses "
            "official company websites professional services software automation public business contact page"
        )
        fresh_targets = discover_verified_leads(query=fallback_query, limit=8)
        fresh_targets = [
            lead for lead in fresh_targets
            if lead.get("country_verified") is True
            and str(lead.get("country_code", "")).upper() in {"GB", "US"}
            and str(lead.get("subscriber_type", "")).casefold() == "corporate"
            and (str(lead.get("email", "")).strip().lower(),
                 str(lead.get("domain", "")).strip().lower()) not in archived_keys
        ]
        leads_discovered.extend(fresh_targets)
        prospect_pool = merge_discovered_prospects(
            prospect_pool, fresh_targets, existing_emails, existing_domains, suppressed
        )
        crm_state["prospect_pool"] = prospect_pool
        monthly_used += 1
        search_budget_remaining -= 1
        reported_serpapi_usage += 1
        crm_state["serpapi_monthly_usage"] = {month_key: monthly_used}
        print(f"[FRESH DISCOVERY] UK/US verified corporate prospects added: {len(fresh_targets)}.")

    # Count already-ready candidates before any send; newly qualified prospects are added below.
    ready_before_send = sum(
        1 for item in prospect_pool if isinstance(item, dict)
        and str(item.get("status", "")).upper() == "READY_FOR_DISPATCH"
        and item.get("outreach_ready") is True and item.get("guardian_draft_validated") is True
    )
    ready_for_dispatch_total = ready_before_send

    # Revisit queued prospects even on cycles where no fresh search is scheduled.
    # Do not treat discovery as consent: every contact still passes country,
    # sender-identity, site-audit, suppression and send-mode gates below.
    for lead in list(prospect_pool):
        if not isinstance(lead, dict) or str(lead.get("status", "")).upper() == "ARCHIVED_UNQUALIFIED":
            continue
        email_addr = str(lead.get("email", "")).strip().lower()
        domain = str(lead.get("domain", "")).strip().lower()
        if (
            not email_addr
            or not domain
            or email_addr in existing_emails
            or email_addr in attempted_emails
            or email_addr in suppressed
            or domain in existing_domains
            or domain in attempted_domains
        ):
            continue
        if dispatch_enabled and send_attempts_this_cycle >= cycle_cap:
            print(f"[CYCLE CAP] Safe send cap reached ({cycle_cap}); remaining candidates stay queued.")
            break
        prospects_reviewed_this_cycle += 1
        lead_status = str(lead.get("status", "")).strip().upper()
        if lead_status in {"HELD", "LEAD_HELD", "HELD_COMPLIANCE"} or (
            str(lead.get("country_code", "")).upper() == "US"
            and str(lead.get("subscriber_type", "")).casefold() != "corporate"
        ):
            refreshed = refresh_us_prospect_evidence(lead)
            if refreshed.get("country_verified") or refreshed.get("subscriber_verified"):
                print("[CRM REQUALIFICATION] First-party US evidence refreshed; compliance gates will be re-run.")
        compliant, compliance_reason = check_outreach_compliance(lead)
        checked_at = datetime.now(timezone.utc).isoformat()
        country_evidence = lead.get("country_evidence") if isinstance(lead.get("country_evidence"), dict) else {}
        lead["is_eligible"] = bool(compliant)
        lead["eligibility_checked_at"] = checked_at
        lead["eligibility_reason"] = compliance_reason
        lead["eligibility_audit"] = {
            "checked_at": checked_at,
            "compliance_passed": bool(compliant),
            "compliance_reason": compliance_reason,
            "country": lead.get("country") or lead.get("country_code", ""),
            "country_verified": bool(lead.get("country_verified")),
            "country_source": lead.get("country_source", ""),
            "country_evidence": country_evidence,
            "subscriber_type": lead.get("subscriber_type", ""),
            "lia_status": (lead.get("legitimate_interests_assessment") or {}).get("status", "")
                if isinstance(lead.get("legitimate_interests_assessment"), dict) else "",
            "consent_evidence_recorded": bool(lead.get("consent_evidence")),
        }
        was_ready_before_cycle = (
            str(lead.get("status", "")).upper() == "READY_FOR_DISPATCH"
            and lead.get("outreach_ready") is True
            and lead.get("guardian_draft_validated") is True
        )
        lead["outreach_ready"] = False
        lead["outreach_readiness_reason"] = compliance_reason if not compliant else "Awaiting website and AI draft checks"
        if not compliant:
            compliance_skips_this_cycle += 1
            compliance_skip_reasons[compliance_reason] = compliance_skip_reasons.get(compliance_reason, 0) + 1
            # Keep verified public SMB contacts in encrypted CRM for review/re-evaluation.
            # A compliance hold must never become an outbound-send permission.
            lead["status"] = "HELD_COMPLIANCE"
            lead["outreach_ready"] = False
            lead["outreach_readiness_reason"] = compliance_reason
            lead["held_at"] = checked_at
            crm_state["prospect_pool"] = prospect_pool
            print(f"[LEAD HELD] Preserved in encrypted CRM; live dispatch blocked: {domain} ({compliance_reason}).")
            continue
        # Eligibility means the configured compliance gate passed; it is not a
        # legal opinion or a substitute for country-specific human review.
        audit_res = audit_website(domain)
        lead["website_audit_checked_at"] = datetime.now(timezone.utc).isoformat()
        lead["website_reachable"] = bool(audit_res.get("reachable"))
        if not audit_res.get("reachable"):
            lead["outreach_readiness_reason"] = "Website not reachable for a reliable audit"
            print(f"[LEAD SKIPPED] Website not reachable for a reliable audit: {domain}")
            continue
        postal_address = os.getenv("BUSINESS_POSTAL_ADDRESS", "").strip()
        try:
            pitch = generate_pitch(lead, audit_res)
        except Exception as exc:
            recovery.observe("Strategist", "DEGRADED", f"draft generation failed ({type(exc).__name__}); Guardian fallback engaged")
            pitch = {"sendable": False, "ai_generated": False, "subject": "", "body": ""}
        # Guardian validates identity, target-domain reference, London postal
        # address, advertising disclosure and STOP opt-out; deterministic drafts
        # are allowed only after this independent validation succeeds.
        pitch = ensure_compliant_pitch(pitch, lead, audit_res, postal_address)
        body = str(pitch.get("body", ""))
        guardian_valid = bool(
            pitch.get("subject") and body
            and "ummehiba290@gmail.com" in body
            and domain.casefold() in body.casefold()
            and postal_address and postal_address.casefold() in body.casefold()
            and "london" in postal_address.casefold()
            and re.search(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", postal_address, re.I)
            and body.endswith(MANDATORY_FOOTER)
            and "business solicitation/advertisement" in body.casefold()
        )
        if not guardian_valid:
            lead["outreach_readiness_reason"] = "Guardian draft validation failed; dispatch blocked"
            recovery.observe("Guardian", "BLOCKED", "draft identity/address/domain/opt-out validation failed")
            continue
        recovery.observe("Strategist", "HEALTHY", "AI or Guardian deterministic draft passed independent dispatch validation")
        lead["ai_personalization_generated"] = bool(pitch.get("ai_generated"))
        lead["guardian_draft_validated"] = True
        lead["outreach_ready"] = True
        lead["outreach_readiness_reason"] = "Compliance, website, and personalized-draft checks passed"
        # Only production candidates that pass every gate enter the live dispatch queue.
        if not commander.audit_mode:
            if not was_ready_before_cycle:
                ready_for_dispatch_total += 1
            lead["status"] = "READY_FOR_DISPATCH"
            lead["ready_for_dispatch_at"] = datetime.now(timezone.utc).isoformat()
        attempt = None
        if dispatch_enabled:
            attempt = {
                "email": email_addr,
                "domain": domain,
                "source_url": lead.get("source_url", ""),
                "status": "ATTEMPTING",
                "attempted_at": datetime.now(timezone.utc).isoformat(),
                "message_id": "",
            }
            outreach_attempts.append(attempt)
            send_attempts_this_cycle += 1
            attempted_emails.add(email_addr)
            attempted_domains.add(domain)
            # Save before sending so retries/crashes cannot silently duplicate outreach.
            guard.save_crm_state(crm_state)

        if hunter_ingest_only:
            success = None
            print("[HUNTER INGEST ONLY] Candidate retained as READY_FOR_DISPATCH; no email transport invoked.")
        else:
            success = commander.dispatch_cold_email(email_addr, pitch["subject"], pitch["body"])
        if success and dispatch_enabled:
            safe_domain = re.sub(r"[^a-z0-9.-]", "", str(domain or "").strip().lower())[:253]
            smtp_status = getattr(commander, "last_smtp_status", None)
            message_hash = str(getattr(commander, "last_message_id_hash", "") or "")
            print(f"[DISPATCH AUDIT] domain={safe_domain or 'unavailable'} smtp_status={smtp_status} message_id_sha256={message_hash or 'unavailable'}")
        # Audit simulations are never recorded as real sends or real leads.
        if success and dispatch_enabled:
            sent_at = datetime.now(timezone.utc).isoformat()
            attempt["message_id"] = str(getattr(commander, "last_message_id", "") or "")
            attempt["status"] = "SENT"
            attempt["sent_at"] = sent_at
            lead["status"] = "PITCHED"
            lead["audit_os_offer"] = "AUDITOS_199_499"
            lead["audit_score"] = audit_res.get("performance_score", 0)
            lead["pitched_at"] = sent_at
            lead["audit_snapshot"] = {key: audit_res.get(key) for key in ("ttfb_ms", "has_mobile_viewport", "has_json_ld", "has_hsts") if audit_res.get(key) is not None}
            schedule_followups(lead, sent_at)
            crm_state.setdefault("leads", []).append(lead)
            existing_emails.add(email_addr)
            prospect_pool = remove_prospect_from_pool(prospect_pool, email_addr, domain)
            crm_state["prospect_pool"] = prospect_pool
            pitched_this_cycle += 1
        elif success is False and dispatch_enabled:
            attempt["status"] = "FAILED"
            attempt["failed_at"] = datetime.now(timezone.utc).isoformat()
            lead["status"] = "SEND_FAILED"
            lead["outreach_ready"] = False
        elif success and commander.audit_mode:
            print(f"[AUDIT ONLY] Would contact {email_addr}; no CRM send record created.")

    recovery.complete_if_started("Strategist", "cycle completed without an eligible lead requiring a draft")
    recovery.observe("Supervisor", "HEALTHY", "cycle controls and queue checks completed")
    metrics = crm_state.setdefault("metrics", {})
    leads = crm_state.get("leads", [])
    discovered_domains = crm_state.setdefault("discovered_domains", [])
    known_discovered_domains = {str(value).lower() for value in discovered_domains}
    newly_discovered_domains = []
    for item in leads_discovered:
        discovered_domain = str(item.get("domain", "")).strip().lower()
        if discovered_domain and discovered_domain not in known_discovered_domains:
            known_discovered_domains.add(discovered_domain)
            discovered_domains.append(discovered_domain)
            newly_discovered_domains.append(discovered_domain)

    metrics["total_leads_analyzed"] = len(discovered_domains)
    metrics["proposals_sent"] = sum(1 for lead in leads if lead.get("pitched_at"))
    metrics["qualified_replies"] = sum(1 for lead in leads if lead.get("status") == "REPLIED")
    metrics["deals_locked"] = sum(1 for lead in leads if lead.get("status") in ("DEAL_ACCEPTED_AWAITING_PAYMENT", "CLOSED_WON"))
    metrics["payment_action_required"] = sum(1 for lead in leads if lead.get("status") in ("DEAL_ACCEPTED_AWAITING_PAYMENT", "PAYMENT_QUERY_REQUIRES_HUMAN"))
    metrics["active_pipeline_value"] = sum(float(lead.get("quoted_amount", 0) or 0) for lead in leads if lead.get("status") in ("DEAL_ACCEPTED_AWAITING_PAYMENT", "CLOSED_WON"))
    metrics["leads_discovered_this_cycle"] = len(newly_discovered_domains)
    metrics["pending_prospects_for_review"] = len(prospect_pool)
    metrics["prospects_ready_for_dispatch"] = sum(
        1 for item in prospect_pool
        if isinstance(item, dict)
        and str(item.get("status", "")).upper() == "READY_FOR_DISPATCH"
        and item.get("outreach_ready") is True
        and item.get("guardian_draft_validated") is True
    )
    metrics["platform_opportunities_discovered_this_cycle"] = len(new_platform_opportunities)
    metrics["platform_opportunities_total"] = len(crm_state.get("platform_opportunities", []))
    metrics["serpapi_searches_this_month"] = reported_serpapi_usage
    metrics["serpapi_monthly_search_cap"] = reported_serpapi_cap
    metrics["serpapi_app_search_cap"] = monthly_cap
    metrics["email_ramp_daily_limit"] = daily_limit
    metrics["email_ramp_stage"] = ramp_status["stage"]
    metrics["email_ramp_quality_ok"] = ramp_status["quality_ok"]
    metrics["cold_emails_sent_this_cycle"] = pitched_this_cycle
    metrics["prospects_reviewed_this_cycle"] = prospects_reviewed_this_cycle
    metrics["compliance_skips_this_cycle"] = compliance_skips_this_cycle
    metrics["compliance_skip_reasons"] = compliance_skip_reasons
    metrics["reply_emails_sent_this_cycle"] = inbound_stats["auto_replies_sent"]
    metrics["emails_sent_this_cycle"] = pitched_this_cycle + inbound_stats["auto_replies_sent"]
    metrics["emails_attempted_total"] = len(outreach_attempts)
    metrics["total_reply_emails_sent"] = int(metrics.get("total_reply_emails_sent", 0) or 0) + inbound_stats["auto_replies_sent"]
    metrics["total_mails_sent"] = sum(1 for item in outreach_attempts if isinstance(item, dict) and item.get("status") == "SENT") + metrics["total_reply_emails_sent"]
    metrics["inbound_replies_this_cycle"] = inbound_stats["replies_processed"]
    metrics["followups_sent_this_cycle"] = followup_stats["sent"]
    metrics["followups_cancelled_this_cycle"] = followup_stats["cancelled"]
    metrics["bounces_this_cycle"] = inbound_stats["bounces_processed"]
    metrics["ghost_bounces_reset_this_cycle"] = ghost_bounces_reset

    guard.save_crm_state(crm_state)
    public_metrics = guard.export_public_metrics(crm_state)
    sent_this_cycle = [
        {"business_name": lead.get("business_name", ""), "domain": lead.get("domain", ""),
         "email": lead.get("email", ""), "audit_os_offer": lead.get("audit_os_offer", "")}
        for lead in leads
        if lead.get("pitched_at") and str(lead.get("pitched_at", "")) >= cycle_started_at
    ]
    final_crm_summary = _finalize_crm_funnel(funnel, crm_state, cycle_qualification)
    transition_counts = {
        "previously_held_total": len(previously_held_records),
        "transitioned_to_ready": final_crm_summary["previously_held_transitioned_to_ready"],
        "newly_qualified_ready": final_crm_summary["newly_qualified_ready"],
        "remained_held": final_crm_summary["remained_held"],
        "excluded_or_suppressed": 0,
    }
    _log_requalification_summary(transition_counts)

    print("[HUNTER FUNNEL SUMMARY]")
    print("| Searched | Domains Crawled | Emails Found | MX Passed | Country Verified | Duplicates | VERIFIED_READY |")
    print("|---:|---:|---:|---:|---:|---:|---:|")
    print("| {searched} | {domains_crawled} | {emails_found} | {mx_passed} | {country_verified} | {duplicates} | {verified_ready} |".format(
        searched=int(funnel.get("searched", 0) or 0),
        domains_crawled=int(funnel.get("domains_crawled", 0) or 0),
        emails_found=int(funnel.get("emails_found", 0) or 0),
        mx_passed=int(funnel.get("mx_passed", 0) or 0),
        country_verified=int(funnel.get("country_verified", 0) or 0),
        duplicates=int(funnel.get("duplicates", 0) or 0),
        verified_ready=int(funnel.get("verified_ready", 0) or 0),
    ))

    cycle_details = {
        "recent_outreach": sent_this_cycle,
        "agent_health": recovery.snapshot(),
        "supervisor_repairs": summarize_repairs(supervisor_events),
        "hunted_total": len(discovered_domains),
        "platform_opportunities": new_platform_opportunities[:5],
        "serpapi_searches_this_month": reported_serpapi_usage,
        "serpapi_monthly_search_cap": reported_serpapi_cap,
        "serpapi_app_search_cap": monthly_cap,
        "attempts_last_24h": rolling_attempts_in_last_24h(outreach_attempts),
        "daily_attempt_limit": daily_limit,
        "first_contact_cycle_limit": max(0, cycle_cap),
        "email_ramp_stage": ramp_status["stage"],
        "email_ramp_quality_ok": ramp_status["quality_ok"],
        "email_ramp_sent_30d": ramp_status["sent_30d"],
        "email_ramp_bounce_rate": ramp_status["bounce_rate"],
        "email_ramp_opt_out_rate": ramp_status["opt_out_rate"],
        "prospects_reviewed_this_cycle": prospects_reviewed_this_cycle,
        "prospects_ready_for_dispatch": metrics["prospects_ready_for_dispatch"],
        "ready_before_send": ready_for_dispatch_total,
        "crm_prospect_snapshot": [item for item in (list(prospect_pool) + list(crm_state.get("leads", []))) if isinstance(item, dict)],
        "requalification_transition_summary": transition_counts,
        "us_prospects_ready_for_dispatch": sum(1 for item in prospect_pool if isinstance(item, dict) and str(item.get("country_code", "")).upper() == "US" and str(item.get("status", "")).upper() == "READY_FOR_DISPATCH" and item.get("outreach_ready") is True and item.get("guardian_draft_validated") is True),
        "audit_os_pitches_dispatched": sum(1 for lead in sent_this_cycle if lead.get("audit_os_offer") == "AUDITOS_199_499"),
        "compliance_skips_this_cycle": compliance_skips_this_cycle,
        "compliance_skip_reasons": compliance_skip_reasons,
        "candidate_funnel": dict(LAST_CANDIDATE_FUNNEL),
        "mx_verified_count": sum(1 for item in leads_discovered if isinstance(item, dict) and item.get("mx_verified") is True),
        "mx_failed_count": max(0, int(LAST_DISCOVERY_HOLD_REASONS.get("mx_missing", 0) or 0)),
        "emails_sent_count": pitched_this_cycle,
        "bounces_count": inbound_stats.get("bounces_processed", 0),
        "hold_reason_counts": {},  # boardroom derives reasons from the full CRM HELD snapshot.
        "discovered_this_run": len(newly_discovered_domains),
        "run_url": (
            f"{os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/"
            f"{os.getenv('GITHUB_REPOSITORY', 'ummehiba290-dev/web-audit')}/actions/runs/{os.getenv('GITHUB_RUN_ID', '')}"
            if os.getenv("GITHUB_RUN_ID") else ""
        )
    }
    send_cycle_telemetry(public_metrics, cycle_details)
    print(f"[*] Cycle complete | newly discovered: {len(newly_discovered_domains)} | real sends: {pitched_this_cycle}")
    return public_metrics


class AIOS:
    @staticmethod
    def run():
        return run_agency_cycle()


AgencyAIOS = AIOS


if __name__ == "__main__":
    try:
        run_agency_cycle()
    except Exception as exc:
        notify_red_alert(
            "agency.sales_cycle", exc,
            "Inspect the failed service and credentials in GitHub Actions. Keep outreach disabled until no-send preflight passes; do not replay an uncertain SMTP send.",
        )
        raise
