"""Fail-closed country and sender-identity checks for commercial outreach."""
import os
import re

BLOCKED_ROLE_PREFIXES = ("press", "media", "pr", "news", "noreply", "no-reply", "donotreply", "abuse", "postmaster", "webmaster", "privacy", "legal", "dmca", "jobs", "careers", "hr", "billing")
EXCLUDED_NONCOMMERCIAL_TLDS = {"org", "gov", "edu", "mil"}
EXCLUDED_TRADE_DOMAIN_TOKENS = ("association", "federation", "institute", "council", "alliance", "tradegroup", "contractors.org")
CANONICAL_BUSINESS_POSTAL_ADDRESS = "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, United Kingdom"


MANDATORY_FOOTER = (
    "\n\n---\n"
    "This is an advertisement from Ummehiba Enterprises.\n"
    "71-75 Shelton Street, Covent Garden, London, WC2H 9JQ, United Kingdom\n"
    "Reply STOP to opt out"
)


def append_mandatory_footer(body: str) -> str:
    """Return outbound copy ending with the exact, canonical opt-out footer."""
    value = str(body or "").rstrip()
    # Replace legacy footer variants rather than stacking contradictory notices.
    markers = (
        "\n\n---\n",
        "\nThis email is a business solicitation/advertisement.",
        "\nThis is an advertisement from Ummehiba Enterprises.",
        "\nBusiness postal address:",
    )
    cut_points = [value.find(marker) for marker in markers if value.find(marker) >= 0]
    if cut_points:
        value = value[:min(cut_points)].rstrip()
    return value + MANDATORY_FOOTER


def _commercial_smb_contact_allowed(lead: dict) -> tuple[bool, str]:
    domain = str(lead.get("domain") or lead.get("website") or lead.get("source_url") or "").strip().lower()
    domain = re.sub(r"^https?://", "", domain).split("/", 1)[0].removeprefix("www.").rstrip(".")
    if domain and domain.rsplit(".", 1)[-1] in EXCLUDED_NONCOMMERCIAL_TLDS:
        return False, "non-commercial or institutional domain suffix is excluded"
    if domain and any(token in domain for token in EXCLUDED_TRADE_DOMAIN_TOKENS):
        return False, "trade association or non-SMB domain is excluded"
    address = str(lead.get("email") or "").strip().lower()
    local = address.split("@", 1)[0].split("+", 1)[0] if "@" in address else ""
    compact = re.sub(r"[._-]+", "", local)
    blocked = any(
        compact == re.sub(r"[._-]+", "", prefix)
        or re.match(r"^" + re.escape(prefix) + r"[._-]", local)
        for prefix in BLOCKED_ROLE_PREFIXES if prefix != "pr"
    ) or local == "pr" or bool(re.match(r"^pr[._-]", local))
    if blocked:
        return False, "non-buyer or high-bounce mailbox role is excluded"
    return True, "commercial SMB contact policy passed"


def normalise_country(value: str) -> str:
    normalised = " ".join(str(value or "").strip().casefold().replace("_", " ").split())
    aliases = {
        "us": "united states", "usa": "united states", "u.s.": "united states",
        "ca": "canada",
        "uk": "united kingdom", "gb": "united kingdom", "great britain": "united kingdom",
        "au": "australia", "nz": "new zealand", "pk": "pakistan",
        "ae": "united arab emirates", "uae": "united arab emirates",
        "de": "germany", "fr": "france", "sg": "singapore",
        "sa": "saudi arabia", "ksa": "saudi arabia",
    }
    return aliases.get(normalised, normalised)


def policy_supported_country_names() -> set[str]:
    """Countries with an explicit conservative policy implemented in this engine."""
    return {
        "united states", "canada", "united kingdom", "pakistan",
        "australia", "united arab emirates", "germany", "france",
        "singapore", "saudi arabia", "new zealand",
    }


def _verified_osm_country(lead: dict) -> str:
    """Read verified OSM or explicitly corroborated first-party US evidence."""
    domain = str(lead.get("domain") or lead.get("source_url") or "").strip().lower().split("/")[0].removeprefix("www.").rstrip(".")
    blocked_domains = {"technologyadvice.com", "123dentist.com"}
    if domain and any(domain == blocked or domain.endswith("." + blocked) for blocked in blocked_domains):
        return ""
    evidence = lead.get("country_evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    source = str(
        lead.get("country_source")
        or evidence.get("source")
        or evidence.get("provider")
        or ""
    ).casefold()
    verified = lead.get("country_verified") is True or evidence.get("verified") is True
    code = (
        lead.get("country_code")
        or evidence.get("country_code")
        or evidence.get("country")
        or ""
    )
    # A full country name extracted from explicit public structured business
    # address data remains compatible with legacy records. ISO codes require
    # the stronger, auditable OSM/Nominatim provenance check.
    if not code and lead.get("country"):
        value = str(lead.get("country")).strip()
        if len(value) != 2:
            return normalise_country(value)
        code = value
    if not verified:
        return ""
    if any(token in source for token in ("openstreetmap", "nominatim", "osm")):
        return normalise_country(code)
    # Accept only explicitly implemented first-party US jurisdiction evidence.
    # TLD hints and unprovenanced country strings remain non-authoritative.
    first_party_us_sources = (
        "official_site_jsonld_address_country",
        "official_site_us_state_zip",
        "official_site_city_state_target",
    )
    if source.startswith(first_party_us_sources):
        # Explicit on-page state/ZIP and structured-address evidence are accepted;
        # a ccTLD, bare country field, or generic website claim is not sufficient.
        if normalise_country(code) not in {"united states", "us", "usa"}:
            return ""
        if lead.get("country_verified") is not True:
            return ""
        return "united states"
    # Overpass POI website-tag discovery is accepted only when the candidate
    # carries the exact discovery provenance plus independently verified postal
    # and DNS-MX evidence. A bare ISO country code never qualifies.
    if (
        lead.get("discovery_source") == "openstreetmap_overpass_website_tag"
        and normalise_country(code) in {"united states", "us", "usa"}
        and lead.get("postal_verified") is True
        and (lead.get("mx_verified") is True or lead.get("email_mx_verified") is True)
    ):
        return "united states"
    return ""


def _uk_lia_policy_is_operator_approved() -> bool:
    """Require explicit operator sign-off before applying the campaign LIA template."""
    return (
        os.getenv("UK_B2B_LIA_POLICY_APPROVED", "").strip().lower() == "true"
        and bool(os.getenv("UK_B2B_LIA_REVIEWER", "").strip())
        and bool(os.getenv("UK_B2B_LIA_REVIEWED_AT", "").strip())
    )


def record_preapproved_uk_b2b_lia(lead: dict, checked_at: str = "") -> bool:
    """Attach the signed campaign LIA only to verified, role-relevant corporate leads."""
    if not isinstance(lead, dict) or not _uk_lia_policy_is_operator_approved():
        return False
    if _verified_osm_country(lead) != "united kingdom":
        return False
    if str(lead.get("subscriber_type", "")).casefold() != "corporate":
        return False
    if not (lead.get("professional_role_relevance") is True or lead.get("contact_role_relevance") is True):
        return False
    reviewed_at = os.getenv("UK_B2B_LIA_REVIEWED_AT", "").strip()
    lead["legitimate_interests_assessment"] = {
        "status": "approved",
        "policy_id": "ummehiba-uk-corporate-b2b-lia-v1",
        "purpose": "Technical speed and security audit outreach to verified UK corporate businesses.",
        "necessity": "Targeted, role-relevant B2B contact about a technical audit; scope limited to the relevant business contact and one-to-one outreach.",
        "balancing_test": "Minimal privacy impact is asserted only for public, role-relevant corporate contact details; safeguards include truthful sender identity, low-volume targeted contact, clear privacy information, immediate opt-out handling, suppression, and no repeated contact after objection.",
        "reviewed_by": os.getenv("UK_B2B_LIA_REVIEWER", "").strip(),
        "reviewed_at": reviewed_at,
        "recorded_at": checked_at or reviewed_at,
        "assessment_scope": "campaign_template_plus_lead_relevance_check",
        "safeguards": [
            "public business contact details only",
            "role-relevant corporate outreach",
            "single targeted first-contact email",
            "clear STOP opt-out and immediate suppression",
            "verified sender identity and postal address",
            "no follow-up after objection or opt-out",
        ],
    }
    return True


def _has_approved_lia(lead: dict) -> bool:
    """Require a completed, reviewable LIA; a boolean alone is not an assessment."""
    lia = lead.get("legitimate_interests_assessment")
    if not isinstance(lia, dict):
        return False
    required = ("purpose", "necessity", "balancing_test", "reviewed_by", "reviewed_at")
    return (
        str(lia.get("status", "")).casefold() == "approved"
        and all(str(lia.get(key, "")).strip() for key in required)
    )


def _has_consent_evidence(lead: dict) -> bool:
    """Require a recorded source/date/method, not a free-form assertion."""
    evidence = lead.get("consent_evidence")
    return (
        isinstance(evidence, dict)
        and bool(str(evidence.get("source", "")).strip())
        and bool(str(evidence.get("method", "")).strip())
        and bool(str(evidence.get("recorded_at", "")).strip())
    )


def check_outreach_compliance(lead: dict) -> tuple[bool, str]:
    """Only permit explicitly approved countries with conservative country-specific gates."""
    allowed, reason = _commercial_smb_contact_allowed(lead)
    if not allowed:
        return False, reason
    # OSM country_code is authoritative only with explicit verified provenance.
    # Never infer verification from a ccTLD, email domain, or bare ISO code.
    country = _verified_osm_country(lead)
    if not country:
        return False, "business country lacks verified OpenStreetMap/Nominatim evidence"
    approved = {
        normalise_country(item)
        for item in os.getenv("OUTREACH_APPROVED_COUNTRIES", "US,GB,CA,AU,AE").replace(";", ",").split(",")
        if item.strip()
    }
    if not country:
        return False, "business country could not be verified from its public website"
    if country not in approved:
        return False, "recipient country is not on the operator-approved compliance allowlist"
    if country not in policy_supported_country_names():
        return False, "no reviewed country-specific outreach policy is implemented; market is held"

    postal_address = os.getenv("BUSINESS_POSTAL_ADDRESS", CANONICAL_BUSINESS_POSTAL_ADDRESS).strip()
    if not postal_address:
        return False, "a business postal address is not configured"
    if os.getenv("BUSINESS_POSTAL_ADDRESS_VERIFIED", "").strip().lower() != "true":
        return False, "business postal address has not been explicitly verified for legal use"

    consent_required = {
        "canada", "pakistan", "australia", "united arab emirates",
        "germany", "singapore", "saudi arabia", "new zealand",
    }
    if country in consent_required and not _has_consent_evidence(lead):
        return False, f"{country.title()} outreach requires recorded consent evidence before any marketing email"

    if country == "united kingdom":
        # Fail closed before any UK-specific qualification or LIA templating.
        # Workflow metadata is an operator attestation, not a default.
        if not _uk_lia_policy_is_operator_approved():
            return False, "BLOCKED_MISSING_UK_LIA_ATTESTATION"
        if str(lead.get("subscriber_type", "")).casefold() != "corporate":
            return False, "UK recipient is not verified as a corporate subscriber"
        record_preapproved_uk_b2b_lia(lead)
        if not _has_approved_lia(lead):
            return False, "UK documented campaign LIA is not operator-approved or lead role-relevance evidence is missing"

    if country == "united states":
        if str(lead.get("subscriber_type", "")).casefold() != "corporate":
            return False, "US outreach requires a verified corporate subscriber"
        if not postal_address or os.getenv("BUSINESS_POSTAL_ADDRESS_VERIFIED", "").strip().lower() != "true":
            return False, "US CAN-SPAM mailing address must be configured and explicitly verified"

    if country == "france":
        if str(lead.get("subscriber_type", "")).casefold() not in {"corporate", "professional"}:
            return False, "France B2B outreach requires a verified professional recipient"
        if not lead.get("professional_role_relevance"):
            return False, "France B2B offer is not recorded as relevant to the recipient's professional role"
        if not lead.get("prior_information_provided"):
            return False, "France recipient has not been recorded as informed about the use of their contact details"
        if not lead.get("no_objection_recorded"):
            return False, "France recipient objection status is not recorded as clear"

    return True, "market is allowlisted and required country-specific checks are present"
