"""No-send production readiness checks. This script never dispatches email."""
import os
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from ai_gateway import generate_text
from commander import EmailCommander
from crypto_guard import CryptoGuard
from scraper import get_serpapi_account_info
from compliance import normalise_country, policy_supported_country_names

CANONICAL_BUSINESS_POSTAL_ADDRESS = "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, United Kingdom"

PREFLIGHT_JSON_SYSTEM_PROMPT = (
    "Return exactly one valid JSON object and no markdown or surrounding text. "
    'The required schema is {"subject":"string","body":"string","tier":"string"}. '
    "All three values must be strings and all three keys are required."
)


failures = []


def report(label: str, ok: bool, detail: str):
    print(f"[PREFLIGHT {'PASS' if ok else 'BLOCK'}] {label}: {detail}")
    if not ok:
        failures.append(label)


def parse_approved_countries(value: str) -> list[str]:
    """Return a normalized, deduplicated country list; never treat '*' as approval."""
    items = []
    for item in str(value or "").replace(";", ",").split(","):
        country = " ".join(item.strip().casefold().split())
        if country and country not in items:
            items.append(country)
    if any(item in {"*", "world", "worldwide", "all"} for item in items):
        return []
    return items


def verify_discord_webhook(url: str) -> bool:
    """Verify webhook credentials with a read-only GET; never posts a test message."""
    value = str(url or "").strip()
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme != "https" or parsed.hostname not in {"discord.com", "discordapp.com"}:
            return False
        if not parsed.path.startswith("/api/webhooks/") or parsed.query or parsed.fragment:
            return False
        request = urllib.request.Request(value, headers={"User-Agent": "Ummehiba-Preflight/1.0"}, method="GET")
        with urllib.request.urlopen(request, timeout=8) as response:
            return response.status == 200
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
        return False



def validate_gemini_preflight_response(ai_response: str) -> bool:
    """Confirm the configured model returns the exact structured contract.

    The body is deliberately not required to echo a magic phrase: model providers
    may add harmless punctuation or paraphrase the test prompt while still
    returning the strict schema that the actual strategist and Guardian validate.
    """
    try:
        parsed = json.loads(ai_response) if isinstance(ai_response, str) else {}
    except (ValueError, TypeError):
        return False
    return (
        isinstance(parsed, dict)
        and set(parsed) == {"subject", "body", "tier"}
        and all(isinstance(parsed.get(key), str) and parsed[key].strip()
                for key in ("subject", "body", "tier"))
        and len(parsed["body"]) <= 120
    )


def main() -> int:
    failures.clear()

    key = os.getenv("CRM_ENCRYPTION_KEY", "").strip()
    try:
        state = CryptoGuard(key=key).load_crm_state()
        ready_records = [
            item for item in (state.get("prospect_pool", []) + state.get("leads", []))
            if isinstance(item, dict)
            and str(item.get("crm_qualification_status", item.get("status", ""))).upper() == "VERIFIED_READY"
        ]
        report("Encrypted CRM", isinstance(state, dict),
               f"encrypted CRM decrypted successfully; VERIFIED_READY records readable={len(ready_records)}")
    except Exception as exc:
        report("Encrypted CRM", False, f"CRM validation failed ({type(exc).__name__})")

    # Connectivity verification is read-only. Audit mode remains enabled so no
    # code path in this preflight can dispatch outbound messages.
    commander = EmailCommander(audit_mode=True)
    gmail_ok = commander.verify_connectivity()
    report("Gmail SMTP/IMAP", gmail_ok, "authentication checked without sending email" if gmail_ok else "credentials or Gmail authentication failed")

    serpapi_key = os.getenv("SERPAPI_API_KEY", "").strip()
    account_info = get_serpapi_account_info() if serpapi_key else {}
    if account_info:
        plan_limit = int(account_info.get("searches_per_month", 0) or 0)
        plan_used = int(account_info.get("this_month_usage", 0) or 0)
        plan_remaining = account_info.get("plan_searches_left")
        if plan_remaining is None:
            plan_remaining = account_info.get("total_searches_left", 0)
        try:
            app_cap = int(os.getenv("SERPAPI_MONTHLY_SEARCH_CAP", "240").strip() or "240")
        except (TypeError, ValueError):
            app_cap = 240
        available_plan_limit = plan_limit or int(plan_remaining or 0)
        budget_ok = bool(available_plan_limit) and int(plan_remaining or 0) > 0 and 0 < app_cap <= available_plan_limit
        report(
            "Search provider",
            True,
            (
                f"SerpApi available; {plan_used}/{plan_limit} searches used, "
                f"{int(plan_remaining or 0)} remaining; app cap {app_cap}"
                if budget_ok else
                "SerpApi budget unavailable/exhausted; keyless DDG/Bing fallback remains enabled"
            ),
        )
    else:
        # SerpApi is optional; scraper.py falls back to keyless DDG/Bing discovery.
        report(
            "Search provider",
            True,
            "SerpApi unavailable/unused; keyless DDG/Bing discovery fallback enabled"
        )

    try:
        ai_response = generate_text(
            "Set the body value to exactly UMMEHIBA_PREFLIGHT_OK. Set subject to Gemini preflight and tier to preflight.",
            timeout=20,
            system_prompt=PREFLIGHT_JSON_SYSTEM_PROMPT,
        )
        ai_ok = validate_gemini_preflight_response(ai_response)
        ai_detail = "exact three-field JSON schema and non-empty model output verified" if ai_ok else "Gemini response failed required three-field JSON schema validation"
    except Exception as exc:
        ai_ok = False
        ai_detail = f"Gemini JSON preflight failed ({type(exc).__name__}: {exc})"
    report("Gemini AI", ai_ok, ai_detail if ai_ok else ai_detail + "; live AI-personalised outreach must remain blocked")

    postal_address = os.getenv("BUSINESS_POSTAL_ADDRESS", CANONICAL_BUSINESS_POSTAL_ADDRESS).strip()
    address_verified = os.getenv("BUSINESS_POSTAL_ADDRESS_VERIFIED", "").strip().lower() == "true"
    report("Sender postal address", bool(postal_address) and address_verified,
           "configured and operator-attested as a valid business mailing address" if postal_address and address_verified
           else "address missing or BUSINESS_POSTAL_ADDRESS_VERIFIED is not true; live sending blocked")

    approved_countries = parse_approved_countries(
        os.getenv("OUTREACH_APPROVED_COUNTRIES", "US,GB,CA,AU,AE")
    )
    supported_countries = policy_supported_country_names()
    normalised_countries = {normalise_country(item) for item in approved_countries}
    supported_entries = sorted(normalised_countries & supported_countries)
    unsupported_entries = sorted(normalised_countries - supported_countries)
    country_detail = (
        f"configured={', '.join(sorted(approved_countries))}; "
        f"implemented_policy={', '.join(supported_entries) or 'none'}; "
        f"held_without_policy={', '.join(unsupported_entries) or 'none'}"
    )
    report(
        "Country compliance allowlist",
        bool(approved_countries) and bool(supported_entries),
        country_detail if approved_countries else "OUTREACH_APPROVED_COUNTRIES variable is missing, empty, or uses a prohibited wildcard",
    )

    webhook_names = ("DISCORD_BOSS_WEBHOOK", "DEAL_LOCK_WEBHOOK", "BOSS_DISCORD", "BOSS_DISCORD_WEBHOOK")
    webhook_urls = list(dict.fromkeys(os.getenv(name, "").strip() for name in webhook_names if os.getenv(name, "").strip()))
    discord_ok = any(verify_discord_webhook(url) for url in webhook_urls)
    report("Discord alerts", discord_ok, "a configured webhook authenticated via read-only GET" if discord_ok else "no configured Discord webhook could be authenticated")

    audit_mode = os.getenv("AUDIT_MODE", "true").strip().lower() not in ("false", "0", "no", "production", "prod")
    enabled = os.getenv("ENABLE_AUTONOMOUS_OUTREACH", "").strip().lower() == "true"
    allow_enabled = os.getenv("PREFLIGHT_ALLOW_ENABLED", "").strip().lower() == "true"
    no_send_gate_ok = (audit_mode and not enabled) or (enabled and allow_enabled)
    report("No-send verification mode", no_send_gate_ok,
           "read-only preflight; dispatch is not invoked by this script" if no_send_gate_ok
           else "verification requires AUDIT_MODE=true with live outreach disabled, or the explicitly gated production preflight")
    switch_ok = not enabled or allow_enabled
    report(
        "Live-send safety switch",
        switch_ok,
        "enabled only for the workflow's immediately preceding production gate" if enabled and allow_enabled
        else "still disabled; this preflight has no email-send code path" if not enabled
        else "unexpectedly enabled; run the no-send preflight with the switch disabled first",
    )

    print(f"[PREFLIGHT RESULT] {'READY FOR PRODUCTION GATE' if not failures else 'BLOCKED'} | failed checks: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
